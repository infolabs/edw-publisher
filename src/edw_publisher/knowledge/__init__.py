"""Domain bridge to `edw.knowledge` for `edw-publisher` (BSD-3-Clause)."""
from __future__ import annotations

from typing import Any

from edw.knowledge import conf as edw_kb_conf


def get_chunk_model():
    return edw_kb_conf.get_chunk_model()


def get_portal_knowledge_settings() -> dict[str, Any]:
    """Return effective merged `edw.knowledge` settings (including `SiteSettings` overrides)."""
    return edw_kb_conf.knowledge_settings()
