"""Analysis service: structural tagger + System-One + template routing.

Used by the admin «Предразметка» button, by ``publisher_analyze_draft`` (MCP)
and by the AI job worker.
"""
from __future__ import annotations

import logging
from typing import Any

from django.apps import apps
from django.utils import timezone

from edw.ai.state import collect_entity_edw_metadata_lines, merge_edw_metadata_into_state

from .. import conf
from ..blocks import registry as block_registry
from ..blocks.loader import RenderedBlock, blocks_text, load_blocks
from . import backends, compiler, resolver, structural

log = logging.getLogger(__name__)


def _model(key):
    name = conf.get(key)
    return apps.get_model(name) if name else None


def infer_entity_kind(entity=None, explicit: str = "", payload: dict | None = None) -> str:
    exp = (explicit or "").strip().lower()
    if exp == "layouttemplate":
        return "layout"
    if exp in ("publication", "page", "person", "layout"):
        return exp
    if entity is not None:
        real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
        mname = getattr(getattr(real, "_meta", None), "model_name", "")
        if mname == "layouttemplate" or (hasattr(real, "template_code") and hasattr(real, "target")):
            return "layout"
        if mname == "person" or (hasattr(real, "bio") and hasattr(real, "position")):
            return "person"
        if mname == "page" or (hasattr(real, "path") and not hasattr(real, "status")):
            return "page"
        return "publication"
    if isinstance(payload, dict):
        if payload.get("layout_id") or ("template_code" in payload and payload.get("target")):
            return "layout"
        if payload.get("person_id") or (
            not payload.get("title")
            and any(payload.get(k) for k in ("name", "position", "bio", "headline", "experience_years"))
        ):
            return "person"
        if payload.get("page_id"):
            return "page"
    return "publication"


def _linked_person_projects_text(person_pk: int | None) -> str:
    if not person_pk:
        return ""
    snippets: list[str] = []
    try:
        from edw.models.entity import EntityModel
        from edw.models.related import EntityRelationModel

        pub_ids = list(
            EntityRelationModel.objects.filter(to_entity_id=int(person_pk))
            .values_list("from_entity_id", flat=True)
            .distinct()[:10]
        )
        if pub_ids:
            for ent in EntityModel.objects.filter(pk__in=pub_ids, active=True):
                real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
                t = str(getattr(real, "title", "") or "").strip()
                ld = str(getattr(real, "lead", "") or "").strip()[:180]
                if t:
                    snippets.append(f"{t} ({ld})" if ld else t)
    except Exception:
        pass

    # Also extract short paragraphs where this person is cross-referenced via data-entity-ref="<pk>"
    try:
        import re as _re
        from django.db.models import TextField
        from django.db.models.functions import Cast

        Block = _model("BLOCK_MODEL")
        if Block is not None:
            marker_dq = f'data-entity-ref="{int(person_pk)}"'
            marker_sq = f"data-entity-ref='{int(person_pk)}'"
            rows = list(
                Block.objects.annotate(_dt=Cast("data", output_field=TextField()))
                .filter(_dt__contains=str(int(person_pk)))
                .exclude(entity_id=int(person_pk))[:12]
            )
            for row in rows:
                raw_html = str((row.data or {}).get("html") or "")
                if marker_dq not in raw_html and marker_sq not in raw_html:
                    continue
                # Extract only the local <article>/<section> or +-260 char window around this person's ref
                for m_ref in _re.finditer(
                    rf"""data-entity-ref=["']{int(person_pk)}["']""",
                    raw_html,
                ):
                    pos = m_ref.start()
                    art_open = raw_html.rfind("<article", max(0, pos - 1400), pos)
                    art_close = raw_html.find("</article>", pos, min(len(raw_html), pos + 1600))
                    if art_open != -1 and art_close != -1:
                        window_html = raw_html[art_open : art_close + 10]
                    else:
                        window_html = raw_html[max(0, pos - 220) : min(len(raw_html), pos + 360)]
                    plain = _re.sub(r"<[^>]+>", " ", window_html)
                    plain = _re.sub(r"\s+", " ", plain).strip()
                    if plain and plain not in snippets:
                        snippets.append(plain[:420])
                    if len(snippets) >= 6:
                        break
                if len(snippets) >= 6:
                    break
    except Exception:
        pass

    return ("Участие в проектах и материалах портала: " + " ; ".join(snippets)) if snippets else ""


