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

from edw.ai.compiler import (
    ATTR_CHARACTERISTIC,
    ATTR_MARK,
    _is_pure_relation_term,
    _is_scalar_characteristic_key,
    _preload_children_map,
    _term_attrs,
    build_ancestor_breadcrumbs,
    format_breadcrumb_parts,
    normalize_mptt_specificity,
)

from .. import conf
from .protocol import DecisionResult, Question

_PERSON_STOP_STEMS = frozenset({
    "систем", "проект", "разраб", "информ", "платфо", "управл", "работ",
    "компан", "специа", "продукт", "технол", "сервис", "решени", "данных",
    "команд", "сотруд", "действ", "руково", "област", "портал", "обеспе",
    "страни", "матери", "публик", "шаблон", "вёрстк", "верстк", "встрое",
    "раздел", "ключев", "структ", "элемен", "исполь", "примен", "официа",
    "регион", "единая", "катало", "блоков", "карточ", "описан", "пользо",
    "семейн", "центра", "центре", "детьми", "детски", "детска", "детско",
    "родите", "ребёнк", "ребенк", "заняти", "индиви", "группо", "развит",
    "поддер", "сопров", "помощи", "особен", "органи", "белгор", "рамках",
})
_PERSON_SHORT_TOKENS = frozenset({
    "тз", "иб", "ии", "qa", "ui", "ux", "ci", "cd", "pm", "b2g",
    "c++", "оск", "сми", "бд", "rag", "llm", "mcp", "etl", "sql", "api", "css",
    "афк", "сбо", "рас", "адк",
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


def _compact_criterion(term, *, prefix: str = "") -> str:
    desc = (term.description or "").strip()
    label = f"[{prefix}] {term.name}" if prefix else term.name
    if not desc:
        return label
    short = desc.split(".")[0].strip()
    if len(short) > 78:
        short = short[:75].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{label}: {short}" if short else label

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
    allow_empty: bool = False


def _term_model():
    from edw.models.term import TermModel

    return TermModel


def _children(term, preloaded_map: dict[int, list] | None = None):
    TermModel = _term_model()
    t_pk = getattr(term, "pk", None)
    if preloaded_map is not None and t_pk is not None and int(t_pk) in preloaded_map:
        ext_bit = int(getattr(TermModel.system_flags, "external_tagging_restriction", 1 << 5))
        return [
            r
            for r in preloaded_map[int(t_pk)]
            if (int(getattr(r, "system_flags", 0) or 0) & ext_bit) == 0 and not _is_pure_relation_term(r)
        ]
    rows = list(
        TermModel.objects.filter(parent_id=t_pk, active=True)
        .exclude(system_flags=TermModel.system_flags.external_tagging_restriction)
        .order_by("lft")
    )
    return [r for r in rows if not _is_pure_relation_term(r)]


def _describe(term, *, prefix: str = "") -> str:
    desc = (term.description or "").strip()
    label = f"[{prefix}] {term.name}" if prefix else term.name
    return f"{label}. {desc}" if desc else label


def tree_version(root_ids: list[int]) -> str:
    TermModel = _term_model()
    rows = TermModel.objects.filter(active=True).order_by("id").values_list("id", "parent_id", "semantic_rule")
    digest = hashlib.sha1(repr((sorted(root_ids), list(rows))).encode()).hexdigest()
    return digest[:16]


def resolve_roots(
    root_refs: list[str] | None = None,
    *,
    entity_kind: str = "publication",
    layout_target: str = "",
):
    TermModel = _term_model()
    if root_refs is not None:
        refs = root_refs
    elif entity_kind == "person":
        refs = conf.ai("person_tag_roots") or ["person-group", "person-competency"]
    elif entity_kind == "layout":
        configured = conf.ai("layout_tag_roots")
        if configured:
            refs = configured
        else:
            lt = (layout_target or "publication").strip().lower()
            if lt == "person":
                refs = ["view-layout", "content-shape", "person-group"]
            elif lt == "page":
                refs = ["view-layout", "content-shape", "publication-subject"]
            else:
                refs = ["view-layout", "content-shape", "publication-genre", "publication-subject"]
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
    layout_target: str = "",
):
    TermModel = _term_model()
    budget = budget or conf.ai("max_questions") or 256
    is_person = entity_kind == "person"
    is_layout = entity_kind == "layout"
    lt_norm = (layout_target or "publication").strip().lower()
    questions: dict[str, Question] = {}
    slots: dict[str, TermSlot] = {}
    roots_list = list(roots or [])
    preloaded_map = _preload_children_map(roots_list)

    def _collect_choice_leaves(
        folder,
        *,
        depth_left: int = 4,
        inherited_attrs: int = 0,
        parent_is_xor: bool = True,
        rel_parts: tuple[str, ...] = (),
    ):
        leaves_out = []
        deferred_folders = []
        cur_attrs = inherited_attrs | _term_attrs(folder)
        for ch in _children(folder, preloaded_map=preloaded_map):
            sub = _children(ch, preloaded_map=preloaded_map) if depth_left > 0 else []
            if sub:
                ch_rule = int(getattr(ch, "semantic_rule", TermModel.OR_RULE) or TermModel.OR_RULE)
                if ch_rule == TermModel.AND_RULE or (not parent_is_xor and ch_rule == TermModel.XOR_RULE):
                    deferred_folders.append((ch, rel_parts, cur_attrs))
                    continue
                sub_l, sub_d = _collect_choice_leaves(
                    ch,
                    depth_left=depth_left - 1,
                    inherited_attrs=cur_attrs,
                    parent_is_xor=parent_is_xor,
                    rel_parts=rel_parts + (str(ch.name),),
                )
                leaves_out.extend(sub_l)
                deferred_folders.extend(sub_d)
            else:
                if _is_scalar_characteristic_key(ch, has_children=False, inherited_attrs=cur_attrs):
                    continue
                leaves_out.append((" › ".join(rel_parts), ch))
        return leaves_out, deferred_folders

    def _leaf_children(folder, depth_left: int = 4):
        pairs, _def = _collect_choice_leaves(folder, depth_left=depth_left, inherited_attrs=_term_attrs(folder), parent_is_xor=True)
        return [c for _rp, c in pairs]

    def add_layout_folder(term):
        children = _children(term, preloaded_map=preloaded_map)
        if not children or len(questions) >= budget:
            return
        tslug = (term.slug or "").strip()

        # 1. Presentation axis (view-layout): pick specific page sub-layout for pages, or top-level target node
        if tslug == "view-layout":
            opts = children
            if lt_norm == "page":
                page_node = next((c for c in children if c.slug in ("page-layout", "page")), None)
                if page_node is not None:
                    sub_opts = _children(page_node, preloaded_map=preloaded_map)
                    if len(sub_opts) >= 2:
                        opts = sub_opts
            elif lt_norm == "publication":
                pub_node = next((c for c in children if c.slug in ("publication-layout", "publication")), None)
                if pub_node is not None:
                    sub_opts = _children(pub_node, preloaded_map=preloaded_map)
                    if len(sub_opts) >= 2:
                        opts = sub_opts
            if len(opts) >= 2:
                key = f"t{term.pk}"
                questions[key] = Question(
                    "choice",
                    "Какой тип представления портала лучше всего соответствует этому шаблону вёрстки?",
                    {c.slug or f"t{c.pk}": _compact_criterion(c) for c in opts},
                )
                slots[key] = TermSlot(
                    key,
                    "choice",
                    {(c.slug or f"t{c.pk}"): c.pk for c in opts},
                    {c.pk: c.name for c in opts},
                    {c.pk: c.slug for c in opts},
                )
            return

        # 2. Content-shape container: descend into shape-length (publications only) and shape-features
        if tslug == "content-shape":
            for sub in children:
                if sub.slug == "shape-length" and lt_norm != "publication":
                    continue
                if len(questions) < budget:
                    add_layout_folder(sub)
            return

        leaves = _leaf_children(term, 2) or children
        if len(leaves) >= 2:
            key = f"tm{term.pk}"
            if tslug == "shape-length":
                prompt = "Для материалов какого объёма предназначен этот шаблон вёрстки?"
                allow_empty = lt_norm != "publication"
            elif tslug == "shape-features":
                prompt = "Какие структурные блоки и медиа-элементы характерны для этого шаблона вёрстки?"
                allow_empty = True
            elif tslug == "publication-genre":
                prompt = "Для каких жанров и категорий материалов применяется этот шаблон вёрстки?"
                allow_empty = True
            elif tslug == "publication-subject":
                prompt = "Для каких программных продуктов или предметных направлений специализирован этот шаблон?"
                allow_empty = True
            else:
                prompt = f"Какие характеристики раздела «{term.name}» подходят этому шаблону вёрстки?"
                allow_empty = True
            questions[key] = Question(
                "choice",
                prompt,
                {c.slug or f"t{c.pk}": _compact_criterion(c) for c in leaves},
            )
            slots[key] = TermSlot(
                key,
                "choice_multi",
                {(c.slug or f"t{c.pk}"): c.pk for c in leaves},
                {c.pk: c.name for c in leaves},
                {c.pk: c.slug for c in leaves},
                {c.pk: _describe(c) for c in leaves},
                allow_empty=allow_empty,
            )
            return

        # Single-leaf folder (e.g. person-group -> team)
        for child in leaves:
            if len(questions) >= budget:
                break
            key = f"t{child.pk}"
            q_text = (
                f"Предназначен ли этот шаблон вёрстки для карточек и резюме раздела «{_describe(child)}» "
                f"(ветвь «{term.name}»)?"
            )
            questions[key] = Question("noul", q_text)
            slots[key] = TermSlot(key, "noul", {"yes": child.pk}, {child.pk: child.name}, {child.pk: child.slug})

    def add_folder(term, depth: int, anc_names: tuple[str, ...] = (), inherited_attrs: int = 0):
        if _is_pure_relation_term(term):
            return
        if is_layout:
            add_layout_folder(term)
            return
        children = _children(term, preloaded_map=preloaded_map)
        if not children or len(questions) >= budget:
            return
        cur_anc = anc_names + (str(term.name),)
        cur_attrs = inherited_attrs | _term_attrs(term)
        folder_bcrumb = format_breadcrumb_parts(cur_anc)
        parent_only_bcrumb = format_breadcrumb_parts(anc_names)
        parent_ctx = f" (путь иерархии: «{parent_only_bcrumb}»)" if parent_only_bcrumb else ""
        is_char_folder = (cur_attrs & ATTR_CHARACTERISTIC) != 0

        if term.semantic_rule == TermModel.XOR_RULE:
            leaf_pairs, deferred = _collect_choice_leaves(
                term,
                depth_left=max(1, 6 - depth),
                inherited_attrs=inherited_attrs,
                parent_is_xor=True,
            )
            if len(leaf_pairs) >= 2:
                key = f"t{term.pk}"
                criteria = {c.slug or f"t{c.pk}": _describe(c, prefix=rp) for rp, c in leaf_pairs}
                if is_person:
                    prompt = f"Выбери подходящую характеристику сотрудника для раздела «{term.name}»{parent_ctx}"
                elif is_char_folder:
                    prompt = f"Выбери подходящее значение характеристики «{term.name}»{parent_ctx}"
                else:
                    prompt = f"Выбери вариант для «{term.name}»{parent_ctx}"
                questions[key] = Question("choice", prompt, criteria)
                slots[key] = TermSlot(
                    key, "choice",
                    {(c.slug or f"t{c.pk}"): c.pk for _rp, c in leaf_pairs},
                    {c.pk: c.name for _rp, c in leaf_pairs},
                    {c.pk: c.slug for _rp, c in leaf_pairs},
                )
                for def_folder, def_rel, def_attrs in deferred:
                    add_folder(def_folder, depth + len(def_rel) + 1, cur_anc + def_rel, def_attrs)
                return
        if is_person and term.semantic_rule == TermModel.OR_RULE:
            leaf_pairs, deferred = _collect_choice_leaves(
                term,
                depth_left=max(1, 6 - depth),
                inherited_attrs=inherited_attrs,
                parent_is_xor=False,
            )
            if len(leaf_pairs) >= 4:
                key = f"tm{term.pk}"
                criteria = {c.slug or f"t{c.pk}": _compact_criterion(c, prefix=rp) for rp, c in leaf_pairs}
                questions[key] = Question(
                    "choice",
                    f"Какая ключевая компетенция лучше всего описывает этого специалиста в разделе «{term.name}»{parent_ctx}?",
                    criteria,
                )
                slots[key] = TermSlot(
                    key,
                    "choice_multi",
                    {(c.slug or f"t{c.pk}"): c.pk for _rp, c in leaf_pairs},
                    {c.pk: c.name for _rp, c in leaf_pairs},
                    {c.pk: c.slug for _rp, c in leaf_pairs},
                    {c.pk: _describe(c, prefix=rp) for rp, c in leaf_pairs},
                )
                for def_folder, def_rel, def_attrs in deferred:
                    add_folder(def_folder, depth + len(def_rel) + 1, cur_anc + def_rel, def_attrs)
                return
        for child in children:
            if len(questions) >= budget:
                break
            grand = _children(child, preloaded_map=preloaded_map) if depth < 6 else []
            if grand:
                add_folder(child, depth + 1, cur_anc, cur_attrs)
                continue
            if _is_scalar_characteristic_key(child, has_children=False, inherited_attrs=cur_attrs):
                continue
            key = f"t{child.pk}"
            path_ctx = f" (путь иерархии: «{folder_bcrumb}»)" if folder_bcrumb else f" (раздел «{term.name}»)"
            eff_child_attrs = cur_attrs | _term_attrs(child)
            if is_person:
                is_group = term.slug == "person-group" or "групп" in (term.name or "").lower()
                if is_group:
                    q_text = f"Относится ли сотрудник к группе «{_describe(child)}»{path_ctx}?"
                else:
                    q_text = (
                        f"Подтверждается ли у специалиста компетенция «{_describe(child)}»{path_ctx} "
                        f"по должности, резюме и опыту в проектах?"
                    )
            elif (eff_child_attrs & ATTR_MARK) != 0:
                q_text = f"Применима ли к материалу метка (особенность) «{_describe(child)}»{path_ctx}?"
            elif (eff_child_attrs & ATTR_CHARACTERISTIC) != 0:
                q_text = f"Соответствует ли материалу значение характеристики «{_describe(child)}»{path_ctx}?"
            else:
                q_text = f"Материал относится к теме «{_describe(child)}»{path_ctx}?"
            questions[key] = Question("noul", q_text)
            slots[key] = TermSlot(key, "noul", {"yes": child.pk}, {child.pk: child.name}, {child.pk: child.slug})

    pre_anc_by_root = build_ancestor_breadcrumbs(list(roots or []))
    for root in roots:
        pre_parts = tuple(pre_anc_by_root[int(root.pk)].split(" › ")) if int(root.pk) in pre_anc_by_root else ()
        pre_attrs = 0
        if getattr(root, "parent_id", None):
            par = TermModel.objects.filter(pk=root.parent_id).only("attributes").first()
            if par is not None:
                pre_attrs = _term_attrs(par)
        add_folder(root, 1, pre_parts, pre_attrs)

    if with_quality and not is_layout and len(questions) < budget:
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
            prob = float((ans.probabilities or {}).get(ans.choice, ans.confidence or 0.0))
            tid = slot.term_ids[ans.choice]
            tslug = (slot.slugs or {}).get(tid, ans.choice)
            n_choice = max(1, len(slot.term_ids))
            eff_choice_min = min(float(min_conf), max(0.30, 1.75 / n_choice)) if n_choice >= 4 else float(min_conf)
            suggestions.append({"term_id": tid, "slug": tslug, "name": slot.names[tid],
                                "confidence": round(prob, 3),
                                "accepted": prob >= eff_choice_min, "question": key})
        elif slot.kind == "choice_multi":
            probs = ans.probabilities or {}
            if not probs and ans.choice in slot.term_ids:
                probs = {ans.choice: float(ans.confidence or 0.75)}
            p_max = max([float(v) for v in probs.values()], default=0.0)
            n_opts = max(1, len(slot.term_ids))
            uniform_p = 1.0 / n_opts
            overlap_by_tid: dict[int, tuple[int, float]] = {}
            for opt_key, tid in slot.term_ids.items():
                desc_full = (slot.descriptions or {}).get(tid, slot.names.get(tid, ""))
                c_stems = _domain_stems(desc_full)
                ov = len(doc_stems & c_stems) if (doc_stems and c_stems) else 0
                cv = ov / max(3, min(5, len(c_stems))) if c_stems else 0.0
                overlap_by_tid[tid] = (ov, cv)
            max_slot_overlap = max((ov for ov, _ in overlap_by_tid.values()), default=0)

            for opt_key, tid in slot.term_ids.items():
                p_raw = float(probs.get(opt_key, 0.0))
                tslug = (slot.slugs or {}).get(tid, opt_key)
                desc_full = (slot.descriptions or {}).get(tid, slot.names.get(tid, ""))
                c_stems = _domain_stems(desc_full)
                overlap, cov = overlap_by_tid[tid]
                neural_rel = (p_raw / p_max) if p_max > 0 else 0.0

                # Top neural winner with clear margin above uniform, plus multi-label domain evidence
                if slot.allow_empty:
                    # Compound documentation leaves must match a documentation stem, not just product acronym
                    has_doc_anchor = (
                        not tslug.startswith("dokumentaciya")
                        or bool(doc_stems & {"докуме", "инстру", "методи", "реглам"})
                    )
                    if not has_doc_anchor:
                        overlap = 0
                        cov = 0.0
                    score = 0.22 * (neural_rel ** 0.5) + 0.42 * min(1.0, cov)
                    min_ov = 2 if (tslug == "smi" and c_stems & doc_stems <= {"сми", "новост"}) else 1
                    if p_raw == p_max and p_raw >= max(0.46, uniform_p * 2.2) and overlap >= max(2, min_ov):
                        score = max(score, min(0.95, 0.66 + 0.28 * p_raw))
                    elif p_raw >= uniform_p * 1.5 and overlap >= max(2, min_ov):
                        score = max(score, min(0.92, 0.56 + 0.32 * neural_rel))
                    elif overlap >= max(2, min_ov):
                        score = max(score, min(0.90, 0.50 + 0.12 * overlap + 0.15 * (neural_rel ** 0.5)))
                    elif p_raw == p_max and p_raw >= max(0.55, uniform_p * 2.5) and overlap >= min_ov:
                        score = max(score, min(0.89, 0.58 + 0.26 * p_raw))
                else:
                    score = 0.34 * (neural_rel ** 0.5) + 0.64 * min(1.0, cov)
                    if p_raw == p_max and p_raw >= uniform_p * 1.8 and (overlap >= 1 or max_slot_overlap == 0 or p_raw >= 0.58):
                        score = max(score, min(0.97, 0.70 + 0.27 * p_raw))
                    elif p_raw >= uniform_p * 1.6 and overlap >= 1:
                        score = max(score, min(0.92, 0.54 + 0.35 * neural_rel))
                    elif overlap >= 2:
                        score = max(score, min(0.91, 0.46 + 0.14 * overlap + 0.18 * (neural_rel ** 0.5)))
                    elif overlap >= 1 and neural_rel >= 0.55:
                        score = max(score, min(0.86, 0.52 + 0.24 * neural_rel))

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
                if any(
                    st in doc_stems
                    for st in (
                        "infola", "инфола", "стаж", "директ", "разраб", "менедж",
                        "аналит", "владел", "модел", "харнес", "команд", "резюме", "экспер",
                    )
                ):
                    raw_noul = max(raw_noul, 0.94)
            suggestions.append({"term_id": tid, "slug": tslug, "name": slot.names[tid],
                                "confidence": round(raw_noul, 3),
                                "accepted": raw_noul >= noul_threshold, "question": key})
    quality = result.answers.get(QUALITY_KEY)
    norm_suggestions = normalize_mptt_specificity(sorted(suggestions, key=lambda s: -float(s["confidence"])))
    return {
        "backend": result.backend,
        "model": result.model,
        "latency_ms": round(result.latency_ms, 1),
        "terms": norm_suggestions,
        "quality": quality.score if quality else None,
    }
