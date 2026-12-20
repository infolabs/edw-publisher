"""v0.4 — System-One (`Laya`) ONNX Model Registry, RegressionGate & Continuous Distillation Lifecycle.

Manages:
* Baseline champion seeding (`s1-v0.3.0-stage-c`);
* Automatic threshold-driven scheduling (`maybe_schedule_auto_distillation`) when editors
  accumulate `>= SiteSettings.s1_auto_distill_threshold` new Gold `AIDecisionTrace` records;
* Held-out & Portal-Sentinel `RegressionGate` evaluation (`choice_accuracy`, `ECE`, `noul_f1`,
  `spam_f1`, `legit_fpr`, `portal_gold_accuracy`, `max_logit_diff`);
* Option B Auto-Promotion (`is_desired_active=True`) on gate pass + instant Hot-Swap / Auto-Rollback.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from django.apps import apps
from django.core.cache import cache
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .. import conf
from . import dataset

log = logging.getLogger(__name__)

DESIRED_MODEL_CACHE_KEY = "edwpub:ai:desired_model_v04"

# Held-out benchmark metrics of the initial Stage-C champion (`laya-edw-media-stage-c`)
DEFAULT_BASELINE_METRICS: dict[str, Any] = {
    "overall": {
        "question_items": 9652,
        "agreement": 0.9086,
        "choice_accuracy": 0.9474,
        "noul_f1": 0.8329,
        "ece": 0.0128,
    },
    "form_antispam_binary": {
        "spam_f1": 1.0,
        "false_positive_rate_on_legit": 0.0,
        "spam_recall": 1.0,
        "intent_accuracy": 0.9583,
    },
    "onnx_artifacts": {
        "max_logit_diff": 0.000003,
        "fp32_mb": 1230.53,
    },
    "cpu_benchmark": {
        "p95_ms": 89.4,
    },
}


def _model(key: str):
    name = conf.get(key)
    if not name:
        return None
    try:
        return apps.get_model(name)
    except (LookupError, ValueError):
        return None


def artifact_model():
    return _model("AI_MODEL_ARTIFACT_MODEL")


def invalidate_desired_model_cache() -> None:
    cache.delete(DESIRED_MODEL_CACHE_KEY)


def distill_policy_settings() -> dict[str, Any]:
    """Return effective continuous distillation settings from `SiteSettings` (with `conf.ai` fallback)."""
    enabled = bool(conf.ai("auto_distill_enabled") if conf.ai("auto_distill_enabled") is not None else True)
    threshold = int(conf.ai("auto_distill_threshold") or 25)
    auto_promote = bool(conf.ai("auto_promote_on_gate") if conf.ai("auto_promote_on_gate") is not None else True)

    SiteSettings = _model("SITE_SETTINGS_MODEL")
    if SiteSettings is not None:
        try:
            ss = SiteSettings.objects.order_by("id").first()
            if ss is not None:
                if hasattr(ss, "s1_auto_distill_enabled"):
                    enabled = bool(ss.s1_auto_distill_enabled)
                if hasattr(ss, "s1_auto_distill_threshold") and ss.s1_auto_distill_threshold:
                    threshold = max(1, int(ss.s1_auto_distill_threshold))
                if hasattr(ss, "s1_auto_promote_on_gate"):
                    auto_promote = bool(ss.s1_auto_promote_on_gate)
        except Exception:
            pass
    return {
        "auto_distill_enabled": enabled,
        "auto_distill_threshold": max(1, threshold),
        "auto_promote_on_gate": auto_promote,
    }


def ensure_baseline_artifact():
    """Idempotently seed the initial Stage-C champion record when the registry table is empty."""
    Artifact = artifact_model()
    if Artifact is None:
        return None
    existing_active = Artifact.objects.filter(is_desired_active=True).order_by("-activated_at", "-id").first()
    if existing_active is not None:
        return existing_active
    if Artifact.objects.exists():
        first_valid = (
            Artifact.objects.filter(status__in=("active", "archived", "candidate"))
            .order_by("-activated_at", "-id")
            .first()
        )
        if first_valid is not None:
            first_valid.status = "active"
            first_valid.is_desired_active = True
            first_valid.activated_at = first_valid.activated_at or timezone.now()
            first_valid.save(update_fields=["status", "is_desired_active", "activated_at", "updated_at"])
            invalidate_desired_model_cache()
            return first_valid
        return None

    vtag = str(conf.ai("baseline_version_tag") or "s1-v0.3.0-stage-c").strip()
    ckpt_path = str(conf.ai("worker_baseline_ckpt") or conf.ai("laya_onnx_ckpt") or "").strip()
    onnx_path = str(conf.ai("worker_baseline_onnx") or conf.ai("laya_onnx_path") or "").strip()
    now = timezone.now()
    art = Artifact.objects.create(
        version_tag=vtag,
        parent_version="convaiinnovations/laya-multilingual",
        status="active",
        is_desired_active=True,
        auto_promote=True,
        ckpt_path=ckpt_path,
        onnx_path=onnx_path,
        onnx_size_mb=1230.53,
        max_gold_trace_id=0,
        gold_traces_count=0,
        training_summary={
            "stage": "Stage-C Open Media & Form Anti-Spam Baseline",
            "corpus_train_docs": 3690,
            "held_out_test_docs": 1236,
        },
        metrics=dict(DEFAULT_BASELINE_METRICS),
        gate_passed=True,
        gate_report={"passed": True, "baseline_seed": True, "checks": [], "reasons": []},
        trigger_reason="baseline_seed",
        activated_at=now,
    )
    invalidate_desired_model_cache()
    return art


def get_active_artifact():
    Artifact = artifact_model()
    if Artifact is None:
        return None
    art = Artifact.objects.filter(is_desired_active=True).order_by("-activated_at", "-id").first()
    if art is None:
        art = ensure_baseline_artifact()
    return art


def desired_model_payload() -> dict[str, Any] | None:
    """Return compact desired active ONNX manifest included in `GET /api/publisher/ai/jobs/next/`."""
    cached = cache.get(DESIRED_MODEL_CACHE_KEY)
    if cached is not None:
        return cached if cached else None
    art = get_active_artifact()
    if art is None or not art.version_tag:
        cache.set(DESIRED_MODEL_CACHE_KEY, False, timeout=5)
        return None
    payload = {
        "version_tag": art.version_tag,
        "ckpt_path": art.ckpt_path,
        "onnx_path": art.onnx_path,
        "quant_onnx_path": art.quant_onnx_path,
        "sha256": art.onnx_sha256,
    }
    cache.set(DESIRED_MODEL_CACHE_KEY, payload, timeout=10)
    return payload


def latest_trained_cursor() -> int:
    """Return the highest `max_gold_trace_id` already digested by any trained model."""
    Artifact = artifact_model()
    if Artifact is None:
        return 0
    agg = Artifact.objects.filter(status__in=("active", "candidate", "archived")).aggregate(
        m=Max("max_gold_trace_id")
    )
    return int(agg.get("m") or 0)


def next_version_tag() -> str:
    """Generate the next unique `s1-v0.4.<N>` version tag."""
    Artifact = artifact_model()
    next_patch = 1
    if Artifact is not None:
        rx = re.compile(r"^s1-v0\.4\.(\d+)$")
        for tag in Artifact.objects.values_list("version_tag", flat=True):
            m = rx.match(str(tag or ""))
            if m:
                next_patch = max(next_patch, int(m.group(1)) + 1)
        while Artifact.objects.filter(version_tag=f"s1-v0.4.{next_patch}").exists():
            next_patch += 1
    return f"s1-v0.4.{next_patch}"


def evaluate_regression_gate(
    candidate_metrics: dict[str, Any],
    baseline_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all safety & quality invariants before allowing an ONNX artifact into production."""
    cand = candidate_metrics or {}
    base = baseline_metrics or DEFAULT_BASELINE_METRICS

    c_ov = cand.get("overall") or {}
    b_ov = base.get("overall") or {}
    c_sp = cand.get("form_antispam_binary") or {}
    b_sp = base.get("form_antispam_binary") or {}
    c_ox = cand.get("onnx_artifacts") or {}
    c_cpu = cand.get("cpu_benchmark") or {}
    c_gold = cand.get("portal_gold") or {}
    b_gold = cand.get("portal_gold_before") or base.get("portal_gold") or {}

    checks: list[dict[str, Any]] = []
    reasons: list[str] = []
    deltas: dict[str, float] = {}

    def _add_check(key: str, label: str, actual: float | None, threshold_desc: str, ok: bool, delta: float | None = None):
        if delta is not None:
            deltas[key] = round(delta, 4)
        checks.append({
            "key": key,
            "label": label,
            "actual": round(float(actual), 6) if actual is not None else None,
            "threshold": threshold_desc,
            "delta": round(delta, 4) if delta is not None else None,
            "passed": bool(ok),
        })
        if not ok:
            reasons.append(f"{label}: {actual} (требовалось {threshold_desc})")

    # 1. Choice Accuracy (overall held-out)
    c_choice = c_ov.get("choice_accuracy")
    b_choice = b_ov.get("choice_accuracy")
    min_choice = max(0.92, (float(b_choice) - 0.005) if b_choice is not None else 0.92)
    d_choice = (float(c_choice) - float(b_choice)) if (c_choice is not None and b_choice is not None) else None
    _add_check(
        "choice_accuracy",
        "Точность рубрикации (Choice Accuracy)",
        float(c_choice) if c_choice is not None else None,
        f">= {min_choice:.4f}",
        c_choice is not None and float(c_choice) >= min_choice - 1e-6,
        d_choice,
    )

    # 2. Calibration Error (ECE)
    c_ece = c_ov.get("ece")
    b_ece = b_ov.get("ece")
    max_ece = min(0.05, (float(b_ece) + 0.010) if b_ece is not None else 0.05)
    d_ece = (float(c_ece) - float(b_ece)) if (c_ece is not None and b_ece is not None) else None
    _add_check(
        "ece",
        "Ошибка калибровки уверенности (ECE)",
        float(c_ece) if c_ece is not None else None,
        f"<= {max_ece:.4f}",
        c_ece is not None and float(c_ece) <= max_ece + 1e-6,
        d_ece,
    )

    # 3. Open-world Binary Taxonomy F1 (Noul F1)
    c_noul = c_ov.get("noul_f1")
    b_noul = b_ov.get("noul_f1")
    min_noul = (float(b_noul) - 0.010) if b_noul is not None else 0.78
    d_noul = (float(c_noul) - float(b_noul)) if (c_noul is not None and b_noul is not None) else None
    _add_check(
        "noul_f1",
        "Бинарные оси таксономии (Noul F1)",
        float(c_noul) if c_noul is not None else None,
        f">= {min_noul:.4f}",
        c_noul is not None and float(c_noul) >= min_noul - 1e-6,
        d_noul,
    )

    # 4. Form Anti-Spam F1 & Zero False-Positive Guard on Legitimate Leads
    c_spam_f1 = c_sp.get("spam_f1")
    b_spam_f1 = b_sp.get("spam_f1")
    d_spam = (float(c_spam_f1) - float(b_spam_f1)) if (c_spam_f1 is not None and b_spam_f1 is not None) else None
    _add_check(
        "spam_f1",
        "Качество S1-антиспама (Spam F1)",
        float(c_spam_f1) if c_spam_f1 is not None else None,
        ">= 0.9700",
        c_spam_f1 is not None and float(c_spam_f1) >= 0.97 - 1e-6,
        d_spam,
    )

    c_fpr = c_sp.get("false_positive_rate_on_legit")
    b_fpr = b_sp.get("false_positive_rate_on_legit")
    d_fpr = (float(c_fpr) - float(b_fpr)) if (c_fpr is not None and b_fpr is not None) else None
    _add_check(
        "legit_fpr",
        "Ложные срабатывания антиспама на целевых заявках (Legit FPR)",
        float(c_fpr) if c_fpr is not None else None,
        "<= 0.0100",
        c_fpr is not None and float(c_fpr) <= 0.01 + 1e-6,
        d_fpr,
    )

    # 5. Portal Gold Sentinel Non-Degradation (Active-Learning Mastery)
    if c_gold.get("agreement") is not None:
        cg_acc = float(c_gold["agreement"])
        bg_acc = float(b_gold["agreement"]) if b_gold.get("agreement") is not None else None
        min_gold = (bg_acc - 0.002) if bg_acc is not None else 0.75
        d_gold = (cg_acc - bg_acc) if bg_acc is not None else None
        _add_check(
            "portal_gold_agreement",
            "Согласие с Gold-эталонами портала",
            cg_acc,
            f">= {min_gold:.4f}",
            cg_acc >= min_gold - 1e-6,
            d_gold,
        )

    # 6. PyTorch -> ONNX Numerical Parity & CPU p95 Latency
    if c_ox.get("max_logit_diff") is not None:
        m_diff = float(c_ox["max_logit_diff"])
        _add_check(
            "max_logit_diff",
            "Точность экспорта PyTorch → ONNX (max_logit_diff)",
            m_diff,
            "<= 0.000100",
            m_diff <= 1e-4 + 1e-7,
        )

    if c_cpu.get("p95_ms") is not None:
        p95 = float(c_cpu["p95_ms"])
        _add_check(
            "cpu_p95_ms",
            "Задержка CPU ONNX инференса (p95, мс)",
            p95,
            "<= 4500.0",
            p95 <= 4500.0,
        )

    passed = len(reasons) == 0 and len(checks) >= 5
    return {
        "passed": passed,
        "checks": checks,
        "deltas": deltas,
        "reasons": reasons,
    }