def build_person_state(
    *,
    name: str = "",
    position: str = "",
    experience_years: Any = None,
    headline: str = "",
    bio: str = "",
    geo_summary: str = "",
    key_facts: Any = None,
    blocks_body: str = "",
    person_pk: int | None = None,
) -> dict:
    nm = (name or "").strip()
    pos = (position or "").strip()
    hd = (headline or "").strip()
    bio_txt = (bio or "").strip()
    geo_txt = (geo_summary or "").strip()

    header_title = f"{nm} — {pos}" if (nm and pos) else (nm or pos)
    sub_parts: list[str] = []
    if hd:
        sub_parts.append(hd)
    if experience_years not in (None, ""):
        sub_parts.append(f"Стаж в ИТ: {experience_years} лет")

    lead_txt = bio_txt or geo_txt
    body_parts: list[str] = []
    if geo_txt and geo_txt != lead_txt:
        body_parts.append(geo_txt)
    if isinstance(key_facts, (list, tuple)):
        facts_clean = [str(f).strip() for f in key_facts if str(f).strip()]
        if facts_clean:
            body_parts.append("Ключевые факты: " + "; ".join(facts_clean))
    elif isinstance(key_facts, str) and key_facts.strip():
        body_parts.append("Ключевые факты: " + key_facts.strip())
    if blocks_body:
        body_parts.append(blocks_body)
    linked_txt = _linked_person_projects_text(person_pk)
    if linked_txt:
        body_parts.append(linked_txt)

    return {
        "title": header_title[:300],
        "subtitle": " · ".join(sub_parts)[:260],
        "lead": lead_txt[:2000],
        "text": "\n\n".join(body_parts)[:12000],
    }


def build_layout_state(
    *,
    key: str = "",
    title: str = "",
    target: str = "publication",
    is_default: bool = False,
    description: str = "",
    template_code: str = "",
) -> dict:
    """Build System-One input state for a ``LayoutTemplate`` from metadata, annotation, and DTL code signals."""
    from ..template_sandbox import inspect_filesystem_chain

    clean_key = (key or "").strip()
    clean_title = (title or "").strip()
    clean_target = (target or "publication").strip().lower()
    if clean_target not in ("publication", "page", "person"):
        clean_target = "publication"
    target_labels = {
        "publication": "Публикация",
        "page": "Страница",
        "person": "Персона / корпоративное резюме (CV)",
    }
    desc_txt = (description or "").strip()
    code_sources: list[str] = []
    if (template_code or "").strip():
        code_sources.append(template_code.strip())
    try:
        chain_info = inspect_filesystem_chain(clean_target, clean_key)
        chain = chain_info.get("chain") or []
        if chain:
            entry_src = str(chain[0].get("source") or "")
            if entry_src:
                code_sources.append(entry_src)
            if len(chain) > 1 and len(entry_src.splitlines()) <= 5:
                parent_src = str(chain[1].get("source") or "")
                if parent_src and "block page_breadcrumbs %}{% endblock" not in entry_src:
                    code_sources.append(parent_src[:4000])
    except Exception:
        pass

    combined_code = "\n".join(code_sources).lower()
    signals: list[str] = []
    if "block page_breadcrumbs %}{% endblock" in combined_code or clean_key == "bez-hlebnyh-kroshek":
        signals.append("Шапка раздела и хлебные крошки отключены (без хлебных крошек).")
    elif "breadcrumbs.html" in combined_code:
        signals.append("Верхняя шапка с хлебными крошками и заголовком.")
    if 'id="index"' in combined_code or clean_key == "home":
        signals.append("Главная корневая витринная страница портала на всю ширину.")
    if "page-product" in combined_code or "программный продукт" in combined_code:
        signals.append("Продуктовый лендинг с кнопками демонстрации и ссылкой на Реестр ПО.")
    if "case-study" in combined_code or "кейс внедрения" in combined_code:
        signals.append("Кейс внедрения информационного портала: команда проекта, ключевые факты и метрики KPI.")
    if "person-cv" in combined_code or "mk-cv-hero" in combined_code:
        signals.append("Персональная карточка сотрудника команды и печатное резюме CV в PDF.")
    if "geo_capsule.html" in combined_code:
        signals.append("Встроенная капсула ключевых фактов GEO.")
    if "col-lg-8" in combined_code and "col-lg-4" in combined_code:
        signals.append("Двухколоночная сетка 8/12 + правый сайдбар 4/12.")
    if "'figure'" in combined_code or '"figure"' in combined_code:
        signals.append("Поддержка ведущей иллюстрации figure и фотогалереи gallery.")

    header_title = f"{clean_title} ({clean_key})" if (clean_title and clean_key) else (clean_title or clean_key)
    sub_parts = [f"Тип представления: {target_labels.get(clean_target, clean_target)}"]
    if is_default:
        sub_parts.append("Базовый шаблон по умолчанию")
    if clean_key:
        sub_parts.append(f"Файл: layouts/{clean_key}.html")

    return {
        "title": header_title[:300],
        "subtitle": " · ".join(sub_parts)[:260],
        "lead": desc_txt[:2500],
        "text": ("Структурные признаки кода шаблона: " + " ".join(signals))[:4000] if signals else "",
        "layout_target": clean_target,
        "layout_key": clean_key,
    }


