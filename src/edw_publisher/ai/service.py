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


def build_state(entity, blocks=None) -> dict:
    blocks = blocks if blocks is not None else load_blocks([entity.pk], live_only=False).get(entity.pk, [])
    text = blocks_text(blocks)
    return {
        "title": getattr(entity, "title", ""),
        "subtitle": getattr(entity, "subtitle", ""),
        "lead": getattr(entity, "lead", ""),
        "text": text[:12000],
    }


def analyze_text(state: Any, roots=None, chain=None) -> dict:
    roots = roots if roots is not None else compiler.resolve_roots()
    questions, slots = compiler.compile_questions(roots)
    result = backends.decide_with_chain(state, questions, chain=chain)
    decoded = compiler.decode(result, slots)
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
    """Analyze an unsaved live draft (title, subtitle, lead, blocks) from Admin DOM via System-One."""
    title = str((payload or {}).get("title") or "").strip()[:300]
    subtitle = str((payload or {}).get("subtitle") or "").strip()[:240]
    lead = str((payload or {}).get("lead") or "").strip()[:1500]
    raw_blocks = (payload or {}).get("blocks")
    if isinstance(raw_blocks, list):
        all_blocks, routed_blocks = build_rendered_blocks_from_raw(raw_blocks)
    elif entity is not None and getattr(entity, "pk", None):
        db_blocks = load_blocks([entity.pk], live_only=False).get(entity.pk, [])
        all_blocks, routed_blocks = db_blocks, db_blocks
    else:
        all_blocks, routed_blocks = [], []

    shape = structural.shape_slugs(routed_blocks, lead)
    shape_ids = structural.shape_term_ids(shape)
    state = {
        "title": title,
        "subtitle": subtitle,
        "lead": lead,
        "text": blocks_text(all_blocks)[:12000],
    }
    ent_pk = getattr(entity, "pk", None)
    with backends.entity_context(ent_pk):
        try:
            decoded = analyze_text(state)
        except RuntimeError as exc:
            decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}

    accepted = [s["term_id"] for s in decoded.get("terms", ()) if s.get("accepted")]
    layouts = resolver.rank_layouts(sorted(set(accepted) | set(shape_ids)), limit=3)
    raw_meta = (decoded.get("raw") or {}).get("raw") or {}
    report = {
        "entity_id": ent_pk,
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
    if record_trace and entity is not None and ent_pk and decoded.get("questions"):
        _record_trace(entity, decoded)
    if entity is not None and ent_pk:
        _run_shadow(entity, state, decoded)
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
    blocks = load_blocks([entity.pk], live_only=False).get(entity.pk, [])
    shape = structural.shape_slugs([b for b in blocks], getattr(entity, "lead", ""))
    shape_ids = structural.shape_term_ids(shape)
    state = build_state(entity, blocks)
    backends.set_current_entity_id(entity.pk)
    try:
        decoded = analyze_text(state, chain=chain)
    except RuntimeError as exc:
        decoded = {"backend": None, "terms": [], "quality": None, "error": str(exc), "questions": {}}
    finally:
        backends.set_current_entity_id(None)
    accepted = [s["term_id"] for s in decoded["terms"] if s["accepted"]]
    layouts = resolver.rank_layouts(sorted(set(accepted) | set(shape_ids)), limit=3)
    report = {
        "entity_id": entity.pk,
        "shape": sorted(shape),
        "shape_term_ids": shape_ids,
        "terms": decoded["terms"],
        "quality": decoded.get("quality"),
        "backend": decoded.get("backend"),
        "latency_ms": decoded.get("latency_ms"),
        "uncertainty": decoded.get("raw", {}).get("raw") or {},
        "layouts": layouts,
        "error": decoded.get("error"),
        "analyzed_at": timezone.now().isoformat(),
    }
    if record_trace and decoded.get("questions"):
        _record_trace(entity, decoded)
    _run_shadow(entity, state, decoded)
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
    if report.get("layouts") and hasattr(entity, "layout_key"):
        entity.layout_key = report["layouts"][0]["key"]
        type(entity).objects.filter(pk=entity.pk).update(layout_key=entity.layout_key)
    return sorted(ids)


def _record_trace(entity, decoded: dict):
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return None
    return Trace.objects.create(
        entity_id=entity.pk, term_tree_version=decoded.get("tree_version", ""),
        questions=decoded.get("questions", {}), teacher_backend=decoded.get("backend") or "",
        teacher_answers=decoded.get("raw", {}).get("answers", {}),
    )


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
    """Called when the editor-in-chief publishes: freeze human-approved terms."""
    Trace = _model("AI_TRACE_MODEL")
    if Trace is None:
        return
    trace = Trace.objects.filter(entity_id=entity.pk).order_by("-created_at").first()
    if trace:
        trace.gold_terms = list(entity.terms.values_list("id", flat=True))
        trace.gold_layout = getattr(entity, "effective_layout", "") or ""
        trace.gold_at = timezone.now()
        trace.save(update_fields=["gold_terms", "gold_layout", "gold_at"])