def has_inflight_distillation() -> tuple[bool, Any]:
    """Check whether a distillation training run is currently queued or running."""
    Artifact = artifact_model()
    Job = _model("AI_JOB_MODEL")
    if Artifact is not None:
        inflight_art = Artifact.objects.filter(status__in=("queued", "training")).order_by("-created_at").first()
        if inflight_art is not None:
            # Cross-check linked AIJob if present so stale orphan rows don't block forever
            if Job is not None and inflight_art.job_id_ref:
                j = Job.objects.filter(pk=inflight_art.job_id_ref).first()
                if j is not None and j.state in ("failed", "done") and inflight_art.status == "queued":
                    inflight_art.status = "failed"
                    inflight_art.last_error = j.error or "Задача AIJob завершена без регистрации модели."
                    inflight_art.save(update_fields=["status", "last_error", "updated_at"])
                else:
                    return True, inflight_art
            else:
                return True, inflight_art
    if Job is not None:
        inflight_job = Job.objects.filter(kind="distill_train", state__in=("queued", "taken")).first()
        if inflight_job is not None:
            return True, inflight_job
    return False, None


def schedule_distillation_run(
    *,
    triggered_by=None,
    auto_promote: bool | None = None,
    reason: str = "manual",
    force: bool = False,
    epochs: int = 2,
    replay_limit: int = 720,
) -> dict[str, Any]:
    """Create a `queued` `AIModelArtifact` and enqueue `AIJob(kind='distill_train')` for the GPU pull-worker."""
    Artifact = artifact_model()
    Job = _model("AI_JOB_MODEL")
    if Artifact is None or Job is None:
        return {"ok": False, "error": "Модели AI_MODEL_ARTIFACT_MODEL / AI_JOB_MODEL не подключены."}

    ensure_baseline_artifact()
    busy, current = has_inflight_distillation()
    if busy and not force:
        cur_tag = getattr(current, "version_tag", None) or f"job#{getattr(current, 'pk', '')}"
        return {
            "ok": False,
            "already_running": True,
            "version_tag": cur_tag,
            "error": f"Цикл дообучения S1 уже выполняется или стоит в очереди ({cur_tag}).",
        }

    cursor = latest_trained_cursor()
    cursor_stats = dataset.gold_trace_cursor_stats(cursor)
    if cursor_stats["total_gold_traces"] <= 0 and not force:
        return {
            "ok": False,
            "error": "В БД ещё нет эталонов Gold AIDecisionTrace для дообучения S1.",
        }

    policy = distill_policy_settings()
    eff_auto_promote = policy["auto_promote_on_gate"] if auto_promote is None else bool(auto_promote)
    active = get_active_artifact()
    parent_tag = active.version_tag if active is not None else "s1-v0.3.0-stage-c"
    base_ckpt = (active.ckpt_path if active is not None else "") or str(conf.ai("worker_baseline_ckpt") or "")

    with transaction.atomic():
        vtag = next_version_tag()
        art = Artifact.objects.create(
            version_tag=vtag,
            parent_version=parent_tag,
            status="queued",
            is_desired_active=False,
            auto_promote=eff_auto_promote,
            max_gold_trace_id=cursor_stats["max_gold_trace_id"],
            gold_traces_count=cursor_stats["total_gold_traces"],
            training_summary={
                "scheduled_new_gold_traces": cursor_stats["new_gold_traces"],
                "scheduled_total_gold_traces": cursor_stats["total_gold_traces"],
                "gold_by_kind": cursor_stats["by_kind"],
                "epochs": max(1, min(int(epochs), 6)),
                "replay_limit": max(120, min(int(replay_limit), 3690)),
            },
            triggered_by=triggered_by if getattr(triggered_by, "pk", None) else None,
            trigger_reason=str(reason or "manual")[:64],
        )
        job = Job.objects.create(
            entity=None,
            kind="distill_train",
            state="queued",
            payload={
                "artifact_id": art.pk,
                "version_tag": vtag,
                "parent_version": parent_tag,
                "base_ckpt": base_ckpt,
                "auto_promote": eff_auto_promote,
                "epochs": max(1, min(int(epochs), 6)),
                "replay_limit": max(120, min(int(replay_limit), 3690)),
            },
        )
        art.job_id_ref = job.pk
        art.save(update_fields=["job_id_ref", "updated_at"])

    return {
        "ok": True,
        "artifact_id": art.pk,
        "job_id": job.pk,
        "version_tag": vtag,
        "parent_version": parent_tag,
        "auto_promote": eff_auto_promote,
        "cursor_stats": cursor_stats,
    }