def build_state(entity, blocks=None) -> dict:
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    kind = infer_entity_kind(real)
    if kind == "layout":
        return build_layout_state(
            key=getattr(real, "key", ""),
            title=getattr(real, "title", ""),
            target=getattr(real, "target", "publication"),
            is_default=bool(getattr(real, "is_default", False)),
            description=getattr(real, "description", ""),
            template_code=getattr(real, "template_code", ""),
        )
    blocks = blocks if blocks is not None else load_blocks([real.pk], live_only=False).get(real.pk, [])
    routed = [b for b in blocks if not getattr(b, "skip_routing", False)]
    text = blocks_text(routed or blocks)
    if kind == "person":
        raw_st = build_person_state(
            name=getattr(real, "name", ""),
            position=getattr(real, "position", ""),
            experience_years=getattr(real, "experience_years", None),
            headline=getattr(real, "headline", ""),
            bio=getattr(real, "bio", ""),
            geo_summary=getattr(real, "geo_summary", ""),
            key_facts=getattr(real, "key_facts", None),
            blocks_body=text,
            person_pk=getattr(real, "pk", None),
        )
        return merge_edw_metadata_into_state(raw_st, collect_entity_edw_metadata_lines(real))
    raw_st = {
        "title": getattr(real, "title", ""),
        "subtitle": getattr(real, "subtitle", ""),
        "lead": getattr(real, "lead", ""),
        "text": text[:12000],
    }
    return merge_edw_metadata_into_state(raw_st, collect_entity_edw_metadata_lines(real))


def analyze_text(state: Any, roots=None, chain=None, *, entity_kind: str = "publication") -> dict:
    layout_target = state.get("layout_target", "") if isinstance(state, dict) else ""
    roots = (
        roots
        if roots is not None
        else compiler.resolve_roots(entity_kind=entity_kind, layout_target=layout_target)
    )
    questions, slots = compiler.compile_questions(
        roots,
        with_quality=(entity_kind != "layout"),
        entity_kind=entity_kind,
        layout_target=layout_target,
    )
    result = backends.decide_with_chain(state, questions, chain=chain)
    if entity_kind == "person":
        noul_thr = float(conf.ai("person_min_confidence") or 0.54)
    elif entity_kind == "layout":
        noul_thr = float(conf.ai("layout_min_confidence") or 0.54)
    else:
        noul_thr = 0.5
    decoded = compiler.decode(result, slots, noul_threshold=noul_thr, state=state)
    decoded["tree_version"] = compiler.tree_version([r.pk for r in roots])
    decoded["questions"] = {k: q.as_payload() for k, q in questions.items()}
    decoded["raw"] = result.as_dict()
    return decoded


def build_rendered_blocks_from_raw(raw_blocks: list[dict] | None) -> tuple[list[RenderedBlock], list[RenderedBlock]]:
    """Convert raw ``{block_type, data, skip_routing}`` dicts from live DOM or JSON into ``RenderedBlock`` lists."""
    known = block_registry.all_types()
    all_blocks: list[RenderedBlock] = []
    routed_blocks: list[RenderedBlock] = []
    for idx, item in enumerate(raw_blocks or ()):
        if not isinstance(item, dict):
            continue
        btype = str(item.get("block_type") or "").strip()
        if btype not in known:
            continue
        raw_data = item.get("data")
        if isinstance(raw_data, str):
            import json as _json

            try:
                raw_data = _json.loads(raw_data)
            except ValueError:
                raw_data = {}
        bdata = raw_data if isinstance(raw_data, dict) else {}
        is_skip = bool(item.get("skip_routing"))
        rb = RenderedBlock(
            id=idx + 1,
            position=idx,
            block_type=btype,
            data=bdata,
            template=known[btype].template,
            skip_routing=is_skip,
        )
        all_blocks.append(rb)
        if not is_skip:
            routed_blocks.append(rb)
    return all_blocks, routed_blocks


