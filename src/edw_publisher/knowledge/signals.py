"""Editorial ContentBlock signal bridge onto `edw.knowledge.signals`."""
from __future__ import annotations

from django.apps import apps

from edw.knowledge.signals import (
    connect_knowledge_signals as _edw_connect_signals,
    schedule_entity_reindex,
    suspend_knowledge_signals,
)

from .. import conf


def connect_knowledge_signals() -> None:
    block_model = None
    block_name = conf.get("BLOCK_MODEL")
    if block_name:
        try:
            block_model = apps.get_model(block_name)
        except Exception:
            block_model = None
    _edw_connect_signals(extra_block_model=block_model)


__all__ = [
    "connect_knowledge_signals",
    "schedule_entity_reindex",
    "suspend_knowledge_signals",
]