def maybe_schedule_auto_distillation(*, reason: str = "auto_threshold") -> dict[str, Any] | None:
    """Automatically enqueue a `distill_train` run when unconsumed Gold traces reach `s1_auto_distill_threshold`."""
    if artifact_model() is None or _model("AI_JOB_MODEL") is None:
        return None
    policy = distill_policy_settings()
    if not policy["auto_distill_enabled"]:
        return None
    busy, _ = has_inflight_distillation()
    if busy:
        return None
    cursor = latest_trained_cursor()
    stats = dataset.gold_trace_cursor_stats(cursor)
    threshold = int(policy["auto_distill_threshold"] or 25)
    if stats["new_gold_traces"] < threshold:
        return None
    trig_reason = f"{reason}:{stats['new_gold_traces']}>={threshold}"
    res = schedule_distillation_run(
        triggered_by=None,
        auto_promote=policy["auto_promote_on_gate"],
        reason=trig_reason,
    )
    if res.get("ok"):
        log.info(
            "Auto-scheduled S1 distillation %s (%d new Gold traces >= %d)",
            res.get("version_tag"),
            stats["new_gold_traces"],
            threshold,
        )
    return res


def mark_artifact_training(version_tag: str, *, worker_name: str = "", job_id: int | None = None) -> None:
    Artifact = artifact_model()
    if Artifact is None or not version_tag:
        return
    updates: dict[str, Any] = {"status": "training", "updated_at": timezone.now()}
    if worker_name:
        updates["worker_id"] = worker_name[:64]
    if job_id:
        updates["job_id_ref"] = int(job_id)
    Artifact.objects.filter(version_tag=version_tag, status="queued").update(**updates)