def analyze_draft_payload(payload: dict, *, entity=None, record_trace: bool = True) -> dict:
    """Analyze an unsaved live draft (Publication, Page, or Person CV) from Admin DOM or MCP via System-One."""
    data = payload or {}
    real_entity = (
        entity.get_real_instance()
        if entity is not None and hasattr(entity, "get_real_instance")
        else entity
    )
    entity_kind = infer_entity_kind(real_entity, str(data.get("entity_kind") or ""), payload=data)
    ent_pk = getattr(real_entity, "pk", None)

    raw_blocks = data.get("blocks")
    if isinstance(raw_blocks, list):
        all_blocks, routed_blocks = build_rendered_blocks_from_raw(raw_blocks)
    elif real_entity is not None and ent_pk:
        db_blocks = load_blocks([ent_pk], live_only=False).get(ent_pk, [])
        all_blocks = db_blocks
        routed_blocks = [b for b in db_blocks if not getattr(b, "skip_routing", False)]
    else:
        all_blocks, routed_blocks = [], []

    blocks_body = blocks_text(all_blocks)
    extra_text = str(data.get("text") or "").strip()
    if extra_text:
        blocks_body = f"{extra_text}\n\n{blocks_body}".strip() if blocks_body else extra_text

    if entity_kind == "layout":
        shape = set()
        shape_ids = []
        state = build_layout_state(
            key=str(data.get("key") or getattr(real_entity, "key", "") or ""),
            title=str(data.get("title") or getattr(real_entity, "title", "") or ""),
            target=str(data.get("target") or getattr(real_entity, "target", "publication") or "publication"),
            is_default=(
                bool(data.get("is_default"))
                if "is_default" in data
                else bool(getattr(real_entity, "is_default", False))
            ),
            description=str(
                data.get("description") or data.get("lead") or getattr(real_entity, "description", "") or ""
            ),
            template_code=str(
                data.get("template_code")
                if "template_code" in data
                else (getattr(real_entity, "template_code", "") or "")
            ),
        )
    elif entity_kind == "person":
        shape: set[str] = set()
        shape_ids: list[int] = []
        raw_kf = data.get("key_facts")
        if raw_kf is None and real_entity is not None:
            raw_kf = getattr(real_entity, "key_facts", None)
        state = build_person_state(
            name=str(data.get("name") or data.get("title") or getattr(real_entity, "name", "") or ""),
            position=str(data.get("position") or getattr(real_entity, "position", "") or ""),
            experience_years=(
                data.get("experience_years")
                if "experience_years" in data
                else getattr(real_entity, "experience_years", None)
            ),
            headline=str(data.get("headline") or data.get("subtitle") or getattr(real_entity, "headline", "") or ""),
            bio=str(data.get("bio") or data.get("lead") or getattr(real_entity, "bio", "") or ""),
            geo_summary=str(data.get("geo_summary") or getattr(real_entity, "geo_summary", "") or ""),
            key_facts=raw_kf,
            blocks_body=blocks_body,
            person_pk=ent_pk,
        )
    else:
        title = str(data.get("title") or getattr(real_entity, "title", "") or "").strip()[:300]
        subtitle = str(data.get("subtitle") or getattr(real_entity, "subtitle", "") or "").strip()[:240]
        lead = str(data.get("lead") or getattr(real_entity, "lead", "") or "").strip()[:1500]
        shape = structural.shape_slugs(routed_blocks, lead)
        shape_ids = structural.shape_term_ids(shape)
        state = {
            "title": title,
            "subtitle": subtitle,
            "lead": lead,
            "text": blocks_body[:12000],
        }

    draft_marks = data.get("marks") if isinstance(data.get("marks"), list) else None
    draft_relations = data.get("relations") if isinstance(data.get("relations"), list) else None
    if entity_kind != "layout":
        meta_lines = collect_entity_edw_metadata_lines(
            real_entity,
            draft_marks=draft_marks,
            draft_relations=draft_relations,
        )
        state = merge_edw_metadata_into_state(state, meta_lines)

    with backends.entity_context(ent_pk):
        try:
            decoded = analyze_text(state, entity_kind=entity_kind)
        except RuntimeError as exc:
            decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}

    raw_terms = decoded.get("terms")
    terms_list = raw_terms if isinstance(raw_terms, list) else []
    accepted = [s["term_id"] for s in terms_list if isinstance(s, dict) and s.get("accepted")]
    layouts = (
        []
        if entity_kind == "layout"
        else resolver.rank_layouts(sorted(set(accepted) | set(shape_ids)), target=entity_kind, limit=3)
    )
    raw_meta = (decoded.get("raw") or {}).get("raw") or {}
    report = {
        "entity_id": ent_pk,
        "entity_kind": entity_kind,
        "shape": sorted(shape),
        "shape_labels": [structural.NAMES.get(s, s) for s in sorted(shape)],
        "shape_term_ids": shape_ids,
        "terms": decoded.get("terms", []),
        "quality": decoded.get("quality"),
        "backend": decoded.get("backend"),
        "worker": raw_meta.get("worker") or "",
        "latency_ms": decoded.get("latency_ms"),
        "uncertainty": raw_meta,
        "layouts": layouts,
        "error": decoded.get("error"),
        "analyzed_at": timezone.now().isoformat(),
    }
    trace_kind = entity_kind if entity_kind in ("person", "layout") else "publication"
    if record_trace and real_entity is not None and ent_pk and decoded.get("questions"):
        _record_trace(real_entity, decoded, trace_kind=trace_kind)
    if real_entity is not None and ent_pk:
        _run_shadow(real_entity, state, decoded)
    return report


