"""Hybrid RAG retriever: PostgreSQL 16 FTS + word-boundary token/acronym + ONNX vectors + RRF.

Enforces transactional ``Zero-Draft-Leak & Zero-PII`` visibility via live subqueries
against ``Page``, ``Publication``, and ``Person`` tables, groups multi-chunk hits into
clean single-entity document cards (`documents` + `sections` by entity kind), and
produces an extractive zero-hallucination GEO Answer Capsule.
"""
from __future__ import annotations

import html
import math
import re
import time
from dataclasses import dataclass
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
_WB_LEFT = r"(?<![0-9A-Za-zА-Яа-яЁё])"
_WB_RIGHT = r"(?![0-9A-Za-zА-Яа-яЁё])"

# Common 2-4 letter Russian prepositions, conjunctions, particles & pronouns.
# Lowercase occurrences are dropped; explicit UPPERCASE 2-3 letter acronyms (e.g. "ПО", "ИИ", "ОС")
# are preserved ONLY as strict case-sensitive whole-word tokens so "ПО" never matches "Пользователя".
_RU_STOPWORDS = {
    "по", "на", "из", "за", "от", "до", "со", "во", "об", "ко", "не", "ни", "но",
    "да", "то", "та", "те", "ту", "он", "им", "ей", "ею", "уж", "ну", "ли", "же", "бы",
    "для", "или", "как", "что", "это", "при", "над", "под", "без", "про", "все", "всё",
    "они", "она", "оно", "мы", "вы", "его", "ее", "её", "их", "кто", "где", "куда",
    "когда", "какие", "какой", "какая", "каких", "есть", "был", "была", "были", "быть",
    "также", "через", "между", "после", "перед", "около", "более", "менее",
}

_KIND_LABELS_RU = {
    "page": "Раздел / продукт",
    "publication": "Публикация / кейс",
    "person": "Команда и CV",
}

_SECTION_META: tuple[tuple[str, str, str], ...] = (
    ("page", "Решения и страницы портала", "fa-cubes"),
    ("person", "Команда, компетенции и свидетельства (CV)", "fa-id-card-o"),
    ("publication", "Публикации и кейсы", "fa-newspaper-o"),
)

_BLOCK_TYPE_LABELS_RU = {
    "header": "Обзор",
    "rich_text": "Описание",
    "markdown": "Описание",
    "faq": "Вопросы и ответы (FAQ)",
    "metrics_kpi": "Ключевые показатели",
    "comparison_table": "Сравнительная таблица",
    "feature_cards": "Возможности",
    "step_timeline": "Этапы",
    "doc_links": "Документы и ссылки",
    "cv_experience": "Опыт и проекты",
    "cv_credentials": "Свидетельства и патенты",
    "cv_education": "Образование и публикации",
    "video": "Видеодемонстрация",
    "callout": "Примечание",
    "official_comment": "Комментарий",
    "expert_quote": "Цитата эксперта",
}


@dataclass(frozen=True)
class QueryTerm:
    raw: str
    low: str
    stem: str
    case_sensitive: bool
    regex: re.Pattern[str]
    html_regex: re.Pattern[str]


