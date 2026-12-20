"""Public & MCP views for edw_publisher.knowledge (v0.2.1 Hybrid RAG & Search)."""
from __future__ import annotations

from typing import Any

from django.core.cache import cache
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from .. import roles
from ..knowledge import get_portal_knowledge_settings
from ..knowledge.indexer import get_knowledge_status, rebuild_knowledge_index
from ..knowledge.retriever import search_knowledge
from ..seo.site import absolute, site_name
from .api import _json_error, _json_ok, _parse_json, editorial_api
from .public import _markdown_response, _nav_roots, _wants_markdown


def _client_ip(request: HttpRequest) -> str:
    xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return xff or (request.META.get("REMOTE_ADDR") or "0.0.0.0")


def _check_rate_limit(request: HttpRequest, limit_per_min: int) -> bool:
    if limit_per_min <= 0:
        return True
    ip = _client_ip(request)
    key = f"edwpub:kb:rl:{ip}"
    try:
        if cache.add(key, 1, 60):
            return True
        cnt = cache.incr(key)
        return int(cnt) <= limit_per_min
    except Exception:
        return True


def _parse_kinds_csv(raw: Any) -> list[str] | None:
    if not raw:
        return None
    if isinstance(raw, list):
        items = [str(x).strip().lower() for x in raw]
    else:
        items = [s.strip().lower() for s in str(raw).split(",")]
    valid = [k for k in items if k in ("page", "publication", "person")]
    return valid or None


def _parse_int_opt(raw: Any) -> int | None:
    if raw in (None, ""):
        return None
    s = str(raw).strip()
    if s.isdigit():
        val = int(s)
        if 1990 <= val <= 2100:
            return val
    return None


def _parse_page_num(raw: Any) -> int:
    if raw in (None, ""):
        return 1
    s = str(raw).strip()
    if s.isdigit():
        return max(1, min(int(s), 200))
    return 1


@require_GET
def public_search_api(request: HttpRequest) -> JsonResponse:
    """Fast rate-limited JSON endpoint powering the ⌘K header modal & live search."""
    cfg = get_portal_knowledge_settings()
    if not cfg.get("public_ui_enabled"):
        return JsonResponse(
            {"ok": False, "error": "Публичный поиск отключён."},
            status=404,
            json_dumps_params={"ensure_ascii": False},
        )

    if not _check_rate_limit(request, int(cfg.get("rate_limit_per_minute") or 60)):
        return JsonResponse(
            {"ok": False, "error": "Слишком много поисковых запросов. Повторите через минуту."},
            status=429,
            json_dumps_params={"ensure_ascii": False},
        )

    q = (request.GET.get("q") or "").strip()
    kinds = _parse_kinds_csv(request.GET.get("kind"))
    year = _parse_int_opt(request.GET.get("year"))
    page_num = _parse_page_num(request.GET.get("page"))
    try:
        limit = max(1, min(int(request.GET.get("limit") or 6), 20))
    except ValueError:
        limit = 6

    report = search_knowledge(
        q,
        mode="auto",
        entity_kinds=kinds,
        year=year,
        top_k=limit,
        page=page_num,
        include_drafts=False,
    )
    return JsonResponse(report, status=200, json_dumps_params={"ensure_ascii": False})


def _format_search_markdown(sname: str, report: dict[str, Any]) -> str:
    q = report.get("query") or ""
    lines = [
        f"# Поиск по базе знаний — {sname}",
        "",
    ]
    if not q:
        lines.append("Укажите поисковый запрос в параметре `?q=...`.")
        return "\n".join(lines) + "\n"

    pag = report.get("pagination") or {}
    page_str = (
        f" · **Страница:** {pag.get('page', 1)} из {pag.get('total_pages', 1)}"
        if int(pag.get("total_pages") or 1) > 1
        else ""
    )
    lines.append(
        f"**Запрос:** `{q}` · **Режим:** `{report.get('mode_used')}` · "
        f"**Найдено материалов:** {report.get('total_candidates', 0)}{page_str} ({report.get('elapsed_ms', 0)} мс)"
    )
    lines.append("")

    cap = report.get("answer_capsule")
    if cap and cap.get("facts"):
        lines.append("## Ключевые факты по материалам портала")
        lines.append("")
        for f_item in cap["facts"]:
            lines.append(f"- {f_item['fact']} — [{f_item['title']}]({f_item['url']})")
        lines.append("")

    docs = report.get("documents") or []
    if not docs:
        lines.append("_По вашему запросу материалов не найдено._")
        return "\n".join(lines) + "\n"

    lines.append("## Найденные материалы")
    lines.append("")
    for idx, doc in enumerate(docs, start=1):
        yr = f" ({doc['published_year']})" if doc.get("published_year") else ""
        sec = f" → {doc['primary_section']}" if doc.get("primary_section") else ""
        lines.append(f"### [{idx}] [{doc['title']}{sec}]({doc['url']}) — _{doc['entity_kind_label']}{yr}_")
        lines.append("")
        lines.append(doc.get("snippet") or "")
        for sub in (doc.get("matched_sections") or []):
            lines.append(f"  - **[{sub['section_title']}]({sub['url']})**: {sub.get('snippet') or ''}")
        lines.append("")
    return "\n".join(lines)