def sync_entity_shape_and_layout(entity) -> None:
    """Refresh structural ``content-shape`` terms and ``layout_key`` from saved blocks & terms."""
    if entity is None or not getattr(entity, "pk", None):
        return
    from edw.models.term import TermModel

    Block = _model("BLOCK_MODEL")
    routed_blocks: list[RenderedBlock] = []
    if Block is not None:
        known = block_registry.all_types()
        for row in Block.objects.filter(entity_id=entity.pk, skip_routing=False).order_by("position", "id"):
            spec = known.get(row.block_type)
            if spec:
                routed_blocks.append(
                    RenderedBlock(
                        id=row.pk,
                        position=row.position,
                        block_type=row.block_type,
                        data=row.data or {},
                        template=spec.template,
                    )
                )
    shape = structural.shape_slugs(routed_blocks, getattr(entity, "lead", "") or "")
    shape_ids = set(structural.shape_term_ids(shape))
    existing_shape_ids = set(
        TermModel.objects.filter(
            entities__id=entity.pk,
            parent__parent__slug=structural.SHAPE_ROOT_SLUG,
        ).values_list("pk", flat=True)
    )
    to_remove = existing_shape_ids - shape_ids
    to_add = shape_ids - existing_shape_ids
    if to_remove:
        entity.terms.remove(*to_remove)
    if to_add:
        entity.terms.add(*to_add)

    if hasattr(entity, "layout_key") and (
        hasattr(entity, "pinned_layout") or not getattr(entity, "layout_key", "")
    ):
        all_tids = sorted(set(entity.terms.values_list("id", flat=True)))
        ranked = resolver.rank_layouts(all_tids, limit=1)
        if ranked:
            new_key = ranked[0]["key"]
            if getattr(entity, "layout_key", "") != new_key:
                entity.layout_key = new_key
                type(entity).objects.filter(pk=entity.pk).update(layout_key=new_key)


def analyze_entity(entity, chain=None, record_trace: bool = True) -> dict:
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    entity_kind = infer_entity_kind(real)
    blocks = [] if entity_kind == "layout" else load_blocks([real.pk], live_only=False).get(real.pk, [])
    routed_blocks = [b for b in blocks if not getattr(b, "skip_routing", False)]
    if entity_kind in ("person", "layout"):
        shape: set[str] = set()
        shape_ids: list[int] = []
    else:
        shape = structural.shape_slugs(routed_blocks, getattr(real, "lead", ""))
        shape_ids = structural.shape_term_ids(shape)
    state = build_state(real, blocks)
    backends.set_current_entity_id(real.pk)
    try:
        decoded = analyze_text(state, chain=chain, entity_kind=entity_kind)
    except RuntimeError as exc:
        decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}
    finally:
        backends.set_current_entity_id(None)
    ent_terms = decoded.get("terms")
    ent_terms_list = ent_terms if isinstance(ent_terms, list) else []
    accepted = [s["term_id"] for s in ent_terms_list if isinstance(s, dict) and s.get("accepted")]
    existing_tids: set[int] = set()
    if getattr(real, "pk", None) and hasattr(real, "terms") and entity_kind != "layout":
        existing_tids = set(
            real.terms.exclude(parent__parent__slug=structural.SHAPE_ROOT_SLUG).values_list("id", flat=True)
        )
    layouts = (
        []
        if entity_kind == "layout"
        else resolver.rank_layouts(sorted(existing_tids | set(accepted) | set(shape_ids)), target=entity_kind, limit=3)
    )
    raw_meta = (decoded.get("raw") or {}).get("raw") or {}
    report = {
        "entity_id": real.pk,
        "entity_kind": entity_kind,
        "shape": sorted(shape),
        "shape_labels": [structural.NAMES.get(s, s) for s in sorted(shape)],
        "shape_term_ids": shape_ids,
        "terms": decoded["terms"],
        "quality": decoded.get("quality"),
        "backend": decoded.get("backend"),
        "worker": raw_meta.get("worker") or "",
        "latency_ms": decoded.get("latency_ms"),
        "uncertainty": raw_meta,
        "layouts": layouts,
        "error": decoded.get("error"),
        "analyzed_at": timezone.now().isoformat(),
    }
    trace_kind = entity_kind if entity_kind in ("person", "layout") else "publication"
    if record_trace and decoded.get("questions"):
        _record_trace(real, decoded, trace_kind=trace_kind)
    _run_shadow(real, state, decoded)
    return report


def analyze_publication(entity, *, apply: bool = False, chain=None, record_trace: bool = True) -> dict:
    """Analyze a publication and optionally apply accepted terms and routed layout."""
    report = analyze_entity(entity, chain=chain, record_trace=record_trace)
    if apply:
        report["applied_term_ids"] = apply_analysis(entity, report)
    return report


