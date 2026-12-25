from __future__ import annotations

from typing import Any

from django.apps import AppConfig
from django.conf import settings


def _publisher_can_use_ai(user: Any) -> bool:
    from . import roles

    return bool(getattr(user, "is_superuser", False) or roles.has_role(user, roles.JOURNALIST))


def _publisher_can_manage_models(user: Any) -> bool:
    from . import conf, roles

    if getattr(user, "is_superuser", False) or roles.has_role(user, roles.EDITOR_IN_CHIEF):
        return True
    # Allow service MCP agents to manage S1 models only when editorial policy is `allow_publish`
    if roles.has_role(user, roles.EDITOR):
        from . import editorial

        return editorial.effective_mcp_publish_policy(user) == "allow_publish"
    return False


def _publisher_edw_ai_settings_provider() -> tuple[dict[str, Any], dict[str, Any]]:
    from . import conf
    from .ai import registry as pub_registry

    ai_cfg = conf.get("AI") or {}
    shadow_single = ai_cfg.get("shadow_backend")
    defaults: dict[str, Any] = {
        "enabled": bool(ai_cfg.get("enabled", True)),
        "job_model": conf.get("AI_JOB_MODEL"),
        "trace_model": conf.get("AI_TRACE_MODEL"),
        "artifact_model": conf.get("AI_MODEL_ARTIFACT_MODEL"),
        "decision_chain": list(ai_cfg.get("decision_chain") or ["laya_http", "pull_worker", "stub"]),
        "shadow_backends": [shadow_single] if shadow_single else [],
        "pull_worker_wait_timeout": float(ai_cfg.get("pull_worker_wait_timeout") or 8.0),
        "pull_worker_heartbeat_ttl": float(ai_cfg.get("pull_worker_heartbeat_ttl") or 20.0),
        "laya_url": ai_cfg.get("laya_url", "http://127.0.0.1:8911"),
        "laya_model": ai_cfg.get("laya_model", "EagerBeager/laya-edw-s1"),
        "laya_timeout": float(ai_cfg.get("laya_timeout") or 30.0),
        "laya_onnx_ckpt": ai_cfg.get("laya_onnx_ckpt", ""),
        "laya_onnx_path": ai_cfg.get("laya_onnx_path", ""),
        "jev_enabled": bool(ai_cfg.get("jev_enabled", False)),
        "jev_api_key_env": ai_cfg.get("jev_api_key_env", "TYPESAFE_API_KEY"),
        "jev_model": ai_cfg.get("jev_model") or "",
        "jev_timeout": float(ai_cfg.get("jev_timeout") or 30.0),
        "max_questions": int(ai_cfg.get("max_questions") or 256),
        "tag_roots": list(ai_cfg.get("tag_roots") or []),
        "person_tag_roots": list(ai_cfg.get("person_tag_roots") or ["person-group", "person-competency"]),
        "min_confidence": float(ai_cfg.get("min_confidence") or 0.55),
        "person_min_confidence": float(ai_cfg.get("person_min_confidence") or 0.54),
        "layout_min_confidence": float(ai_cfg.get("layout_min_confidence") or 0.54),
        "uncertainty_threshold": float(ai_cfg.get("uncertainty_threshold") or 0.0),
        "uncertainty_fallback_backend": ai_cfg.get("uncertainty_fallback_backend", "jev"),
        "worker_token": ai_cfg.get("worker_token", ""),
        "baseline_version_tag": ai_cfg.get("baseline_version_tag", "s1-v0.3.0-stage-c"),
        "version_tag_prefix": "s1-v0.4",
        "worker_baseline_ckpt": ai_cfg.get("worker_baseline_ckpt", ""),
        "worker_baseline_onnx": ai_cfg.get("worker_baseline_onnx", ""),
        "default_baseline_metrics": pub_registry.DEFAULT_BASELINE_METRICS,
        "default_replay_tracks": pub_registry.PUBLISHER_REPLAY_TRACKS,
        "auto_distill_enabled": bool(ai_cfg.get("auto_distill_enabled", True)),
        "auto_distill_gold_threshold": int(ai_cfg.get("auto_distill_threshold") or 25),
        "auto_distill_cooldown_hours": 0,
        "auto_promote_on_gate": bool(ai_cfg.get("auto_promote_on_gate", True)),
        "require_gold_for_distill": True,
        "gate_profile": "publisher_full",
        "expected_trace_kinds": ["publication", "person", "layout", "form_triage"],
        "policy_overrides_provider": "edw_publisher.ai.registry.publisher_policy_overrides",
        "extra_trace_exporter": "edw_publisher.ai.dataset.export_training_dataset",
        "state_builder": "edw_publisher.ai.s1_coprocessor.publisher_entity_state_builder",
        "classify_target_resolver": "edw_publisher.ai.s1_coprocessor.publisher_classify_target_resolver",
        "classify_extra_questions_hook": "edw_publisher.ai.s1_coprocessor.publisher_classify_extra_questions",
        "classify_postprocess_hook": "edw_publisher.ai.s1_coprocessor.publisher_classify_postprocess",
        "can_use_ai": _publisher_can_use_ai,
        "can_manage_models": _publisher_can_manage_models,
    }

    # If a caller/test explicitly passed `EDW_PUBLISHER['AI']` or `AI_*_MODEL` while `EDW_AI` was not overridden,
    # surface those explicit keys so `@override_settings(EDW_PUBLISHER=...)` continues to work transparently.
    raw_pub = getattr(settings, "EDW_PUBLISHER", None) or {}
    explicit: dict[str, Any] = {}
    if isinstance(raw_pub, dict):
        if "AI_JOB_MODEL" in raw_pub:
            explicit["job_model"] = raw_pub["AI_JOB_MODEL"]
        if "AI_TRACE_MODEL" in raw_pub:
            explicit["trace_model"] = raw_pub["AI_TRACE_MODEL"]
        if "AI_MODEL_ARTIFACT_MODEL" in raw_pub:
            explicit["artifact_model"] = raw_pub["AI_MODEL_ARTIFACT_MODEL"]
        raw_ai = raw_pub.get("AI")
        if isinstance(raw_ai, dict):
            key_map = {
                "enabled": "enabled",
                "decision_chain": "decision_chain",
                "pull_worker_wait_timeout": "pull_worker_wait_timeout",
                "pull_worker_heartbeat_ttl": "pull_worker_heartbeat_ttl",
                "laya_url": "laya_url",
                "laya_model": "laya_model",
                "laya_timeout": "laya_timeout",
                "laya_onnx_ckpt": "laya_onnx_ckpt",
                "laya_onnx_path": "laya_onnx_path",
                "jev_enabled": "jev_enabled",
                "jev_api_key_env": "jev_api_key_env",
                "jev_model": "jev_model",
                "jev_timeout": "jev_timeout",
                "max_questions": "max_questions",
                "tag_roots": "tag_roots",
                "min_confidence": "min_confidence",
                "uncertainty_threshold": "uncertainty_threshold",
                "uncertainty_fallback_backend": "uncertainty_fallback_backend",
                "worker_token": "worker_token",
                "baseline_version_tag": "baseline_version_tag",
                "worker_baseline_ckpt": "worker_baseline_ckpt",
                "worker_baseline_onnx": "worker_baseline_onnx",
                "auto_distill_enabled": "auto_distill_enabled",
                "auto_distill_threshold": "auto_distill_gold_threshold",
                "auto_promote_on_gate": "auto_promote_on_gate",
            }
            for src_k, dst_k in key_map.items():
                if src_k in raw_ai:
                    explicit[dst_k] = raw_ai[src_k]
            if "shadow_backend" in raw_ai:
                explicit["shadow_backends"] = [raw_ai["shadow_backend"]] if raw_ai["shadow_backend"] else []

    return defaults, explicit


