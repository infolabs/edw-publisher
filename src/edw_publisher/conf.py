"""Package settings.

A site overrides any key through ``settings.EDW_PUBLISHER`` (dict). Lookups are
lazy so tests can use ``override_settings``.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from django.conf import settings

DEFAULTS: dict[str, Any] = {
    # Model names of the site's materialised classes, "app_label.ModelName".
    "PAGE_MODEL": None,
    "PUBLICATION_MODEL": None,
    "PERSON_MODEL": None,
    "LAYOUT_MODEL": None,
    "BLOCK_MODEL": None,
    "SITE_SETTINGS_MODEL": None,
    "FEED_MODEL": None,
    "AI_JOB_MODEL": None,
    "AI_TRACE_MODEL": None,
    "AI_MODEL_ARTIFACT_MODEL": None,
    "EDITORIAL_EVENT_MODEL": None,
    "TELEMETRY_MODEL": None,
    "EXTERNAL_SYNC_MODEL": None,
    "POLL_MODEL": None,
    "POLL_OPTION_MODEL": None,
    "POLL_VOTE_MODEL": None,
    "FORM_DEFINITION_MODEL": None,
    "FORM_FIELD_MODEL": None,
    "FORM_SUBMISSION_MODEL": None,
    "REVISION_MODEL": None,
    "KNOWLEDGE_CHUNK_MODEL": None,
    "LEGACY_REDIRECT_MODEL": None,
    # Public site.
    "SITE_NAME": "",
    "SITE_URL": "",
    "ADMIN_FAVICON_URL": "",
    "ADMIN_LOGO_URL": "",
    "ADMIN_BRAND_BADGE": "",
    "LANGUAGE": "ru",
    "PREVIEW_SALT": "edw-publisher-preview",
    "PREVIEW_MAX_AGE": 7 * 24 * 3600,
    # Template routing.
    "TEMPLATE_DIRS_PREFIX": "edw_publisher/layouts",
    "DEFAULT_LAYOUT": "article",
    "ALLOW_DB_TEMPLATES": True,
    # Schema.org type of publications: Article | NewsArticle | TechArticle
    "ARTICLE_TYPE": "Article",
    # Branded Pillow social OG covers (1200x630).
    "OG_IMAGE": {
        "enabled": True,
        "style": "editorial_card",
        "page_cards_enabled": True,
        "default_preset": "dark",
        "brand_label": "",
        "watermark_static": "",
        "default_image": "",
        "font_bold": "",
        "font_regular": "",
    },
    # Optional editorial FSM e-mail notifications via django-post-office.
    "EDITORIAL_NOTIFICATIONS": False,
    # AI (System One / System Two).
    "AI": {
        "enabled": True,
        # Ordered fallback chain of System-One backends: laya_http | laya_onnx | pull_worker | jev | stub
        "decision_chain": ["laya_http", "pull_worker", "stub"],
        "pull_worker_wait_timeout": 8.0,
        "pull_worker_heartbeat_ttl": 20,
        "laya_url": "http://127.0.0.1:8911",
        "laya_model": "convaiinnovations/laya-multilingual",
        "laya_timeout": 30.0,
        "laya_onnx_ckpt": "",
        "laya_onnx_path": "",
        # Jev (TypeSafe AI) is a foreign cloud API: off by default in the package.
        "jev_enabled": False,
        "jev_api_key_env": "TYPESAFE_API_KEY",
        "jev_model": None,
        "jev_timeout": 30.0,
        # Shadow mode: run the student in the background and record traces.
        "shadow_backend": None,
        "max_questions": 256,
        # Term folders (path or slug) compiled into System-One questions.
        "tag_roots": [],
        "person_tag_roots": ["person-group", "person-competency"],
        "min_confidence": 0.55,
        "person_min_confidence": 0.54,
        # Uncertainty routing: when fast Laya primary confidence < threshold, escalate to fallback teacher.
        "uncertainty_threshold": 0.0,
        "uncertainty_fallback_backend": "jev",
        # Bearer token of the pull worker (remote Laya on the GPU node).
        "worker_token": "",
        # v0.4 Continuous Active-Learning Distillation & ONNX Model Registry defaults.
        "baseline_version_tag": "s1-v0.3.0-stage-c",
        "worker_baseline_ckpt": "",
        "worker_baseline_onnx": "",
        "auto_distill_enabled": True,
        "auto_distill_threshold": 25,
        "auto_promote_on_gate": True,
    },
    # Two-way crossposting (Site <-> VK / MAX) with transactional Outbox & anti-echo.
    "CROSSPOST": {
        "enabled": False,
        "inbound_default_status": "on_editing",
        "ca_bundle": "",
        "vk": {
            "enabled": False,
            "group_id": "",
            "access_token": "",
            "secret": "",
            "confirmation_code": "",
            "api_version": "5.199",
            "data_mart_slug": "",
            "dry_run": False,
        },
        "max": {
            "enabled": False,
            "chat_id": "",
            "access_token": "",
            "webhook_secret": "",
            "base_url": "https://platform-api2.max.ru",
            "data_mart_slug": "",
            "dry_run": False,
        },
    },
    # Editorial policy for MCP agents: draft_only | allow_publish
    "MCP_PUBLISH_POLICY": "draft_only",
    # Optional native Rust accelerator (`edw_accel`) for Semantic Graph Gardener & Hybrid RAG.
    "USE_RUST_ACCEL": True,
    # Stage 3: Event-driven one-tap editorial approval cards (Webhook / Telegram / MAX / DSH).
    "APPROVALS": {
        "enabled": True,
        "auto_notify_on_stage": True,
        "salt": "edw-publisher-approval-v1",
        "max_age_seconds": 7 * 24 * 3600,
        "require_staff_session": False,
        "webhook_url": "",
        "webhook_secret": "",
        "dry_run": False,
        "telegram": {
            "enabled": False,
            "bot_token": "",
            "chat_id": "",
            "api_base": "https://api.telegram.org",
        },
        "max": {
            "enabled": False,
            "access_token": "",
            "chat_id": "",
            "base_url": "https://platform-api2.max.ru",
        },
    },
    # Telemetry.
    "TELEMETRY": {
        "enabled": True,
        "flush_seconds": 5,
        "slow_ms": 200,
        "retention_days": 90,
        "redis_alias": "default",
    },
    # Feedback form anti-spam.
    "FEEDBACK": {
        "recipients": [],
        "min_fill_seconds": 3,
        "rate_limit_per_hour": 5,
        "smartcaptcha_server_key": "",
    },
    # Dynamic Form Designer & Variant B multi-layer anti-spam.
    "FORMS": {
        "min_fill_seconds": 3,
        "max_token_age_seconds": 3600,
        "pow_required": True,
        "pow_difficulty_bits": 12,
        "rate_limit_per_hour": 10,
        "step_up_threshold": 30,
        "quarantine_threshold": 50,
        "reject_threshold": 90,
        "smartcaptcha_client_key": "",
        "smartcaptcha_server_key": "",
    },
    # Self-describing host theme & design-system tokens exposed to MCP agents.
    "DESIGN_SYSTEM": {
        "theme_name": "default",
        "tokens": {},
        "allowed_css_classes": [],
        "icon_library": "",
        "notes": "",
    },
    # v0.2.1: Optional Ontology-Grounded Hybrid RAG & Semantic Search (edw_publisher.knowledge).
    "KNOWLEDGE": {
        "enabled": False,
        "mode": "auto",  # auto | hybrid | lexical | off
        "public_ui": True,
        "embedding_backend": "http",  # http | local_onnx | none
        "embedding_preset": "pro",  # pro (Qwen3-Embedding-0.6B INT8, 1024d) | light (multilingual-e5-small INT8, 384d)
        "embedding_url": "http://127.0.0.1:8915",
        "embedding_timeout": 3.5,
        "embedding_model_dir": "",
        "embedding_model_name": "qwen3-embedding-0.6b-int8",
        "embedding_dim": 1024,
        "auto_index_on_save": True,
        "max_chunk_chars": 1100,
        "chunk_overlap_chars": 120,
        "rrf_k": 60,
        "lexical_weight": 1.0,
        "vector_weight": 1.15,
        "min_vector_similarity": 0.38,
        "vector_only_min_similarity": 0.56,
        "vector_only_max_drop": 0.08,
        "relative_score_cutoff": 0.55,
        "per_page": 10,
        "max_chunks_per_entity": 2,
        "rate_limit_per_minute": 60,
        "query_cache_seconds": 300,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    for k, v in override.items():
        if isinstance(base.get(k), dict) and isinstance(v, dict):
            _deep_merge(base[k], v)
        else:
            base[k] = deepcopy(v)
    return base


def get(key: str) -> Any:
    user = getattr(settings, "EDW_PUBLISHER", {}) or {}
    value = deepcopy(DEFAULTS.get(key))
    override = user.get(key, None)
    if isinstance(value, dict) and isinstance(override, dict):
        return _deep_merge(value, override)
    return override if key in user else value


def ai(key: str) -> Any:
    from edw.ai import conf as edw_ai_conf

    merged = edw_ai_conf.ai_settings()
    alias_map = {"auto_distill_threshold": "auto_distill_gold_threshold"}
    edw_key = alias_map.get(key, key)
    if key == "shadow_backend":
        sb = merged.get("shadow_backends") or []
        return sb[0] if sb else None
    if edw_key in merged:
        return merged[edw_key]
    return (get("AI") or {}).get(key)


def crosspost(key: str | None = None) -> Any:
    cfg = get("CROSSPOST") or {}
    return cfg if key is None else cfg.get(key)


def knowledge(key: str | None = None) -> Any:
    cfg = get("KNOWLEDGE") or {}
    return cfg if key is None else cfg.get(key)
