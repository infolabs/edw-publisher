"""AI endpoints: editor-side analysis + pull-worker queue for a remote Laya.

The pull worker runs on the GPU node (``neural``) and polls the site over
HTTPS with a bearer token, so the node never accepts inbound connections.
"""
from __future__ import annotations

import hmac
import json
from dataclasses import asdict

from django.apps import apps
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .. import conf, roles
from ..ai import compiler, service
from ..ai.protocol import Answer, DecisionResult


def _entity(pk):
    from edw.models.entity import EntityModel

    return get_object_or_404(EntityModel, pk=pk)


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
    roots = compiler.resolve_roots()
    questions, slots = compiler.compile_questions(roots)
    state = service.build_state(entity)
    return _job_model().objects.create(
        entity_id=entity.pk, kind="analyze",
        payload={"state": state, "questions": {k: q.as_payload() for k, q in questions.items()},
                 "slots": {k: asdict(s) for k, s in slots.items()},
                 "tree_version": compiler.tree_version([r.pk for r in roots])},
    )


def _worker_ok(request) -> bool:
    token = (conf.ai("worker_token") or "").encode()
    got = request.META.get("HTTP_AUTHORIZATION", "").removeprefix("Bearer ").encode()
    return bool(token) and hmac.compare_digest(token, got)


@csrf_exempt
@require_GET
def next_job(request):
    if not _worker_ok(request):
        return HttpResponseForbidden()
    Job = _job_model()
    job = Job.objects.filter(state="queued").order_by("created_at").first()
    if job is None:
        return JsonResponse({"job": None})
    updated = Job.objects.filter(pk=job.pk, state="queued").update(
        state="taken", taken_by=request.META.get("HTTP_X_WORKER", "")[:64], updated_at=timezone.now())
    if not updated:
        return JsonResponse({"job": None})
    return JsonResponse({"job": {"id": job.pk, "state": job.payload["state"],
                                 "questions": job.payload["questions"]}},
                        json_dumps_params={"ensure_ascii": False})


@csrf_exempt
@require_POST
def job_result(request, job_id):
    if not _worker_ok(request):
        return HttpResponseForbidden()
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
    slots = {k: compiler.TermSlot(**v) for k, v in job.payload.get("slots", {}).items()}
    for s in slots.values():  # JSON turned int keys into strings
        s.names = {int(k): v for k, v in s.names.items()}
        if s.slugs:
            s.slugs = {int(k): v for k, v in s.slugs.items()}
    job.result = compiler.decode(result, slots)
    job.backend = result.backend
    job.state = "done"
    job.save(update_fields=["result", "backend", "state", "updated_at"])
    return JsonResponse({"ok": True})


@staff_member_required
@require_GET
def telemetry_report(request):
    from ..telemetry import live_snapshot

    return JsonResponse(live_snapshot(), json_dumps_params={"ensure_ascii": False})
