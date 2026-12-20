"""Incremental & full-corpus knowledge indexer for edw_publisher.knowledge."""
from __future__ import annotations

import logging
import time
from typing import Any

from django.apps import apps
from django.contrib.postgres.search import SearchVector
from django.db import connection, transaction

from .. import conf
from . import get_chunk_model, get_portal_knowledge_settings
from .chunker import ChunkSpec, build_entity_chunks
from .embedders import BaseEmbedder, NoopEmbedder, get_embedder

logger = logging.getLogger(__name__)


def combined_search_vector() -> Any:
    return (
        SearchVector("title", weight="A", config="russian")
        + SearchVector("heading_path", weight="B", config="russian")
        + SearchVector("content", weight="C", config="russian")
        + SearchVector("title", weight="B", config="simple")
        + SearchVector("content", weight="D", config="simple")
    )


def detect_pgvector_installed() -> bool:
    if connection.vendor != "postgresql":
        return False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector' LIMIT 1;")
            avail = cur.fetchone() is not None
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector' LIMIT 1;")
            active = cur.fetchone() is not None
            return bool(avail and active)
    except Exception:
        return False


def _domain_models() -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for kind, key in (("page", "PAGE_MODEL"), ("publication", "PUBLICATION_MODEL"), ("person", "PERSON_MODEL")):
        name = conf.get(key)
        if not name:
            continue
        try:
            out.append((kind, apps.get_model(name)))
        except Exception:
            continue
    return out


def delete_entity_chunks(entity_id: int) -> int:
    ChunkModel = get_chunk_model()
    if ChunkModel is None or not entity_id:
        return 0
    deleted, _ = ChunkModel.objects.filter(entity_id=int(entity_id)).delete()
    return int(deleted)


def index_entity(
    entity: Any,
    *,
    embed: bool = True,
    force: bool = False,
    embedder: BaseEmbedder | None = None,
    batch_size: int = 2,
) -> dict[str, Any]:
    """Incrementally index a single ``Page``, ``Publication``, or ``Person``."""
    ChunkModel = get_chunk_model()
    cfg = get_portal_knowledge_settings()
    if ChunkModel is None or not cfg.get("package_enabled"):
        return {"ok": False, "skipped": True, "reason": "knowledge_disabled"}

    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    if not getattr(real, "pk", None):
        return {"ok": False, "skipped": True, "reason": "unsaved_entity"}

    if not getattr(real, "active", True):
        removed = delete_entity_chunks(int(real.pk))
        return {"ok": True, "entity_id": int(real.pk), "chunks": 0, "embedded": 0, "removed": removed}

    specs: list[ChunkSpec] = build_entity_chunks(
        real,
        max_chunk_chars=int(cfg.get("max_chunk_chars") or 1100),
        overlap_chars=int(cfg.get("chunk_overlap_chars") or 120),
    )
    if not specs:
        removed = delete_entity_chunks(int(real.pk))
        return {"ok": True, "entity_id": int(real.pk), "chunks": 0, "embedded": 0, "removed": removed}

    active_embedder: BaseEmbedder = (
        embedder if embedder is not None else (get_embedder(cfg) if embed else NoopEmbedder())
    )
    target_model_name = active_embedder.model_name if embed and not isinstance(active_embedder, NoopEmbedder) else ""

    existing_rows = list(ChunkModel.objects.filter(entity_id=int(real.pk)))
    existing_by_hash = {r.content_hash: r for r in existing_rows}

    vectors_by_idx: dict[int, tuple[bytes | None, str, int]] = {}
    need_embed_indices: list[int] = []

    for i, sp in enumerate(specs):
        prev = existing_by_hash.get(sp.content_hash)
        if (
            not force
            and prev is not None
            and prev.embedding_f16
            and (not target_model_name or prev.embedding_model == target_model_name)
        ):
            vectors_by_idx[i] = (bytes(prev.embedding_f16), prev.embedding_model, int(prev.embedding_dim or 0))
        elif embed and target_model_name:
            need_embed_indices.append(i)
        else:
            vectors_by_idx[i] = (None, "", 0)

    newly_embedded = 0
    if need_embed_indices and not isinstance(active_embedder, NoopEmbedder):
        for start in range(0, len(need_embed_indices), max(1, batch_size)):
            batch_idxs = need_embed_indices[start : start + max(1, batch_size)]
            batch_texts = [specs[idx].content for idx in batch_idxs]
            vecs = active_embedder.embed_f16(batch_texts, is_query=False)
            if vecs and len(vecs) == len(batch_idxs):
                for idx, v_bytes in zip(batch_idxs, vecs):
                    vectors_by_idx[idx] = (v_bytes, active_embedder.model_name, int(active_embedder.dim))
                    newly_embedded += 1
            else:
                # Graceful lexical-only fallback if embedder is temporarily offline
                for idx in batch_idxs:
                    prev = existing_by_hash.get(specs[idx].content_hash)
                    if prev is not None and prev.embedding_f16:
                        vectors_by_idx[idx] = (bytes(prev.embedding_f16), prev.embedding_model, int(prev.embedding_dim or 0))
                    else:
                        vectors_by_idx[idx] = (None, "", 0)

    rows_to_create = []
    for i, sp in enumerate(specs):
        v_bytes, v_model, v_dim = vectors_by_idx.get(i, (None, "", 0))
        rows_to_create.append(
            ChunkModel(
                entity_id=sp.entity_id,
                entity_kind=sp.entity_kind,
                block_id=sp.block_id,
                block_type=sp.block_type,
                chunk_index=sp.chunk_index,
                title=sp.title,
                heading_path=sp.heading_path,
                url=sp.url,
                published_year=sp.published_year,
                term_ids=sp.term_ids,
                key_facts=sp.key_facts,
                content=sp.content,
                content_hash=sp.content_hash,
                embedding_model=v_model,
                embedding_dim=v_dim,
                embedding_f16=v_bytes,
            )
        )

    with transaction.atomic():
        ChunkModel.objects.filter(entity_id=int(real.pk)).delete()
        ChunkModel.objects.bulk_create(rows_to_create, batch_size=100)
        if connection.vendor == "postgresql":
            ChunkModel.objects.filter(entity_id=int(real.pk)).update(search_vector=combined_search_vector())

    return {
        "ok": True,
        "entity_id": int(real.pk),
        "entity_kind": specs[0].entity_kind,
        "chunks": len(rows_to_create),
        "embedded": newly_embedded,
        "vector_ready": sum(1 for r in rows_to_create if r.embedding_f16),
    }


