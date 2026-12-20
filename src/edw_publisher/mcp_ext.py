"""``edw_mcp`` domain extension: ``EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext``.

Registers 32 editorial, Stage 1 & Stage 2 AI-Native Page Studio (interactive
MCP App ``ui://edw-publisher/studio.html``, multimodal Playwright visual
snapshots, granular block surgery, content revisions & Shadow Drafts,
self-describing design-system catalog, deterministic preflight QA, navigation
tree management, portal-wide Graft site health audit, Filer media search &
focal-point portrait cropping, Zero-PII Form Designer CRUD), System-One AI
pre-tagging, contrastive dataset export, GEO audit, MCP publish-policy, and
telemetry tools on top of ``edw_mcp.McpServer``.
"""
from __future__ import annotations

import base64
import io
import json
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

STUDIO_RESOURCE_URI = "ui://edw-publisher/studio.html"
STUDIO_MIME_TYPE = "text/html;profile=mcp-app"
STUDIO_UI_META: dict[str, Any] = {
    "ui": {
        "resourceUri": STUDIO_RESOURCE_URI,
        "visibility": ["model", "app"],
    },
    "ui/resourceUri": STUDIO_RESOURCE_URI,
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "EDW Publisher Studio"},
            {"type": "global", "title": "EDW Publisher Studio"},
        ]
    },
}

try:
    from edw_mcp.protocol import PromptSpec, ResourceSpec, ToolResult, ToolSpec, clamp_model_text
    from edw_mcp.telemetry import compute_graft_telemetry, format_telemetry_footer
