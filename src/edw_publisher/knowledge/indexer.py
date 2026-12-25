"""Re-export of `edw.knowledge.indexer` for `edw_publisher.knowledge` compatibility."""
from __future__ import annotations

from edw.knowledge.indexer import (
    combined_search_vector,
    delete_entity_chunks,
    delete_source_chunks,
    detect_pgvector_installed,
    get_knowledge_status,
    index_entity,
    index_specs,
    rebuild_knowledge_index,
)

__all__ = [
    "combined_search_vector",
    "delete_entity_chunks",
    "delete_source_chunks",
    "detect_pgvector_installed",
    "get_knowledge_status",
    "index_entity",
    "index_specs",
    "rebuild_knowledge_index",
]
