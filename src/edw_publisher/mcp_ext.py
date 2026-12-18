"""``edw_mcp`` domain extension: ``EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext``.

Registers 18 editorial, System-One AI pre-tagging, contrastive dataset export,
GEO audit, MCP publish-policy, and telemetry tools on top of ``edw_mcp.McpServer``
using ``EdwClient``.
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

try:
    from edw_mcp.protocol import ToolResult, ToolSpec, clamp_model_text
    from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer
except ImportError:  # pragma: no cover — fallback when loaded outside edw-mcp host venv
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
        payload, raw = _post_json(client, "/api/publisher/mcp/publications/upsert/", args)
        pub = payload["publication"]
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
        payload, raw = _post_json(client, "/api/publisher/mcp/pages/upsert/", args)
        page = payload["page"]
        deferred_note = (
            " · публикация отложена политикой draft_only"
            if payload.get("publish_deferred_by_policy")
            else ""
        )
        body = (
            f"Страница `#{page['id']}` **{page['title']}** "
            f"(`{page['path']}`, `published={page['is_published']}`, `policy={payload.get('mcp_publish_policy')}`{deferred_note})"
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
        payload, raw = _post_json(client, "/api/publisher/mcp/persons/upsert/", args)
        p = payload["person"]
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
