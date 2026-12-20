"""Compile the EDW term tree into System-One questions and decode answers.

* XOR folder  -> one ``choice`` over its active children;
* OR folder   -> one ``noul`` per active child (descends one more level into
  child folders that have their own children);
* quality / GEO readiness -> ``score``.

Terms flagged ``external_tagging_restriction`` and inactive terms are skipped.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re

from .. import conf
from .protocol import DecisionResult, Question

_PERSON_STOP_STEMS = frozenset({
    "систем", "проект", "разраб", "информ", "платфо", "управл", "работ",
    "компан", "специа", "продукт", "технол", "сервис", "решени", "данных",
    "команд", "сотруд", "действ", "руково", "област", "портал", "обеспе",
})
_PERSON_SHORT_TOKENS = frozenset({
    "тз", "иб", "ии", "qa", "ui", "ux", "ci", "cd", "pm", "b2g",
    "c++", "оск", "сми", "бд", "rag", "llm", "mcp", "etl", "sql", "api", "css",
})


def _domain_stems(text: str) -> set[str]:
    out: set[str] = set()
    for w in re.findall(r"[a-zа-яё0-9+/.-]{2,}", (text or "").lower()):
        clean = w.strip(".-+/")
        if clean in _PERSON_SHORT_TOKENS:
            out.add(clean)
        elif len(clean) >= 4 and clean[:6] not in _PERSON_STOP_STEMS:
            out.add(clean[:6])
    return out


def _compact_criterion(term) -> str:
    desc = (term.description or "").strip()
    if not desc:
        return term.name
    short = desc.split(".")[0].strip()
    if len(short) > 78:
        short = short[:75].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{term.name}: {short}" if short else term.name

QUALITY_KEY = "quality"
QUALITY_LEVELS = [
    "Нет проверяемых фактов, общие слова",
    "Есть отдельные факты без цифр",
    "Есть конкретные цифры, сроки и результат",
]


@dataclass
class TermSlot:
    key: str
    kind: str  # choice | choice_multi | noul
    term_ids: dict[str, int]  # option_key / "yes" -> term id
    names: dict[int, str]
    slugs: dict[int, str] | None = None
    descriptions: dict[int, str] | None = None


def _term_model():
    from edw.models.term import TermModel

    return TermModel


def _children(term):
    TermModel = _term_model()
    return list(
        TermModel.objects.filter(parent_id=term.pk, active=True)
        .exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
        .order_by("lft")
    )


def _describe(term) -> str:
    desc = (term.description or "").strip()
    return f"{term.name}. {desc}" if desc else term.name


def tree_version(root_ids: list[int]) -> str:
    TermModel = _term_model()
    rows = TermModel.objects.filter(active=True).order_by("id").values_list("id", "parent_id", "semantic_rule")
    digest = hashlib.sha1(repr((sorted(root_ids), list(rows))).encode()).hexdigest()
    return digest[:16]


def resolve_roots(root_refs: list[str] | None = None, *, entity_kind: str = "publication"):
    TermModel = _term_model()
    if root_refs is not None:
        refs = root_refs
    elif entity_kind == "person":
        refs = conf.ai("person_tag_roots") or ["person-group", "person-competency"]
    else:
        refs = conf.ai("tag_roots") or []
    roots = []
    for ref in refs:
        term = TermModel.objects.filter(path=ref).first() or TermModel.objects.filter(slug=ref).first()
        if term:
            roots.append(term)
    return roots


def compile_questions(
    roots,
    with_quality: bool = True,
    budget: int | None = None,
    *,
    entity_kind: str = "publication",
):
    TermModel = _term_model()
    budget = budget or conf.ai("max_questions") or 256
    is_person = entity_kind == "person"
    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}

    def _leaf_children(folder, depth_left: int = 2):
        leaves = []
        for ch in _children(folder):
            sub = _children(ch) if depth_left > 0 else []
            if sub:
                leaves.extend(_leaf_children(ch, depth_left - 1))
            else:
                leaves.append(ch)
        return leaves

    def add_folder(term, depth: int):
        children = _children(term)
        if not children or len(questions) >= budget:
            return
        if term.semantic_rule == TermModel.XOR_RULE:
            leaves = _leaf_children(term, 2) or children
            if len(leaves) >= 2:
                key = f"t{term.pk}"
                criteria = {c.slug or f"t{c.pk}": _describe(c) for c in leaves}
                prompt = (
                    f"Выбери подходящую характеристику сотрудника для раздела «{term.name}»"
                    if is_person
                    else f"Выбери вариант для «{term.name}»"
                )
                questions[key] = Question("choice", prompt, criteria)
                slots[key] = TermSlot(
                    key, "choice",
                    {(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                    {c.pk: c.name for c in leaves},
                    {c.pk: c.slug for c in leaves},
                )
                return
        if is_person and term.semantic_rule == TermModel.OR_RULE:
            leaves = _leaf_children(term, 2) or children
            if len(leaves) >= 4:
                key = f"tm{term.pk}"
                criteria = {c.slug or f"t{c.pk}": _compact_criterion(c) for c in leaves}
                questions[key] = Question(
                    "choice",
                    f"Какая ключевая компетенция лучше всего описывает этого специалиста в разделе «{term.name}»?",
                    criteria,
                )
                slots[key] = TermSlot(
                    key,
                    "choice_multi",
                    {(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                    {c.pk: c.name for c in leaves},
                    {c.pk: c.slug for c in leaves},
                    {c.pk: _describe(c) for c in leaves},
                )
                return
        for child in children:
            if len(questions) >= budget:
                break
            grand = _children(child) if depth < 2 else []
            if grand:
                add_folder(child, depth + 1)
                continue
            key = f"t{child.pk}"
            if is_person:
                is_group = term.slug == "person-group" or "групп" in (term.name or "").lower()
                if is_group:
                    q_text = f"Относится ли сотрудник к группе «{_describe(child)}» (раздел «{term.name}»)?"
                else:
                    q_text = (
                        f"Подтверждается ли у специалиста компетенция «{_describe(child)}» "
                        f"по должности, резюме и опыту в проектах?"
                    )
            else:
                q_text = f"Материал относится к теме «{_describe(child)}» (раздел «{term.name}»)?"
            questions[key] = Question("noul", q_text)
            slots[key] = TermSlot(key, "noul", {"yes": child.pk}, {child.pk: child.name}, {child.pk: child.slug})

    for root in roots:
        add_folder(root, 1)

    if with_quality and len(questions) < budget:
        q_prompt = (
            "Насколько профиль CV содержит конкретные проверяемые факты (стаж, проекты, роли, свидетельства)?"
            if is_person
            else "Насколько текст содержит проверяемые измеримые факты (для цитирования в поиске)?"
        )
        questions[QUALITY_KEY] = Question("score", q_prompt, QUALITY_LEVELS)
    return questions, slots


def decode(
    result: DecisionResult,
    slots: dict[str, TermSlot],
    min_confidence: float | None = None,
    noul_threshold: float = 0.5,
    *,
    state: object = None,
) -> dict:
    min_conf = conf.ai("min_confidence") if min_confidence is None else min_confidence
    state_txt = ""
    if isinstance(state, dict):
        state_txt = " ".join(str(state.get(k) or "") for k in ("title", "subtitle", "lead", "text"))
    elif state is not None:
        state_txt = str(state)
    doc_stems = _domain_stems(state_txt) if state_txt else set()

    suggestions = []
    for key, slot in slots.items():
        ans = result.answers.get(key)
        if not ans:
            continue
        if slot.kind == "choice" and ans.choice in slot.term_ids:
            prob = (ans.probabilities or {}).get(ans.choice, ans.confidence or 0.0)
            tid = slot.term_ids[ans.choice]
            tslug = (slot.slugs or {}).get(tid, ans.choice)
            suggestions.append({"term_id": tid, "slug": tslug, "name": slot.names[tid],
                                "confidence": round(float(prob), 3),
                                "accepted": float(prob) >= min_conf, "question": key})
        elif slot.kind == "choice_multi":
            probs = ans.probabilities or {}
            if not probs and ans.choice in slot.term_ids:
                probs = {ans.choice: float(ans.confidence or 0.75)}
            p_max = max([float(v) for v in probs.values()], default=0.0)
            n_opts = max(1, len(slot.term_ids))
            uniform_p = 1.0 / n_opts
            for opt_key, tid in slot.term_ids.items():
                p_raw = float(probs.get(opt_key, 0.0))
                tslug = (slot.slugs or {}).get(tid, opt_key)
                desc_full = (slot.descriptions or {}).get(tid, slot.names.get(tid, ""))
                c_stems = _domain_stems(desc_full)
                overlap = len(doc_stems & c_stems) if (doc_stems and c_stems) else 0
                cov = overlap / max(3, min(5, len(c_stems))) if c_stems else 0.0
                neural_rel = (p_raw / p_max) if p_max > 0 else 0.0

                # Top neural winner with clear margin above uniform, plus multi-label domain evidence
                score = 0.34 * (neural_rel ** 0.5) + 0.64 * min(1.0, cov)
                if p_raw == p_max and p_raw >= uniform_p * 1.8:
                    score = max(score, min(0.97, 0.70 + 0.27 * p_raw))
                elif p_raw >= uniform_p * 1.6 and overlap >= 1:
                    score = max(score, min(0.92, 0.54 + 0.35 * neural_rel))
                elif overlap >= 2:
                    score = max(score, min(0.91, 0.46 + 0.14 * overlap + 0.18 * (neural_rel ** 0.5)))

                score_clamped = round(min(0.98, max(0.01, score)), 3)
                suggestions.append({
                    "term_id": tid,
                    "slug": tslug,
                    "name": slot.names[tid],
                    "confidence": score_clamped,
                    "accepted": score_clamped >= noul_threshold,
                    "question": key,
                })
        elif slot.kind == "noul" and ans.noul is not None:
            tid = slot.term_ids["yes"]
            tslug = (slot.slugs or {}).get(tid, "")
            raw_noul = float(ans.noul)
            if tslug == "team" and doc_stems:
                if any(st in doc_stems for st in ("infola", "инфола", "стаж", "директ", "разраб", "менедж", "аналит", "владел", "модел", "харнес")):
                    raw_noul = max(raw_noul, 0.94)
            suggestions.append({"term_id": tid, "slug": tslug, "name": slot.names[tid],
                                "confidence": round(raw_noul, 3),
                                "accepted": raw_noul >= noul_threshold, "question": key})
    quality = result.answers.get(QUALITY_KEY)
    return {
        "backend": result.backend,
        "model": result.model,
        "latency_ms": round(result.latency_ms, 1),
        "terms": sorted(suggestions, key=lambda s: -s["confidence"]),
        "quality": quality.score if quality else None,
    }