def _build_query_term(raw_tok: str) -> QueryTerm | None:
    low = raw_tok.lower()
    if len(low) < 2:
        return None
    has_alpha = any(ch.isalpha() for ch in raw_tok)
    is_upper_acronym = has_alpha and len(raw_tok) <= 4 and raw_tok == raw_tok.upper()

    if low in _RU_STOPWORDS:
        if not is_upper_acronym:
            return None
        # Uppercase acronym colliding with a Russian preposition/pronoun (e.g. "ПО", "ИИ", "ОС"):
        # require exact uppercase whole-word match!
        pat = re.compile(_WB_LEFT + re.escape(raw_tok) + _WB_RIGHT)
        esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(raw_tok)) + _WB_RIGHT)
        return QueryTerm(
            raw=raw_tok,
            low=low,
            stem=raw_tok,
            case_sensitive=True,
            regex=pat,
            html_regex=esc_pat,
        )

    if len(low) >= 5 and re.match(r"^[а-яё]+$", low):
        stem = low[: max(4, len(low) - 2)]
        pat = re.compile(_WB_LEFT + re.escape(stem) + r"[А-Яа-яЁё]{0,6}" + _WB_RIGHT, re.I)
        esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(stem)) + r"[А-Яа-яЁё]{0,6}" + _WB_RIGHT, re.I)
        return QueryTerm(
            raw=raw_tok,
            low=low,
            stem=stem,
            case_sensitive=False,
            regex=pat,
            html_regex=esc_pat,
        )

    pat = re.compile(_WB_LEFT + re.escape(low) + _WB_RIGHT, re.I)
    esc_pat = re.compile(_WB_LEFT + re.escape(html.escape(low)) + _WB_RIGHT, re.I)
    return QueryTerm(
        raw=raw_tok,
        low=low,
        stem=low,
        case_sensitive=False,
        regex=pat,
        html_regex=esc_pat,
    )


def _parse_query_terms(query: str) -> list[QueryTerm]:
    out: list[QueryTerm] = []
    seen_keys: set[tuple[str, bool]] = set()
    for raw in _WORD_RE.findall(query or ""):
        qt = _build_query_term(raw)
        if qt is None:
            continue
        key = (qt.raw if qt.case_sensitive else qt.low, qt.case_sensitive)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(qt)
        if len(out) >= 12:
            break
    return out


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


def _build_snippet(content: str, qterms: list[QueryTerm], max_len: int = 240) -> tuple[str, str]:
    """Return ``(plain_snippet, safe_word_boundary_highlighted_html_snippet)``."""
    text = " ".join((content or "").split())
    if not text:
        return "", ""

    best_pos = 0
    for qt in qterms:
        m = qt.regex.search(text)
        if m is not None:
            best_pos = m.start()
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
    # Apply strict word-boundary highlighting using temporary non-HTML placeholders so nested tags cannot occur
    if qterms:
        marks: list[str] = []

        def _stash(m: re.Match[str]) -> str:
            idx = len(marks)
            marks.append(m.group(0))
            return f"\x00M{idx}\x01"

        for qt in sorted(qterms, key=lambda x: len(x.stem), reverse=True)[:8]:
            escaped = qt.html_regex.sub(_stash, escaped)

        for idx, val in enumerate(marks):
            escaped = escaped.replace(f"\x00M{idx}\x01", f"<mark>{val}</mark>")

    return window, escaped


def _section_label_from_hit(hit: dict[str, Any]) -> str:
    title = (hit.get("title") or "").strip()
    hpath = (hit.get("heading_path") or "").strip()
    if hpath and title and hpath.startswith(title + " → "):
        sub = hpath[len(title) + 3 :].strip()
        if sub:
            return sub
    if hpath and hpath != title:
        return hpath
    btype = str(hit.get("block_type") or "header")
    return _BLOCK_TYPE_LABELS_RU.get(btype, "Фрагмент документа")