except ImportError:  # pragma: no cover — fallback when loaded outside edw-mcp host venv
    @dataclass
    class PromptSpec:  # type: ignore[no-redef]
        name: str
        title: str
        description: str
        renderer: Callable[[dict[str, Any]], str | list[dict[str, Any]]]
        arguments: list[dict[str, Any]] | None = None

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
        is_error: bool = False
        meta: dict[str, Any] | None = None
        images: list[dict[str, str]] | None = None

    @dataclass
    class ToolSpec:  # type: ignore[no-redef]
        name: str
        title: str
        description: str
        input_schema: dict[str, Any]
        handler: Callable[[dict[str, Any]], ToolResult]
        meta: dict[str, Any] | None = None

    def clamp_model_text(text: str, footer: str = "") -> str:
        return f"{text}\n\n{footer}".strip() if footer else text

    def compute_graft_telemetry(*, output_text: str, equivalent_rest_calls: int = 1, explicit_baseline_bytes: int = 0):
        out_bytes = len(output_text.encode("utf-8"))
        saved = max(0, (explicit_baseline_bytes - out_bytes) // 4)
        return {"rest_calls_equivalent": equivalent_rest_calls, "tokens_saved": saved}

    def format_telemetry_footer(metrics: dict[str, Any]) -> str:
        return f"[tokens_saved={metrics.get('tokens_saved', 0)}]"


def _mcp_client_node() -> str:
    import os
    import re
    import socket

    raw = (os.environ.get("EDW_MCP_CLIENT_NAME") or socket.gethostname().split(".")[0] or "mcp").strip()
    return re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")[:24] or "mcp"


def _post_json(client, path: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    rel = path if path.startswith("/") else f"/{path}"
    url = f"{client.base_url}{rel}"
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": f"edw-mcp-publisher/0.2.1 (node={_mcp_client_node()})",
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


def _wrap(
    body: str,
    structured: dict[str, Any],
    raw_bytes: int,
    rest_calls: int = 3,
    *,
    meta: dict[str, Any] | None = None,
    images: list[dict[str, str]] | None = None,
) -> ToolResult:
    metrics = compute_graft_telemetry(
        output_text=body,
        equivalent_rest_calls=rest_calls,
        explicit_baseline_bytes=max(raw_bytes, 2400 * rest_calls),
    )
    footer = format_telemetry_footer(metrics)
    return ToolResult(
        text=clamp_model_text(body, footer=footer),
        structured_content={**structured, "telemetry": metrics},
        meta=meta,
        images=images,
    )


def _extract_origin(raw_url: str) -> str | None:
    if not raw_url:
        return None
    parsed = urlsplit(str(raw_url).strip())
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def _encode_screenshot_webp(png_bytes: bytes) -> tuple[str, str, int, int, int]:
    """Compress PNG screenshot bytes into compact WebP (<220 KB) for MCP ImageContent."""
    try:
        from PIL import Image as PilImage

        with PilImage.open(io.BytesIO(png_bytes)) as im_in:
            im = im_in.convert("RGB")
            w, h = im.size
            if max(w, h) > 1600:
                im.thumbnail((1600, 1600), PilImage.Resampling.LANCZOS)
                w, h = im.size
            buf = io.BytesIO()
            im.save(buf, format="WEBP", quality=80, method=4)
            webp = buf.getvalue()
            if len(webp) > 220_000:
                buf = io.BytesIO()
                im.save(buf, format="WEBP", quality=64, method=4)
                webp = buf.getvalue()
            return base64.b64encode(webp).decode("ascii"), "image/webp", len(webp), w, h
    except Exception:
        return base64.b64encode(png_bytes).decode("ascii"), "image/png", len(png_bytes), 0, 0


def capture_visual_snapshots(
    target_url: str,
    *,
    viewports: list[str] | None = None,
    full_page: bool = False,
    selector: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Render Desktop (1440×900) and/or Mobile (430×932) snapshots via Playwright Chromium."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return {
            "available": False,
            "reason": f"Playwright не установлен в окружении MCP-сервера ({exc}).",
            "images": [],
            "snapshots": [],
        }

    vp_specs = {
        "desktop": {"width": 1440, "height": 900, "device_scale_factor": 1, "is_mobile": False, "has_touch": False},
        "mobile": {"width": 430, "height": 932, "device_scale_factor": 2, "is_mobile": True, "has_touch": True},
    }
    requested = [v for v in (viewports or ["desktop", "mobile"]) if v in vp_specs] or ["desktop", "mobile"]

    images: list[dict[str, str]] = []
    snapshots: list[dict[str, Any]] = []
    prev_tmpdir = os.environ.get("TMPDIR")
    try:
        custom_tmp = os.environ.get("EDW_VISUAL_TMPDIR") or (
            str(Path(os.environ["DSH_WORKSPACE"]) / ".cache" / "chrome-tmp")
            if os.environ.get("DSH_WORKSPACE")
            else ""
        )
        if custom_tmp:
            Path(custom_tmp).mkdir(parents=True, exist_ok=True)
            os.environ["TMPDIR"] = custom_tmp

        launch_kwargs: dict[str, Any] = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        }
        for candidate_bin in (
            os.environ.get("EDW_CHROME_EXECUTABLE_PATH", ""),
            os.environ.get("DSH_CHROME_BIN", ""),
            str(Path.home() / ".local" / "opt" / "chrome-headless-shell" / "chrome-headless-shell"),
        ):
            if candidate_bin and os.access(candidate_bin, os.X_OK):
                launch_kwargs["executable_path"] = candidate_bin
                break

        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch_kwargs)
            try:
                for vp_name in requested:
                    spec = vp_specs[vp_name]
                    ctx_kwargs: dict[str, Any] = {
                        "viewport": {"width": spec["width"], "height": spec["height"]},
                        "device_scale_factor": spec["device_scale_factor"],
                        "is_mobile": spec["is_mobile"],
                        "has_touch": spec["has_touch"],
                    }
                    if extra_headers:
                        ctx_kwargs["extra_http_headers"] = extra_headers
                    context = browser.new_context(**ctx_kwargs)
                    page = context.new_page()
                    page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception:
                        pass
                    dom_metrics = page.evaluate(
                        """() => ({
                            innerWidth: window.innerWidth,
                            scrollWidth: document.documentElement.scrollWidth,
                            scrollHeight: document.documentElement.scrollHeight,
                            horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 2,
                            brokenImages: Array.from(document.images || [])
                                .filter((img) => img.complete && img.naturalWidth === 0)
                                .map((img) => img.getAttribute('src') || ''),
                        })"""
                    )
                    if selector:
                        loc = page.locator(selector).first
                        png_bytes = loc.screenshot(type="png", timeout=6000)
                    else:
                        png_bytes = page.screenshot(type="png", full_page=bool(full_page))
                    context.close()

                    b64, mime, byte_sz, out_w, out_h = _encode_screenshot_webp(png_bytes)
                    images.append({"data": b64, "mimeType": mime})
                    snapshots.append({
                        "viewport": vp_name,
                        "configured_size": f"{spec['width']}x{spec['height']}",
                        "image_width": out_w or spec["width"],
                        "image_height": out_h or spec["height"],
                        "mime_type": mime,
                        "byte_size": byte_sz,
                        "scroll_width": dom_metrics.get("scrollWidth"),
                        "scroll_height": dom_metrics.get("scrollHeight"),
                        "horizontal_overflow": bool(dom_metrics.get("horizontalOverflow")),
                        "broken_images": dom_metrics.get("brokenImages") or [],
                    })
            finally:
                browser.close()
    except Exception as exc:
        return {
            "available": False,
            "reason": f"Не удалось выполнить headless-рендер Chromium: {exc}",
            "images": [],
            "snapshots": [],
        }
    finally:
        if prev_tmpdir is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = prev_tmpdir

    return {
        "available": True,
        "reason": "",
        "images": images,
        "snapshots": snapshots,
    }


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
        title="ИИ-предразметка материала, профиля сотрудника или шаблона вёрстки (Laya / System-One)",
        description=(
            "Анализирует публикацию (`publication_id`), страницу (`page_id`), персону (`person_id`), шаблон вёрстки (`layout_id`) "
            "или черновик (`entity_kind='publication'|'page'|'person'|'layout'`, `title`/`name`, `description`/`lead`, `blocks`) "
            "через System-One (Laya) и подбирает термины EDW (включая компетенции сотрудников и профиль маршрутизации шаблонов)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "entity_kind": {"type": "string", "enum": ["publication", "page", "person", "layout"]},
                "publication_id": {"type": "integer"},
                "person_id": {"type": "integer"},
                "page_id": {"type": "integer"},
                "layout_id": {"type": "integer"},
                "entity_id": {"type": "integer"},
                "key": {"type": "string"},
                "target": {"type": "string", "enum": ["publication", "page", "person"]},
                "is_default": {"type": "boolean"},
                "description": {"type": "string"},
                "template_code": {"type": "string"},
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "lead": {"type": "string"},
                "name": {"type": "string"},
                "position": {"type": "string"},
                "experience_years": {"type": "integer"},
                "headline": {"type": "string"},
                "bio": {"type": "string"},
                "geo_summary": {"type": "string"},
                "key_facts": {"type": "array", "items": {"type": "string"}},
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
            review_line = f"- Приёмка в 1 клик (Approve / Reject): {rev['approval_review_url']}\n" if rev.get("approval_review_url") else ""
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для живой публикации `#{pub['id']}` — **{pub['title']}** (`policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"{review_line}"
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
            f"- Публичная доступность: `{(pub.get('public_reachability') or {}).get('summary', '')}`\n"
            f"- Рекомендуемая ссылка для отправки: `{(pub.get('public_reachability') or {}).get('recommended_share_url') or pub['preview_url']}`\n"
            f"- Подписанный предпросмотр: {pub['preview_url']}\n"
            f"- Боевой URL: {pub['url']}"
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
                "redirect_url": {
                    "type": "string",
                    "description": "Внешний URL или локальный путь (/media/...) для редирект-публикации (например, упоминание в СМИ).",
                },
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
            review_line = f"- Приёмка в 1 клик (Approve / Reject): {rev['approval_review_url']}\n" if rev.get("approval_review_url") else ""
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для опубликованной страницы `#{page['id']}` **{page['title']}** (`{page['path']}`, `policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"{review_line}"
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
            f"- Публичная доступность: `{(page.get('public_reachability') or {}).get('summary', '')}`\n"
            f"- Рекомендуемая ссылка: `{(page.get('public_reachability') or {}).get('recommended_share_url') or page.get('preview_url', page['url'])}`"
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
        focal_note = (
            f" · точка фокуса `subject_location={payload['subject_location']}`"
            if payload.get("subject_location")
            else ""
        )
        verb = "Обновлена точка фокуса файла" if (args.get("file_id") and not args.get("content_base64")) else "Загружен файл"
        body = (
            f"{verb} Filer `#{payload['file_id']}` (`{payload['kind']}`, "
            f"`{payload['filename']}`, `{payload['size']} байт`{focal_note}): {payload['url']}"
        )
        return _wrap(body, payload, raw, rest_calls=3)

    server.register_tool(ToolSpec(
        name="publisher_attach_media",
        title="Загрузить медиафайл в Filer или задать точку фокуса портрета",
        description=(
            "Загружает изображение/документ (base64, до 20 МБ, с автоконвертацией тяжёлых растров в WebP) или видеоролик "
            "(MP4/WebM до 50 МБ) в django-filer, либо обновляет умную точку фокуса кадрирования "
            "(`focal_x`, `focal_y` в диапазоне 0..1 → `subject_location`) для существующего `file_id` без повторной загрузки файла."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "file_id": {"type": "integer", "description": "ID существующего изображения Filer для обновления focal_x/focal_y."},
                "filename": {"type": "string"},
                "content_base64": {"type": "string"},
                "kind": {"type": "string", "enum": ["image", "file", "video"]},
                "folder": {"type": "string"},
                "title": {"type": "string"},
                "alt": {"type": "string"},
                "caption": {"type": "string"},
                "entity_id": {"type": "integer"},
                "focal_x": {"type": "number", "description": "Горизонтальный фокус кадрирования (0.0..1.0, по умолчанию 0.5)."},
                "focal_y": {"type": "number", "description": "Вертикальный фокус кадрирования (0.0 — верх/голова, 0.5 — центр, 1.0 — низ)."},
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

    def handle_manage_s1_models(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "status").strip().lower()
        if getattr(server, "profile", "full") == "analyst" and action not in ("status", "list"):
            raise ValueError(
                "Профиль 'analyst' работает только в режиме чтения: доступны action='status' и action='list'."
            )
        if action in ("status", "list"):
            payload, raw = client.get_json(
                "/api/publisher/mcp/s1-models/",
                params={"limit": args.get("limit", 15)},
            )
            snap = payload
        else:
            payload, raw = _post_json(client, "/api/publisher/mcp/s1-models/", args)
            snap = payload.get("snapshot") or payload

        wk = snap.get("worker") or {}
        gc = snap.get("gold_cursor") or {}
        pol = snap.get("policy") or {}
        act = snap.get("active_model") or {}
        lines = [
            f"Реестр S1-моделей (`action={action}`, целевая версия=`{act.get('version_tag') or '—'}`):",
            f"- Воркер: `{'онлайн' if wk.get('online') else 'офлайн'}` (`{wk.get('name') or '—'}`), "
            f"ONNX в памяти=`{wk.get('active_model') or '—'}`, обучение=`{snap.get('inflight_training') or 'нет'}`",
            f"- Эталоны Gold: `+{gc.get('new_gold_traces', 0)}` новых (порог автозапуска `{pol.get('auto_distill_threshold', 25)}`, "
            f"всего Gold=`{gc.get('total_gold_traces', 0)}`), авто-Hot-Swap=`{pol.get('auto_promote_on_gate', True)}`",
        ]
        for m in (snap.get("models") or [])[:10]:
            ca = m.get("choice_accuracy")
            ece = m.get("ece")
            sf1 = m.get("spam_f1")
            star = "★ " if m.get("is_desired_active") else "  "
            lines.append(
                f"  {star}`{m.get('version_tag')}` [{m.get('status')}] "
                f"gate=`{m.get('gate_passed')}` choice_acc=`{ca}` ECE=`{ece}` spam_f1=`{sf1}` gold=`{m.get('gold_traces_count', 0)}`"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_manage_s1_models",
        title="Реестр ONNX-моделей S1 (Laya), непрерывная дистилляция и Hot-Swap (v0.4)",
        description=(
            "Управляет реестром версий ONNX-модели System-One (`Laya`) и циклом непрерывной дистилляции по эталонам Gold: "
            "`status` / `list` — активная модель на воркере, счётчик новых Gold-трасс и метрики шлюза RegressionGate; "
            "`trigger_train` — запустить фоновое дообучение на GPU-воркере; "
            "`activate` — горячее переключение (`Hot-Swap < 1 с`) на выбранный `version_tag`; "
            "`rollback` — мгновенный откат на предыдущего чемпиона."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "list", "trigger_train", "activate", "rollback"],
                },
                "version_tag": {"type": "string"},
                "artifact_id": {"type": "integer"},
                "auto_promote": {"type": "boolean"},
                "epochs": {"type": "integer"},
                "replay_limit": {"type": "integer"},
                "reason": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
        handler=handle_manage_s1_models,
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
            review_line = f"- Приёмка в 1 клик (Approve / Reject): {rev['approval_review_url']}\n" if rev.get("approval_review_url") else ""
            body = (
                f"Сохранена теневая ревизия `#{rev['id']}` (Rev `#{rev['revision_number']}`, `staged`) "
                f"для профиля `#{p['id']}` — **{p['name']}** (`slug={p['slug']}`, `policy=draft_only`)\n"
                f"- Подписанный предпросмотр ревизии CV: {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}\n"
                f"{review_line}"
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
            f"- Публичная доступность: `{(p.get('public_reachability') or {}).get('summary', '')}`\n"
            f"- Рекомендуемая ссылка: `{(p.get('public_reachability') or {}).get('recommended_share_url') or p['preview_url']}`\n"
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
        active_prof = getattr(server, "profile", "full")
        payload["mcp_profile"] = active_prof
        s1 = payload.get("s1_pull_worker") or {}
        s1_txt = (
            f" · S1 pull-worker: `ONLINE ({s1.get('worker')})`"
            if s1.get("online")
            else " · S1 pull-worker: `offline (fallback chain active)`"
        )
        body = (
            f"Текущая политика публикации MCP: `{payload['mcp_publish_policy']}` "
            f"(`can_publish_directly={payload['can_publish_directly']}`, источник `{payload['source']}`, "
            f"профиль тулов `{active_prof}`){s1_txt}."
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
            review_line = f"\n- Приёмка в 1 клик (Approve / Reject): {rev['approval_review_url']}" if rev.get("approval_review_url") else ""
            return (
                f"Выполнена операция `{op}` в **теневой ревизии `#{rev['id']}`** (Rev `#{rev['revision_number']}`, `staged`) "
                f"для `{ek} #{eid}` (`policy=draft_only`)\n"
                f"- Детали: `{detail}`\n"
                f"- Подписанный предпросмотр ревизии (HTML): {rev['preview_url']}\n"
                f"- Предпросмотр Markdown (.md): {rev['preview_markdown_url']}"
                f"{review_line}"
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
        pr = payload.get("public_reachability") or {}
        lines = [
            f"Preflight-аудит `{payload.get('entity_kind')} #{payload.get('entity_id')}`"
            + (f" (`revision_id={payload['revision_id']}`)" if payload.get("revision_id") else "")
            + f": **{status_lbl}** (`preflight={payload.get('preflight_score')}/100`, `GEO={payload.get('geo_score')}/100`)",
            f"- Блоков: `{m.get('blocks_count', 0)}` · Картинок проверено: `{m.get('images_checked', 0)}` "
            f"· Внутренних ссылок: `{m.get('internal_links_checked', 0)}` · Витрин: `{m.get('datamarts_checked', 0)}` "
            f"· JSON-LD: `{m.get('jsonld_types', [])}`",
        ]
        if pr:
            lines.append(
                f"- Анонимная доступность (`HTTP {pr.get('anonymous_http_status')}`): {pr.get('summary')} "
                f"(ссылка: {pr.get('recommended_share_url')})"
            )
        s1c = payload.get("s1_semantic_check") or {}
        if s1c.get("ran"):
            ad_pct = int(round(float(s1c.get("ad_promo_probability") or 0.0) * 100))
            lines.append(
                f"- Семантический контроль S1 (`{s1c.get('backend')}`): `P(ad_promo)={ad_pct}%` "
                f"(`erid_marked={s1c.get('erid_marked')}`), фактологическая плотность=`{s1c.get('factual_quality_score')}/2.0`"
            )
        for err in payload.get("errors") or []:
            lines.append(f"- [ERROR] {err}")
        for warn in payload.get("warnings") or []:
            lines.append(f"- [WARN] {warn}")
        return _wrap("\n".join(lines), payload, raw, rest_calls=8)

    server.register_tool(ToolSpec(
        name="publisher_preflight_check",
        title="Детерминированный предпусковой контроль вёрстки, медиа, ссылок, GEO и S1 ОРД/фактологии",
        description=(
            "Рендерит страницу, публикацию, профиль CV или теневую ревизию (`revision_id`) на сервере и проверяет: "
            "существование и вес (< 250 КБ) изображений на диске, целостность внутренних ссылок и модальных форм `data-open-form`, "
            "непустоту встроенных витрин `DataMart`, отсутствие широких фиксированных inline-стилей (мобильный адаптив), "
            "иерархию `<h1>`, валидность `Schema.org` / `GEO`, а также быстрый `S1`-контроль маркировки рекламы `erid` (ОРД) и фактологической плотности."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "revision_id": {"type": "integer"},
                "include_s1": {"type": "boolean", "description": "Включить быстрый семантический контроль S1 (признаки рекламы без erid и фактологическая плотность, по умолчанию true)."},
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
        description="Ищет существующие изображения, видеоролики (MP4/WebM), логотипы, портреты и PDF-документы в `django-filer` по названию, папке и типу (`image` / `video` / `file` / `all`), возвращая `file_id`, размеры в пикселях/КБ и URL.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "folder": {"type": "string"},
                "kind": {"type": "string", "enum": ["all", "image", "file", "video"]},
                "limit": {"type": "integer"},
            },
        },
        handler=handle_search_media,
    ))

    def handle_manage_form(args: dict[str, Any]) -> ToolResult:
        default_act = "simulate" if args.get("samples") else ("upsert" if args.get("fields") or args.get("title") else "list")
        action = str(args.get("action") or default_act).lower()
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

        if action == "simulate":
            payload, raw = _post_json(client, "/api/publisher/mcp/forms/simulate/", args)
            sims = payload.get("simulations") or []
            lines = [
                f"Dry-Run симуляция S1-триажа формы `{payload.get('form_slug')}` "
                f"(`примеров={len(sims)}`, `БД=не затронута`, `SMTP=не отправлялся`):"
            ]
            for s in sims:
                sp_pct = int(round(float(s.get("combined_spam_probability") or 0.0) * 100))
                rt_str = ", ".join(f"{t['name']} ({int(round(t['confidence'] * 100))}%)" for t in (s.get("routed_terms") or [])) or "—"
                rec_str = ", ".join(s.get("simulated_recipients") or []) or "БЛОКИРОВАН (карантин)"
                lines.append(
                    f"- `{s['id']}`: **{s['verdict']}** (`{s['spam_class']}`, спам=`{sp_pct}%`, "
                    f"намерение=`{s['intent']}`, приоритет=`{s['priority']}`, направления=`{rt_str}`) "
                    f"→ получатели: `{rec_str}` {s.get('simulated_subject_prefix') or ''}"
                )
            empty_terms = payload.get("ontology_empty_description_terms") or []
            if empty_terms:
                hint_names = ", ".join(f"`{t['slug']}` ({t['name']})" for t in empty_terms[:6])
                lines.append(
                    f"- Подсказка онтологии S1: у терминов {hint_names} пустое поле `description` "
                    f"— заполнение описания через `edw_manage_term` повысит точность маршрутизации без переобучения."
                )
            return _wrap("\n".join(lines), payload, raw, rest_calls=max(4, len(sims) * 2))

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
        title="Управление конструктором форм, Zero-PII статистикой и dry-run симулятором S1-триажа",
        description=(
            "Список и инспекция форм обратной связи со сводной Zero-PII статистикой заявок и спам-карантина (`action='list'|'get'`), "
            "создание/обновление структуры полей и правил маршрутизации (`action='upsert'`, с учётом `mcp_publish_policy`), "
            "а также безопасная `dry-run` симуляция S1-антиспама и маршрутизации на контрольных примерах (`action='simulate'`, без записи в БД и отправки SMTP)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "get", "upsert", "simulate"]},
                "slug": {"type": "string"},
                "samples": {
                    "type": "array",
                    "description": "Для action='simulate': 1..15 тестовых сообщений (строки или объекты {id, message, page_url, company}) для проверки S1-триажа.",
                    "items": {},
                },
                "page_url": {"type": "string", "description": "URL страницы по умолчанию для action='simulate'."},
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
                "ai_triage_enabled": {"type": "boolean", "description": "Включить локальный S1 ИИ-антиспам и семантическую маршрутизацию."},
                "ai_spam_quarantine_threshold": {"type": "number", "description": "Порог S1-карантина 0..1 (по умолчанию 0.80 — без отправки SMTP/Webhook)."},
                "ai_spam_suspect_threshold": {"type": "number", "description": "Порог пометки [ПРОВЕРИТЬ S1] 0..1 (по умолчанию 0.50)."},
                "ai_routing_term_root": {"type": "string", "description": "Слаги корневых веток Term для маршрутизации заявок через запятую."},
                "routing_rules": {"type": "object", "description": "Карта переадресации slug/intent -> e-mail с откатом на mail_to."},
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

    # --- Stage 2 AI-Native Page Studio Tools (MCP App Studio, Multimodal Snapshots, Navigation Tree, Site Health) ---

    if hasattr(server, "register_resource"):
        studio_bundle_path = Path(__file__).resolve().parent / "ui" / "studio.html"
        allowed_origins: list[str] = []
        for candidate in (
            getattr(client, "base_url", ""),
            os.environ.get("EDW_PUBLIC_SITE_URL", "https://infolabs.ru"),
        ):
            origin = _extract_origin(str(candidate))
            if origin and origin not in allowed_origins:
                allowed_origins.append(origin)

        def _read_studio_ui_resource() -> str:
            return studio_bundle_path.read_text(encoding="utf-8")

        server.register_resource(ResourceSpec(
            uri=STUDIO_RESOURCE_URI,
            name="EDW Publisher Studio (MCP App)",
            description="Интерактивный холст страниц, профилей CV, контент-блоков, теневых ревизий и GEO-контроля (Desktop + Mobile iPhone 15 Pro Max).",
            mime_type=STUDIO_MIME_TYPE,
            reader=_read_studio_ui_resource,
            meta={
                "ui": {
                    "prefersBorder": False,
                    "csp": {
                        "resourceDomains": allowed_origins,
                        "frameDomains": allowed_origins,
                        "baseUriDomains": allowed_origins,
                    },
                }
            },
        ))

    def handle_open_studio(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/studio/", args or {})
        ui_call_meta = {"ui": {"resourceUri": STUDIO_RESOURCE_URI}}
        if payload.get("mode") == "dashboard":
            h = payload.get("health") or {}
            body = (
                f"Открыта **EDW Publisher Studio** (обзор портала · `policy={payload.get('mcp_publish_policy')}`):\n"
                f"- Здоровье сайта: `{h.get('health_score', 100)}/100` (`{h.get('status', 'healthy')}`) · "
                f"Средний GEO: `{h.get('average_geo_score', 100)}/100`\n"
                f"- Разделов: `{len(payload.get('pages') or [])}` · Профилей CV: `{len(payload.get('persons') or [])}` · "
                f"Публикаций: `{len(payload.get('publications') or [])}` · Теневых ревизий на утверждении: `{len(payload.get('staged_revisions') or [])}`"
            )
            return _wrap(body, payload, raw, rest_calls=8, meta=ui_call_meta)

        ent = payload.get("entity") or {}
        pf = payload.get("preflight") or {}
        arev = payload.get("active_revision")
        title_lbl = ent.get("title") or ent.get("name") or f"#{ent.get('id')}"
        rev_lbl = f" (ревизия `#{arev['id']}` · `{arev['state']}`)" if arev else ""
        body = (
            f"Открыта **EDW Publisher Studio**: `{payload.get('entity_kind')} #{ent.get('id')}` — **{title_lbl}**{rev_lbl}\n"
            f"- Блоков: `{len(payload.get('blocks') or [])}` · Ревизий в журнале: `{len(payload.get('revisions') or [])}` · "
            f"Preflight: `{pf.get('preflight_score', 100)}/100` · GEO: `{pf.get('geo_score', 100)}/100`\n"
            f"- Подписанный предпросмотр (HTML): {payload.get('preview_url')}\n"
            f"- Машиночитаемое зеркало (.md): {payload.get('preview_markdown_url')}"
        )
        return _wrap(body, payload, raw, rest_calls=7, meta=ui_call_meta)

    server.register_tool(ToolSpec(
        name="publisher_open_studio",
        title="Открыть интерактивную студию страниц EDW Publisher Studio (MCP App)",
        description=(
            "Открывает интерактивное визуальное приложение `EDW Publisher Studio` (в чате или боковой панели): "
            "Desktop (1440px) и Mobile (430×932) предпросмотр, drag-and-drop дерево блоков, зеркало `.md` + Preflight и журнал ревизий. "
            "Без параметров `{}` открывает дашборд всего портала."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "revision_id": {"type": "integer", "description": "ID теневой или применённой ревизии."},
                "entity_id": {"type": "integer"},
                "page_id": {"type": "integer"},
                "path": {"type": "string", "description": "Путь страницы (например '/' или '/sozdaem/smi/')."},
                "publication_id": {"type": "integer"},
                "person_id": {"type": "integer"},
                "slug": {"type": "string", "description": "Слаг персоны (например 'ai')."},
            },
        },
        handler=handle_open_studio,
        meta=STUDIO_UI_META,
    ))

    def handle_visual_snapshot(args: dict[str, Any]) -> ToolResult:
        target_keys = ("revision_id", "entity_id", "page_id", "path", "publication_id", "person_id", "slug")
        studio_req = {k: args[k] for k in target_keys if args.get(k) not in (None, "")}
        if not studio_req:
            studio_req = {"path": "/"}

        studio_data, raw = _post_json(client, "/api/publisher/mcp/studio/", studio_req)
        preview_rel = str(studio_data.get("preview_rel") or "/")
        base_url = str(getattr(client, "base_url", "") or "").rstrip("/")
        target_url = f"{base_url}{preview_rel}"
        extra_headers: dict[str, str] = {}
        if base_url.startswith("http://") and str(studio_data.get("site_origin") or "").startswith("https://"):
            extra_headers["X-Forwarded-Proto"] = "https"

        cap = capture_visual_snapshots(
            target_url,
            viewports=args.get("viewports"),
            full_page=bool(args.get("full_page", False)),
            selector=args.get("selector"),
            extra_headers=extra_headers or None,
        )
        ent = studio_data.get("entity") or {}
        pf = studio_data.get("preflight") or {}
        title_lbl = ent.get("title") or ent.get("name") or f"#{ent.get('id')}"
        out_struct = {
            "visual_capture_available": cap["available"],
            "reason": cap.get("reason") or "",
            "entity_kind": studio_data.get("entity_kind"),
            "entity_id": ent.get("id"),
            "title": title_lbl,
            "active_revision": studio_data.get("active_revision"),
            "preview_url": studio_data.get("preview_url"),
            "snapshots": cap["snapshots"],
            "preflight": pf,
        }
        lines = [
            f"Визуальный снимок `{studio_data.get('entity_kind')} #{ent.get('id')}` — **{title_lbl}** "
            f"(`preflight={pf.get('preflight_score', 100)}/100`, `GEO={pf.get('geo_score', 100)}/100`):"
        ]
        if cap["available"]:
            for sn in cap["snapshots"]:
                ovf = " · ⚠ ГОРИЗОНТАЛЬНЫЙ СКРОЛЛ" if sn.get("horizontal_overflow") else " · без переполнения ✓"
                brk = f" · битых картинок={len(sn['broken_images'])}" if sn.get("broken_images") else ""
                lines.append(
                    f"- `{sn['viewport']}` ({sn['configured_size']} → `{sn['image_width']}×{sn['image_height']}`, "
                    f"`{sn['byte_size'] // 1024} КБ` WebP, scrollWidth=`{sn.get('scroll_width')}px`{ovf}{brk})"
                )
        else:
            lines.append(f"- Визуальный рендер Chromium недоступен: {cap.get('reason')}")
            lines.append("- Выполнен детерминированный серверный `preflight`-контроль шаблона, медиа и мобильных стилей.")
        for err in pf.get("errors") or []:
            lines.append(f"- [PREFLIGHT ERROR] {err}")
        for warn in pf.get("warnings") or []:
            lines.append(f"- [PREFLIGHT WARN] {warn}")
        return _wrap("\n".join(lines), out_struct, raw, rest_calls=8, images=cap["images"] or None)

    server.register_tool(ToolSpec(
        name="publisher_visual_snapshot",
        title="Мультимодальный визуальный снимок страницы (Desktop 1440px + Mobile 430px WebP)",
        description=(
            "Рендерит живую страницу, черновик или теневую ревизию (`revision_id`) через подписанный `/preview/` в headless Chromium "
            "на вьюпортах Desktop (`1440×900`) и Mobile (`430×932` iPhone 15 Pro Max), возвращает мультимодальные WebP-снимки (`ImageContent`) "
            "в контекст модели, проверяет горизонтальное переполнение (`scrollWidth`) и совмещает результат с `preflight`-аудитом."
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
                "viewports": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["desktop", "mobile"]},
                },
                "full_page": {"type": "boolean"},
                "selector": {"type": "string"},
            },
        },
        handler=handle_visual_snapshot,
    ))

    def _render_nav_lines(nodes: list[dict[str, Any]], depth: int = 0) -> list[str]:
        out: list[str] = []
        indent = "  " * depth
        for n in nodes:
            nav_flag = "меню✓" if n.get("in_navigation") else "скрыт-из-меню"
            pub_flag = "LIVE" if n.get("is_published") else "черновик"
            mtitle = f" (меню: «{n['menu_title']}»)" if n.get("menu_title") else ""
            out.append(
                f"{indent}- `#{n['id']}` `{n['path']}` **{n['title']}**{mtitle} "
                f"[pos=`{n.get('position', 0)}`, {nav_flag}, {pub_flag}]"
            )
            if n.get("children"):
                out.extend(_render_nav_lines(n["children"], depth + 1))
        return out

    def handle_manage_navigation(args: dict[str, Any]) -> ToolResult:
        raw_action = args.get("action")
        if not raw_action:
            if args.get("ordered_ids") or args.get("ordered_paths"):
                raw_action = "reorder"
            elif "parent_id" in args or "parent_path" in args:
                raw_action = "reparent"
            elif args.get("page_id") or args.get("path"):
                raw_action = "update"
            else:
                raw_action = "tree"
        action = str(raw_action).strip().lower()

        if action == "tree":
            payload, raw = client.get_json("/api/publisher/mcp/navigation/")
            lines = [f"Дерево навигации сайта (`всего страниц={payload.get('count', 0)}`):"]
            lines.extend(_render_nav_lines(payload.get("tree") or []))
            return _wrap("\n".join(lines), payload, raw, rest_calls=4)

        payload, raw = _post_json(client, "/api/publisher/mcp/navigation/", {**args, "action": action})
        lines = [
            f"Навигация обновлена (`action={payload.get('action')}`, изменены пути `{payload.get('changed_paths')}`):",
            *_render_nav_lines(payload.get("tree") or []),
        ]
        return _wrap("\n".join(lines), payload, raw, rest_calls=5)

    server.register_tool(ToolSpec(
        name="publisher_manage_navigation",
        title="Дерево разделов и управление навигацией сайта",
        description=(
            "Инспектирует иерархию разделов `Page` (`action='tree'`) и управляет главным меню и структурой портала: "
            "перестановка порядка (`action='reorder'`, `ordered_ids`/`ordered_paths`), настройка `menu_title` / `in_navigation` / `in_sitemaps` (`action='update'`) "
            "и перенос ветки к новому родителю (`action='reparent'`) с автоматическим каскадом URL, сохранением 301 `legacy_url` и синхронизацией `section_path` публикаций."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["tree", "reorder", "update", "reparent"]},
                "page_id": {"type": "integer"},
                "path": {"type": "string"},
                "parent_id": {"type": "integer", "description": "ID новой родительской страницы (или 0 для верхнего уровня)."},
                "parent_path": {"type": "string"},
                "ordered_ids": {"type": "array", "items": {"type": "integer"}},
                "ordered_paths": {"type": "array", "items": {"type": "string"}},
                "menu_title": {"type": "string"},
                "slug": {"type": "string"},
                "position": {"type": "integer"},
                "in_navigation": {"type": "boolean"},
                "in_sitemaps": {"type": "boolean"},
            },
        },
        handler=handle_manage_navigation,
    ))

    def handle_site_health_audit(args: dict[str, Any]) -> ToolResult:
        payload, raw = client.get_json("/api/publisher/mcp/site-health/")
        c = payload.get("counts") or {}
        lines = [
            f"Сводный Graft-аудит здоровья портала: **{str(payload.get('status', 'healthy')).upper()}** "
            f"(`health_score={payload.get('health_score')}/100`, средний GEO `{payload.get('average_geo_score')}/100`)",
            f"- Опубликовано: страниц `{c.get('live_pages', 0)}`, профилей CV `{c.get('live_persons', 0)}`, "
            f"публикаций `{c.get('live_publications', 0)}` · витрин проверено `{c.get('checked_datamarts', 0)}` · "
            f"активных форм `{c.get('active_forms', 0)}` · ожидают утверждения staged-ревизий `{c.get('pending_staged_revisions', 0)}`",
        ]
        for lg in (payload.get("low_geo_entities") or [])[:10]:
            lines.append(
                f"- [LOW GEO `{lg['geo_score']}/100`] `{lg['kind']} #{lg['id']}` **{lg['title']}** ({lg.get('url')}) — `{lg.get('missing')}`"
            )
        for dm in payload.get("datamart_issues") or []:
            lines.append(f"- [DATAMART] витрина `#{dm.get('data_mart_id')}`: `{dm.get('issue')}` (entity `#{dm.get('entity_id')}`)")
        for mi in payload.get("media_issues") or []:
            lines.append(f"- [MEDIA] `{mi}`")
        for fi in payload.get("form_issues") or []:
            lines.append(f"- [FORM ZERO-PII] форма `{fi.get('form_slug')}`: ошибок доставки=`{fi.get('undelivered_errors_count')}`")
        equiv_calls = max(10, int(c.get("live_pages", 0)) + int(c.get("live_persons", 0)) + 6)
        return _wrap("\n".join(lines), payload, raw, rest_calls=equiv_calls)

    server.register_tool(ToolSpec(
        name="publisher_site_health_audit",
        title="Сводный Graft-аудит здоровья всего сайта (GEO, витрины, медиа, формы, ревизии)",
        description=(
            "За один компактный вызов (~500 токенов вместо обхода десятков страниц) проверяет весь портал внутри СУБД: "
            "средний балл GEO и объекты с неполными капсулами, непустоту встроенных витрин `DataMart`, наличие и вес медиафайлов/портретов Filer, "
            "Zero-PII ошибки доставки форм и очередь ожидающих `staged`-ревизий."
        ),
        input_schema={"type": "object", "properties": {}},
        handler=handle_site_health_audit,
    ))

    # --- Stage 3: Event-Driven Editorial Approvals & Semantic Graph Gardener --------

    def handle_manage_approvals(args: dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or ("decide" if args.get("decision") else "list")).strip().lower()
        if action == "list":
            payload, raw = client.get_json(
                "/api/publisher/mcp/approvals/",
                params={"state": args.get("state", "staged"), "limit": args.get("limit", 25)},
            )
            cards = payload.get("results") or []
            lines = [f"Очередь приёмки ревизий (`state={payload.get('state_filter')}`, `count={len(cards)}`):"]
            for c in cards:
                ent = c.get("entity") or {}
                urls = c.get("urls") or {}
                lines.append(
                    f"- `rev_id={c['revision_id']}` [`{c['state']}`] `{ent.get('kind')} #{ent.get('id')}` "
                    f"**{ent.get('title')}** — {c.get('human_diff')}\n"
                    f"  Превью: {urls.get('preview_url')} · 1-клик приёмка: {urls.get('review_url')}"
                )
            return _wrap("\n".join(lines), payload, raw, rest_calls=max(2, len(cards)))

        payload, raw = _post_json(client, "/api/publisher/mcp/approvals/", {**args, "action": action})
        if action == "notify":
            card = payload.get("card") or {}
            urls = card.get("urls") or {}
            body = (
                f"Карточка приёмки ревизии `#{card.get('revision_id')}` сформирована "
                f"(`каналов={payload.get('channels_configured', 0)}`, `dry_run={payload.get('dry_run')}`):\n"
                f"- Доставка: `{payload.get('deliveries')}`\n"
                f"- Ссылка приёмки в 1 тап: {urls.get('review_url')}\n"
                f"- Превью: {urls.get('preview_url')}"
            )
            return _wrap(body, payload, raw, rest_calls=3)

        res = payload.get("result") or {}
        body = (
            f"Решение по ревизии `#{res.get('revision_id')}`: **{res.get('decision')}** → `{res.get('state')}` "
            f"(`{res.get('entity_kind')} #{res.get('entity_id')}`, комментарий: «{res.get('comment')}»)."
        )
        return _wrap(body, payload, raw, rest_calls=4)

    server.register_tool(ToolSpec(
        name="publisher_manage_approvals",
        title="Очередь one-tap приёмки ревизий и отправка карточек в мессенджеры",
        description=(
            "Управляет событийной приёмкой теневых ревизий (`staged`): список ожидающих/возвращённых правок с подписанными "
            "ссылками `/editorial/review/<token>/` (`action='list'`), отправка карточки согласования в Webhook / Telegram / MAX (`action='notify'`) "
            "и утверждение или возврат с комментарием (`action='decide'`, `decision='approve'|'reject'`)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "notify", "decide"]},
                "state": {"type": "string", "description": "Фильтр для list: staged (по умолчанию), rejected, applied, all."},
                "revision_id": {"type": "integer"},
                "decision": {"type": "string", "enum": ["approve", "reject"]},
                "comment": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
        handler=handle_manage_approvals,
    ))

    def handle_semantic_gardener(args: dict[str, Any]) -> ToolResult:
        wants_apply = bool(args.get("apply"))
        wants_apply_facets = bool(args.get("apply_facets"))
        if (wants_apply or wants_apply_facets) and getattr(server, "profile", "full") == "analyst":
            return ToolResult(
                text="Профиль EDW_MCP_PROFILE='analyst' работает строго в режиме чтения: параметры apply=true и apply_facets=true запрещены.",
                is_error=True,
            )
        if wants_apply:
            payload, raw = _post_json(client, "/api/publisher/mcp/gardener/", args)
            if payload.get("noop"):
                return _wrap(str(payload.get("message") or "Новых ссылок не найдено."), payload, raw, rest_calls=4)
            return _wrap(_format_block_op_result(payload), payload, raw, rest_calls=6)

        if wants_apply_facets:
            payload, raw = _post_json(client, "/api/publisher/mcp/gardener/", args)
            if payload.get("noop"):
                return _wrap(str(payload.get("message") or "Новых фасетов S1 не найдено."), payload, raw, rest_calls=4)
            added = ((payload.get("operation_detail") or {}).get("added_terms")) or []
            added_txt = ", ".join(f"`{t['slug']}` ({t['name']}, {int(round(t['confidence'] * 100))}%)" for t in added)
            if payload.get("staged") and payload.get("revision"):
                rev = payload["revision"]
                body = (
                    f"Сохранена теневая ревизия `#{rev['id']}` (`staged`, `policy=draft_only`) "
                    f"с обогащением фасетов S1 для `{payload.get('entity_kind')} #{payload.get('entity_id')}`: {added_txt}\n"
                    f"- Предпросмотр: {rev.get('preview_url')}\n"
                    f"- Приёмка в 1 клик: {rev.get('approval_review_url') or '—'}"
                )
            else:
                body = (
                    f"Применены пропущенные фасеты S1 к `{payload.get('entity_kind')} #{payload.get('entity_id')}`: {added_txt}"
                )
            return _wrap(body, payload, raw, rest_calls=6)

        payload, raw = _post_json(client, "/api/publisher/mcp/gardener/", {**args, "apply": False, "apply_facets": False})
        lines = [
            f"Семантический аудит графа и фактов (`проверено объектов={payload.get('scanned_entities', 0)}`, "
            f"`словарь сущностей={payload.get('catalog_phrases_count', 0)}`):",
            f"- Найдено неразмеченных упоминаний для `<a data-entity-ref>`: `{payload.get('total_link_suggestions', 0)}`",
            f"- Устаревших `data-entity-ref` на снятые объекты: `{len(payload.get('stale_entity_refs') or [])}`",
            f"- Расхождений числовых метрик между страницами: `{len(payload.get('metric_conflicts') or [])}`",
        ]
        fa = payload.get("s1_facet_audit") or {}
        if fa.get("enabled"):
            lines.append(
                f"- Аудит пропущенных фасетов S1 (`{fa.get('backend')}`, `min_conf={fa.get('min_confidence')}`): "
                f"проверено=`{fa.get('scanned_entities', 0)}`, найдено пропущенных терминов=`{fa.get('total_missing_terms', 0)}`"
            )
            for fopp in (fa.get("missing_facet_opportunities") or [])[:12]:
                mt_str = ", ".join(
                    f"`{t['slug']}` ({t['name']}, {int(round(t['confidence'] * 100))}%)"
                    for t in (fopp.get("missing_terms") or [])
                )
                lines.append(f"  · [MISSING FACET] `{fopp['entity_kind']} #{fopp['entity_id']}` **{fopp['entity_title']}**: {mt_str}")
        for opp in (payload.get("link_opportunities") or [])[:12]:
            hits_preview = ", ".join(
                f"«{s['matched_text']}» → `{s['target_kind']}#{s['target_entity_id']}`"
                for s in (opp.get("suggestions") or [])[:4]
            )
            lines.append(
                f"- `{opp['entity_kind']} #{opp['entity_id']}` **{opp['entity_title']}**: {hits_preview}"
            )
        for mc in payload.get("metric_conflicts") or []:
            lines.append(f"- [METRIC DRIFT] **{mc.get('label')}**: `{mc.get('observed_values')}`")
        for sr in (payload.get("stale_entity_refs") or [])[:10]:
            lines.append(
                f"- [STALE REF] `{sr['entity_kind']} #{sr['entity_id']}` блок `#{sr['block_id']}` → неактивный `entity #{sr['dead_target_entity_id']}`"
            )
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(6, int(payload.get("scanned_entities") or 1)))

    server.register_tool(ToolSpec(
        name="publisher_semantic_gardener",
        title="Семантический садовник графа: перелинковка data-entity-ref, сверка фактов и S1-фасеты",
        description=(
            "Находит в текстах неразмеченные упоминания живых персон, продуктов и публикаций EDW (вне заголовков и ссылок), "
            "проверяет целостность `data-entity-ref`, расхождения числовых метрик между страницами и (при `include_s1_facets=true`) "
            "пропущенные высокоуверенные фасеты `Term` для витрин `DataMart`; поддерживает версионированную расстановку ссылок (`apply=true`) "
            "и обогащение фасетов (`apply_facets=true`) с учётом `mcp_publish_policy`."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **_TARGET_PROPS,
                "apply": {"type": "boolean", "description": "Автоматически расставить первые упоминания как <a data-entity-ref> (по умолчанию false)."},
                "max_links": {"type": "integer", "description": "Максимум новых ссылок на объект (по умолчанию 8)."},
                "include_s1_facets": {"type": "boolean", "description": "Проверить через локальную модель S1 пропущенные фасеты Term высокой уверенности (по умолчанию false)."},
                "apply_facets": {"type": "boolean", "description": "Применить (или сохранить в staged-ревизию при draft_only) найденные S1 пропущенные фасеты на целевой сущности."},
                "s1_term_roots": {"type": "array", "items": {"type": "string"}, "description": "Опциональный список корневых веток Term для S1-проверки фасетов."},
                "s1_min_confidence": {"type": "number", "description": "Минимальный порог уверенности S1 для предложения пропущенного фасета (по умолчанию 0.85)."},
                "s1_limit": {"type": "integer", "description": "Максимум объектов за один S1-обход (по умолчанию 12, до 30)."},
            },
        },
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=handle_semantic_gardener,
    ))

    def handle_s1_classify(args: dict[str, Any]) -> ToolResult:
        payload, raw = _post_json(client, "/api/publisher/mcp/s1-classify/", args)
        rows = payload.get("results") or []
        lines = [
            f"System-One сопроцессор (`элементов={payload.get('count', 0)}`, `backend={payload.get('backend')}`, "
            f"`model={payload.get('model') or '—'}`, `суммарно={payload.get('total_latency_ms')} мс`):"
        ]
        for r in rows:
            t_str = ", ".join(f"`{t['slug']}` ({int(round(t['confidence'] * 100))}%)" for t in (r.get("accepted_terms") or [])) or "—"
            miss_str = ""
            if r.get("missing_terms"):
                m_list = ", ".join(f"`{t['slug']}`" for t in r["missing_terms"])
                miss_str = f" · не проставлены в БД: {m_list}"
            ad_str = ""
            if r.get("ad_promo_probability") is not None:
                ad_str = f" · промо=`{int(round(float(r['ad_promo_probability']) * 100))}%`"
            q_str = f" · фактология=`{r['factual_quality_score']}/2.0`" if r.get("factual_quality_score") is not None else ""
            cust_str = ""
            if r.get("custom_answers"):
                c_parts = []
                for ck, ca in r["custom_answers"].items():
                    val = ca.get("choice") if ca.get("choice") is not None else (ca.get("noul") if ca.get("noul") is not None else ca.get("score"))
                    c_parts.append(f"`{ck}={val}`")
                cust_str = " · custom: " + ", ".join(c_parts)
            lines.append(
                f"- `{r['id']}` (**{r.get('title') or r['entity_kind']}**): термины={t_str}{miss_str}{ad_str}{q_str}{cust_str}"
            )
            if r.get("erid_compliance_warning"):
                lines.append(f"  · [WARN ОРД] {r['erid_compliance_warning']}")
        empty_terms = payload.get("ontology_empty_description_terms") or []
        if empty_terms:
            hint_names = ", ".join(f"`{t['slug']}` ({t['name']})" for t in empty_terms[:6])
            lines.append(f"- Подсказка онтологии: пустое поле `description` у терминов {hint_names}.")
        return _wrap("\n".join(lines), payload, raw, rest_calls=max(4, len(rows) * 3))

    server.register_tool(ToolSpec(
        name="publisher_s1_classify",
        title="Универсальный и пакетный System-One (S1) сопроцессор классификации (Zero-PII)",
        description=(
            "Быстрый локальный System-One сопроцессор для ИИ-агента: за один вызов классифицирует до 25 объектов БД "
            "(`Page`, `Person`, `Publication`) или сырых внешних текстов/анонсов (`items`) по выбранным веткам таксономии `Term` "
            "(`open_world=true` — независимые вопросы `noul` с правом воздержания), проверяет рекламный/промо-характер (`erid`-контроль), "
            "фактологическую плотность `0..2` и отвечает на произвольные вопросы агента `custom_questions` (`choice` / `noul` / `score`)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **_TARGET_PROPS,
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "lead": {"type": "string"},
                "text": {"type": "string"},
                "items": {
                    "type": "array",
                    "description": "Пакет до 25 элементов (строки, {id, title, lead, text} или ссылки на сущности {entity_id / path / publication_id / person_slug}).",
                    "items": {},
                },
                "term_roots": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Список корневых слагов Term для классификации (по умолчанию AI.tag_roots).",
                },
                "include_taxonomy": {"type": "boolean", "description": "Классифицировать по таксономии Term (по умолчанию true)."},
                "open_world": {"type": "boolean", "description": "Независимые вопросы noul с правом воздержания 0..N терминов (по умолчанию true)."},
                "include_ad_promo": {"type": "boolean", "description": "Оценить вероятность рекламного/промо-материала P(ad_promo) (по умолчанию true)."},
                "include_quality": {"type": "boolean", "description": "Оценить фактологическую плотность 0..2 для GEO (по умолчанию true)."},
                "min_confidence": {"type": "number", "description": "Порог принятия термина 0..1 (по умолчанию 0.58)."},
                "custom_questions": {
                    "type": "object",
                    "description": "Произвольная S1-анкета агента: {ключ: {type: 'choice'|'noul'|'score', instructions: '...', criteria: ...}} (до 16 вопросов).",
                },
            },
        },
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=handle_s1_classify,
    ))

    # 36. publisher_knowledge_search (v0.2.1 Optional Hybrid RAG & Semantic Search)
    def handle_knowledge_search(args: dict[str, Any]) -> ToolResult:
        active_profile = str(getattr(server, "active_profile", "full") or "full").lower()
        action = str(args.get("action") or "search").strip().lower()
        if active_profile == "analyst" and action == "reindex":
            return ToolResult(
                text="Профиль analyst (read-only) не может запускать action='reindex'.",
                structured_content={"ok": False, "error": "analyst_read_only"},
                is_error=True,
            )
        inc_drafts = False if active_profile == "analyst" else bool(args.get("include_drafts", False))
        payload: dict[str, Any] = {
            "action": action,
            "query": args.get("query") or args.get("q") or "",
            "mode": args.get("mode") or "auto",
            "entity_kinds": args.get("entity_kinds"),
            "term_ids": args.get("term_ids"),
            "year": args.get("year"),
            "top_k": args.get("top_k", 8),
            "page": args.get("page", 1),
            "include_drafts": inc_drafts,
            "lexical_only": bool(args.get("lexical_only", False)),
            "force": bool(args.get("force", False)),
        }
        data, raw_bytes = _post_json(client, "/api/publisher/mcp/knowledge/", payload)
        if not data.get("ok"):
            return ToolResult(
                text=str(data.get("error") or "Ошибка запроса к базе знаний"),
                structured_content=data,
                is_error=True,
            )
        if action == "status":
            st = data.get("status") or {}
            body = (
                f"### Статус базы знаний (`edw_publisher.knowledge`)\n"
                f"- Режим: `{st.get('mode')}` (UI: `{st.get('public_ui_enabled')}`)\n"
                f"- Фрагментов в индексе: **{st.get('total_chunks')}** (объектов: {st.get('total_entities')})\n"
                f"- Векторов ONNX: **{st.get('vector_chunks')}** ({st.get('vector_coverage_pct')}%, "
                f"модель `{st.get('embedding_model')}`, online=`{st.get('embedder_online')}`)"
            )
            return _wrap(body, data, raw_bytes, rest_calls=2)
        if action == "reindex":
            rx = data.get("reindex") or {}
            body = (
                f"### Индекс знаний пересобран\n"
                f"- Объектов: **{rx.get('entities_indexed')}** · Фрагментов: **{rx.get('total_chunks')}** "
                f"· Векторов: **{rx.get('vector_ready_chunks')}** ({rx.get('elapsed_ms')} мс)"
            )
            return _wrap(body, data, raw_bytes, rest_calls=5)

        hits = data.get("results") or []
        lines = [
            f"### Hybrid RAG поиск (`{data.get('mode_used')}`) по запросу «{data.get('query')}» "
            f"— найдено {len(hits)} фрагментов (объектов: {data.get('total_candidates')}, {data.get('elapsed_ms')} мс)"
        ]
        cap = data.get("answer_capsule")
        if cap and cap.get("facts"):
            lines.append("\n**Ключевые факты (GEO Capsule):**")
            for f_item in cap["facts"]:
                lines.append(f"- {f_item['fact']} ([{f_item['title']}]({f_item['url']}))")
        lines.append("")
        for idx, h in enumerate(hits, start=1):
            sem_str = f" · cos={h['semantic_score']}" if h.get("semantic_score") is not None else ""
            blk_str = f" · block#{h['block_id']} ({h['block_type']})" if h.get("block_id") else f" · ({h['block_type']})"
            lines.append(
                f"{idx}. **[{h['heading_path']}]({h['url']})** (`{h['entity_kind']}#{h['entity_id']}`{blk_str}{sem_str})\n"
                f"   {h.get('snippet') or ''}"
            )
        corpus_scanned = int((data.get("index_summary") or {}).get("total_chunks") or 20)
        return _wrap("\n".join(lines), data, raw_bytes, rest_calls=max(6, min(corpus_scanned // 8, 25)))

    server.register_tool(ToolSpec(
        name="publisher_knowledge_search",
        title="Гибридный RAG-поиск по базе знаний портала (FTS + ONNX Qwen3 + RRF)",
        description=(
            "Гибридный RAG-поиск по онтологическому индексу знаний портала (`edw_publisher.knowledge`: "
            "PostgreSQL 16 FTS + локальные ONNX-эмбеддинги Qwen3-Embedding-0.6B INT8 / E5 + слияние RRF). "
            "Возвращает точные блоки `ContentBlock` (`entity_id`, `block_id`, `heading_path`, `url`, `snippet`, "
            "`key_facts`) и экстрактивную GEO-капсулу фактов за ~300–500 токенов вместо чтения десятков страниц. "
            "Поддерживает фильтрацию по типам (`page`/`publication`/`person`), фасетам `term_ids`, году `year`, "
            "поиск по черновикам (`include_drafts=true`), проверку статуса (`action='status'`) и пересборку (`action='reindex'`)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "status", "reindex"],
                    "description": "Операция: 'search' (по умолчанию), 'status' (диагностика индекса и ONNX-эмбеддера) или 'reindex' (пересборка).",
                },
                "query": {
                    "type": "string",
                    "description": "Поисковый запрос или вопрос на естественном языке (обязателен при action='search').",
                },
                "mode": {
                    "type": "string",
                    "enum": ["auto", "hybrid", "lexical"],
                    "description": "Режим поиска: 'auto' (RRF: FTS + ONNX с фолбэком), 'hybrid' или 'lexical'.",
                },
                "entity_kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["page", "publication", "person"]},
                    "description": "Фильтр по классам сущностей.",
                },
                "term_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Фильтр по ID терминов дерева таксономии EDW (включая дочерние).",
                },
                "year": {
                    "type": "integer",
                    "description": "Хронологический фильтр по году публикации (например 2026).",
                },
                "top_k": {
                    "type": "integer",
                    "description": "Максимум возвращаемых документов на страницу (1..25, по умолчанию 8).",
                },
                "page": {
                    "type": "integer",
                    "description": "Номер страницы выдачи (1..200, по умолчанию 1).",
                },
                "include_drafts": {
                    "type": "boolean",
                    "description": "Включить неопубликованные черновики (только для редакции/вебмастера; по умолчанию false).",
                },
                "lexical_only": {
                    "type": "boolean",
                    "description": "Для action='reindex': пересобрать только FTS без векторизации.",
                },
                "force": {
                    "type": "boolean",
                    "description": "Для action='reindex': принудительно пересчитать векторы всех фрагментов.",
                },
            },
        },
        handler=handle_knowledge_search,
    ))

    # --- Stage 3: Role-Scoped Tool Profiles (`EDW_MCP_PROFILE`) ---------------------
    if hasattr(server, "register_profile_tools"):
        server.register_profile_tools(
            "journalist",
            (
                "publisher_list_publications",
                "publisher_get_publication",
                "publisher_analyze_draft",
                "publisher_s1_classify",
                "publisher_knowledge_search",
                "publisher_upsert_publication",
                "publisher_attach_media",
                "publisher_render_preview",
                "publisher_transition_state",
                "publisher_get_mcp_policy",
                "publisher_patch_block",
                "publisher_insert_block",
                "publisher_preflight_check",
                "publisher_search_media",
                "publisher_manage_approvals",
            ),
        )
        server.register_profile_tools(
            "webmaster",
            (
                "publisher_list_publications",
                "publisher_get_publication",
                "publisher_analyze_draft",
                "publisher_s1_classify",
                "publisher_knowledge_search",
                "publisher_upsert_publication",
                "publisher_list_pages",
                "publisher_get_page",
                "publisher_upsert_page",
                "publisher_attach_media",
                "publisher_render_preview",
                "publisher_transition_state",
                "publisher_geo_audit",
                "publisher_crosspost_sync",
                "publisher_list_persons",
                "publisher_get_person",
                "publisher_upsert_person",
                "publisher_get_mcp_policy",
                "publisher_patch_block",
                "publisher_insert_block",
                "publisher_move_block",
                "publisher_delete_block",
                "publisher_list_revisions",
                "publisher_rollback_revision",
                "publisher_get_design_system",
                "publisher_preflight_check",
                "publisher_search_media",
                "publisher_manage_form",
                "publisher_open_studio",
                "publisher_visual_snapshot",
                "publisher_manage_navigation",
                "publisher_site_health_audit",
                "publisher_manage_approvals",
                "publisher_semantic_gardener",
                "publisher_manage_s1_models",
            ),
        )
        server.register_profile_tools(
            "analyst",
            (
                "publisher_get_mcp_policy",
                "publisher_s1_classify",
                "publisher_knowledge_search",
                "publisher_geo_audit",
                "publisher_telemetry_report",
                "publisher_list_revisions",
                "publisher_preflight_check",
                "publisher_site_health_audit",
                "publisher_semantic_gardener",
                "publisher_manage_s1_models",
            ),
        )

    # --- Turnkey Webmaster Skill Resource, Prompts Catalog & Server Instructions ----
    _skill_candidates = (
        Path(__file__).resolve().parent / "skills" / "edw-webmaster" / "SKILL.md",
        Path(__file__).resolve().parents[2] / "skills" / "edw-webmaster" / "SKILL.md",
    )
    skill_md_path = next((cand for cand in _skill_candidates if cand.is_file()), None)
    if hasattr(server, "register_resource") and skill_md_path is not None:
        server.register_resource(ResourceSpec(
            uri="publisher://skills/edw-webmaster",
            name="Навык и регламент ИИ-вебмастера edw-publisher (SKILL.md)",
            description=(
                "Коробочное руководство для ИИ-агентов по сборке типизированных страниц из 24 блоков, "
                "профилей CV, видеовитрин 9:16, теневых ревизий Shadow Drafts, one-tap приёмки /editorial/review/<token>/, "
                "семантической перелинковки data-entity-ref, диагностике public_reachability (Why-404), "
                "GEO 100/100 и мультимодальному Visual QA."
            ),
            mime_type="text/markdown",
            reader=lambda _p=skill_md_path: _p.read_text(encoding="utf-8"),
        ))

    playbooks: list[PromptSpec] = [
        PromptSpec(
            name="publisher_compose_landing_page",
            title="Собрать или модернизировать продуктовую страницу (Page)",
            description="Пошаговый рецепт сборки адаптивной продуктовой или разделовой страницы из 24 типизированных блоков с проверкой GEO 100/100 и Desktop/Mobile Visual QA.",
            arguments=[
                {"name": "target_path", "description": "URL-путь страницы (например '/sozdaem/smi/')", "required": True},
                {"name": "product_name", "description": "Название продукта или раздела", "required": True},
                {"name": "goal", "description": "Что нужно добавить или переработать", "required": False},
            ],
            renderer=lambda a: (
                f"Задача ИИ-вебмастера: собрать или обновить страницу `{a['target_path']}` (**{a['product_name']}**).\n"
                + (f"Контекст задачи: {a['goal']}\n" if a.get("goal") else "")
                + "\nВыполни строго по регламенту `edw-webmaster`:\n"
                "1. Вызови `publisher_get_mcp_policy` и `publisher_get_design_system` (используй типизированные блоки `feature_cards`, `comparison_table`, `step_timeline`, `video`, `doc_links`, `datamart_embed`, `faq`, `form_embed` вместо вёрстки сеток в `rich_text`).\n"
                f"2. Проверь текущее состояние `publisher_get_page(path='{a['target_path']}')` и доступные медиа `publisher_search_media`.\n"
                "3. Заполни `lead`, `geo_summary` и 3–5 проверяемых `key_facts`; изменения блоков вноси точечно через `publisher_patch_block` / `publisher_insert_block` / `publisher_move_block`.\n"
                "4. При необходимости свяжи упоминания продуктов и участников через `publisher_semantic_gardener` (`apply=true`).\n"
                "5. Проверь результат через `publisher_preflight_check` (`preflight_score=100/100`, `geo_score >= 95`, `errors=[]`) и `publisher_visual_snapshot` (`horizontal_overflow: false`).\n"
                "6. Перед отчётом прочитай `public_reachability`: если страница в черновике или создана `staged`-ревизия (`draft_only`), явно объясни это и передай `recommended_share_url` (`/preview/...`) и `approval_review_url` (`/editorial/review/...`)."
            ),
        ),
        PromptSpec(
            name="publisher_onboard_team_member_cv",
            title="Оформить карточку сотрудника и страницу CV (Person)",
            description="Рецепт создания или обновления профиля участника команды / эксперта с умным кадрированием портрета (focal_x/focal_y), фасетами компетенций, блоками CV и диагностикой Why-404.",
            arguments=[
                {"name": "full_name", "description": "Имя и фамилия сотрудника", "required": True},
                {"name": "position", "description": "Должность (2–4 слова)", "required": True},
                {"name": "experience_years", "description": "Целое число лет стажа в ИТ", "required": False},
            ],
            renderer=lambda a: (
                f"Задача ИИ-вебмастера: оформить профиль и страницу CV сотрудника **{a['full_name']}** ({a['position']}"
                + (f", стаж в ИТ: {a['experience_years']} лет" if a.get("experience_years") else "")
                + ").\n\nВыполни строго по регламенту `edw-webmaster`:\n"
                "1. Проверь доступные компетенции через `edw_search_terms(query='person-competency')` и группу витрины (`team`).\n"
                "2. Если есть портрет — загрузи через `publisher_attach_media` с координатами лица `focal_x` / `focal_y` (0..1); если фото ещё не согласовано — оставь `photo_file_id` пустым для фирменной монограммы.\n"
                "3. Создай/обнови метаданные через `publisher_upsert_person` (`name`, `position`, `experience_years`, `headline`, `geo_summary`, `key_facts`, `terms` включая `team` и 3–5 компетенций, `publish=true`) и наполни секции `cv_experience`, `cv_credentials`, `cv_education`.\n"
                "4. Запусти `publisher_preflight_check` (`100/100`), `publisher_visual_snapshot` и обязательно проверь `public_reachability` (`is_publicly_reachable`, `directory_visible`, `recommended_share_url`), чтобы сразу сообщить человеку: карточка уже видна анонимно или ждёт утверждения по `preview_url`."
            ),
        ),
        PromptSpec(
            name="publisher_release_news_or_case_study",
            title="Выпустить новость, статью или проектный кейс (Publication)",
            description="Рецепт подготовки публикации или кейса с S1 ИИ-предразметкой, привязкой команды проекта, проверкой ОРД/erid, GEO 100/100 и кросспостингом в VK / MAX.",
            arguments=[
                {"name": "title", "description": "Рабочий заголовок материала", "required": True},
                {"name": "layout", "description": "Целевой макет (news, article, case_study)", "required": False},
                {"name": "section_path", "description": "Путь раздела (например '/sozdaem/osk/' или '/references/')", "required": False},
            ],
            renderer=lambda a: (
                f"Задача ИИ-вебмастера: подготовить и выпустить материал **«{a['title']}»** "
                f"(макет: `{a.get('layout') or 'auto'}`, раздел: `{a.get('section_path') or '/'}`).\n\n"
                "Последовательность шагов:\n"
                "1. Создай черновик `publisher_upsert_publication` с заполненными `subtitle`, `lead`, `geo_summary`, `key_facts`, `author_ids` (для кейсов — участники «Команды проекта») и типизированными блоками (`figure`/`video`, `metrics_kpi`, `step_timeline`, `faq`, `doc_links`).\n"
                "2. Запусти `publisher_analyze_draft` (маршрутизируется в живой `S1` ONNX pull-worker при его активности) для проверки рекомендуемых рубрик EDW и шаблона вёрстки.\n"
                "3. Выполни `publisher_preflight_check` и `publisher_visual_snapshot` (Desktop + Mobile).\n"
                "4. Продвинь по маршруту `publisher_transition_state` (с учётом `mcp_publish_policy`), проверь `public_reachability` и при необходимости выполни `publisher_crosspost_sync`."
            ),
        ),
        PromptSpec(
            name="publisher_surgical_page_edit",
            title="Безопасная точечная правка живой страницы (Shadow Draft / Block Surgery)",
            description="Неразрушающее редактирование одного или нескольких блоков опубликованной страницы, кейса или профиля CV с автоматической теневой ревизией в режиме draft_only.",
            arguments=[
                {"name": "target", "description": "Путь страницы ('/sozdaem/smi/'), slug персоны ('ai') или ID публикации", "required": True},
                {"name": "change_request", "description": "Что именно требуется изменить", "required": True},
            ],
            renderer=lambda a: (
                f"Задача ИИ-вебмастера: внести точечную правку в `{a['target']}`.\n"
                f"Требуемое изменение: {a['change_request']}\n\n"
                "Правила безопасности:\n"
                "1. Получи текущую структуру блоков (`publisher_get_page` / `publisher_get_person` / `publisher_get_publication`) и политику `publisher_get_mcp_policy`.\n"
                "2. НЕ перезаписывай весь массив `blocks` через `upsert` — примени `publisher_patch_block`, `publisher_insert_block`, `publisher_move_block` или `publisher_delete_block`.\n"
                "3. Запусти `publisher_preflight_check` (передав `revision_id`, если создана `staged`-ревизия) и `publisher_visual_snapshot`.\n"
                "4. Сообщи статус из `public_reachability` и дай точную ссылку (`recommended_share_url` / `approval_review_url`)."
            ),
        ),
        PromptSpec(
            name="publisher_portal_geo_and_health_sweep",
            title="Сводный GEO, семантический граф и технический аудит здоровья портала",
            description="Экономный (~500 токенов) обход всего сайта: GEO-капсулы, витрины DataMart, тяжёлые медиафайлы, перелинковка data-entity-ref, сверка метрик, формы Zero-PII и очередь staged-ревизий.",
            arguments=[
                {"name": "auto_fix", "description": "Исправлять ли найденные недочёты GEO сразу ('true'/'false')", "required": False},
            ],
            renderer=lambda a: (
                "Задача ИИ-вебмастера: провести сводный аудит здоровья и семантического графа портала.\n"
                "1. Вызови `publisher_site_health_audit` (один компактный Graft-запрос по всей БД) и `publisher_semantic_gardener(apply=false)`.\n"
                "2. Для объектов из `low_geo_entities`, `datamart_issues`, `media_issues` и `metric_conflicts` выполни точечный `publisher_preflight_check`.\n"
                + (
                    "3. Исправь выявленные пробелы (`geo_summary`, `key_facts`, перелинковка `data-entity-ref`, сжатие тяжёлых растров в WebP) точечными вызовами и повторно сними `publisher_site_health_audit`."
                    if str(a.get("auto_fix") or "").lower() in ("1", "true", "yes", "да")
                    else "3. Сформируй приоритизированный план исправлений без раскрытия ПДн (`Zero-PII`)."
                )
            ),
        ),
    ]

    if hasattr(server, "register_prompt"):
        for pb in playbooks:
            server.register_prompt(pb)

    if hasattr(server, "register_resource"):
        def _read_prompts_catalog() -> str:
            sample_args = {
                "publisher_compose_landing_page": {"target_path": "/sozdaem/smi/", "product_name": "Платформа сетевых СМИ"},
                "publisher_onboard_team_member_cv": {"full_name": "Имя Фамилия", "position": "Ведущий инженер", "experience_years": "7"},
                "publisher_release_news_or_case_study": {"title": "Кейс внедрения портала", "layout": "case_study", "section_path": "/sozdaem/osk/"},
                "publisher_surgical_page_edit": {"target": "/sozdaem/smi/", "change_request": "Обновить блок видео или KPI"},
                "publisher_portal_geo_and_health_sweep": {"auto_fix": "false"},
            }
            items = [
                {
                    "name": pb.name,
                    "title": pb.title,
                    "description": pb.description,
                    "arguments": pb.arguments,
                    "example_playbook": pb.renderer(sample_args.get(pb.name, {})),
                }
                for pb in playbooks
            ]
            return json.dumps({"count": len(items), "playbooks": items}, ensure_ascii=False, indent=2)

        server.register_resource(ResourceSpec(
            uri="publisher://prompts/catalog",
            name="Каталог 5 редакционных плейбуков edw-publisher",
            description="Готовые пошаговые рецепты сборки страниц, CV, кейсов, хирургии блоков и сводного GEO/граф-аудита (для клиентов MCP с поддержкой resources/read).",
            mime_type="application/json",
            reader=_read_prompts_catalog,
        ))

    if hasattr(server, "append_instructions"):
        active_prof = getattr(server, "profile", "full")
        server.append_instructions(
            f"EDW Publisher + Graft MCP (`EDW_MCP_PROFILE={active_prof}`): управляемый контур ИИ-вебмастера и семантической аналитики.\n"
            "1. ПЕРВЫЙ ШАГ: перед изменением контента вызови `publisher_get_mcp_policy` (режим `allow_publish` vs `draft_only` и статус живого ONNX-воркера `s1_pull_worker`) и при сборке секций сверяйся с `publisher_get_design_system` (24 типизированных блока, включая `video` 9:16 Split Showcase с главами, `feature_cards`, `comparison_table`, `step_timeline`, `doc_links`, `datamart_embed`, `cv_*`). Не верстай многоколоночные сетки сырым HTML внутри `rich_text`.\n"
            "2. ХИРУРГИЯ БЛОКОВ: для правок существующих страниц/кейсов/CV всегда используй `publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, `publisher_delete_block` вместо перезаписи всего массива `blocks`.\n"
            "3. КОНТРОЛЬ КАЧЕСТВА И WHY-404: после правок запускай `publisher_preflight_check` (цель `100/100`) и мультимодальный `publisher_visual_snapshot` (Desktop + Mobile WebP). Всегда проверяй поле `public_reachability`: если `is_publicly_reachable=false` (например, создана `staged`-ревизия в режиме `draft_only`), явно объясни это пользователю и передай `recommended_share_url` (`/preview/<token>/`) либо карточку one-tap приёмки `/editorial/review/<token>/` через `publisher_manage_approvals`.\n"
            "4. ГИБРИДНЫЙ RAG, СЕМАНТИЧЕСКИЙ ГРАФ, S1-СОПРОЦЕССОР, РЕЕСТР МОДЕЛЕЙ И ZERO-PII: используй `publisher_knowledge_search` для быстрого (~300–500 токенов) поиска фактов, номеров свидетельств и блоков по базе знаний портала; `publisher_analyze_draft` (`publication_id` / `person_id` / `layout_id`) — для 1-клик S1-предразметки статей, компетенций сотрудников и профилей маршрутизации шаблонов вёрстки; `publisher_manage_s1_models` (`status` / `trigger_train` / `activate` / `rollback`) — для мониторинга активной версии ONNX-модели `Laya` на воркере, запуска дообучения по эталонам Gold со шлюзом `RegressionGate` и горячего переключения (`Hot-Swap < 1 с`); `publisher_s1_classify` — для пакетной классификации до 25 объектов/текстов по таксономии `Term`, ОРД/`erid`-контроля и произвольных `custom_questions` без расхода контекста LLM; `publisher_manage_form(action='simulate')` — для dry-run проверки S1-антиспама и маршрутизации форм; `publisher_semantic_gardener` — для автоперелинковки `<a data-entity-ref='ID'>`, сверки фактов и поиска пропущенных фасетов витрин (`include_s1_facets=true` / `apply_facets=true`); `edw_save_datamart(action='update', data_mart='...', active=false)` — для обратимого снятия активности с витрины без потери условий (боевые витрины `datamart_embed` защищены от удаления); `publisher_site_health_audit` — для сводного аудита портала за 1 вызов. Никогда не запрашивай сырые ПДн из форм.\n"
            "5. РЕСУРСЫ MCP: подробный регламент доступен через `publisher://skills/edw-webmaster`, схемы 24 блоков — `publisher://design-system/catalog`, 5 сценарных плейбуков — `publisher://prompts/catalog`, интерактивная студия — `ui://edw-publisher/studio.html`."
        )