def register_trained_artifact(payload: dict[str, Any], *, worker_name: str = "") -> dict[str, Any]:
    """Receive training metrics & ONNX manifest from worker, run `RegressionGate`, and auto-promote if passed."""
    Artifact = artifact_model()
    Job = _model("AI_JOB_MODEL")
    if Artifact is None:
        return {"ok": False, "error": "AI_MODEL_ARTIFACT_MODEL не подключён."}

    ensure_baseline_artifact()
    vtag = str(payload.get("version_tag") or "").strip()
    if not vtag:
        return {"ok": False, "error": "Не указан version_tag."}

    active = get_active_artifact()
    baseline_metrics = (active.metrics if active and active.metrics else None) or DEFAULT_BASELINE_METRICS

    art = Artifact.objects.filter(version_tag=vtag).first()
    if art is None:
        policy = distill_policy_settings()
        art = Artifact(
            version_tag=vtag,
            parent_version=str(payload.get("parent_version") or (active.version_tag if active else "")),
            auto_promote=bool(payload.get("auto_promote", policy["auto_promote_on_gate"])),
            trigger_reason="worker_register",
        )

    eff_worker = (str(payload.get("worker_id") or worker_name or art.worker_id))[:64]
    art.worker_id = eff_worker
    if payload.get("parent_version"):
        art.parent_version = str(payload["parent_version"])[:80]

    job_id = payload.get("job_id") or art.job_id_ref
    err_msg = str(payload.get("error") or "").strip()
    if err_msg:
        art.status = "failed"
        art.is_desired_active = False
        art.gate_passed = False
        art.last_error = err_msg[:3000]
        if isinstance(payload.get("training_summary"), dict):
            art.training_summary = payload["training_summary"]
        art.save()
        if Job is not None and job_id:
            Job.objects.filter(pk=int(job_id)).update(
                state="failed",
                error=err_msg[:2000],
                updated_at=timezone.now(),
            )
        return {"ok": False, "version_tag": vtag, "status": "failed", "error": err_msg}

    metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}
    gate = evaluate_regression_gate(metrics, baseline_metrics)

    art.ckpt_path = str(payload.get("ckpt_path") or art.ckpt_path or "")[:400]
    art.onnx_path = str(payload.get("onnx_path") or art.onnx_path or "")[:400]
    art.quant_onnx_path = str(payload.get("quant_onnx_path") or art.quant_onnx_path or "")[:400]
    art.onnx_sha256 = str(payload.get("onnx_sha256") or art.onnx_sha256 or "").lower()[:64]
    art.onnx_size_mb = float(payload.get("onnx_size_mb") or art.onnx_size_mb or 0.0)
    if payload.get("max_gold_trace_id") is not None:
        art.max_gold_trace_id = max(art.max_gold_trace_id, int(payload["max_gold_trace_id"] or 0))
    if payload.get("gold_traces_count") is not None:
        art.gold_traces_count = int(payload["gold_traces_count"] or 0)
    if isinstance(payload.get("training_summary"), dict):
        art.training_summary = payload["training_summary"]

    art.metrics = metrics
    art.baseline_deltas = gate["deltas"]
    art.gate_passed = gate["passed"]
    art.gate_report = gate

    promoted = False
    now = timezone.now()
    with transaction.atomic():
        if gate["passed"] and art.auto_promote and art.onnx_path:
            Artifact.objects.filter(is_desired_active=True).exclude(version_tag=vtag).update(
                is_desired_active=False,
                updated_at=now,
            )
            Artifact.objects.filter(status="active").exclude(version_tag=vtag).update(
                status="archived",
                is_desired_active=False,
                updated_at=now,
            )
            art.status = "active"
            art.is_desired_active = True
            art.activated_at = now
            art.last_error = ""
            promoted = True
        elif gate["passed"]:
            art.status = "candidate"
            art.is_desired_active = False
            art.last_error = ""
        else:
            art.status = "rejected"
            art.is_desired_active = False
            art.last_error = "; ".join(gate["reasons"])[:3000]
        art.save()

        if Job is not None and job_id:
            Job.objects.filter(pk=int(job_id)).update(
                state="done",
                backend="distill_trainer",
                result={
                    "version_tag": vtag,
                    "status": art.status,
                    "gate_passed": gate["passed"],
                    "promoted": promoted,
                    "deltas": gate["deltas"],
                },
                error="",
                updated_at=now,
            )

    invalidate_desired_model_cache()
    return {
        "ok": True,
        "artifact_id": art.pk,
        "version_tag": vtag,
        "status": art.status,
        "gate_passed": gate["passed"],
        "promoted": promoted,
        "gate_report": gate,
        "desired_model": desired_model_payload(),
    }