def _publisher_edw_knowledge_settings_provider() -> tuple[dict[str, Any], dict[str, Any]]:
    from django.apps import apps

    from . import conf

    if not apps.is_installed("edw_publisher") and not getattr(settings, "EDW_PUBLISHER", None):
        return {}, {}

    kb_cfg = dict(conf.knowledge() or {})
    mode = str(kb_cfg.get("mode") or "auto").strip().lower()
    public_ui = bool(kb_cfg.get("public_ui", True))

    settings_model_name = conf.get("SITE_SETTINGS_MODEL")
    if settings_model_name:
        try:
            SettingsModel = apps.get_model(settings_model_name)
            row = SettingsModel.objects.order_by("id").first()
            if row is not None:
                if hasattr(row, "knowledge_mode") and row.knowledge_mode:
                    mode = str(row.knowledge_mode).strip().lower()
                if hasattr(row, "knowledge_search_enabled"):
                    public_ui = public_ui and bool(row.knowledge_search_enabled)
        except Exception:
            pass

    indexed_models = [
        (kind, conf.get(key))
        for kind, key in (("page", "PAGE_MODEL"), ("publication", "PUBLICATION_MODEL"), ("person", "PERSON_MODEL"))
        if conf.get(key)
    ]

    defaults: dict[str, Any] = {
        **kb_cfg,
        "enabled": bool(kb_cfg.get("enabled", False)),
        "chunk_model": conf.get("KNOWLEDGE_CHUNK_MODEL"),
        "mode": mode,
        "public_ui": public_ui,
        "indexed_entity_models": indexed_models,
        "chunk_builder": "edw_publisher.knowledge.chunker.build_entity_chunks",
        "visibility_filter": "edw_publisher.knowledge.retriever.publisher_live_visibility_filter",
        "section_meta": (
            ("page", "Решения и страницы портала", "fa-cubes"),
            ("person", "Команда, компетенции и свидетельства (CV)", "fa-id-card-o"),
            ("publication", "Публикации и кейсы", "fa-newspaper-o"),
        ),
    }

    raw_pub = getattr(settings, "EDW_PUBLISHER", None) or {}
    explicit: dict[str, Any] = {}
    if isinstance(raw_pub, dict):
        if "KNOWLEDGE_CHUNK_MODEL" in raw_pub:
            explicit["chunk_model"] = raw_pub["KNOWLEDGE_CHUNK_MODEL"]
        raw_kb = raw_pub.get("KNOWLEDGE")
        if isinstance(raw_kb, dict):
            for k, v in raw_kb.items():
                explicit[k] = v
            explicit["mode"] = mode
            explicit["public_ui"] = public_ui

    return defaults, explicit


class EdwPublisherConfig(AppConfig):
    """Package app: templates, template tags, views, commands."""

    name = "edw_publisher"
    label = "edw_publisher"
    verbose_name = "EDW Publisher"
    default_auto_field = "django.db.models.AutoField"

    def ready(self) -> None:
        from edw.ai import conf as edw_ai_conf
        from edw.knowledge import conf as edw_kb_conf

        from .ai import registry as pub_registry
        from .knowledge import signals as knowledge_signals

        pub_registry.register_publisher_gate_profile()
        edw_ai_conf.register_domain_settings_provider(_publisher_edw_ai_settings_provider)
        edw_kb_conf.register_domain_settings_provider(_publisher_edw_knowledge_settings_provider)
        knowledge_signals.connect_knowledge_signals()
