"""AI endpoints: editor-side analysis + pull-worker queue for remote System-One inference.

The pull worker runs on an isolated GPU/inference node and polls the site over
HTTPS with a bearer token, so the inference node never opens inbound ports.
"""
from __future__ import annotations

import hmac
import json
import time
from dataclasses import asdict

from django.apps import apps
from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .. import conf, roles
from ..ai import compiler, resolver, service, structural
from ..ai.protocol import Answer, DecisionResult, canonicalize_s1_payload
from ..blocks.loader import load_blocks


def _entity(pk):
    from edw.models.entity import EntityModel

    ent = get_object_or_404(EntityModel, pk=pk)
    return ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent


def _job_model():
    return apps.get_model(conf.get("AI_JOB_MODEL"))


@staff_member_required
@require_POST
def analyze(request, pk):
    if not roles.has_role(request.user, roles.JOURNALIST):
        return HttpResponseForbidden("role required")
    entity = _entity(pk)
    report = service.analyze_entity(entity)
    return JsonResponse(report, json_dumps_params={"ensure_ascii": False})


@staff_member_required
@require_POST
def analyze_live_draft(request):
    """Analyze live unsaved form content (title, subtitle, lead, blocks) from Admin DOM."""
    if not roles.has_role(request.user, roles.JOURNALIST):
        return HttpResponseForbidden("role required")
    try:
        body = json.loads(request.body or "{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": "Некорректный JSON черновика."}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"ok": False, "error": "Ожидался JSON-объект."}, status=400)

    entity = None
    raw_eid = body.get("entity_id")
    if raw_eid is not None and str(raw_eid).isdigit() and int(raw_eid) > 0:
        from edw.models.entity import EntityModel

        entity = EntityModel.objects.filter(pk=int(raw_eid)).first()
        if entity is not None and hasattr(entity, "get_real_instance"):
            entity = entity.get_real_instance()

    report = service.analyze_draft_payload(body, entity=entity, record_trace=entity is not None)
    report["ok"] = not bool(report.get("error"))
    return JsonResponse(report, json_dumps_params={"ensure_ascii": False})


@staff_member_required
@require_POST
def apply(request, pk):
    if not roles.has_role(request.user, roles.JOURNALIST):
        return HttpResponseForbidden("role required")
    entity = _entity(pk)
    body = json.loads(request.body or "{}")
    term_ids = [int(i) for i in body.get("term_ids", [])]
    if term_ids:
        entity.terms.add(*term_ids)
    layout = body.get("layout")
    if layout and hasattr(entity, "layout_key"):
        type(entity).objects.filter(pk=entity.pk).update(layout_key=layout)
    return JsonResponse({"ok": True, "term_ids": term_ids, "layout": layout})


# --- queue (pull worker) ----------------------------------------------------------

def enqueue_analysis(entity):
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    entity_kind = service.infer_entity_kind(real)
    roots = compiler.resolve_roots(entity_kind=entity_kind)
    questions, slots = compiler.compile_questions(roots, entity_kind=entity_kind)
    state = service.build_state(real)
    return _job_model().objects.create(
        entity_id=real.pk, kind="analyze",
        payload={"state": state, "entity_kind": entity_kind,
                 "questions": {k: q.as_payload() for k, q in questions.items()},
                 "slots": {k: asdict(s) for k, s in slots.items()},
                 "tree_version": compiler.tree_version([r.pk for r in roots])},
    )


@staff_member_required
@require_POST
def enqueue(request, pk):
    if not roles.has_role(request.user, roles.JOURNALIST):
        return HttpResponseForbidden("role required")
    entity = _entity(pk)
    job = enqueue_analysis(entity)
    return JsonResponse({"ok": True, "job_id": job.pk, "state": job.state})


@staff_member_required
@require_GET
def job_status(request, job_id):
    if not roles.has_role(request.user, roles.JOURNALIST):
        return HttpResponseForbidden("role required")
    job = get_object_or_404(_job_model(), pk=job_id)
    report = None
    if job.state == "done" and job.result:
        blocks = load_blocks([job.entity_id], live_only=False).get(job.entity_id, [])
        shape = structural.shape_slugs(blocks, "")
        shape_ids = structural.shape_term_ids(shape)
        accepted = [s["term_id"] for s in (job.result.get("terms") or []) if s.get("accepted")]
        layouts = resolver.rank_layouts(sorted(set(accepted) | set(shape_ids)), limit=3)
        report = {
            "entity_id": job.entity_id,
            "shape": sorted(shape),
            "shape_term_ids": shape_ids,
            "terms": job.result.get("terms") or [],
            "quality": job.result.get("quality"),
            "backend": job.backend,
            "latency_ms": job.result.get("latency_ms"),
            "layouts": layouts,
        }
    return JsonResponse(
        {"id": job.pk, "state": job.state, "backend": job.backend, "error": job.error, "report": report},
        json_dumps_params={"ensure_ascii": False},
    )


def _worker_ok(request) -> bool:
    token = (conf.ai("worker_token") or "").encode()
    got = request.META.get("HTTP_AUTHORIZATION", "").removeprefix("Bearer ").encode()
    return bool(token) and hmac.compare_digest(token, got)


WORKER_HEARTBEAT_CACHE_KEY = "edwpub:ai:worker_heartbeat"


