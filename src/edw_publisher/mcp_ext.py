"""``edw_mcp`` domain extension: ``EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext``.

Registers 28 editorial, Stage 1 AI-Native Page Studio (granular block surgery,
content revisions & Shadow Drafts, self-describing design-system catalog,
deterministic preflight QA, Filer media search, Zero-PII Form Designer CRUD),
System-One AI pre-tagging, contrastive dataset export, GEO audit, MCP
publish-policy, and telemetry tools on top of ``edw_mcp.McpServer``.
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

try:
    from edw_mcp.protocol import ResourceSpec, ToolResult, ToolSpec, clamp_model_text
    from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer
except ImportError:  # pragma: no cover — fallback when loaded outside edw-mcp host venv
    @dataclass
    class ResourceSpec:  # type: ignore[no-redef]
        uri: str
        name: str
        description: str
        mime_type: str
        reader: Callable[[], str]
        meta: dict[str, Any] | None = None

    @dataclass
    class ToolResult:  # type: ignore[no-redef]
        text: str
        structured_content: dict[str, Any] | None = None

    @dataclass
    class ToolSpec:  # type: ignore[no-redef]
        name: str
        title: str
        description: str
        input_schema: dict[str, Any]
        handler: Callable[[dict[str, Any]], ToolResult]

    def clamp_model_text(text: str, footer: str = "") -> str:
        return f"{text}\n\n{footer}".strip() if footer else text

    def compute_graft_telemetry(*, output_text: str, equivalent_rest_calls: int = 1, explicit_baseline_bytes: int = 0):
        out_bytes = len(output_text.encode("utf-8"))
        saved = max(0, (explicit_baseline_bytes - out_bytes) // 4)
        return {"rest_calls_equivalent": equivalent_rest_calls, "tokens_saved": saved}

    def format_telemetry_footer(metrics: dict[str, Any]) -> str:
        return f"[tokens_saved={metrics.get('tokens_saved', 0)}]"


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
        req_args = {"stage_revision": True, **args}
        payload, raw = _post_json(client, "/api/publisher/mcp/publications/upsert/", req_args)
        pub = payload["publication"]
        if payload.get("staged") and payload.get("revision"):
            rev = payload["revision"]
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для живой публикации `#{pub['id']}` — **{pub['title']}** (`policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"- Изменения: `{rev.get('diff_summary')}`"
            )
            return _wrap(body, payload, raw, rest_calls=6)
        verb = "Создана" if payload.get("created") else "Обновлена"
        deferred_note = (
            f"\n- Примечание политики (`draft_only`): прямая публикация отложена, материал переведён в `{pub['status']}`"
            if payload.get("publish_deferred_by_policy")
            else ""
        )
        body = (
            f"{verb} публикация `#{pub['id']}` — **{pub['title']}** (`policy={payload.get('mcp_publish_policy')}`)\n"
            f"- Статус: `{pub['status']}` · Шаблон: `{pub['effective_layout']}`{deferred_note}\n"
            f"- Подписанный предпросмотр: {pub['preview_url']}\n"
            f"- Боевой URL после публикации: {pub['url']}"
        )
        return _wrap(body, payload, raw, rest_calls=6)

    server.register_tool(ToolSpec(
        name="publisher_upsert_publication",
        title="Создать или обновить публикацию",
        description="Создаёт черновик или обновляет публикацию с типизированными блоками, GEO-капсулой, ключевыми фактами, терминами EDW, автоподбором шаблона и опцией `publish` (с учётом настройки политики MCP в админке: `draft_only` или `allow_publish`).",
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
                "replace_terms": {"type": "boolean"},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "pinned_layout": {"type": "string"},
                "seo_title": {"type": "string"},
                "meta_description": {"type": "string"},
                "no_index": {"type": "boolean"},
                "pinned": {"type": "boolean"},
                "publish_at": {"type": "string"},
                "unpublish_at": {"type": "string"},
                "erid": {"type": "string"},
                "auto_analyze": {"type": "boolean"},
                "publish": {"type": "boolean"},
                "stage_revision": {"type": "boolean"},
                "comment": {"type": "string"},
            },
        },
        handler=handle_upsert_pub,
    ))

    def handle_list_pages(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/pages/",
            params={"search": args.get("search")},
        )
        rows = payload.get("results") or []
        lines = [f"Страницы дерева сайта ({len(rows)}):"]
        for r in rows:
            lines.append(
                f"- `#{r['id']}` `{r['path']}` — **{r['title']}** "
                f"(`published={r['is_published']}`, шаблон `{r.get('layout_key') or 'page'}`)"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(rows)))

    server.register_tool(ToolSpec(
        name="publisher_list_pages",
        title="Дерево страниц сайта",
        description="Возвращает список страниц (`Page`) сайта с их путями (`path`), заголовками и шаблонами.",
        input_schema={
            "type": "object",
            "properties": {"search": {"type": "string"}},
        },
        handler=handle_list_pages,
    ))

    def handle_get_page(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/pages/detail/",
            params={"page_id": args.get("page_id"), "path": args.get("path")},
        )
        page = payload["page"]
        lines = [
            f"# Страница #{page['id']} — {page['title']} (`{page['path']}`)",
            f"- Шаблон: `{page.get('layout_key') or 'page'}` · Опубликована: `{page['is_published']}`",
            f"- Блоки ({len(page.get('blocks', []))}): "
            + ", ".join(f"#{b['id']}:{b['block_type']}" for b in page.get("blocks", [])),
        ]
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_get_page",
        title="Карточка страницы с контент-блоками",
        description="Возвращает страницу (`Page`) по `page_id` или `path` (например `/`) вместе с полным списком её контент-блоков.",
        input_schema={
            "type": "object",
            "properties": {
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
            },
        },
        handler=handle_get_page,
    ))

    def handle_upsert_page(args: dict[str, Any]) -> ToolResult:
        req_args = {"stage_revision": True, **args}
        payload, raw = _post_json(client, "/api/publisher/mcp/pages/upsert/", req_args)
        page = payload["page"]
        if payload.get("staged") and payload.get("revision"):
            rev = payload["revision"]
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для опубликованной страницы `#{page['id']}` **{page['title']}** (`{page['path']}`, `policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"- Изменения: `{rev.get('diff_summary')}`"
            )
            return _wrap(body, payload, raw, rest_calls=4)
        deferred_note = (
            " · публикация отложена политикой draft_only"
            if payload.get("publish_deferred_by_policy")
            else ""
        )
        body = (
            f"Страница `#{page['id']}` **{page['title']}** "
            f"(`{page['path']}`, `published={page['is_published']}`, `policy={payload.get('mcp_publish_policy')}`{deferred_note})\n"
            f"- Предпросмотр: {page.get('preview_url', page['url'])}"
        )
        return _wrap(body, payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_upsert_page",
        title="Создать или обновить страницу раздела",
        description="Создаёт или обновляет раздел дерева страниц (`Page`), его SEO/GEO-поля, термины EDW и контент-блоки (требуется роль editor; изменение опубликованных страниц учитывает политику MCP `draft_only` / `allow_publish`).",
        input_schema={
            "type": "object",
            "properties": {
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
                "parent_id": {"type": "integer"},
                "slug": {"type": "string"},
                "title": {"type": "string"},
                "menu_title": {"type": "string"},
                "lead": {"type": "string"},
                "geo_summary": {"type": "string"},
                "key_facts": {"type": "array", "items": {"type": "string"}},
                "seo_title": {"type": "string"},
                "meta_description": {"type": "string"},
                "meta_keywords": {"type": "string"},
                "layout_key": {"type": "string"},
                "position": {"type": "integer"},
                "is_published": {"type": "boolean"},
                "publish": {"type": "boolean"},
                "in_navigation": {"type": "boolean"},
                "in_sitemaps": {"type": "boolean"},
                "no_index": {"type": "boolean"},
                "terms": {"type": "array", "items": {"type": "string"}},
                "replace_terms": {"type": "boolean"},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "stage_revision": {"type": "boolean"},
                "comment": {"type": "string"},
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
        req_body: dict[str, Any] = {
            "transition": args["transition"],
            "comment": args.get("comment", ""),
            "via": "mcp",
        }
        for dt_key in ("publish_at", "unpublish_at"):
            if dt_key in args:
                req_body[dt_key] = args[dt_key]
        payload, raw = _post_json(client, f"/api/publisher/mcp/publications/{pk}/transition/", req_body)
        pub = payload["publication"]
        body = f"Переход `{args['transition']}` выполнен: публикация `#{pub['id']}` теперь в статусе `{pub['status']}`."
        return _wrap(body, payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_transition_state",
        title="Перевести публикацию по редакционному маршруту FSM",
        description="Выполняет переход статуса (`send_to_editing`, `to_draft`, `send_to_approval`, `return_to_editing`, `publish`, `unpublish`, `archive`, `unarchive`) с поддержкой отложенной публикации `publish_at` и политики EDW_MCP_PUBLISH_POLICY.",
        input_schema={
            "type": "object",
            "required": ["publication_id", "transition"],
            "properties": {
                "publication_id": {"type": "integer"},
                "transition": {"type": "string"},
                "comment": {"type": "string"},
                "publish_at": {"type": "string"},
                "unpublish_at": {"type": "string"},
            },
        },
        handler=handle_transition,
    ))

    def handle_geo_audit(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/geo-audit/",
            params={
                "publication_id": args.get("publication_id"),
                "page_id": args.get("page_id"),
                "person_id": args.get("person_id"),
            },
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
        description="Проверяет микроразметку Schema.org @graph (Article / ProfilePage+Person / WebPage), GEO-капсулу, ключевые факты, Markdown-зеркало и индексацию в /llms.txt.",
        input_schema={
            "type": "object",
            "properties": {
                "publication_id": {"type": "integer"},
                "page_id": {"type": "integer"},
                "person_id": {"type": "integer"},
            },
        },
        handler=handle_geo_audit,
    ))

    def handle_telemetry(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json("/api/publisher/mcp/telemetry/")
        routes = payload.get("routes") or {}
        shadow = payload.get("shadow_ai") or {}
        lines = [
            f"Живая телеметрия нагрузки (хитов `{int(payload.get('hits', 0))}`, маршрутов `{len(routes)}`, "
            f"аудитории `{payload.get('audiences')}`, MCP policy `{payload.get('mcp_publish_policy')}`):",
            f"- Shadow AI (`AIDecisionTrace`): всего `{shadow.get('traces_total', 0)}`, парных `{shadow.get('paired_traces', 0)}`, "
            f"gold `{shadow.get('gold_traces', 0)}`, question agreement `{shadow.get('mean_question_agreement')}`, "
            f"term F1 `{shadow.get('term_f1')}`, layout top-1 `{shadow.get('layout_top1_agreement')}`",
        ]
        for rname, row in list(routes.items())[:15]:
            lines.append(
                f"- `{rname}`: `{int(row.get('hits', 0))}` хитов, "
                f"avg `{row.get('avg_ms', 0)} мс`, db `{row.get('avg_queries', 0)} запр.`"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=2)

    server.register_tool(ToolSpec(
        name="publisher_telemetry_report",
        title="Сводка нагрузки веб-сервера, трафика ботов и Shadow Agreement Rate",
        description="Возвращает метрики TTFB, числа SQL-запросов, ошибок 4xx/5xx, разбивку трафика по аудиториям и метрики согласия теневой модели Laya (Shadow Agreement Rate).",
        input_schema={"type": "object", "properties": {}},
        handler=handle_telemetry,
    ))

    def handle_export_dataset(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/training-dataset/",
            params={
                "limit": args.get("limit", 100),
                "only_paired": "1" if args.get("only_paired") else "0",
            },
        )
        summary = payload.get("summary") or {}
        body = (
            f"Контрастный датасет дообучения Laya (`записей={summary.get('exported_records', 0)}`, "
            f"`hard_negatives={summary.get('total_hard_negatives', 0)}`):\n"
            f"- Всего трасс: `{summary.get('traces_total', 0)}` · Парных (учитель+студент): `{summary.get('paired_traces', 0)}` · "
            f"Human Gold: `{summary.get('gold_traces', 0)}`\n"
            f"- Shadow Agreement Rate: вопросы `{summary.get('mean_question_agreement')}`, "
            f"term F1 `{summary.get('term_f1')}`, шаблон top-1 `{summary.get('layout_top1_agreement')}`"
        )
        return _wrap(body, payload, raw, rest_calls=5)

    server.register_tool(ToolSpec(
        name="publisher_export_training_dataset",
        title="Экспорт контрастного JSONL-датасета для дообучения Laya",
        description="Выгружает контрастный датасет (`anchor`, `positives` с soft-вероятностями Jev / Human Gold и `hard_negatives` расхождений теневой Laya) и сводку Shadow Agreement Rate.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "only_paired": {"type": "boolean"},
            },
        },
        handler=handle_export_dataset,
    ))

    def handle_crosspost_sync(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/crosspost/sync/", args)
        records = payload.get("sync_records") or []
        lines = [f"Кросспостинг VK / MAX (`обработано={len(payload.get('results') or {})}`, `записей={len(records)}`):"]
        for r in records[:15]:
            lines.append(
                f"- `{r.get('channel')}` [{r.get('direction')}:{r.get('sync_state')}] "
                f"`ext_id={r.get('external_id') or '—'}` {r.get('external_url') or r.get('last_error') or ''}"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_crosspost_sync",
        title="Синхронизация кросспостинга Сайт ⇄ VK / MAX",
        description="Синхронизирует исходящий Outbox кросспостинга или конкретную публикацию (`publication_id`) в каналы `vk` и `max` с защитой от эхо-петель.",
        input_schema={
            "type": "object",
            "properties": {
                "publication_id": {"type": "integer"},
                "channels": {"type": "array", "items": {"type": "string"}},
            },
        },
        handler=handle_crosspost_sync,
    ))

    def handle_list_persons(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/persons/",
            params={
                "term": args.get("term"),
                "is_published": args.get("is_published"),
                "search": args.get("search"),
            },
        )
        rows = payload.get("results") or []
        lines = [f"Персоналии / команда ({len(rows)}):"]
        for r in rows:
            status_lbl = "LIVE" if r.get("is_live") else ("черновик" if not r.get("is_published") else "скрыт")
            lines.append(
                f"- `#{r['id']}` (`{r.get('slug') or '—'}`) [{status_lbl}] **{r['name']}** — "
                f"{r.get('position') or '—'} → {r.get('url')}"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(rows)))

    server.register_tool(ToolSpec(
        name="publisher_list_persons",
        title="Список персоналий и участников команды (EDW Person)",
        description="Возвращает персоналии (`Person`) с фильтрацией по термину EDW (например `team` или компетенции), статусу публикации CV и поисковой строке.",
        input_schema={
            "type": "object",
            "properties": {
                "term": {"type": "string"},
                "is_published": {"type": "boolean"},
                "search": {"type": "string"},
            },
        },
        handler=handle_list_persons,
    ))

    def handle_get_person(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/persons/detail/",
            params={"person_id": args.get("person_id"), "slug": args.get("slug")},
        )
        p = payload["person"]
        lines = [
            f"# Персона #{p['id']} — {p['name']} (`{p.get('slug')}`)",
            f"- Должность: {p.get('position') or '—'} · Стаж: {p.get('experience_years') or '—'} лет · Опубликовано: `{p['is_published']}`",
            f"- URL CV: {p['url']} · Предпросмотр: {p['preview_url']}",
            f"- Термины EDW ({len(p['terms'])}): " + ", ".join(f"`{t['slug']}`" for t in p["terms"]),
            f"- Блоки CV ({len(p.get('blocks', []))}): " + ", ".join(b["block_type"] for b in p.get("blocks", [])),
        ]
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_get_person",
        title="Карточка персоны и её CV-блоки",
        description="Возвращает полную карточку персоны (`Person`) по `person_id` или `slug` вместе с терминами EDW, CV-блоками и ссылкой предпросмотра.",
        input_schema={
            "type": "object",
            "properties": {
                "person_id": {"type": "integer"},
                "slug": {"type": "string"},
            },
        },
        handler=handle_get_person,
    ))

    def handle_upsert_person(args: dict[str, Any]) -> ToolResult:
        req_args = {"stage_revision": True, **args}
        payload, raw = _post_json(client, "/api/publisher/mcp/persons/upsert/", req_args)
        p = payload["person"]
        if payload.get("staged") and payload.get("revision"):
            rev = payload["revision"]
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для профиля `#{p['id']}` — **{p['name']}** (`slug={p['slug']}`, `policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии CV: {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"- Изменения: `{rev.get('diff_summary')}`"
            )
            return _wrap(body, payload, raw, rest_calls=5)
        verb = "Создана" if payload.get("created") else "Обновлена"
        deferred_note = (
            "\n- Примечание политики (`draft_only`): прямая публикация отложена, профиль сохранён как черновик"
            if payload.get("publish_deferred_by_policy")
            else ""
        )
        body = (
            f"{verb} персона `#{p['id']}` — **{p['name']}** (`slug={p['slug']}`, `is_published={p['is_published']}`, `policy={payload.get('mcp_publish_policy')}`){deferred_note}\n"
            f"- Подписанный предпросмотр CV: {p['preview_url']}\n"
            f"- Боевой URL CV: {p['url']}"
        )
        return _wrap(body, payload, raw, rest_calls=5)

    server.register_tool(ToolSpec(
        name="publisher_upsert_person",
        title="Создать или обновить персону и её страницу CV",
        description="Создаёт или обновляет карточку персоны (`Person`), её термины EDW (например `team` и компетенции), блоки CV (`cv_experience`, `cv_credentials`, `cv_education`, `metrics_kpi`, `rich_text`, `file_attachments`) и флаг `publish` / `is_published` с учётом настроенной в админке политики MCP (`draft_only` или `allow_publish`).",
        input_schema={
            "type": "object",
            "properties": {
                "person_id": {"type": "integer"},
                "name": {"type": "string"},
                "slug": {"type": "string"},
                "section_path": {"type": "string"},
                "position": {"type": "string"},
                "headline": {"type": "string"},
                "experience_years": {"type": "integer"},
                "bio": {"type": "string"},
                "geo_summary": {"type": "string"},
                "key_facts": {"type": "array", "items": {"type": "string"}},
                "photo_file_id": {"type": "integer"},
                "sort_order": {"type": "integer"},
                "layout_key": {"type": "string"},
                "seo_title": {"type": "string"},
                "meta_description": {"type": "string"},
                "no_index": {"type": "boolean"},
                "active": {"type": "boolean"},
                "terms": {"type": "array", "items": {"type": "string"}},
                "replace_terms": {"type": "boolean"},
                "related_publication_ids": {"type": "array", "items": {"type": "integer"}},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "is_published": {"type": "boolean"},
                "publish": {"type": "boolean"},
                "stage_revision": {"type": "boolean"},
                "comment": {"type": "string"},
            },
        },
        handler=handle_upsert_person,
    ))

    def handle_mcp_policy(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json("/api/publisher/mcp/policy/")
        body = (
            f"Текущая политика публикации MCP: `{payload['mcp_publish_policy']}` "
            f"(`can_publish_directly={payload['can_publish_directly']}`, источник `{payload['source']}`)."
        )
        return _wrap(body, payload, raw, rest_calls=1)

    server.register_tool(ToolSpec(
        name="publisher_get_mcp_policy",
        title="Проверить текущую политику публикации MCP",
        description="Возвращает действующую политику публикации MCP (`draft_only` или `allow_publish`), настроенную администратором в админке сайта.",
        input_schema={"type": "object", "properties": {}},
        handler=handle_mcp_policy,
    ))

    # --- Stage 1 AI-Native Page Studio Tools (Block Surgery, Revisions, Design-System, Preflight, Media & Forms) ---

    _TARGET_PROPS: dict[str, Any] = {
        "entity_id": {"type": "integer", "description": "ID полиморфной сущности (Page, Publication или Person)."},
        "page_id": {"type": "integer", "description": "ID страницы Page."},
        "path": {"type": "string", "description": "Путь страницы Page (например '/sozdaem/smi/')."},
        "publication_id": {"type": "integer", "description": "ID публикации Publication."},
        "person_id": {"type": "integer", "description": "ID персоны Person."},
        "slug": {"type": "string", "description": "Слаг персоны Person (например 'ai')."},
        "stage_revision": {"type": "boolean", "description": "При draft_only на живом объекте сохранить теневую ревизию (по умолчанию true)."},
        "comment": {"type": "string", "description": "Комментарий для журнала ревизий."},
    }

    def _format_block_op_result(payload: dict[str, Any]) -> str:
        op = payload.get("operation", "block_op")
        ek = payload.get("entity_kind", "entity")
        eid = payload.get("entity_id")
        detail = payload.get("operation_detail") or {}
        if payload.get("staged") and payload.get("revision"):
            rev = payload["revision"]
            return (
                f"Выполнена операция `{op}` в **теневой ревизии `#{rev['id']}`** (Rev `#{rev['revision_number']}`, `staged`) "
                f"для `{ek} #{eid}` (`policy=draft_only`)\n"
                f"- Детали: `{detail}`\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}"
            )
        return (
            f"Выполнена операция `{op}` на `{ek} #{eid}` "
            f"(`revision_id={payload.get('revision_id')}`, `policy={payload.get('mcp_publish_policy')}`): `{detail}`"
        )

    def handle_patch_block(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/blocks/patch/", args)
        return _wrap(_format_block_op_result(payload), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_patch_block",
        title="Точечно обновить один контент-блок",
        description=(
            "Точечно обновляет один контент-блок (`block_id` или `position`) страницы, публикации или профиля CV "
            "без пересылки остальных блоков: поддерживает слияние ключей `data_patch` и замену подстрок `replace_text` "
            "(`[{'target': '...', 'replacement': '...'}]`). При `draft_only` на живом объекте создаёт теневую ревизию с `/preview/`."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **_TARGET_PROPS,
                "block_id": {"type": "integer"},
                "position": {"type": "integer"},
                "block_type": {"type": "string"},
                "data_patch": {"type": "object"},
                "replace_text": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["target", "replacement"],
                        "properties": {
                            "field": {"type": "string"},
                            "target": {"type": "string"},
                            "replacement": {"type": "string"},
                        },
                    },
                },
                "skip_routing": {"type": "boolean"},
            },
        },
        handler=handle_patch_block,
    ))

    def handle_insert_block(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/blocks/insert/", args)
        return _wrap(_format_block_op_result(payload), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_insert_block",
        title="Вставить новый контент-блок на позицию",
        description="Валидирует и вставляет один типизированный контент-блок (`block_type`, `data`) на позицию `position` (или в конец) с сохранением ревизии.",
        input_schema={
            "type": "object",
            "required": ["block_type", "data"],
            "properties": {
                **_TARGET_PROPS,
                "position": {"type": "integer"},
                "block_type": {"type": "string"},
                "data": {"type": "object"},
                "skip_routing": {"type": "boolean"},
            },
        },
        handler=handle_insert_block,
    ))

    def handle_move_block(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/blocks/move/", args)
        return _wrap(_format_block_op_result(payload), payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_move_block",
        title="Переместить контент-блок на другую позицию",
        description="Меняет порядок одного блока (`block_id` или `from_position` → `to_position`) без повторной передачи данных блоков.",
        input_schema={
            "type": "object",
            "required": ["to_position"],
            "properties": {
                **_TARGET_PROPS,
                "block_id": {"type": "integer"},
                "from_position": {"type": "integer"},
                "to_position": {"type": "integer"},
            },
        },
        handler=handle_move_block,
    ))

    def handle_delete_block(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/blocks/delete/", args)
        return _wrap(_format_block_op_result(payload), payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_delete_block",
        title="Удалить один контент-блок",
        description="Удаляет один блок по `block_id` или `position` и перенумеровывает оставшиеся блоки (с сохранением снимка ревизии для отката).",
        input_schema={
            "type": "object",
            "properties": {
                **_TARGET_PROPS,
                "block_id": {"type": "integer"},
                "position": {"type": "integer"},
            },
        },
        handler=handle_delete_block,
    ))

    def handle_list_revisions(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/revisions/",
            params={
                "entity_id": args.get("entity_id"),
                "page_id": args.get("page_id"),
                "path": args.get("path"),
                "publication_id": args.get("publication_id"),
                "person_id": args.get("person_id"),
                "slug": args.get("slug"),
                "state": args.get("state"),
                "limit": args.get("limit", 20),
            },
        )
        rows = payload.get("results") or []
        lines = [f"Ревизии контента ({len(rows)}):"]
        for r in rows:
            lines.append(
                f"- `rev_id={r['id']}` (Rev `#{r['revision_number']}` · `{r['state']}` · `{r['entity_kind']} #{r['entity_id']}`) "
                f"op=`{r['operation']}` by `{r['actor_name']}` · блоки=`{r['blocks_count']}` · предпросмотр: {r['preview_url']}"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(rows)))

    server.register_tool(ToolSpec(
        name="publisher_list_revisions",
        title="История ревизий и теневых черновиков объекта",
        description="Возвращает историю ревизий (`applied`, `staged`, `superseded`, `rejected`), сводку отличий `diff_summary` и ссылки `/preview/` для страницы, публикации или персоны.",
        input_schema={
            "type": "object",
            "properties": {
                "entity_id": {"type": "integer"},
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
                "publication_id": {"type": "integer"},
                "person_id": {"type": "integer"},
                "slug": {"type": "string"},
                "state": {"type": "string", "enum": ["applied", "staged", "superseded", "rejected"]},
                "limit": {"type": "integer"},
            },
        },
        handler=handle_list_revisions,
    ))

    def handle_rollback_revision(args: dict[str, Any]) -> ToolResult:
        rev_id = int(args["revision_id"])
        payload, raw = _post_json(
            client,
            f"/api/publisher/mcp/revisions/{rev_id}/rollback/",
            {
                "comment": args.get("comment", ""),
                "stage_revision": args.get("stage_revision", True),
            },
        )
        rev = payload.get("revision") or {}
        if payload.get("staged"):
            body = (
                f"Откат к ревизии `#{rev_id}` сохранён как теневая ревизия `#{rev.get('id')}` (`policy=draft_only`)\n"
                f"- Предпросмотр на утверждение: {rev.get('preview_url')}"
            )
        else:
            body = (
                f"Ревизия `#{rev_id}` применена на сайт (`applied=True`, новая ревизия `#{rev.get('id')}`, "
                f"`policy={payload.get('mcp_publish_policy')}`)."
            )
        return _wrap(body, payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_rollback_revision",
        title="Откатить объект к выбранной ревизии или утвердить staged-ревизию",
        description="Восстанавливает состояние полей, терминов и блоков из указанной ревизии `revision_id` (или применяет теневую `staged`-ревизию при `allow_publish`).",
        input_schema={
            "type": "object",
            "required": ["revision_id"],
            "properties": {
                "revision_id": {"type": "integer"},
                "stage_revision": {"type": "boolean"},
                "comment": {"type": "string"},
            },
        },
        handler=handle_rollback_revision,
    ))

    def handle_design_system(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json("/api/publisher/mcp/design-system/")
        bts = payload.get("block_types") or []
        theme = payload.get("theme") or {}
        lines = [
            f"# Каталог дизайн-системы и блоков ({len(bts)} типов блоков · тема `{theme.get('theme_name') or 'default'}`)",
        ]
        for b in bts:
            req = ", ".join(b.get("required_fields") or []) or "—"
            all_f = ", ".join((b.get("fields") or {}).keys())
            lines.append(f"- `{b['block_type']}` ({b['label']}): поля `[{all_f}]`, обязательные `[{req}]`")
        if payload.get("authoring_guidelines"):
            lines.append("\n## Правила сборки страниц:")
            for g in payload["authoring_guidelines"]:
                lines.append(f"- {g}")
        return _wrap("\n".join(lines), payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_get_design_system",
        title="Каталог типов блоков, JSON-схем и токенов дизайн-системы",
        description="Возвращает все зарегистрированные типы контент-блоков (включая секционные блоки `feature_cards`, `comparison_table`, `step_timeline`, `doc_links`), их точные JSON-схемы, эталонные примеры и CSS-токены темы сайта.",
        input_schema={"type": "object", "properties": {}},
        handler=handle_design_system,
    ))

    if hasattr(server, "register_resource"):
        def _read_design_system_resource() -> str:
            payload, _ = client.get_json("/api/publisher/mcp/design-system/")
            return json.dumps(payload, ensure_ascii=False, indent=2)

        server.register_resource(ResourceSpec(
            uri="publisher://design-system/catalog",
            name="Каталог дизайн-системы и JSON-схем блоков edw-publisher",
            description="Актуальные JSON-схемы всех типов ContentBlock, эталонные примеры секций и CSS-токены темы портала.",
            mime_type="application/json",
            reader=_read_design_system_resource,
        ))

    def handle_preflight(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/preflight/", args)
        status_lbl = "PASSED ✓" if payload.get("passed") else "FAILED ✗"
        m = payload.get("metrics") or {}
        lines = [
            f"Preflight-аудит `{payload.get('entity_kind')} #{payload.get('entity_id')}`"
            + (f" (`revision_id={payload['revision_id']}`)" if payload.get("revision_id") else "")
            + f": **{status_lbl}** (`preflight={payload.get('preflight_score')}/100`, `GEO={payload.get('geo_score')}/100`)",
            f"- Блоков: `{m.get('blocks_count', 0)}` · Картинок проверено: `{m.get('images_checked', 0)}` "
            f"· Внутренних ссылок: `{m.get('internal_links_checked', 0)}` · Витрин: `{m.get('datamarts_checked', 0)}` "
            f"· JSON-LD: `{m.get('jsonld_types', [])}`",
        ]
        for err in payload.get("errors") or []:
            lines.append(f"- [ERROR] {err}")
        for warn in payload.get("warnings") or []:
            lines.append(f"- [WARN] {warn}")
        return _wrap("\n".join(lines), payload, raw, rest_calls=8)

    server.register_tool(ToolSpec(
        name="publisher_preflight_check",
        title="Детерминированный предпусковой контроль вёрстки, медиа, ссылок и GEO",
        description=(
            "Рендерит страницу, публикацию, профиль CV или теневую ревизию (`revision_id`) на сервере и проверяет: "
            "существование и вес (< 250 КБ) изображений на диске, целостность внутренних ссылок и модальных форм `data-open-form`, "
            "непустоту встроенных витрин `DataMart`, отсутствие широких фиксированных inline-стилей (мобильный адаптив), "
            "иерархию `<h1>` и валидность `Schema.org` / `GEO`."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "revision_id": {"type": "integer"},
                "entity_id": {"type": "integer"},
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
                "publication_id": {"type": "integer"},
                "person_id": {"type": "integer"},
                "slug": {"type": "string"},
            },
        },
        handler=handle_preflight,
    ))

    def handle_search_media(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json(
            "/api/publisher/mcp/media/search/",
            params={
                "query": args.get("query"),
                "folder": args.get("folder"),
                "kind": args.get("kind", "all"),
                "limit": args.get("limit", 25),
            },
        )
        rows = payload.get("results") or []
        lines = [f"Файлы медиатеки Filer ({len(rows)}):"]
        for r in rows:
            dims = f" · {r['width']}×{r['height']}" if r.get("width") and r.get("height") else ""
            lines.append(
                f"- `file_id={r['file_id']}` [{r['kind']}{dims} · `{(r.get('size') or 0) // 1024} КБ`] "
                f"**{r['name']}** (папка `{r.get('folder') or '—'}`) → {r.get('url')}"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(rows)))

    server.register_tool(ToolSpec(
        name="publisher_search_media",
        title="Поиск изображений и документов в медиатеке Filer",
        description="Ищет существующие изображения, логотипы, портреты и PDF-документы в `django-filer` по названию, папке и типу (`image` / `file` / `all`), возвращая `file_id`, размеры в пикселях/КБ и URL.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "folder": {"type": "string"},
                "kind": {"type": "string", "enum": ["all", "image", "file"]},
                "limit": {"type": "integer"},
            },
        },
        handler=handle_search_media,
    ))

    def handle_manage_form(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or ("upsert" if args.get("fields") or args.get("title") else "list")).lower()
        if action in ("list", "get"):
            payload, raw = client.get_json(
                "/api/publisher/mcp/forms/",
                params={"slug": args.get("slug")},
            )
            if "form" in payload:
                f = payload["form"]
                st = f["submission_stats_zero_pii"]
                body = (
                    f"# Форма `{f['slug']}` — {f['title']} (`active={f['is_active']}`, `PoW={f['require_pow']}`)\n"
                    f"- Поля ({len(f['fields'])}): " + ", ".join(f"`{x['name']}` ({x['field_type']})" for x in f["fields"]) + "\n"
                    f"- Сводка заявок (Zero-PII): всего=`{st['total']}`, доставлено=`{st['delivered']}`, "
                    f"новые=`{st['new']}`, спам-карантин=`{st['spam_quarantined']}`, ошибки доставки=`{st['delivery_errors']}`"
                )
            else:
                rows = payload.get("results") or []
                lines = [f"Формы конструктора ({len(rows)}):"]
                for f in rows:
                    st = f["submission_stats_zero_pii"]
                    lines.append(
                        f"- `{f['slug']}` — **{f['title']}** (`active={f['is_active']}`, полей=`{len(f['fields'])}`, "
                        f"заявок=`{st['total']}`, спам=`{st['spam_quarantined']}`)"
                    )
                body = "\n".join(lines)
            return _wrap(body, payload, raw, rest_calls=3)

        payload, raw = _post_json(client, "/api/publisher/mcp/forms/upsert/", args)
        f = payload["form"]
        verb = "Создана" if payload.get("created") else "Обновлена"
        deferred = " (активация отложена политикой draft_only)" if payload.get("publish_deferred_by_policy") else ""
        body = (
            f"{verb} форма `{f['slug']}` — **{f['title']}** "
            f"(`is_active={f['is_active']}`, полей=`{len(f['fields'])}`){deferred}."
        )
        return _wrap(body, payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_manage_form",
        title="Управление конструктором форм и Zero-PII статистикой заявок",
        description=(
            "Список и инспекция форм обратной связи со сводной Zero-PII статистикой заявок и спам-карантина (`action='list'|'get'`, без доступа к ПДн заявок), "
            "а также создание/обновление структуры полей формы (`action='upsert'`, с защитой WebCrypto SHA-256 Micro-PoW и учётом `mcp_publish_policy`)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "get", "upsert"]},
                "slug": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "submit_label": {"type": "string"},
                "success_message": {"type": "string"},
                "is_active": {"type": "boolean"},
                "log_submissions": {"type": "boolean"},
                "send_email": {"type": "boolean"},
                "mail_to": {"type": "string"},
                "mail_subject": {"type": "string"},
                "webhook_url": {"type": "string"},
                "purge_after_delivery": {"type": "boolean"},
                "require_consent": {"type": "boolean"},
                "consent_label": {"type": "string"},
                "require_pow": {"type": "boolean"},
                "fields": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name", "label"],
                        "properties": {
                            "position": {"type": "integer"},
                            "name": {"type": "string"},
                            "label": {"type": "string"},
                            "field_type": {"type": "string"},
                            "required": {"type": "boolean"},
                            "placeholder": {"type": "string"},
                            "help_text": {"type": "string"},
                            "choices_text": {"type": "string"},
                        },
                    },
                },
            },
        },
        handler=handle_manage_form,
    ))