def activate_artifact(version_or_id: str | int, *, actor=None, allow_rejected: bool = False) -> dict[str, Any]:
    """Atomically switch `is_desired_active=True` to a specific registered ONNX version (1-click Hot-Swap)."""
    Artifact = artifact_model()
    if Artifact is None:
        return {"ok": False, "error": "AI_MODEL_ARTIFACT_MODEL не подключён."}

    if isinstance(version_or_id, int) or str(version_or_id).isdigit():
        target = Artifact.objects.filter(pk=int(version_or_id)).first()
    else:
        target = Artifact.objects.filter(version_tag=str(version_or_id).strip()).first()
    if target is None:
        return {"ok": False, "error": f"Версия модели {version_or_id!r} не найдена в реестре."}
    if target.status in ("queued", "training", "failed"):
        return {"ok": False, "error": f"Нельзя активировать модель в статусе «{target.get_status_display()}»."}
    if target.status == "rejected" and not allow_rejected:
        return {
            "ok": False,
            "error": "Модель отклонена контрольным шлюзом RegressionGate и заблокирована от выката в бой.",
        }
    if not target.onnx_path:
        return {"ok": False, "error": f"У модели {target.version_tag} отсутствует путь к ONNX-артефакту."}

    now = timezone.now()
    with transaction.atomic():
        Artifact.objects.filter(is_desired_active=True).exclude(pk=target.pk).update(
            is_desired_active=False,
            updated_at=now,
        )
        Artifact.objects.filter(status="active").exclude(pk=target.pk).update(
            status="archived",
            is_desired_active=False,
            updated_at=now,
        )
        target.status = "active"
        target.is_desired_active = True
        target.activated_at = now
        if getattr(actor, "pk", None):
            target.triggered_by = actor
        target.save(update_fields=["status", "is_desired_active", "activated_at", "triggered_by", "updated_at"])

    invalidate_desired_model_cache()
    return {
        "ok": True,
        "version_tag": target.version_tag,
        "status": target.status,
        "desired_model": desired_model_payload(),
    }


