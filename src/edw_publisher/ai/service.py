"""Analysis service: structural tagger + System-One + template routing.

Used by the admin «Предразметка» button, by ``publisher_analyze_draft`` (MCP)
and by the AI job worker.
"""
from __future__ import annotations

import logging
from typing import Any

from django.apps import apps
from django.utils import timezone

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
    try:
        from edw.models.entity import EntityModel
        from edw.models.related import EntityRelationModel

        pub_ids = list(
            EntityRelationModel.objects.filter(to_entity_id=int(person_pk))
            .values_list("from_entity_id", flat=True)
            .distinct()[:10]
        )
        if not pub_ids:
            return ""
        snippets: list[str] = []
        for ent in EntityModel.objects.filter(pk__in=pub_ids, active=True):
            real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
            t = str(getattr(real, "title", "") or "").strip()
            ld = str(getattr(real, "lead", "") or "").strip()[:180]
            if t:
                snippets.append(f"{t} ({ld})" if ld else t)
        return ("Участие в проектах и публикациях портала: " + "; ".join(snippets)) if snippets else ""
    except Exception:
        return ""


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
    text = blocks_text(blocks)
    if kind == "person":
        return build_person_state(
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
    return {
        "title": getattr(real, "title", ""),
        "subtitle": getattr(real, "subtitle", ""),
        "lead": getattr(real, "lead", ""),
        "text": text[:12000],
    }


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
        rb = RenderedBlock(
            id=idx + 1,
            position=idx,
            block_type=btype,
            data=bdata,
            template=known[btype].template,
        )
        all_blocks.append(rb)
        if not bool(item.get("skip_routing")):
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
        all_blocks, routed_blocks = db_blocks, db_blocks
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

    with backends.entity_context(ent_pk):
        try:
            decoded = analyze_text(state, entity_kind=entity_kind)
        except RuntimeError as exc:
            decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}

    accepted = [s["term_id"] for s in decoded.get("terms", ()) if s.get("accepted")]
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
    if entity_kind in ("person", "layout"):
        shape: set[str] = set()
        shape_ids: list[int] = []
    else:
        shape = structural.shape_slugs([b for b in blocks], getattr(real, "lead", ""))
        shape_ids = structural.shape_term_ids(shape)
    state = build_state(real, blocks)
    backends.set_current_entity_id(real.pk)
    try:
        decoded = analyze_text(state, chain=chain, entity_kind=entity_kind)
    except RuntimeError as exc:
        decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}
    finally:
        backends.set_current_entity_id(None)
    accepted = [s["term_id"] for s in decoded["terms"] if s["accepted"]]
    layouts = (
        []
        if entity_kind == "layout"
        else resolver.rank_layouts(sorted(set(accepted) | set(shape_ids)), target=entity_kind, limit=3)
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


def apply_analysis(entity, report: dict, replace_branches: bool = False) -> list[int]:
    """Attach accepted suggestion terms and shape terms; store the layout."""
    ids = set(report.get("shape_term_ids", []))
    ids.update(s["term_id"] for s in report.get("terms", []) if s.get("accepted"))
    if ids:
        entity.terms.add(*ids)
    if infer_entity_kind(entity) == "layout":
        resolver.invalidate()
    elif report.get("layouts") and hasattr(entity, "layout_key"):
        entity.layout_key = report["layouts"][0]["key"]
        type(entity).objects.filter(pk=entity.pk).update(layout_key=entity.layout_key)
    return sorted(ids)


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
            trace.gold_layout = getattr(entity, "key", "") or ""
        else:
            trace.gold_layout = getattr(entity, "effective_layout", "") or getattr(entity, "layout_key", "") or ""
        trace.gold_at = timezone.now()
        trace.save(update_fields=["gold_terms", "gold_layout", "gold_at"])
        try:
            from . import registry

            registry.maybe_schedule_auto_distillation(reason=f"record_gold:{infer_entity_kind(entity)}")
        except Exception as exc:
            log.debug("auto-distillation check skipped on record_gold: %s", exc)