def record_worker_heartbeat(worker_name: str) -> None:
    ttl = int(conf.ai("pull_worker_heartbeat_ttl") or 20)
    cache.set(
        WORKER_HEARTBEAT_CACHE_KEY,
        {"worker": (worker_name or "pull-worker")[:64], "ts": time.time()},
        timeout=max(5, ttl),
    )


@csrf_exempt
@require_GET
def next_job(request):
    if not _worker_ok(request):
        return HttpResponseForbidden()
    worker_name = request.META.get("HTTP_X_WORKER", "")[:64]
    record_worker_heartbeat(worker_name)
    Job = _job_model()
    job = Job.objects.filter(state="queued").order_by("created_at").first()
    if job is None:
        return JsonResponse({"job": None})
    updated = Job.objects.filter(pk=job.pk, state="queued").update(
        state="taken", taken_by=worker_name, updated_at=timezone.now())
    if not updated:
        return JsonResponse({"job": None})
    c_state, c_questions = canonicalize_s1_payload(
        job.payload["state"],
        job.payload["questions"],
    )
    return JsonResponse({"job": {"id": job.pk, "state": c_state,
                                 "questions": c_questions}},
                        json_dumps_params={"ensure_ascii": False})


@csrf_exempt
@require_POST
def job_result(request, job_id):
    if not _worker_ok(request):
        return HttpResponseForbidden()
    record_worker_heartbeat(request.META.get("HTTP_X_WORKER", "")[:64])
    job = get_object_or_404(_job_model(), pk=job_id)
    body = json.loads(request.body or "{}")
    if body.get("error"):
        job.state, job.error = "failed", str(body["error"])[:2000]
        job.save(update_fields=["state", "error", "updated_at"])
        return JsonResponse({"ok": True})
    result = DecisionResult(
        backend=body.get("backend", "laya_worker"), model=body.get("model", ""),
        latency_ms=float(body.get("latency_ms") or 0),
        answers={k: Answer.from_payload(v) for k, v in (body.get("answers") or {}).items()},
    )
    raw_decision = {
        "backend": result.backend,
        "model": result.model,
        "latency_ms": result.latency_ms,
        "answers": {k: a.as_dict() for k, a in result.answers.items()},
    }
    raw_slots = job.payload.get("slots") or {}
    if raw_slots:
        slots = {k: compiler.TermSlot(**v) for k, v in raw_slots.items()}
        for s in slots.values():  # JSON turned int keys into strings
            s.names = {int(k): v for k, v in s.names.items()}
            if s.slugs:
                s.slugs = {int(k): v for k, v in s.slugs.items()}
        decoded_res = compiler.decode(result, slots)
        decoded_res["raw_decision"] = raw_decision
        job.result = decoded_res
    else:
        job.result = {"raw_decision": raw_decision}
    job.backend = result.backend
    job.state = "done"
    job.save(update_fields=["result", "backend", "state", "updated_at"])

    # Sync student predictions into AIDecisionTrace for entity-bound analysis jobs
    trace_model_name = conf.get("AI_TRACE_MODEL")
    if trace_model_name and job.kind != "sync_decide":
        Trace = apps.get_model(trace_model_name)
        student_ans = {k: a.as_dict() for k, a in result.answers.items()}
        trace = Trace.objects.filter(entity_id=job.entity_id).order_by("-created_at").first()
        if trace is not None and trace.teacher_answers:
            trace.student_backend = result.backend
            trace.student_answers = student_ans
            trace.agreement = service.agreement(trace.teacher_answers, student_ans)
            trace.save(update_fields=["student_backend", "student_answers", "agreement"])
        elif trace is None:
            Trace.objects.create(
                entity_id=job.entity_id,
                term_tree_version=job.payload.get("tree_version", ""),
                questions=job.payload.get("questions", {}),
                student_backend=result.backend,
                student_answers=student_ans,
            )
    return JsonResponse({"ok": True})


@staff_member_required
@require_GET
def telemetry_report(request):
    from ..telemetry import live_snapshot

    return JsonResponse(live_snapshot(), json_dumps_params={"ensure_ascii": False})


@csrf_exempt
@require_POST
def reload_model(request):
    """Trigger atomic hot-reload of local Laya ONNX weights or remote Laya sidecar."""
    is_chief = bool(
        getattr(request, "user", None)
        and request.user.is_authenticated
        and roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
    )
    if not (is_chief or _worker_ok(request)):
        return HttpResponseForbidden("editor_in_chief or worker token required")

    from ..ai import backends

    body = json.loads(request.body or "{}") if request.body else {}
    onnx_path = (body.get("onnx_path") or "").strip()
    ckpt = (body.get("ckpt") or "").strip()
    target = (body.get("target") or "auto").strip()

    out: dict[str, object] = {"ok": True}
    if target in ("auto", "onnx") and (onnx_path or conf.ai("laya_onnx_path")):
        out["onnx"] = backends.LayaOnnxBackend.reload_model(
            ckpt=ckpt or None,
            onnx_path=onnx_path or None,
        )
    if target == "http":
        http_b = backends.LayaHttpBackend()
        out["http"] = http_b.reload_remote(onnx_path=onnx_path, ckpt=ckpt)
    return JsonResponse(out, json_dumps_params={"ensure_ascii": False})