def rebuild_knowledge_index(
    *,
    entity_kinds: list[str] | None = None,
    embed: bool = True,
    force: bool = False,
    batch_size: int = 2,
) -> dict[str, Any]:
    """Rebuild the entire knowledge index across Page, Publication, and Person models."""
    t0 = time.perf_counter()
    ChunkModel = get_chunk_model()
    cfg = get_portal_knowledge_settings()
    if ChunkModel is None:
        return {"ok": False, "error": "KNOWLEDGE_CHUNK_MODEL is not configured."}

    allowed_kinds = {k.strip().lower() for k in (entity_kinds or ["page", "publication", "person"]) if k}
    active_embedder = get_embedder(cfg) if embed else NoopEmbedder()

    seen_entity_ids: set[int] = set()
    entities_indexed = 0
    total_chunks = 0
    newly_embedded = 0
    vector_ready = 0

    for kind, Model in _domain_models():
        if kind not in allowed_kinds:
            continue
        qs = Model.objects.filter(active=True).prefetch_related("content_blocks", "terms").order_by("id")
        for obj in qs:
            seen_entity_ids.add(int(obj.pk))
            res = index_entity(
                obj,
                embed=embed,
                force=force,
                embedder=active_embedder,
                batch_size=batch_size,
            )
            if res.get("ok"):
                entities_indexed += 1
                total_chunks += int(res.get("chunks") or 0)
                newly_embedded += int(res.get("embedded") or 0)
                vector_ready += int(res.get("vector_ready") or 0)

    pruned = 0
    if allowed_kinds >= {"page", "publication", "person"}:
        pruned, _ = ChunkModel.objects.exclude(entity_id__in=seen_entity_ids).delete()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "ok": True,
        "entities_indexed": entities_indexed,
        "total_chunks": total_chunks,
        "newly_embedded": newly_embedded,
        "vector_ready_chunks": vector_ready,
        "pruned_orphan_chunks": int(pruned),
        "embedding_model": active_embedder.model_name,
        "embedding_dim": active_embedder.dim,
        "embedder_online": active_embedder.is_available(),
        "pgvector_installed": detect_pgvector_installed(),
        "elapsed_ms": elapsed_ms,
    }


def get_knowledge_status(*, use_cache: bool = False) -> dict[str, Any]:
    """Return index health, chunk counts, vector coverage, and active backend diagnostics."""
    from django.core.cache import cache

    cache_key = "edwpub:kb:status:v1"
    if use_cache:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and "total_chunks" in cached:
            return cached

    cfg = get_portal_knowledge_settings()
    ChunkModel = get_chunk_model()
    if ChunkModel is None:
        return {
            "enabled": False,
            "mode": "off",
            "public_ui_enabled": False,
            "total_chunks": 0,
            "vector_chunks": 0,
            "by_kind": {},
        }

    from django.db.models import Count, Q

    agg = ChunkModel.objects.aggregate(
        total=Count("id"),
        vec=Count("id", filter=Q(embedding_f16__isnull=False)),
        entities=Count("entity_id", distinct=True),
    )
    by_kind = {
        row["entity_kind"]: int(row["cnt"])
        for row in ChunkModel.objects.values("entity_kind").annotate(cnt=Count("id"))
    }
    models_present = list(
        ChunkModel.objects.exclude(embedding_model="")
        .values_list("embedding_model", flat=True)
        .distinct()[:5]
    )
    embedder = get_embedder(cfg)
    embedder_online = embedder.is_available() if cfg.get("enabled") else False
    total = int(agg.get("total") or 0)
    vec = int(agg.get("vec") or 0)

    result = {
        "enabled": bool(cfg.get("enabled")),
        "mode": str(cfg.get("mode") or "off"),
        "public_ui_enabled": bool(cfg.get("public_ui_enabled")),
        "embedding_backend": str(cfg.get("embedding_backend") or "none"),
        "embedding_preset": str(cfg.get("embedding_preset") or "pro"),
        "embedding_model": embedder.model_name if embedder_online else (models_present[0] if models_present else str(cfg.get("embedding_model_name") or "")),
        "embedding_dim": int(embedder.dim or cfg.get("embedding_dim") or 0),
        "embedder_online": embedder_online,
        "pgvector_installed": detect_pgvector_installed(),
        "vector_engine": "pgvector_hnsw" if detect_pgvector_installed() else "float16_simd",
        "total_entities": int(agg.get("entities") or 0),
        "total_chunks": total,
        "vector_chunks": vec,
        "vector_coverage_pct": round((vec / total) * 100.0, 1) if total > 0 else 0.0,
        "by_kind": by_kind,
    }
    if use_cache and embedder_online:
        try:
            cache.set(cache_key, result, 30)
        except Exception:
            pass
    return result
