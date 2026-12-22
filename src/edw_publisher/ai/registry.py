"""Publisher domain adapter for `edw.ai.registry`: registers `GateProfile('publisher_full')` and `SiteSettings` policy."""
from __future__ import annotations

from typing import Any

from django.apps import apps

from edw.ai import registry as core_registry
from edw.ai.registry import (
    activate_artifact,
    desired_model_payload,
    ensure_baseline_artifact,
    get_active_artifact,
    get_desired_artifact,
    inflight_distillation_job,
    invalidate_desired_model_cache,
    mark_artifact_training,
    maybe_schedule_auto_distillation,
    next_version_tag,
    policy_snapshot,
    record_worker_health,
    register_trained_artifact,
    registry_status_snapshot,
    rollback_to_previous,
    schedule_distillation_run,
    serialize_artifact,
)

from .. import conf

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

PUBLISHER_REPLAY_TRACKS: list[dict[str, Any]] = [
    {"track": "form_triage_contrastive", "share": 0.28},
]


def _publisher_full_gate(
    metrics: dict[str, Any],
    training_summary: dict[str, Any],
    baseline_artifact: Any = None,
) -> tuple[list[str], dict[str, Any]]:
    reasons, deltas = core_registry._taxonomy_core_gate(metrics, training_summary, baseline_artifact)
    sp = (metrics or {}).get("form_antispam_binary") or {}
    sf1 = sp.get("spam_f1")
    if sf1 is None or float(sf1) < 0.97 - 1e-6:
        reasons.append(f"Качество S1-антиспама Spam F1 ({sf1}) ниже порога 0.9700")
    fpr = sp.get("false_positive_rate_on_legit")
    if fpr is None or float(fpr) > 0.01 + 1e-6:
        reasons.append(f"Ложные срабатывания антиспама на целевых заявках Legit FPR ({fpr}) выше предела 0.0100")
    ox = (metrics or {}).get("onnx_artifacts") or {}
    if ox.get("max_logit_diff") is not None and float(ox["max_logit_diff"]) > 1e-4 + 1e-7:
        reasons.append(f"Расхождение ONNX FP32 логитов ({ox['max_logit_diff']}) превышает допуск 0.000100")
    return reasons, deltas


def publisher_policy_overrides() -> dict[str, Any]:
    """Read live distillation policy switches from `SiteSettings`."""
    model_name = conf.get("SITE_SETTINGS_MODEL")
    if not model_name:
        return {}
    try:
        SiteSettings = apps.get_model(model_name)
        ss = SiteSettings.objects.order_by("id").first()
        if ss is None:
            return {}
        out: dict[str, Any] = {}
        if hasattr(ss, "s1_auto_distill_enabled"):
            out["auto_distill_enabled"] = bool(ss.s1_auto_distill_enabled)
        if hasattr(ss, "s1_auto_distill_threshold") and ss.s1_auto_distill_threshold:
            out["auto_distill_threshold"] = max(1, int(ss.s1_auto_distill_threshold))
        if hasattr(ss, "s1_auto_promote_on_gate"):
            out["auto_promote_on_gate"] = bool(ss.s1_auto_promote_on_gate)
        return out
    except Exception:
        return {}


def register_publisher_gate_profile() -> None:
    core_registry.register_gate_profile(
        "publisher_full",
        _publisher_full_gate,
        description="Издательский шлюз edw-publisher: таксономия EDW + S1-антиспам веб-форм (Spam F1 >= 0.97, Legit FPR <= 1%).",
    )


register_publisher_gate_profile()

distill_policy_settings = policy_snapshot

__all__ = [
    "DEFAULT_BASELINE_METRICS",
    "PUBLISHER_REPLAY_TRACKS",
    "activate_artifact",
    "desired_model_payload",
    "distill_policy_settings",
    "ensure_baseline_artifact",
    "get_active_artifact",
    "get_desired_artifact",
    "inflight_distillation_job",
    "invalidate_desired_model_cache",
    "mark_artifact_training",
    "maybe_schedule_auto_distillation",
    "next_version_tag",
    "policy_snapshot",
    "publisher_policy_overrides",
    "record_worker_health",
    "register_publisher_gate_profile",
    "register_trained_artifact",
    "registry_status_snapshot",
    "rollback_to_previous",
    "schedule_distillation_run",
    "serialize_artifact",
]