def apply_analysis(
    entity,
    report: dict,
    replace_branches: bool = False,
    *,
    min_confidence: float | None = None,
    apply_layout: bool | None = None,
) -> list[int]:
    """Attach accepted suggestion terms and shape terms; optionally store routed layout.

    Respects ``XOR_RULE`` folders:
    - When ``replace_branches=False`` (complement mode), existing ``XOR_RULE`` assignments on
      ``entity`` are preserved so batch enrichment never merges mutually exclusive cohorts.
    - When ``replace_branches=True``, existing terms under the active S1 tag roots are replaced
      by the newly accepted recommendations (preserving any ``XOR_RULE`` branch for which S1
      produced no accepted replacement).
    """
    from edw.models.term import TermModel

    entity_kind = infer_entity_kind(entity)
    candidate_rows = []
    for s in report.get("terms", ()):
        if min_confidence is not None:
            is_ok = float(s.get("confidence") or 0.0) >= float(min_confidence)
        else:
            is_ok = bool(s.get("accepted"))
        if is_ok and s.get("term_id"):
            candidate_rows.append((int(s["term_id"]), float(s.get("confidence") or 0.0)))

    # Sort descending by confidence so the strongest sibling wins inside any XOR_RULE parent
    candidate_rows.sort(key=lambda pair: -pair[1])
    cand_tids = [tid for tid, _ in candidate_rows]

    term_objs = {
        t.pk: t
        for t in TermModel.objects.filter(pk__in=cand_tids).select_related("parent")
    } if cand_tids else {}

    existing_non_sys = list(
        entity.terms.exclude(path__startswith="entity/").select_related("parent")
    )
    existing_by_parent: dict[int, list[int]] = {}
    for et in existing_non_sys:
        if et.parent_id:
            existing_by_parent.setdefault(et.parent_id, []).append(et.pk)

    to_remove: set[int] = set()
    if replace_branches:
        roots = compiler.resolve_roots(entity_kind=entity_kind)
        root_prefixes = tuple(f"{r.path}/" for r in roots if getattr(r, "path", ""))
        if root_prefixes:
            # Keep XOR branches intact if S1 produced no accepted candidate for that XOR parent
            covered_parents = {term_objs[tid].parent_id for tid in cand_tids if tid in term_objs}
            for et in existing_non_sys:
                if not str(getattr(et, "path", "") or "").startswith(root_prefixes):
                    continue
                if et.parent and et.parent.semantic_rule == TermModel.XOR_RULE and et.parent_id not in covered_parents:
                    continue
                to_remove.add(et.pk)

    new_shape_ids: set[int] = {int(x) for x in (report.get("shape_term_ids") or []) if x}
    if new_shape_ids or "shape_term_ids" in report:
        shape_prefix = f"{structural.SHAPE_ROOT_SLUG}/"
        for et in existing_non_sys:
            if str(getattr(et, "path", "") or "").startswith(shape_prefix) and et.pk not in new_shape_ids:
                to_remove.add(et.pk)
    final_add: set[int] = set(new_shape_ids)
    chosen_xor_parents: set[int] = set()
    for tid in cand_tids:
        t_obj = term_objs.get(tid)
        if t_obj is None:
            continue
        parent = t_obj.parent
        if parent is not None and parent.semantic_rule == TermModel.XOR_RULE:
            if parent.pk in chosen_xor_parents:
                continue
            existing_sibs = [pk for pk in existing_by_parent.get(parent.pk, ()) if pk not in to_remove]
            if not replace_branches and existing_sibs:
                # Preserve already-assigned XOR cohort in complement mode
                chosen_xor_parents.add(parent.pk)
                continue
            for sib_pk in existing_by_parent.get(parent.pk, ()):
                if sib_pk != tid:
                    to_remove.add(sib_pk)
            chosen_xor_parents.add(parent.pk)
        to_remove.discard(tid)
        final_add.add(tid)

    if to_remove:
        entity.terms.remove(*sorted(to_remove))
    if final_add:
        entity.terms.add(*sorted(final_add))

    if entity_kind == "layout":
        resolver.invalidate()
    elif hasattr(entity, "layout_key"):
        if apply_layout is None:
            # Publications have a separate pinned_layout field; Pages/Persons store explicit layouts in layout_key
            should_set_layout = hasattr(entity, "pinned_layout") or not bool(getattr(entity, "layout_key", ""))
        else:
            should_set_layout = bool(apply_layout)
        if should_set_layout:
            chosen_key = ""
            if getattr(entity, "pk", None) and hasattr(entity, "terms"):
                all_tids = sorted(set(entity.terms.values_list("id", flat=True)))
                ranked_final = resolver.rank_layouts(all_tids, target=entity_kind, limit=1)
                if ranked_final:
                    chosen_key = ranked_final[0]["key"]
            if not chosen_key and report.get("layouts"):
                chosen_key = report["layouts"][0]["key"]
            if chosen_key:
                entity.layout_key = chosen_key
                type(entity).objects.filter(pk=entity.pk).update(layout_key=entity.layout_key)
    return sorted(final_add)


