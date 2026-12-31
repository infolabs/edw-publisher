"""Re-export of `edw.knowledge.indexer` for `edw_publisher.knowledge` compatibility."""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

import edw.knowledge.indexer as _core_indexer
from edw.knowledge.embedders import get_embedder as _default_get_embedder
from edw.knowledge.indexer import (
    combined_search_vector,
    delete_entity_chunks,
    delete_source_chunks,
    detect_pgvector_installed,
    get_knowledge_status as _core_get_knowledge_status,
    index_entity as _core_index_entity,
    index_specs as _core_index_specs,
)

get_embedder = _default_get_embedder


def _call_with_embedder(fn: Any, *args: Any, **kwargs: Any) -> Any:
    if get_embedder is not _default_get_embedder:
        with patch.object(_core_indexer, "get_embedder", get_embedder):
            return fn(*args, **kwargs)
    return fn(*args, **kwargs)


def index_specs(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return _call_with_embedder(_core_index_specs, *args, **kwargs)


def index_entity(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return _call_with_embedder(_core_index_entity, *args, **kwargs)


def rebuild_knowledge_index(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return _call_with_embedder(_core_indexer.rebuild_knowledge_index, *args, **kwargs)


def get_knowledge_status(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return _call_with_embedder(_core_get_knowledge_status, *args, **kwargs)


__all__ = [
    "combined_search_vector",
    "delete_entity_chunks",
    "delete_source_chunks",
    "detect_pgvector_installed",
    "get_embedder",
    "get_knowledge_status",
    "index_entity",
    "index_specs",
    "rebuild_knowledge_index",
]