def _group_chunks_into_documents(
    chunk_hits: list[dict[str, Any]],
    *,
    max_docs: int,
    max_subhits_per_doc: int = 2,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Group flat chunk hits into 1 card per entity (`documents`) + kind-grouped `sections`."""
    docs_by_eid: dict[int, dict[str, Any]] = {}
    doc_order: list[int] = []

    for hit in chunk_hits:
        eid = int(hit["entity_id"])
        sec_lbl = _section_label_from_hit(hit)
        base_url = str(hit["url"]).split("#", 1)[0] or hit["url"]

        if eid not in docs_by_eid:
            if len(doc_order) >= max_docs:
                continue
            doc_order.append(eid)
            primary_sub = (
                sec_lbl
                if (hit.get("heading_path") and hit.get("heading_path") != hit.get("title"))
                else ""
            )
            docs_by_eid[eid] = {
                "entity_id": eid,
                "entity_kind": hit["entity_kind"],
                "entity_kind_label": hit["entity_kind_label"],
                "title": hit["title"],
                "primary_section": primary_sub,
                "heading_path": hit["heading_path"],
                "url": hit["url"],
                "base_url": base_url,
                "published_year": hit.get("published_year"),
                "snippet": hit["snippet"],
                "snippet_html": hit["snippet_html"],
                "key_facts": list(hit.get("key_facts") or [])[:4],
                "term_ids": list(hit.get("term_ids") or []),
                "score": hit["score"],
                "lexical_rank": hit.get("lexical_rank"),
                "semantic_score": hit.get("semantic_score"),
                "matched_sections": [],
                "matched_chunks_count": 1,
            }
        else:
            doc = docs_by_eid[eid]
            doc["matched_chunks_count"] += 1
            # Merge additional unique key_facts onto the document card
            existing_facts = set(doc["key_facts"])
            for kf in (hit.get("key_facts") or []):
                if kf not in existing_facts and len(doc["key_facts"]) < 4:
                    doc["key_facts"].append(kf)
                    existing_facts.add(kf)

            if len(doc["matched_sections"]) >= max_subhits_per_doc:
                continue
            # Avoid showing near-identical snippets twice inside the same card
            norm_primary = re.sub(r"\W+", "", (doc["snippet"] or "").lower())[:120]
            norm_cand = re.sub(r"\W+", "", (hit["snippet"] or "").lower())[:120]
            if norm_cand and norm_cand == norm_primary:
                continue
            doc["matched_sections"].append(
                {
                    "chunk_id": hit["chunk_id"],
                    "block_id": hit.get("block_id"),
                    "block_type": hit.get("block_type"),
                    "section_title": sec_lbl,
                    "url": hit["url"],
                    "snippet": hit["snippet"],
                    "snippet_html": hit["snippet_html"],
                }
            )

    documents = [docs_by_eid[eid] for eid in doc_order]

    sections: list[dict[str, Any]] = []
    for kind_key, sec_title, sec_icon in _SECTION_META:
        kind_docs = [d for d in documents if d["entity_kind"] == kind_key]
        if kind_docs:
            sections.append(
                {
                    "kind": kind_key,
                    "title": sec_title,
                    "icon": sec_icon,
                    "count": len(kind_docs),
                    "documents": kind_docs,
                }
            )

    return documents, sections


def _build_answer_capsule(documents: list[dict[str, Any]], qterms: list[QueryTerm]) -> dict[str, Any] | None:
    """Compile a zero-hallucination Extractive GEO Answer Capsule from top ranked documents."""
    if not documents:
        return None

    scored_facts: list[tuple[int, dict[str, Any]]] = []
    seen_norm: set[str] = set()

    for idx, doc in enumerate(documents[:5], start=1):
        for fact in (doc.get("key_facts") or []):
            f_str = str(fact or "").strip()
            if not f_str:
                continue
            norm = re.sub(r"\W+", " ", f_str.lower()).strip()
            if not norm or norm in seen_norm:
                continue
            seen_norm.add(norm)
            overlap = sum(1 for qt in qterms if qt.regex.search(f_str) is not None)
            priority = overlap * 10 + max(0, 6 - idx)
            scored_facts.append(
                (
                    priority,
                    {
                        "fact": f_str,
                        "source_index": idx,
                        "title": doc["title"],
                        "url": doc["url"],
                    },
                )
            )

    scored_facts.sort(key=lambda pair: -pair[0])
    selected = [item for _, item in scored_facts[:4]]
    top_doc = documents[0]
    lead_summary = top_doc["snippet"]
    if not selected and not lead_summary:
        return None

    return {
        "lead": lead_summary,
        "lead_source": {
            "source_index": 1,
            "title": top_doc["title"],
            "heading_path": top_doc["heading_path"],
            "url": top_doc["url"],
        },
        "facts": selected,
    }


def _build_pagination(total_items: int, page: int, per_page: int) -> dict[str, Any]:
    per_page = max(1, int(per_page or 10))
    total_pages = max(1, math.ceil(total_items / per_page)) if total_items > 0 else 1
    cur = max(1, min(int(page or 1), total_pages))
    start_idx = (cur - 1) * per_page + 1 if total_items > 0 else 0
    end_idx = min(cur * per_page, total_items) if total_items > 0 else 0

    # Compact window of page numbers (with None sentinel for ellipsis)
    page_numbers: list[int | None] = []
    if total_pages <= 7:
        page_numbers = list(range(1, total_pages + 1))
    else:
        for p in range(1, total_pages + 1):
            if p == 1 or p == total_pages or abs(p - cur) <= 1:
                page_numbers.append(p)
            elif page_numbers and page_numbers[-1] is not None:
                page_numbers.append(None)

    return {
        "page": cur,
        "per_page": per_page,
        "total_items": total_items,
        "total_pages": total_pages,
        "has_prev": cur > 1,
        "has_next": cur < total_pages,
        "prev_page": cur - 1 if cur > 1 else None,
        "next_page": cur + 1 if cur < total_pages else None,
        "start_index": start_idx,
        "end_index": end_idx,
        "page_numbers": page_numbers,
    }


def search_knowledge(
    query: str,
    *,
    mode: str = "auto",
    entity_kinds: list[str] | None = None,
    term_ids: list[int] | None = None,
    year: int | None = None,
    top_k: int = 10,
    page: int = 1,
    include_drafts: bool = False,
    max_per_entity: int | None = None,
) -> dict[str, Any]:
    """Execute hybrid (`FTS + ONNX Dense + RRF`) or lexical search with adaptive cutoff & pagination."""
    t0 = time.perf_counter()
    cfg = get_portal_knowledge_settings()
    ChunkModel = get_chunk_model()
    q_clean = " ".join((query or "").strip().split())[:400]
    per_page = max(1, min(int(top_k or cfg.get("per_page") or 10), 30))

    if ChunkModel is None or not cfg.get("enabled"):
        return {
            "ok": False,
            "error": "Контур базы знаний (edw_publisher.knowledge) отключён.",
            "mode_used": "off",
            "query": q_clean,
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
        }

    if not q_clean:
        return {
            "ok": True,
            "mode_used": str(cfg.get("mode") or "auto"),
            "query": "",
            "total_candidates": 0,
            "elapsed_ms": 0.0,
            "answer_capsule": None,
            "facets": {"by_kind": {}, "total_all_kinds": 0},
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
        }

    req_mode = (mode or str(cfg.get("mode") or "auto")).strip().lower()
    if cfg.get("mode") == "lexical":
        req_mode = "lexical"

    base_qs = ChunkModel.objects.filter(_live_visibility_q(include_drafts=include_drafts))
    clean_kinds: set[str] = set()
    if entity_kinds:
        clean_kinds = {str(k).strip().lower() for k in entity_kinds if str(k).strip()}
    if year:
        base_qs = base_qs.filter(published_year=int(year))
    if term_ids:
        exp_terms = _expand_term_ids(term_ids)
        if exp_terms:
            base_qs = base_qs.filter(entity__terms__id__in=exp_terms).distinct()

    qterms = _parse_query_terms(q_clean)
    cand_limit = max(per_page * 16, 160)

    # --- 1. Lexical Pass (PostgreSQL FTS + strict word-boundary token/acronym match) ---
    lexical_scores: dict[int, float] = {}
    fts_and_ids: set[int] = set()
    lexical_term_hits: dict[int, int] = {}
    if connection.vendor == "postgresql":
        # Strip lowercase 2-3 char prepositions before building FTS query so 'simple' dictionary
        # does not over-match common prepositions like 'по'/'на'/'и' when user typed uppercase 'ПО'
        fts_query_text = " ".join(qt.raw for qt in qterms) or q_clean
        sq_ru = SearchQuery(fts_query_text, search_type="websearch", config="russian")
        sq_simple = SearchQuery(fts_query_text, search_type="websearch", config="simple")
        fts_qs = (
            base_qs.filter(Q(search_vector=sq_ru) | Q(search_vector=sq_simple))
            .annotate(
                fts_rank=SearchRank(F("search_vector"), sq_ru)
                + SearchRank(F("search_vector"), sq_simple) * 0.55
            )
            .order_by("-fts_rank", "chunk_index", "id")
            .values_list("id", "fts_rank")[:cand_limit]
        )
        for cid, r_val in fts_qs:
            cid_int = int(cid)
            lexical_scores[cid_int] = float(r_val or 0.0)
            fts_and_ids.add(cid_int)

    # Word-boundary token & uppercase acronym scoring (never matches 'ПО' inside 'Пользователя')
    if qterms:
        tok_q = Q()
        for qt in qterms[:8]:
            if qt.case_sensitive:
                tok_q |= (
                    Q(title__contains=qt.raw)
                    | Q(heading_path__contains=qt.raw)
                    | Q(content__contains=qt.raw)
                )
            else:
                probe = qt.stem
                tok_q |= (
                    Q(title__icontains=probe)
                    | Q(heading_path__icontains=probe)
                    | Q(content__icontains=probe)
                )
        for row in base_qs.filter(tok_q).values("id", "title", "heading_path", "content")[: cand_limit * 2]:
            cid = int(row["id"])
            t_txt = row["title"] or ""
            h_txt = row["heading_path"] or ""
            c_txt = row["content"] or ""
            bonus = 0.0
            matched_terms = 0
            for qt in qterms:
                if qt.regex.search(t_txt):
                    bonus += 0.50
                    matched_terms += 1
                elif qt.regex.search(h_txt):
                    bonus += 0.32
                    matched_terms += 1
                elif qt.regex.search(c_txt):
                    bonus += 0.16
                    matched_terms += 1
            if matched_terms > 0:
                lexical_term_hits[cid] = matched_terms
                # Reward documents covering multiple distinct query concepts
                coverage_ratio = matched_terms / max(1, len(qterms))
                lexical_scores[cid] = lexical_scores.get(cid, 0.0) + bonus * (0.7 + 0.6 * coverage_ratio)

    min_anchor_terms = min(2, max(1, len(qterms)))
    anchored_lexical_ids = {
        cid
        for cid in lexical_scores
        if cid in fts_and_ids or lexical_term_hits.get(cid, 0) >= min_anchor_terms
    }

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
                    base_min_sim = float(cfg.get("min_vector_similarity") or 0.38)
                    vec_only_min = float(cfg.get("vector_only_min_similarity") or 0.56)
                    vec_max_drop = float(cfg.get("vector_only_max_drop") or 0.08)
                    max_sim = max(sims) if sims else 0.0
                    has_lexical = bool(lexical_rank_pos)

                    paired: list[tuple[int, float]] = []
                    for cid, sim in zip(cids, sims):
                        if cid in anchored_lexical_ids:
                            # Chunks anchored by multi-term/FTS lexical match gain dense boost above base floor
                            if sim >= base_min_sim:
                                paired.append((cid, sim))
                        else:
                            # Pure vector-only or single-token peripheral hits: require strong semantic proximity
                            eff_floor = (
                                max(vec_only_min, max_sim - vec_max_drop)
                                if has_lexical
                                else max(base_min_sim, max_sim - vec_max_drop)
                            )
                            if sim >= eff_floor:
                                paired.append((cid, sim))

                    paired.sort(key=lambda kv: -kv[1])
                    for pos, (cid, sim) in enumerate(paired[:cand_limit], start=1):
                        vector_scores[cid] = float(sim)
                        vector_rank_pos[cid] = pos

    # --- 3. Reciprocal Rank Fusion (RRF), Adaptive Cutoff & Pagination -----------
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
            "facets": {"by_kind": {}, "total_all_kinds": 0},
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": _build_pagination(0, 1, per_page),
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
            if cid in anchored_lexical_ids:
                lex_cov_factor = 1.0
            else:
                lex_cov_factor = max(0.25, lexical_term_hits.get(cid, 1) / max(1, len(qterms)))
            score += (w_lex * lex_cov_factor) / (rrf_k + r_lex)
        if r_vec is not None:
            score += w_vec / (rrf_k + r_vec)
            score += vector_scores[cid] * 0.008
        if cid in anchored_lexical_ids and r_vec is not None:
            score += 0.007
        if q_low in (c_obj.title or "").lower():
            score += 0.009
        elif qterms and sum(1 for qt in qterms if qt.regex.search(c_obj.title or "")) >= max(1, len(qterms) - 1):
            score += 0.006
        elif c_obj.block_type in ("header", "faq", "metrics_kpi", "cv_credentials"):
            score += 0.0018
        fused.append((score, cid))

    fused.sort(key=lambda pair: -pair[0])

    # Adaptive relative leader cutoff (default >= 55% of top RRF score)
    rel_cutoff_ratio = float(cfg.get("relative_score_cutoff") or 0.55)
    if fused and rel_cutoff_ratio > 0:
        min_rrf_score = fused[0][0] * rel_cutoff_ratio
        fused = [(sc, cid) for sc, cid in fused if sc >= min_rrf_score]

    cap_per_entity = int(max_per_entity if max_per_entity is not None else max(3, int(cfg.get("max_chunks_per_entity") or 2)))
    cap_per_entity = max(1, cap_per_entity)

    # Group all surviving relevant documents (up to 200) so facet counts & pagination stay 100% consistent across kind tabs
    max_relevant_docs = 200
    per_entity_used: dict[int, int] = {}
    distinct_eids: set[int] = set()
    all_relevant_hits: list[dict[str, Any]] = []

    for rrf_score, cid in fused:
        c_obj = chunk_objs[cid]
        eid = int(c_obj.entity_id)
        if eid not in distinct_eids and len(distinct_eids) >= max_relevant_docs:
            continue
        if per_entity_used.get(eid, 0) >= cap_per_entity:
            continue
        distinct_eids.add(eid)
        per_entity_used[eid] = per_entity_used.get(eid, 0) + 1
        plain_snip, html_snip = _build_snippet(c_obj.content, qterms)
        all_relevant_hits.append(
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

    unfiltered_documents, _ = _group_chunks_into_documents(
        all_relevant_hits,
        max_docs=max_relevant_docs,
        max_subhits_per_doc=2,
    )

    by_kind_counts: dict[str, int] = {}
    for doc in unfiltered_documents:
        k = doc["entity_kind"]
        by_kind_counts[k] = by_kind_counts.get(k, 0) + 1
    total_all_kinds = len(unfiltered_documents)

    all_documents = (
        [d for d in unfiltered_documents if d["entity_kind"] in clean_kinds]
        if clean_kinds
        else unfiltered_documents
    )

    total_docs = len(all_documents)
    pagination = _build_pagination(total_docs, page=page, per_page=per_page)
    cur_page = pagination["page"]
    offset = (cur_page - 1) * per_page
    page_documents = all_documents[offset : offset + per_page]

    sections: list[dict[str, Any]] = []
    for kind_key, sec_title, sec_icon in _SECTION_META:
        kind_docs = [d for d in page_documents if d["entity_kind"] == kind_key]
        if kind_docs:
            sections.append(
                {
                    "kind": kind_key,
                    "title": sec_title,
                    "icon": sec_icon,
                    "count": len(kind_docs),
                    "total_in_kind": by_kind_counts.get(kind_key, len(kind_docs)),
                    "documents": kind_docs,
                }
            )

    page_eids = {d["entity_id"] for d in page_documents}
    flat_results = [h for h in all_relevant_hits if h["entity_id"] in page_eids]
    capsule = _build_answer_capsule(all_documents[:5], qterms) if cur_page == 1 else None
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "ok": True,
        "mode_used": mode_used,
        "query": q_clean,
        "total_candidates": total_docs,
        "elapsed_ms": elapsed_ms,
        "answer_capsule": capsule,
        "facets": {"by_kind": by_kind_counts, "total_all_kinds": total_all_kinds},
        "results": flat_results,
        "documents": page_documents,
        "sections": sections,
        "pagination": pagination,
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