@require_GET
def public_search_page(request: HttpRequest, as_markdown: bool = False) -> HttpResponse:
    """SSR search page `/search/` (+ `/search.md` / `Accept: text/markdown` GEO mirror)."""
    cfg = get_portal_knowledge_settings()
    if not cfg.get("public_ui_enabled"):
        raise Http404("Публичный поиск отключён.")

    q = (request.GET.get("q") or "").strip()
    active_kind = (request.GET.get("kind") or "").strip().lower()
    if active_kind not in ("page", "publication", "person"):
        active_kind = ""
    active_year = _parse_int_opt(request.GET.get("year"))
    page_num = _parse_page_num(request.GET.get("page"))
    per_page = max(1, min(int(cfg.get("per_page") or 10), 30))
    raw_group = (request.GET.get("group") or "").strip().lower()
    group_mode = "kind" if (raw_group == "kind" and not active_kind) else "relevance"

    report = (
        search_knowledge(
            q,
            mode="auto",
            entity_kinds=[active_kind] if active_kind else None,
            year=active_year,
            top_k=per_page,
            page=page_num,
            include_drafts=False,
        )
        if q
        else {
            "ok": True,
            "mode_used": cfg.get("mode", "auto"),
            "query": "",
            "total_candidates": 0,
            "elapsed_ms": 0.0,
            "answer_capsule": None,
            "facets": {"by_kind": {}},
            "results": [],
            "documents": [],
            "sections": [],
            "pagination": {
                "page": 1,
                "per_page": per_page,
                "total_items": 0,
                "total_pages": 1,
                "has_prev": False,
                "has_next": False,
                "prev_page": None,
                "next_page": None,
                "start_index": 0,
                "end_index": 0,
                "page_numbers": [1],
            },
        }
    )

    sname = site_name()
    if as_markdown or _wants_markdown(request):
        return _markdown_response(_format_search_markdown(sname, report))

    status_info = get_knowledge_status(use_cache=True)
    title_str = f"Поиск: «{q}» — {sname}" if q else f"Поиск по сайту и базе знаний — {sname}"
    breadcrumbs = [("Главная", "/"), ("Поиск по базе знаний", "/search/")]
    if q:
        breadcrumbs.append((f"«{q[:48]}»", request.get_full_path()))

    ctx = {
        "site_name": sname,
        "meta_title": title_str,
        "meta_description": f"Гибридный семантический и полнотекстовый поиск по материалам портала {sname}.",
        "robots": "noindex, follow",
        "canonical_url": absolute("/search/"),
        "markdown_url": absolute(f"/search.md?q={q}" if q else "/search.md"),
        "nav_roots": _nav_roots(),
        "breadcrumbs": breadcrumbs,
        "query": q,
        "active_kind": active_kind,
        "active_year": active_year,
        "group_mode": group_mode,
        "search_report": report,
        "knowledge_status": status_info,
    }
    return render(request, "edw_publisher/search.html", ctx)


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def mcp_knowledge(request: HttpRequest) -> JsonResponse:
    """Authenticated MCP endpoint for `publisher_knowledge_search` (`search | status | reindex`)."""
    try:
        body = _parse_json(request) if request.method == "POST" else dict(request.GET.items())
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    action = str(body.get("action") or "search").strip().lower()
    if action == "status":
        return _json_ok({"status": get_knowledge_status()})

    if action == "reindex":
        if not (request.user.is_superuser or roles.has_role(request.user, roles.EDITOR)):
            return _json_error("Переиндексация базы знаний требует роли editor или superuser.", status=403)
        kinds = _parse_kinds_csv(body.get("entity_kinds"))
        lexical_only = str(body.get("lexical_only") or "").lower() in ("1", "true", "yes")
        force = str(body.get("force") or "").lower() in ("1", "true", "yes")
        stats = rebuild_knowledge_index(
            entity_kinds=kinds,
            embed=not lexical_only,
            force=force,
        )
        return _json_ok({"reindex": stats})

    if action != "search":
        return _json_error(f"Неизвестное действие action='{action}' (ожидается search | status | reindex).", status=400)

    q = str(body.get("query") or body.get("q") or "").strip()
    if not q:
        return _json_error("Параметр 'query' обязателен для action='search'.", status=400)

    kinds = _parse_kinds_csv(body.get("entity_kinds") or body.get("kind"))
    raw_terms = body.get("term_ids")
    term_ids: list[int] | None = None
    if isinstance(raw_terms, list):
        term_ids = [int(x) for x in raw_terms if str(x).isdigit()]
    elif isinstance(raw_terms, str) and raw_terms.strip():
        term_ids = [int(x.strip()) for x in raw_terms.split(",") if x.strip().isdigit()]

    year = _parse_int_opt(body.get("year"))
    top_k = max(1, min(int(body.get("top_k") or 8), 25))
    page_num = _parse_page_num(body.get("page"))
    mode = str(body.get("mode") or "auto").strip().lower()
    inc_raw = body.get("include_drafts", False)
    include_drafts = inc_raw in (True, "1", "true", "yes", 1)

    report = search_knowledge(
        q,
        mode=mode,
        entity_kinds=kinds,
        term_ids=term_ids,
        year=year,
        top_k=top_k,
        page=page_num,
        include_drafts=include_drafts,
    )
    if not report.get("ok"):
        return _json_error(str(report.get("error") or "Ошибка поиска"), status=503)

    status_brief = get_knowledge_status()
    total_chunks = int(status_brief.get("total_chunks") or 0)
    returned_chunks = len(report.get("results") or [])
    # Graft token savings estimate: ~220 tokens per skipped chunk not loaded into LLM context
    est_tokens_saved = max(0, (total_chunks - returned_chunks) * 220)

    return _json_ok({
        **report,
        "include_drafts": include_drafts,
        "index_summary": {
            "total_chunks": total_chunks,
            "vector_chunks": status_brief.get("vector_chunks", 0),
            "embedding_model": status_brief.get("embedding_model", ""),
            "embedder_online": status_brief.get("embedder_online", False),
        },
        "telemetry": {
            "tokens_saved": est_tokens_saved,
            "corpus_chunks_scanned": total_chunks,
            "chunks_returned": returned_chunks,
        },
    })
