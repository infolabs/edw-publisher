"""Optional Ontology-Grounded Hybrid RAG & Semantic Search for edw-publisher (v0.2.1).

Combines PostgreSQL 16 Full-Text Search (Russian + Simple morphology) and trigram/token
matching with optional local ONNX dense embeddings (e.g. ``Qwen3-Embedding-0.6B-ONNX`` INT8
or lightweight ``multilingual-e5-small`` INT8) merged via Reciprocal Rank Fusion (RRF).

All code in this subpackage is original InfoLabs work released under BSD-3-Clause.
"""
from __future__ import annotations

from typing import Any

from django.apps import apps

from .. import conf


def get_chunk_model():
    model_name = conf.get("KNOWLEDGE_CHUNK_MODEL")
    if not model_name:
        return None
    try:
        return apps.get_model(model_name)
    except Exception:
        return None


def get_portal_knowledge_settings() -> dict[str, Any]:
    """Merge static ``EDW_PUBLISHER['KNOWLEDGE']`` with runtime ``SiteSettings`` flags."""
    cfg = dict(conf.knowledge() or {})
    pkg_enabled = bool(cfg.get("enabled", False))
    mode = str(cfg.get("mode") or "auto").strip().lower()
    public_ui = bool(cfg.get("public_ui", True))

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

    effective_enabled = pkg_enabled and mode != "off" and get_chunk_model() is not None
    return {
        **cfg,
        "package_enabled": pkg_enabled,
        "enabled": effective_enabled,
        "mode": mode if effective_enabled else "off",
        "public_ui_enabled": effective_enabled and public_ui,
    }
