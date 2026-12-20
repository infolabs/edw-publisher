"""Automatic incremental KnowledgeChunk synchronization signals."""
from __future__ import annotations

from contextlib import contextmanager
import logging
import threading
from typing import Any

from django.apps import apps
from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save

from .. import conf
from . import get_chunk_model, get_portal_knowledge_settings
from .indexer import delete_entity_chunks, index_entity

logger = logging.getLogger(__name__)

_CONNECTED = False
_STATE = threading.local()


@contextmanager
def suspend_knowledge_signals():
    """Temporarily suppress per-save KnowledgeChunk re-indexing during bulk ETL imports."""
    prev = getattr(_STATE, "suspended", False)
    _STATE.suspended = True
    try:
        yield
    finally:
        _STATE.suspended = prev


def _schedule_entity_reindex(entity_id: int) -> None:
    if not entity_id or getattr(_STATE, "suspended", False):
        return
    cfg = get_portal_knowledge_settings()
    if not cfg.get("package_enabled") or not cfg.get("auto_index_on_save", True):
        return
    if get_chunk_model() is None:
        return

    def _run() -> None:
        try:
            from edw.models.entity import EntityModel

            ent = EntityModel.materialized.objects.filter(pk=entity_id).first()
            if ent is None:
                delete_entity_chunks(entity_id)
                return
            index_entity(ent, embed=True, force=False)
        except Exception:
            logger.debug("Knowledge auto-index skipped for entity_id=%s", entity_id, exc_info=True)

    transaction.on_commit(_run)


def _on_entity_saved(sender: Any, instance: Any, **kwargs: Any) -> None:
    if getattr(instance, "pk", None):
        _schedule_entity_reindex(int(instance.pk))


def _on_entity_deleted(sender: Any, instance: Any, **kwargs: Any) -> None:
    pk = getattr(instance, "pk", None)
    if pk:
        transaction.on_commit(lambda: delete_entity_chunks(int(pk)))


def _on_block_changed(sender: Any, instance: Any, **kwargs: Any) -> None:
    eid = getattr(instance, "entity_id", None)
    if eid:
        _schedule_entity_reindex(int(eid))


def _on_terms_changed(sender: Any, instance: Any, action: str, **kwargs: Any) -> None:
    if action in ("post_add", "post_remove", "post_clear") and getattr(instance, "pk", None):
        _schedule_entity_reindex(int(instance.pk))


def connect_knowledge_signals() -> None:
    global _CONNECTED
    if _CONNECTED:
        return
    if get_chunk_model() is None:
        return

    for key in ("PAGE_MODEL", "PUBLICATION_MODEL", "PERSON_MODEL"):
        name = conf.get(key)
        if not name:
            continue
        try:
            Model = apps.get_model(name)
        except Exception:
            continue
        post_save.connect(_on_entity_saved, sender=Model, dispatch_uid=f"edwpub_kb_save_{name}")
        post_delete.connect(_on_entity_deleted, sender=Model, dispatch_uid=f"edwpub_kb_del_{name}")
        if hasattr(Model, "terms"):
            m2m_changed.connect(
                _on_terms_changed,
                sender=Model.terms.through,
                dispatch_uid=f"edwpub_kb_terms_{name}",
            )

    block_name = conf.get("BLOCK_MODEL")
    if block_name:
        try:
            BlockModel = apps.get_model(block_name)
            post_save.connect(_on_block_changed, sender=BlockModel, dispatch_uid="edwpub_kb_block_save")
            post_delete.connect(_on_block_changed, sender=BlockModel, dispatch_uid="edwpub_kb_block_del")
        except Exception:
            pass

    _CONNECTED = True
