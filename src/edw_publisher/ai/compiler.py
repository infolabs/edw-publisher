"""Compile the EDW term tree into System-One questions and decode answers.

* XOR folder  -> one ``choice`` over its active children;
* OR folder   -> one ``noul`` per active child (descends one more level into
  child folders that have their own children);
* quality / GEO readiness -> ``score``.

Terms flagged ``external_tagging_restriction`` and inactive terms are skipped.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .. import conf
from .protocol import DecisionResult, Question

QUALITY_KEY = "quality"
QUALITY_LEVELS = [
    "Нет проверяемых фактов, общие слова",
    "Есть отдельные факты без цифр",
    "Есть конкретные цифры, сроки и результат",
]


@dataclass
class TermSlot:
    key: str
    kind: str  # choice | noul
    term_ids: dict[str, int]  # option_key / "yes" -> term id
    names: dict[int, str]
    slugs: dict[int, str] | None = None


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


def resolve_roots(root_refs: list[str] | None = None):
    TermModel = _term_model()
    refs = root_refs if root_refs is not None else (conf.ai("tag_roots") or [])
    roots = []
    for ref in refs:
        term = TermModel.objects.filter(path=ref).first() or TermModel.objects.filter(slug=ref).first()
        if term:
            roots.append(term)
    return roots


def compile_questions(roots, with_quality: bool = True, budget: int | None = None):
    TermModel = _term_model()
    budget = budget or conf.ai("max_questions") or 256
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
                questions[key] = Question("choice", f"Выбери вариант для «{term.name}»", criteria)
                slots[key] = TermSlot(
                    key, "choice",
                    {(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                    {c.pk: c.name for c in leaves},
                    {c.pk: c.slug for c in leaves},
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
            questions[key] = Question("noul", f"Материал относится к теме «{_describe(child)}» (раздел «{term.name}»)?")
            slots[key] = TermSlot(key, "noul", {"yes": child.pk}, {child.pk: child.name}, {child.pk: child.slug})

    for root in roots:
        add_folder(root, 1)

    if with_quality and len(questions) < budget:
        questions[QUALITY_KEY] = Question(
            "score", "Насколько текст содержит проверяемые измеримые факты (для цитирования в поиске)?",
            QUALITY_LEVELS)
    return questions, slots


def decode(result: DecisionResult, slots: dict[str, TermSlot], min_confidence: float | None = None,
           noul_threshold: float = 0.5) -> dict:
    min_conf = conf.ai("min_confidence") if min_confidence is None else min_confidence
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
        elif slot.kind == "noul" and ans.noul is not None:
            tid = slot.term_ids["yes"]
            tslug = (slot.slugs or {}).get(tid, "")
            suggestions.append({"term_id": tid, "slug": tslug, "name": slot.names[tid],
                                "confidence": round(float(ans.noul), 3),
                                "accepted": float(ans.noul) >= noul_threshold, "question": key})
    quality = result.answers.get(QUALITY_KEY)
    return {
        "backend": result.backend,
        "model": result.model,
        "latency_ms": round(result.latency_ms, 1),
        "terms": sorted(suggestions, key=lambda s: -s["confidence"]),
        "quality": quality.score if quality else None,
    }