def bulk_autotag_entities(
    pks: list[int],
    *,
    replace_branches: bool = False,
    min_confidence: float | None = None,
    apply_layout: bool = False,
    record_gold_for_live: bool = False,
    dry_run: bool = False,
    actor=None,
    via: str = "admin_bulk",
    max_workers: int = 4,
) -> dict[str, Any]:
    """Run System-One (Laya) auto-tagging across a batch of entities (`Person`, `Publication`, `Page`, `LayoutTemplate`)."""
    from concurrent.futures import ThreadPoolExecutor
    from django.contrib.admin.models import CHANGE
    from django.db import connection, connections
    from edw.models.entity import EntityModel
    from .. import cache as pub_cache, editorial

    clean_pks = [int(x) for x in dict.fromkeys(pks) if x]
    entities_raw = list(EntityModel.objects.filter(pk__in=clean_pks).order_by("pk"))
    targets = []
    skipped_service = 0
    for ent in entities_raw:
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        if getattr(real, "is_service_agent", False):
            skipped_service += 1
            continue
        targets.append(real)

    def _infer_one(real_obj):
        kind = infer_entity_kind(real_obj)
        blocks = [] if kind == "layout" else load_blocks([real_obj.pk], live_only=False).get(real_obj.pk, [])
        routed_blocks = [b for b in blocks if not getattr(b, "skip_routing", False)]
        if kind in ("person", "layout"):
            shape: set[str] = set()
            shape_ids: list[int] = []
        else:
            shape = structural.shape_slugs(routed_blocks, getattr(real_obj, "lead", ""))
            shape_ids = structural.shape_term_ids(shape)
        st = build_state(real_obj, blocks)
        with backends.entity_context(real_obj.pk):
            try:
                dec = analyze_text(st, entity_kind=kind)
            except Exception as exc:
                dec = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}
        return real_obj, kind, st, shape, shape_ids, dec

    use_threads = (
        len(targets) > 1
        and max_workers > 1
        and connection.vendor == "postgresql"
        and not connection.in_atomic_block
    )

    inferred_rows = []
    if use_threads:
        def _thread_worker(real_obj):
            try:
                return _infer_one(real_obj)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=min(max_workers, len(targets))) as pool:
            inferred_rows = list(pool.map(_thread_worker, targets))
    else:
        inferred_rows = [_infer_one(obj) for obj in targets]

    processed = 0
    updated_entities = 0
    added_terms_total = 0
    errors = 0
    backends_seen: list[str] = []
    per_entity: list[dict[str, Any]] = []

    for real_obj, kind, st, shape, shape_ids, decoded in inferred_rows:
        if decoded.get("error") and not decoded.get("terms"):
            errors += 1
            per_entity.append({
                "id": real_obj.pk,
                "kind": kind,
                "name": str(real_obj),
                "error": decoded.get("error"),
                "added_terms": [],
            })
            continue

        processed += 1
        b_name = str(decoded.get("backend") or "")
        if b_name and b_name not in backends_seen:
            backends_seen.append(b_name)

        eff_terms = decoded.get("terms") or []
        if min_confidence is not None:
            accepted_ids = [
                int(s["term_id"]) for s in eff_terms if float(s.get("confidence") or 0.0) >= float(min_confidence)
            ]
        else:
            accepted_ids = [int(s["term_id"]) for s in eff_terms if s.get("accepted")]

        layouts = (
            []
            if kind == "layout"
            else resolver.rank_layouts(sorted(set(accepted_ids) | set(shape_ids)), target=kind, limit=3)
        )
        report = {
            "entity_id": real_obj.pk,
            "entity_kind": kind,
            "shape": sorted(shape),
            "shape_term_ids": shape_ids,
            "terms": eff_terms,
            "quality": decoded.get("quality"),
            "backend": b_name,
            "latency_ms": decoded.get("latency_ms"),
            "layouts": layouts,
        }

        before_tids = set(real_obj.terms.exclude(path__startswith="entity/").values_list("id", flat=True))
        if dry_run:
            # Preview which terms would be newly added without mutating DB
            term_name_map = {int(s["term_id"]): s.get("slug") or s.get("name") for s in eff_terms if s.get("term_id")}
            newly_added = [term_name_map.get(tid, str(tid)) for tid in accepted_ids if tid not in before_tids]
            if newly_added:
                updated_entities += 1
                added_terms_total += len(newly_added)
            per_entity.append({
                "id": real_obj.pk,
                "kind": kind,
                "name": str(real_obj),
                "backend": b_name,
                "existing_count": len(before_tids),
                "added_terms": newly_added,
                "accepted_terms": [
                    {"slug": s.get("slug"), "name": s.get("name"), "confidence": s.get("confidence")}
                    for s in eff_terms
                    if (float(s.get("confidence") or 0.0) >= float(min_confidence) if min_confidence is not None else s.get("accepted"))
                ],
            })
            continue

        trace_kind = kind if kind in ("person", "layout") else "publication"
        if decoded.get("questions"):
            _record_trace(real_obj, decoded, trace_kind=trace_kind)
        _run_shadow(real_obj, st, decoded)

        apply_analysis(
            real_obj,
            report,
            replace_branches=replace_branches,
            min_confidence=min_confidence,
            apply_layout=apply_layout,
        )
        after_terms = list(real_obj.terms.exclude(path__startswith="entity/").values("id", "slug", "name"))
        after_tids = {int(t["id"]) for t in after_terms}
        new_tids = after_tids - before_tids
        removed_tids = before_tids - after_tids
        new_slugs = [t["slug"] for t in after_terms if int(t["id"]) in new_tids]

        if new_tids or removed_tids:
            updated_entities += 1
            added_terms_total += len(new_tids)
            if actor is not None and getattr(actor, "pk", None):
                editorial.record_admin_log_entry(
                    real_obj,
                    actor,
                    action_flag=CHANGE,
                    message=f"Пакетная ИИ-разметка S1 ({b_name or 's1'}, {via}): +{len(new_tids)} терминов ({', '.join(new_slugs[:6])})",
                )

        if record_gold_for_live:
            is_live = False
            if hasattr(real_obj, "is_live"):
                is_live = bool(real_obj.is_live())
            elif hasattr(real_obj, "is_published"):
                is_live = bool(real_obj.is_published and getattr(real_obj, "active", True))
            elif getattr(real_obj, "active", False):
                is_live = True
            if is_live:
                record_gold(real_obj)

        pub_cache.invalidate_entity(real_obj)
        per_entity.append({
            "id": real_obj.pk,
            "kind": kind,
            "name": str(real_obj),
            "backend": b_name,
            "added_terms": new_slugs,
            "removed_count": len(removed_tids),
            "total_terms": [t["slug"] for t in after_terms],
        })

    if not dry_run:
        try:
            from edw.admin.modern import invalidate_edw_caches

            invalidate_edw_caches()
        except Exception:
            pass

    return {
        "requested": len(clean_pks),
        "processed": processed,
        "updated_entities": updated_entities,
        "added_terms_total": added_terms_total,
        "skipped_service": skipped_service,
        "errors": errors,
        "backends": backends_seen,
        "dry_run": dry_run,
        "per_entity": per_entity,
    }