def rollback_to_previous(
    *,
    actor=None,
    reason: str = "Откат на предыдущего чемпиона",
    failed_version: str = "",
) -> dict[str, Any]:
    """Roll back from the current (or failed) model to the most recent prior healthy champion."""
    Artifact = artifact_model()
    if Artifact is None:
        return {"ok": False, "error": "AI_MODEL_ARTIFACT_MODEL не подключён."}

    ensure_baseline_artifact()
    current = (
        Artifact.objects.filter(version_tag=failed_version).first()
        if failed_version
        else get_active_artifact()
    )
    exclude_pk = current.pk if current is not None else -1

    prev = (
        Artifact.objects.filter(status__in=("archived", "candidate", "active"))
        .exclude(pk=exclude_pk)
        .exclude(onnx_path="")
        .exclude(gate_passed=False)
        .order_by("-activated_at", "-id")
        .first()
    )
    if prev is None:
        return {"ok": False, "error": "В реестре нет предыдущей проверенной версии для отката."}

    now = timezone.now()
    with transaction.atomic():
        if current is not None:
            current.status = "rolled_back"
            current.is_desired_active = False
            current.last_error = str(reason or "rolled_back")[:3000]
            current.save(update_fields=["status", "is_desired_active", "last_error", "updated_at"])

        Artifact.objects.filter(is_desired_active=True).exclude(pk=prev.pk).update(
            is_desired_active=False,
            updated_at=now,
        )
        Artifact.objects.filter(status="active").exclude(pk=prev.pk).update(
            status="archived",
            is_desired_active=False,
            updated_at=now,
        )
        prev.status = "active"
        prev.is_desired_active = True
        prev.activated_at = now
        prev.save(update_fields=["status", "is_desired_active", "activated_at", "updated_at"])

    invalidate_desired_model_cache()
    return {
        "ok": True,
        "rolled_back_from": current.version_tag if current is not None else "",
        "active_version": prev.version_tag,
        "reason": reason,
        "desired_model": desired_model_payload(),
    }


