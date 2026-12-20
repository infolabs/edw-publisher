"""Hybrid RAG retriever: PostgreSQL 16 FTS + token/trigram + ONNX vectors + RRF.

Enforces transactional ``Zero-Draft-Leak & Zero-PII`` visibility via live subqueries
against ``Page``, ``Publication``, and ``Person`` tables, and produces an extractive
zero-hallucination GEO Answer Capsule alongside ranked block citations.
"""
from __future__ import annotations

import html
import re
import time
from typing import Any

from django.apps import apps
from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db import connection
from django.db.models import F, Q, Subquery

from .. import conf
from ..models.publication import live_q
from . import get_chunk_model, get_portal_knowledge_settings
from .embedders import NoopEmbedder, batch_cosine_scores, get_embedder

_WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё\-]{1,48}")
_RU_STOPWORDS = {
    "для", "или", "как", "что", "это", "при", "над", "под", "без", "про", "все",
    "они", "она", "оно", "мы", "вы", "его", "ее", "их", "кто", "где", "когда",
    "какие", "какой", "какая", "есть", "был", "были", "быть", "же", "ли", "бы",
}

_KIND_LABELS_RU = {
    "page": "Раздел / продукт",
    "publication": "Публикация / кейс",
    "person": "Команда и CV",
}


def _query_tokens(query: str) -> list[str]:
    seen: list[str] = []
    for raw in _WORD_RE.findall(query or ""):
        low = raw.lower()
        if low in _RU_STOPWORDS:
            continue
        if len(low) < 2:
            continue
        if low not in seen:
            seen.append(low)
        if len(seen) >= 12:
            break
    return seen


