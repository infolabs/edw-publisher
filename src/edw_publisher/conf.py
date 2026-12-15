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
    "EDITORIAL_EVENT_MODEL": None,
    "TELEMETRY_MODEL": None,
    # Public site.
    "SITE_NAME": "",
    "SITE_URL": "",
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
        "default_preset": "dark",
        "brand_label": "",
        "font_bold": "",
        "font_regular": "",
    },
    # Optional editorial FSM e-mail notifications via django-post-office.
    "EDITORIAL_NOTIFICATIONS": False,
    # AI (System One / System Two).
    "AI": {
        "enabled": True,
        # Ordered fallback chain of System-One backends: laya_http | laya_onnx | jev | stub
        "decision_chain": ["laya_http", "stub"],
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
        "min_confidence": 0.55,
        # Bearer token of the pull worker (remote Laya on the GPU node).
        "worker_token": "",
    },
    # Editorial policy for MCP agents: draft_only | allow_publish
    "MCP_PUBLISH_POLICY": "draft_only",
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
}


def get(key: str) -> Any:
    user = getattr(settings, "EDW_PUBLISHER", {}) or {}
    value = deepcopy(DEFAULTS.get(key))
    override = user.get(key, None)
    if isinstance(value, dict) and isinstance(override, dict):
        value.update(override)
        return value
    return override if key in user else value


def ai(key: str) -> Any:
    return get("AI").get(key)