def record_worker_health(
    *,
    version_tag: str,
    ok: bool,
    worker_name: str = "",
    error: str = "",
    warmup_ms: float | None = None,
) -> dict[str, Any]:
    """Handle Hot-Swap confirmation or trigger Self-Healing Auto-Rollback on ONNX load error."""
    Artifact = artifact_model()
    if Artifact is None or not version_tag:
        return {"ok": False, "error": "Реестр моделей недоступен или пуст version_tag."}

    art = Artifact.objects.filter(version_tag=version_tag).first()
    if ok:
        if art is not None:
            now = timezone.now()
            summary = dict(art.training_summary or {})
            if warmup_ms is not None:
                summary["last_hot_swap_warmup_ms"] = round(float(warmup_ms), 2)
            art.worker_id = (worker_name or art.worker_id)[:64]
            art.worker_active_confirmed_at = now
            art.training_summary = summary
            art.save(update_fields=["worker_id", "worker_active_confirmed_at", "training_summary", "updated_at"])
        return {"ok": True, "version_tag": version_tag, "confirmed": True}

    # Load failure on worker -> automatic self-healing rollback if this version is desired active!
    err_clean = f"Ошибка Hot-Swap на {worker_name or 'pull-worker'}: {error or 'load_error'}"
    log.warning("Worker %s reported ONNX load failure for %s: %s", worker_name, version_tag, error)
    if art is not None and art.is_desired_active:
        rb = rollback_to_previous(reason=err_clean, failed_version=version_tag)
        return {"ok": True, "auto_rolled_back": rb.get("ok", False), **rb}
    if art is not None:
        art.status = "rolled_back"
        art.last_error = err_clean[:3000]
        art.save(update_fields=["status", "last_error", "updated_at"])
    return {"ok": True, "auto_rolled_back": False, "version_tag": version_tag}