def _record_trace(entity, decoded: dict, *, trace_kind: str = "publication"):
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return None
    create_kwargs = {
        "entity_id": entity.pk,
        "term_tree_version": decoded.get("tree_version", ""),
        "questions": decoded.get("questions", {}),
        "teacher_backend": decoded.get("backend") or "",
        "teacher_answers": decoded.get("raw", {}).get("answers", {}),
    }
    if any(f.name == "trace_kind" for f in Trace._meta.fields):
        create_kwargs["trace_kind"] = trace_kind
    return Trace.objects.create(**create_kwargs)


def _run_shadow(entity, state, decoded):
    shadow = conf.ai("shadow_backend")
    if not shadow or shadow == decoded.get("backend"):
        return
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return
    try:
        backend = backends.build(shadow)
        if not backend.available():
            return
        questions = {k: compiler.Question(**v) for k, v in decoded.get("questions", {}).items()}
        res = backend.decide(state, questions)
        trace = Trace.objects.filter(entity_id=entity.pk).order_by("-created_at").first()
        if trace:
            trace.student_backend = res.backend
            trace.student_answers = {k: a.as_dict() for k, a in res.answers.items()}
            trace.agreement = agreement(trace.teacher_answers, trace.student_answers)
            trace.save(update_fields=["student_backend", "student_answers", "agreement"])
    except Exception as exc:
        log.info("shadow backend %s skipped: %s", shadow, exc)


def agreement(teacher: dict, student: dict) -> float | None:
    keys = [k for k in teacher if k in student]
    if not keys:
        return None
    hits = 0
    for k in keys:
        t, s = teacher[k], student[k]
        if t.get("type") == "choice":
            hits += int(t.get("choice") == s.get("choice"))
        elif t.get("type") == "noul":
            hits += int((t.get("noul", 0) >= 0.5) == (s.get("noul", 0) >= 0.5))
        else:
            hits += int(abs((t.get("score") or 0) - (s.get("score") or 0)) < 0.5)
    return round(hits / len(keys), 3)


def record_gold(entity):
    """Called when an editor saves/publishes a Publication, Person CV, or LayoutTemplate: freeze human-approved terms."""
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None or entity is None or not getattr(entity, "pk", None):
        return
    trace = Trace.objects.filter(entity_id=entity.pk).order_by("-created_at").first()
    if trace:
        trace.gold_terms = list(entity.terms.values_list("id", flat=True))
        if infer_entity_kind(entity) == "layout":
            trace.gold_routing_target = getattr(entity, "key", "") or ""
        else:
            trace.gold_routing_target = getattr(entity, "effective_layout", "") or getattr(entity, "layout_key", "") or ""
        trace.gold_at = timezone.now()
        trace.save(update_fields=["gold_terms", "gold_routing_target", "gold_at"])
        try:
            from . import registry

            registry.maybe_schedule_auto_distillation(reason=f"record_gold:{infer_entity_kind(entity)}")
        except Exception as exc:
            log.debug("auto-distillation check skipped on record_gold: %s", exc)
