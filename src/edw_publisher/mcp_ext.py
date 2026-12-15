"""``edw_mcp`` domain extension: ``EDW_MCP_EXTENSIONS=edw_publisher``.

Registers 10 editorial, System-One AI (Laya / Jev), GEO audit and telemetry tools
on top of ``edw_mcp.McpServer`` using ``EdwClient`` over HTTP Basic auth.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any

from edw_mcp.protocol import ToolResult, ToolSpec, clamp_model_text
from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer


def _post_json(client, path: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    rel = path if path.startswith("/") else f"/{path}"
    url = f"{client.base_url}{rel}"
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "edw-mcp-publisher/0.1.0",
    }
    auth = client._auth_header()
    if auth:
        headers["Authorization"] = auth
    req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=client.timeout, context=client._ssl_ctx) as resp:
            resp_bytes = resp.read()
            return json.loads(resp_bytes.decode("utf-8")), len(resp_bytes)
    except urllib.error.HTTPError as exc:
        err_bytes = exc.read()
        try:
            parsed = json.loads(err_bytes.decode("utf-8"))
            msg = parsed.get("error") or str(parsed)
        except Exception:
            msg = err_bytes.decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {exc.code}: {msg}") from exc


def _wrap(body: str, structured: dict[str, Any], raw_bytes: int, rest_calls: int = 3) -> ToolResult:
    metrics = compute_graft_telemetry(
        output_text=body,
        equivalent_rest_calls=rest_calls,
        explicit_baseline_bytes=max(raw_bytes, 2400 * rest_calls),
    )
    footer = format_telemetry_footer(metrics)
    return ToolResult(
        text=clamp_model_text(body, footer=footer),
        structured_content={**structured, "telemetry": metrics},
    )


def register_extension(server, client) -> None:
    """Entrypoint called by ``edw_mcp.server.load_extensions``."""

    def handle_list(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/publications/",
            params={
                "status": args.get("status"),
                "section_path": args.get("section_path"),
                "term": args.get("term"),
                "search": args.get("search"),
                "limit": args.get("limit", 20),
                "offset": args.get("offset", 0),
            },
        )
        rows = payload.get("results") or []
        lines = [f"Публикации ({len(rows)} из {payload.get('count', 0)}):"]
        for r in rows:
            lines.append(
                f"- `#{r['id']}` [{r['status']}{' · LIVE' if r.get('is_live') else ''}] "
                f"**{r['title']}** (`{r['section_path']}`, шаблон `{r['effective_layout']}`)"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(rows)))

    server.register_tool(ToolSpec(
        name="publisher_list_publications",
        title="Список публикаций сайта",
        description="Возвращает публикации с фильтрацией по статусу (draft/on_editing/on_approval/published), разделу, термину EDW и поиску.",
        input_schema={
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "section_path": {"type": "string"},
                "term": {"type": "string"},
                "search": {"type": "string"},
                "limit": {"type": "integer"},
                "offset": {"type": "integer"},
            },
        },
        handler=handle_list,
    ))

    def handle_get(args: dict[str, Any]) -> ToolResult:
        pk = int(args["publication_id"])
        payload, raw = client.get_json(f"/api/publisher/mcp/publications/{pk}/")
        pub = payload["publication"]
        lines = [
            f"# #{pub['id']} — {pub['title']}",
            f"- Статус: `{pub['status']}` (`is_live={pub['is_live']}`) · Шаблон: `{pub['effective_layout']}`",
            f"- URL: {pub['url']} · Предпросмотр: {pub['preview_url']}",
            f"- Термины ({len(pub['terms'])}): " + ", ".join(f"`{t['slug']}`" for t in pub["terms"]),
            f"- Блоки ({len(pub.get('blocks', []))}): " + ", ".join(b["block_type"] for b in pub.get("blocks", [])),
        ]
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_get_publication",
        title="Карточка публикации с блоками",
        description="Возвращает полную карточку публикации, упорядоченные контент-блоки, термины EDW, доступные переходы FSM и ссылку предпросмотра.",
        input_schema={
            "type": "object",
            "required": ["publication_id"],
            "properties": {"publication_id": {"type": "integer"}},
        },
        handler=handle_get,
    ))

    def handle_analyze(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/analyze-draft/", args)
        rep = payload["report"]
        terms_txt = ", ".join(
            f"`{t['slug']}` ({t['confidence']:.2f})" for t in rep.get("terms", []) if t.get("accepted")
        ) or "нет выше порога"
        layouts_txt = ", ".join(f"`{l['key']}` ({l['score']:.2f})" for l in rep.get("layouts", [])) or "default"
        body = (
            f"Предразметка System-One (`backend={rep.get('backend')}`, `{rep.get('latency_ms')} мс`):\n"
            f"- Форма контента: {', '.join(rep.get('shape', [])) or '—'}\n"
            f"- Принятые термины EDW: {terms_txt}\n"
            f"- Рекомендуемые шаблоны: {layouts_txt}"
        )
        return _wrap(body, payload, raw, rest_calls=5)

    server.register_tool(ToolSpec(
        name="publisher_analyze_draft",
        title="ИИ-предразметка текста и подбор шаблона (Laya / Jev)",
        description="Анализирует существующую публикацию (`publication_id`) или черновой текст (`title`, `lead`, `text`, `blocks`) через Laya/Jev и подбирает термины EDW и шаблон вёрстки.",
        input_schema={
            "type": "object",
            "properties": {
                "publication_id": {"type": "integer"},
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "lead": {"type": "string"},
                "text": {"type": "string"},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "apply": {"type": "boolean"},
            },
        },
        handler=handle_analyze,
    ))

    def handle_upsert_pub(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/publications/upsert/", args)
        pub = payload["publication"]
        verb = "Создана" if payload.get("created") else "Обновлена"
        body = (
            f"{verb} публикация `#{pub['id']}` — **{pub['title']}**\n"
            f"- Статус: `{pub['status']}` · Шаблон: `{pub['effective_layout']}`\n"
            f"- Подписанный предпросмотр: {pub['preview_url']}\n"
            f"- Боевой URL после публикации: {pub['url']}"
        )
        return _wrap(body, payload, raw, rest_calls=6)

    server.register_tool(ToolSpec(
        name="publisher_upsert_publication",
        title="Создать или обновить публикацию",
        description="Создаёт черновик или обновляет публикацию с типизированными блоками, GEO-капсулой, ключевыми фактами, терминами EDW и автоподбором шаблона.",
        input_schema={
            "type": "object",
            "properties": {
                "publication_id": {"type": "integer"},
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "lead": {"type": "string"},
                "geo_summary": {"type": "string"},
                "key_facts": {"type": "array", "items": {"type": "string"}},
                "section_path": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "terms": {"type": "array", "items": {"type": "string"}},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "pinned_layout": {"type": "string"},
                "erid": {"type": "string"},
                "auto_analyze": {"type": "boolean"},
                "comment": {"type": "string"},
            },
        },
        handler=handle_upsert_pub,
    ))

    def handle_upsert_page(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/pages/upsert/", args)
        page = payload["page"]
        body = f"Страница `#{page['id']}` **{page['title']}** (`{page['path']}`, `published={page['is_published']}`)"
        return _wrap(body, payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_upsert_page",
        title="Создать или обновить страницу раздела",
        description="Создаёт или обновляет раздел дерева страниц (`Page`) и его контент-блоки (требуется роль editor).",
        input_schema={
            "type": "object",
            "properties": {
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
                "title": {"type": "string"},
                "menu_title": {"type": "string"},
                "lead": {"type": "string"},
                "geo_summary": {"type": "string"},
                "layout_key": {"type": "string"},
                "is_published": {"type": "boolean"},
                "in_navigation": {"type": "boolean"},
                "blocks": {"type": "array", "items": {"type": "object"}},
            },
        },
        handler=handle_upsert_page,
    ))

    def handle_attach(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/media/attach/", args)
        body = (
            f"Загружен файл Filer `#{payload['file_id']}` (`{payload['kind']}`, "
            f"`{payload['filename']}`, `{payload['size']} байт`): {payload['url']}"
        )
        return _wrap(body, payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_attach_media",
        title="Загрузить изображение или документ в Filer",
        description="Загружает файл (base64, до 20 МБ) в django-filer для использования в блоках figure, gallery и file_attachments.",
        input_schema={
            "type": "object",
            "required": ["filename", "content_base64"],
            "properties": {
                "filename": {"type": "string"},
                "content_base64": {"type": "string"},
                "kind": {"type": "string", "enum": ["image", "file"]},
                "title": {"type": "string"},
                "alt": {"type": "string"},
                "caption": {"type": "string"},
                "entity_id": {"type": "integer"},
            },
        },
        handler=handle_attach,
    ))

    def handle_preview(args: dict[str, Any]) -> ToolResult:
        pk = int(args["publication_id"])
        payload, raw = client.get_json(f"/api/publisher/mcp/publications/{pk}/preview/")
        body = (
            f"Предпросмотр `#{pk}` — **{payload['title']}** (`{payload['status']}`):\n"
            f"- Ссылка предпросмотра: {payload['preview_url']}\n"
            f"- Шаблон: `{payload['effective_layout']}` · Блоков: `{payload['blocks_count']}` · Слов: `{payload['word_count']}`"
        )
        return _wrap(body, payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_render_preview",
        title="Получить подписанную ссылку предпросмотра и объяснение шаблона",
        description="Возвращает подписанную ссылку предпросмотра черновика (`/preview/<token>/`) и ранжированный список подходящих шаблонов.",
        input_schema={
            "type": "object",
            "required": ["publication_id"],
            "properties": {"publication_id": {"type": "integer"}},
        },
        handler=handle_preview,
    ))

    def handle_transition(args: dict[str, Any]) -> ToolResult:
        pk = int(args["publication_id"])
        payload, raw = _post_json(
            client, f"/api/publisher/mcp/publications/{pk}/transition/",
            {"transition": args["transition"], "comment": args.get("comment", ""), "via": "mcp"},
        )
        pub = payload["publication"]
        body = f"Переход `{args['transition']}` выполнен: публикация `#{pub['id']}` теперь в статусе `{pub['status']}`."
        return _wrap(body, payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_transition_state",
        title="Перевести публикацию по редакционному маршруту FSM",
        description="Выполняет переход статуса (`send_to_editing`, `to_draft`, `send_to_approval`, `return_to_editing`, `publish`, `unpublish`) с проверкой роли и политики MCP_PUBLISH_POLICY.",
        input_schema={
            "type": "object",
            "required": ["publication_id", "transition"],
            "properties": {
                "publication_id": {"type": "integer"},
                "transition": {"type": "string"},
                "comment": {"type": "string"},
            },
        },
        handler=handle_transition,
    ))

    def handle_geo_audit(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/geo-audit/",
            params={"publication_id": args.get("publication_id"), "page_id": args.get("page_id")},
        )
        lines = [f"SEO/GEO-аудит (`средний балл {payload['average_score']}/100`, проверено `{payload['checked_count']}`):"]
        for item in payload.get("items", []):
            issues = "; ".join(item["issues"]) if item["issues"] else "замечаний нет"
            lines.append(
                f"- `{item['kind']}#{item['id']}` **{item['title']}** — `{item['score']}/100`, "
                f"JSON-LD: `{','.join(item['jsonld_types'])}`, MD `{item['markdown_chars']} симв.` ({issues})"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_geo_audit",
        title="Аудит SEO / Schema.org JSON-LD / GEO-готовности",
        description="Проверяет микроразметку Schema.org @graph, GEO-капсулу, ключевые факты, Markdown-зеркало и индексацию в /llms.txt.",
        input_schema={
            "type": "object",
            "properties": {
                "publication_id": {"type": "integer"},
                "page_id": {"type": "integer"},
            },
        },
        handler=handle_geo_audit,
    ))

    def handle_telemetry(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json("/api/publisher/mcp/telemetry/")
        routes = payload.get("routes") or {}
        lines = [
            f"Живая телеметрия нагрузки (хитов `{int(payload.get('hits', 0))}`, маршрутов `{len(routes)}`, "
            f"аудитории `{payload.get('audiences')}`):"
        ]
        for rname, row in list(routes.items())[:15]:
            lines.append(
                f"- `{rname}`: `{int(row.get('hits', 0))}` хитов, "
                f"avg `{row.get('avg_ms', 0)} мс`, db `{row.get('avg_queries', 0)} запр.`"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=2)

    server.register_tool(ToolSpec(
        name="publisher_telemetry_report",
        title="Сводка нагрузки веб-сервера и трафика ботов",
        description="Возвращает метрики TTFB, числа SQL-запросов, ошибок 4xx/5xx и разбивку трафика по аудиториям (human / search / llm / rss).",
        input_schema={"type": "object", "properties": {}},
        handler=handle_telemetry,
    ))