def _live_visibility_q(*, include_drafts: bool = False) -> Q:
    """Build a zero-stale-draft visibility filter over Page, Publication, and Person."""
    clauses = Q(pk__in=[])
    has_any = False

    page_model_name = conf.get("PAGE_MODEL")
    if page_model_name:
        try:
            PageModel = apps.get_model(page_model_name)
            p_qs = PageModel.objects.filter(active=True)
            if not include_drafts:
                p_qs = p_qs.filter(is_published=True, no_index=False)
            clauses |= Q(entity_kind="page", entity_id__in=Subquery(p_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    pub_model_name = conf.get("PUBLICATION_MODEL")
    if pub_model_name:
        try:
            PubModel = apps.get_model(pub_model_name)
            pub_qs = PubModel.objects.filter(active=True)
            if not include_drafts:
                pub_qs = pub_qs.filter(live_q(), no_index=False)
            clauses |= Q(entity_kind="publication", entity_id__in=Subquery(pub_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    person_model_name = conf.get("PERSON_MODEL")
    if person_model_name:
        try:
            PersonModel = apps.get_model(person_model_name)
            per_qs = PersonModel.objects.filter(active=True, is_anonymous=False)
            if not include_drafts:
                per_qs = per_qs.filter(is_published=True, no_index=False)
            clauses |= Q(entity_kind="person", entity_id__in=Subquery(per_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    return clauses if has_any else Q(pk__in=[])


def _expand_term_ids(term_ids: list[int]) -> list[int]:
    clean = [int(t) for t in term_ids if int(t) > 0]
    if not clean:
        return []
    try:
        from edw.models.term import TermModel

        expanded = list(TermModel.decompress(clean, fix_it=False).keys())
        return [int(x) for x in expanded] or clean
    except Exception:
        return clean


def _build_snippet(content: str, tokens: list[str], max_len: int = 240) -> tuple[str, str]:
    """Return ``(plain_snippet, safe_highlighted_html_snippet)``."""
    text = " ".join((content or "").split())
    if not text:
        return "", ""

    best_pos = 0
    low_text = text.lower()
    for tok in tokens:
        pos = low_text.find(tok)
        if pos >= 0:
            best_pos = pos
            break
        # Try 4-char stem prefix for inflected Russian words
        if len(tok) >= 5:
            pos = low_text.find(tok[:4])
            if pos >= 0:
                best_pos = pos
                break

    if len(text) <= max_len:
        window = text
    else:
        start = max(0, best_pos - max_len // 3)
        if start > 0:
            sp = text.find(" ", start)
            if 0 < sp < start + 24:
                start = sp + 1
        end = min(len(text), start + max_len)
        if end < len(text):
            sp_end = text.rfind(" ", start, end)
            if sp_end > start + max_len // 2:
                end = sp_end
        prefix = "… " if start > 0 else ""
        suffix = " …" if end < len(text) else ""
        window = f"{prefix}{text[start:end].strip()}{suffix}"

    escaped = html.escape(window)
    if tokens:
        # Highlight exact tokens or 5+ char stems safely inside already-escaped text
        patterns: list[str] = []
        for tok in sorted(tokens, key=len, reverse=True)[:8]:
            esc_tok = re.escape(html.escape(tok))
            if len(tok) >= 5 and re.match(r"^[а-яё]+$", tok):
                stem = re.escape(html.escape(tok[: max(4, len(tok) - 2)]))
                patterns.append(rf"{stem}[А-Яа-яЁё]{{0,5}}")
            else:
                patterns.append(esc_tok)
        if patterns:
            hl_re = re.compile(r"(" + "|".join(patterns) + r")", re.I)
            escaped = hl_re.sub(r"<mark>\1</mark>", escaped)

    return window, escaped


def _build_answer_capsule(results: list[dict[str, Any]], tokens: list[str]) -> dict[str, Any] | None:
    """Compile a zero-hallucination Extractive GEO Answer Capsule from top ranked chunks."""
    if not results:
        return None

    scored_facts: list[tuple[int, dict[str, Any]]] = []
    seen_norm: set[str] = set()

    for idx, hit in enumerate(results[:5], start=1):
        for fact in (hit.get("key_facts") or []):
            f_str = str(fact or "").strip()
            if not f_str:
                continue
            norm = re.sub(r"\W+", " ", f_str.lower()).strip()
            if not norm or norm in seen_norm:
                continue
            seen_norm.add(norm)
            overlap = sum(
                1 for tok in tokens
                if tok in f_str.lower() or (len(tok) >= 5 and tok[:4] in f_str.lower())
            )
            priority = overlap * 10 + max(0, 6 - idx)
            scored_facts.append(
                (
                    priority,
                    {
                        "fact": f_str,
                        "source_index": idx,
                        "title": hit["title"],
                        "url": hit["url"],
                    },
                )
            )

    scored_facts.sort(key=lambda pair: -pair[0])
    selected = [item for _, item in scored_facts[:4]]
    top_hit = results[0]
    lead_summary = top_hit["snippet"]
    if not selected and not lead_summary:
        return None

    return {
        "lead": lead_summary,
        "lead_source": {
            "source_index": 1,
            "title": top_hit["title"],
            "heading_path": top_hit["heading_path"],
            "url": top_hit["url"],
        },
        "facts": selected,
    }


def search_knowledge(
    query: str,
    *,
    mode: str = "auto",
    entity_kinds: list[str] | None = None,
    term_ids: list[int] | None = None,
    year: int | None = None,
    top_k: int = 8,
    include_drafts: bool = False,
    max_per_entity: int | None = None,
) -> dict[str, Any]:
    """Execute hybrid (`FTS + ONNX Dense + RRF`) or lexical search over indexed chunks."""
    t0 = time.perf_counter()
    cfg = get_portal_knowledge_settings()
    ChunkModel = get_chunk_model()
    q_clean = " ".join((query or "").strip().split())[:400]

    if ChunkModel is None or not cfg.get("enabled"):
        return {
            "ok": False,
            "error": "Контур базы знаний (edw_publisher.knowledge) отключён.",
            "mode_used": "off",
            "query": q_clean,
            "results": [],
        }

    top_k = max(1, min(int(top_k or 8), 30))
    if not q_clean:
        return {
            "ok": True,
            "mode_used": str(cfg.get("mode") or "auto"),
            "query": "",
            "total_candidates": 0,
            "elapsed_ms": 0.0,
            "answer_capsule": None,
            "facets": {"by_kind": {}},
            "results": [],
        }

    req_mode = (mode or str(cfg.get("mode") or "auto")).strip().lower()
    if cfg.get("mode") == "lexical":
        req_mode = "lexical"

    base_qs = ChunkModel.objects.filter(_live_visibility_q(include_drafts=include_drafts))
    if entity_kinds:
        clean_kinds = [str(k).strip().lower() for k in entity_kinds if str(k).strip()]
        if clean_kinds:
            base_qs = base_qs.filter(entity_kind__in=clean_kinds)
    if year:
        base_qs = base_qs.filter(published_year=int(year))
    if term_ids:
        exp_terms = _expand_term_ids(term_ids)
        if exp_terms:
            base_qs = base_qs.filter(entity__terms__id__in=exp_terms).distinct()

    tokens = _query_tokens(q_clean)
    cand_limit = max(top_k * 8, 48)

    # --- 1. Lexical Pass (PostgreSQL FTS + exact/stem token fallback) ------------
    lexical_scores: dict[int, float] = {}
    if connection.vendor == "postgresql":
        sq_ru = SearchQuery(q_clean, search_type="websearch", config="russian")
        sq_simple = SearchQuery(q_clean, search_type="websearch", config="simple")
        fts_qs = (
            base_qs.filter(Q(search_vector=sq_ru) | Q(search_vector=sq_simple))
            .annotate(
                fts_rank=SearchRank(F("search_vector"), sq_ru)
                + SearchRank(F("search_vector"), sq_simple) * 0.6
            )
            .order_by("-fts_rank", "chunk_index", "id")
            .values_list("id", "fts_rank")[:cand_limit]
        )
        for cid, r_val in fts_qs:
            lexical_scores[int(cid)] = float(r_val or 0.0)

    # Token & acronym match (handles 2-3 char acronyms like ИИ, S1, ОСК, ОРД, GNN, 1С, MCP)
    if tokens:
        tok_q = Q()
        for tok in tokens[:6]:
            tok_q |= Q(title__icontains=tok) | Q(heading_path__icontains=tok) | Q(content__icontains=tok)
            if len(tok) >= 6 and re.match(r"^[а-яё]+$", tok):
                stem = tok[: max(4, len(tok) - 2)]
                tok_q |= Q(title__icontains=stem) | Q(content__icontains=stem)
        for row in base_qs.filter(tok_q).values("id", "title", "heading_path", "content")[:cand_limit]:
            cid = int(row["id"])
            t_low = (row["title"] or "").lower()
            h_low = (row["heading_path"] or "").lower()
            c_low = (row["content"] or "").lower()
            bonus = 0.0
            for tok in tokens:
                stem = tok[: max(4, len(tok) - 2)] if (len(tok) >= 6 and re.match(r"^[а-яё]+$", tok)) else tok
                if tok in t_low or stem in t_low:
                    bonus += 0.45
                elif tok in h_low or stem in h_low:
                    bonus += 0.28
                elif tok in c_low or stem in c_low:
                    bonus += 0.14
            if bonus > 0:
                lexical_scores[cid] = lexical_scores.get(cid, 0.0) + bonus

    lexical_ranked_ids = [
        cid for cid, _ in sorted(lexical_scores.items(), key=lambda kv: -kv[1])[:cand_limit]
    ]
    lexical_rank_pos = {cid: pos for pos, cid in enumerate(lexical_ranked_ids, start=1)}

    # --- 2. Dense Vector Pass (ONNX Qwen3-Embedding / E5) ------------------------
    vector_scores: dict[int, float] = {}
    vector_rank_pos: dict[int, int] = {}
    mode_used = "lexical"

    if req_mode in ("auto", "hybrid"):
        embedder = get_embedder(cfg)
        if not isinstance(embedder, NoopEmbedder):
            q_vecs = embedder.embed_f16([q_clean], is_query=True)
            if q_vecs and len(q_vecs) == 1:
                q_f16 = q_vecs[0]
                vec_rows = list(
                    base_qs.filter(
                        embedding_f16__isnull=False,
                        embedding_model=embedder.model_name,
                        embedding_dim=embedder.dim,
                    ).values_list("id", "embedding_f16")[:15000]
                )
                if vec_rows:
                    mode_used = "hybrid"
                    cids = [int(r[0]) for r in vec_rows]
                    bufs = [bytes(r[1]) for r in vec_rows]
                    sims = batch_cosine_scores(q_f16, bufs, embedder.dim)
                    min_sim = float(cfg.get("min_vector_similarity") or 0.30)
                    paired = [
                        (cid, sim)
                        for cid, sim in zip(cids, sims)
                        if sim >= min_sim
                    ]
                    paired.sort(key=lambda kv: -kv[1])
                    for pos, (cid, sim) in enumerate(paired[:cand_limit], start=1):
                        vector_scores[cid] = float(sim)
                        vector_rank_pos[cid] = pos

    # --- 3. Reciprocal Rank Fusion (RRF) & Diversity De-duplication --------------
    all_candidate_ids = set(lexical_rank_pos) | set(vector_rank_pos)
    if not all_candidate_ids:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "mode_used": mode_used,
            "query": q_clean,
            "total_candidates": 0,
            "elapsed_ms": elapsed_ms,
            "answer_capsule": None,
            "facets": {"by_kind": {}},
            "results": [],
        }

    rrf_k = float(cfg.get("rrf_k") or 60)
    w_lex = float(cfg.get("lexical_weight") or 1.0)
    w_vec = float(cfg.get("vector_weight") or 1.15)

    chunk_objs = {
        int(c.pk): c
        for c in ChunkModel.objects.filter(pk__in=all_candidate_ids)
    }

    fused: list[tuple[float, int]] = []
    q_low = q_clean.lower()
    for cid in all_candidate_ids:
        c_obj = chunk_objs.get(cid)
        if c_obj is None:
            continue
        score = 0.0
        r_lex = lexical_rank_pos.get(cid)
        r_vec = vector_rank_pos.get(cid)
        if r_lex is not None:
            score += w_lex / (rrf_k + r_lex)
        if r_vec is not None:
            score += w_vec / (rrf_k + r_vec)
            # Direct tie-breaker bonus proportional to cosine similarity
            score += vector_scores[cid] * 0.008
        if r_lex is not None and r_vec is not None:
            # Hybrid consensus bonus when both lexical FTS and dense ONNX agree
            score += 0.006
        if q_low in (c_obj.title or "").lower():
            score += 0.008
        elif c_obj.block_type in ("header", "faq", "metrics_kpi", "cv_credentials"):
            score += 0.0015
        fused.append((score, cid))

    fused.sort(key=lambda pair: -pair[0])

    cap_per_entity = int(max_per_entity if max_per_entity is not None else (cfg.get("max_chunks_per_entity") or 2))
    cap_per_entity = max(1, cap_per_entity)

    by_kind_counts: dict[str, int] = {}
    seen_entities_for_facets: set[tuple[str, int]] = set()
    for _, cid in fused:
        c_obj = chunk_objs[cid]
        ekey = (c_obj.entity_kind, int(c_obj.entity_id))
        if ekey not in seen_entities_for_facets:
            seen_entities_for_facets.add(ekey)
            by_kind_counts[c_obj.entity_kind] = by_kind_counts.get(c_obj.entity_kind, 0) + 1

    per_entity_used: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    for rrf_score, cid in fused:
        c_obj = chunk_objs[cid]
        eid = int(c_obj.entity_id)
        if per_entity_used.get(eid, 0) >= cap_per_entity:
            continue
        per_entity_used[eid] = per_entity_used.get(eid, 0) + 1
        plain_snip, html_snip = _build_snippet(c_obj.content, tokens)
        results.append(
            {
                "chunk_id": cid,
                "entity_id": eid,
                "entity_kind": c_obj.entity_kind,
                "entity_kind_label": _KIND_LABELS_RU.get(c_obj.entity_kind, c_obj.entity_kind),
                "block_id": c_obj.block_id,
                "block_type": c_obj.block_type,
                "title": c_obj.title,
                "heading_path": c_obj.heading_path,
                "url": c_obj.url,
                "published_year": c_obj.published_year,
                "snippet": plain_snip,
                "snippet_html": html_snip,
                "key_facts": list(c_obj.key_facts or [])[:5],
                "term_ids": list(c_obj.term_ids or [])[:20],
                "score": round(rrf_score, 5),
                "lexical_rank": lexical_rank_pos.get(cid),
                "semantic_score": round(vector_scores[cid], 4) if cid in vector_scores else None,
            }
        )
        if len(results) >= top_k:
            break

    capsule = _build_answer_capsule(results, tokens)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "ok": True,
        "mode_used": mode_used,
        "query": q_clean,
        "total_candidates": len(seen_entities_for_facets),
        "elapsed_ms": elapsed_ms,
        "answer_capsule": capsule,
        "facets": {"by_kind": by_kind_counts},
        "results": results,
    }


def find_semantic_crosslink_candidates(
    *,
    entity_id: int | None = None,
    min_similarity: float = 0.72,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Find semantically close live entity pairs via dense vectors (for Semantic Gardener)."""
    ChunkModel = get_chunk_model()
    cfg = get_portal_knowledge_settings()
    if ChunkModel is None or not cfg.get("enabled"):
        return []

    try:
        import numpy as np  # type: ignore
    except Exception:
        return []

    qs = (
        ChunkModel.objects.filter(
            _live_visibility_q(include_drafts=False),
            block_type="header",
            embedding_f16__isnull=False,
            embedding_dim__gt=0,
        )
        .order_by("entity_id", "chunk_index")
    )
    rows = list(qs.values("entity_id", "entity_kind", "title", "url", "embedding_f16", "embedding_dim")[:500])
    if len(rows) < 2:
        return []

    # Deduplicate to 1 header vector per entity matching the majority dimension
    dim = int(rows[0]["embedding_dim"])
    expected_bytes = dim * 2
    dedup: list[dict[str, Any]] = []
    seen_eids: set[int] = set()
    for r in rows:
        eid = int(r["entity_id"])
        raw = bytes(r["embedding_f16"])
        if eid in seen_eids or len(raw) != expected_bytes:
            continue
        seen_eids.add(eid)
        dedup.append({**r, "raw": raw})

    if len(dedup) < 2:
        return []

    mat = np.frombuffer(b"".join(d["raw"] for d in dedup), dtype=np.float16).reshape(len(dedup), dim).astype(np.float32)
    sim_mat = mat @ mat.T

    pairs: list[tuple[float, int, int]] = []
    n = len(dedup)
    for i in range(n):
        if entity_id and int(dedup[i]["entity_id"]) != int(entity_id):
            continue
        j_start = 0 if entity_id else i + 1
        for j in range(j_start, n):
            if i == j:
                continue
            sim = float(sim_mat[i, j])
            if sim >= min_similarity:
                pairs.append((sim, i, j))

    pairs.sort(key=lambda t: -t[0])
    out: list[dict[str, Any]] = []
    for sim, i, j in pairs[:limit]:
        a, b = dedup[i], dedup[j]
        out.append(
            {
                "similarity": round(sim, 4),
                "source_entity_id": int(a["entity_id"]),
                "source_kind": a["entity_kind"],
                "source_title": a["title"],
                "source_url": a["url"],
                "target_entity_id": int(b["entity_id"]),
                "target_kind": b["entity_kind"],
                "target_title": b["title"],
                "target_url": b["url"],
            }
        )
    return out