def serialize_artifact(art) -> dict[str, Any]:
    """JSON-serializable summary of an `AIModelArtifact` for MCP & API responses."""
    ov = (art.metrics or {}).get("overall") or {}
    sp = (art.metrics or {}).get("form_antispam_binary") or {}
    pg = (art.metrics or {}).get("portal_gold") or {}
    return {
        "id": art.pk,
        "version_tag": art.version_tag,
        "parent_version": art.parent_version,
        "status": art.status,
        "status_label": art.get_status_display(),
        "is_desired_active": art.is_desired_active,
        "auto_promote": art.auto_promote,
        "ckpt_path": art.ckpt_path,
        "onnx_path": art.onnx_path,
        "onnx_sha256": art.onnx_sha256,
        "onnx_size_mb": art.onnx_size_mb,
        "gold_traces_count": art.gold_traces_count,
        "max_gold_trace_id": art.max_gold_trace_id,
        "gate_passed": art.gate_passed,
        "choice_accuracy": ov.get("choice_accuracy"),
        "ece": ov.get("ece"),
        "noul_f1": ov.get("noul_f1"),
        "spam_f1": sp.get("spam_f1"),
        "legit_fpr": sp.get("false_positive_rate_on_legit"),
        "portal_gold_agreement": pg.get("agreement"),
        "baseline_deltas": art.baseline_deltas or {},
        "gate_reasons": (art.gate_report or {}).get("reasons") or [],
        "worker_id": art.worker_id,
        "worker_active_confirmed_at": (
            art.worker_active_confirmed_at.isoformat() if art.worker_active_confirmed_at else None
        ),
        "trigger_reason": art.trigger_reason,
        "last_error": art.last_error,
        "created_at": art.created_at.isoformat() if art.created_at else None,
        "activated_at": art.activated_at.isoformat() if art.activated_at else None,
    }


def registry_status_snapshot(limit: int = 15) -> dict[str, Any]:
    """Comprehensive snapshot of active champion, worker heartbeat, Gold trace cursor, and recent versions."""
    import time as _time

    Artifact = artifact_model()
    ensure_baseline_artifact()
    active = get_active_artifact()
    cursor = latest_trained_cursor()
    cursor_stats = dataset.gold_trace_cursor_stats(cursor)
    policy = distill_policy_settings()
    busy, inflight = has_inflight_distillation()

    hb = cache.get("edwpub:ai:worker_heartbeat")
    ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
    hb_age = (_time.time() - float(hb.get("ts") or 0.0)) if isinstance(hb, dict) and hb.get("ts") else None
    worker_online = bool(hb_age is not None and hb_age <= ttl)

    items = []
    if Artifact is not None:
        for row in Artifact.objects.all().order_by("-created_at", "-id")[: max(1, min(int(limit), 50))]:
            items.append(serialize_artifact(row))

    return {
        "policy": policy,
        "worker": {
            "online": worker_online,
            "name": (hb.get("worker") if isinstance(hb, dict) else None) or "",
            "active_model": (hb.get("active_model") if isinstance(hb, dict) else None) or "",
            "training_busy": bool(hb.get("training_busy")) if isinstance(hb, dict) else False,
            "heartbeat_age_s": round(hb_age, 1) if hb_age is not None else None,
        },
        "active_model": serialize_artifact(active) if active is not None else None,
        "desired_model": desired_model_payload(),
        "inflight_training": (
            getattr(inflight, "version_tag", None) or f"job#{getattr(inflight, 'pk', '')}"
            if busy and inflight is not None
            else None
        ),
        "gold_cursor": cursor_stats,
        "models": items,
    }
