"""Block-type registry: validation, sanitising, text/markdown export.

Each block type declares its JSON shape in a tiny schema DSL (no external
jsonschema dependency) and how it contributes to plain text, Markdown and the
structural tagger. Sites may register extra types with :func:`register`.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

import nh3

ALLOWED_TAGS = {
    "div", "section", "header", "footer", "article", "aside", "nav",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "br", "strong", "b", "em", "i", "u", "s", "sub", "sup", "small",
    "a", "button", "ul", "ol", "li", "dl", "dt", "dd",
    "blockquote", "table", "thead", "tbody", "tr", "th", "td", "caption",
    "code", "pre", "hr", "span", "figure", "figcaption", "img", "iframe",
}
_COMMON_ATTRS = {"class", "id", "style", "title", "role", "aria-hidden", "aria-label",
                 "itemscope", "itemtype", "itemprop"}
ALLOWED_ATTRS = {
    "*": _COMMON_ATTRS,
    "a": {"href", "target", "data-entity-ref", "data-type", "data-video-src", "data-open-feedback", "data-open-form"},
    "button": {"type", "data-open-feedback", "data-open-form"},
    "img": {"src", "alt", "width", "height", "loading"},
    "span": {"data-entity-ref"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan", "scope"},
    "iframe": {"src", "width", "height", "frameborder", "allowfullscreen", "loading"},
}

EMBED_PROVIDERS = {
    "rutube": ("rutube.ru",),
    "vk_video": ("vk.com", "vkvideo.ru", "vk.ru"),
    "youtube": ("youtube.com", "www.youtube.com", "youtu.be", "www.youtube-nocookie.com"),
    "yandex_maps": ("yandex.ru", "yandex.com"),
}

_ALL_EMBED_HOSTS = tuple(h for hosts in EMBED_PROVIDERS.values() for h in hosts)
_INLINE_IFRAME_RE = re.compile(r"<iframe\b[^>]*>.*?</iframe>", re.I | re.S)
_SRC_ATTR_RE = re.compile(r'\bsrc=["\']([^"\']+)["\']', re.I)


def _filter_untrusted_iframes(html_str: str) -> str:
    def _check(m: re.Match) -> str:
        tag = m.group(0)
        sm = _SRC_ATTR_RE.search(tag)
        if not sm:
            return ""
        host = (urlparse(sm.group(1)).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in _ALL_EMBED_HOSTS):
            return tag
        return ""

    return _INLINE_IFRAME_RE.sub(_check, html_str)


def sanitize_html(value: str) -> str:
    cleaned = nh3.clean(
        value or "",
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        url_schemes={"http", "https", "mailto", "tel"},
        link_rel="noopener",
    )
    return _filter_untrusted_iframes(cleaned)


_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_END_RE = re.compile(r"</(p|h[1-6]|li|blockquote|tr|figcaption)>", re.I)
_ENTITY_REF_ATTR_RE = re.compile(r'\bdata-entity-ref=["\'](\d+)["\']', re.I)
_ENTITY_REF_LINK_RE = re.compile(
    r'<a\b([^>]*\bdata-entity-ref=["\'](\d+)["\'][^>]*)>(.*?)</a>',
    re.I | re.S,
)


def extract_entity_ref_ids(html_str: str) -> list[int]:
    """Extract unique integer entity IDs referenced via ``data-entity-ref`` in HTML."""
    if not html_str or "data-entity-ref" not in html_str:
        return []
    seen: list[int] = []
    for raw_id in _ENTITY_REF_ATTR_RE.findall(html_str):
        pk = int(raw_id)
        if pk not in seen:
            seen.append(pk)
    return seen


def render_entity_refs(html_str: str, entities: dict[int, Any] | None = None) -> str:
    """Batch rewrite ``<a data-entity-ref="ID">`` links without BeautifulSoup.

    * Live target in ``entities`` -> canonical ``<a href="..." class="entity-ref" data-entity-ref="ID">``.
    * Unpublished / archived / missing target -> auto-unlinked ``<span class="entity-ref entity-ref--inactive" data-entity-ref="ID">``.
    """
    if not html_str or "data-entity-ref" not in html_str:
        return html_str or ""
    ent_map = entities or {}

    def _replace(m: re.Match) -> str:
        pk = int(m.group(2))
        inner = m.group(3)
        target = ent_map.get(pk)
        if target is None:
            return f'<span class="entity-ref entity-ref--inactive" data-entity-ref="{pk}">{inner}</span>'
        url_fn = getattr(target, "get_detail_url", None) or getattr(target, "get_absolute_url", None)
        href = html.escape(str(url_fn() if callable(url_fn) else "#"), quote=True)
        title_val = getattr(target, "title", "") or getattr(target, "entity_name", "") or ""
        title_attr = f' title="{html.escape(str(title_val), quote=True)}"' if title_val else ""
        return f'<a href="{href}" class="entity-ref" data-entity-ref="{pk}"{title_attr}>{inner}</a>'

    return _ENTITY_REF_LINK_RE.sub(_replace, html_str)


def html_to_text(value: str) -> str:
    text = _BLOCK_END_RE.sub("\n", value or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = html.unescape(_TAG_RE.sub("", text)).replace("\u00a0", " ")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def html_to_markdown(value: str) -> str:
    s = value or ""
    s = re.sub(r"<h2[^>]*>(.*?)</h2>", r"\n## \1\n", s, flags=re.I | re.S)
    s = re.sub(r"<h3[^>]*>(.*?)</h3>", r"\n### \1\n", s, flags=re.I | re.S)
    s = re.sub(r"<h4[^>]*>(.*?)</h4>", r"\n#### \1\n", s, flags=re.I | re.S)
    s = re.sub(r"<(strong|b)>(.*?)</\1>", r"**\2**", s, flags=re.I | re.S)
    s = re.sub(r"<(em|i)>(.*?)</\1>", r"*\2*", s, flags=re.I | re.S)
    s = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"[\2](\1)", s, flags=re.I | re.S)
    s = re.sub(r"<li[^>]*>(.*?)</li>", r"- \1\n", s, flags=re.I | re.S)
    s = re.sub(r"<blockquote[^>]*>(.*?)</blockquote>", lambda m: "\n> " + html_to_text(m.group(1)) + "\n", s,
               flags=re.I | re.S)
    return html_to_text(s)


# --- tiny schema DSL -----------------------------------------------------------

def _str(max_len: int = 10000, required: bool = False):
    def check(v, path):
        if v in (None, ""):
            if required:
                raise ValueError(f"{path}: обязательное поле")
            return ""
        if not isinstance(v, str):
            raise ValueError(f"{path}: ожидается строка")
        if len(v) > max_len:
            raise ValueError(f"{path}: длиннее {max_len} символов")
        return v
    check._meta = {"type": "string", "max_length": max_len, "required": required}
    return check


def _int(required: bool = False, minimum: int | None = None):
    def check(v, path):
        if v in (None, ""):
            if required:
                raise ValueError(f"{path}: обязательное поле")
            return None
        try:
            iv = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"{path}: ожидается целое число") from None
        if minimum is not None and iv < minimum:
            raise ValueError(f"{path}: не меньше {minimum}")
        return iv
    check._meta = {"type": "integer", "required": required, **({"minimum": minimum} if minimum is not None else {})}
    return check


def _choice(options: tuple[str, ...], default: str):
    def check(v, path):
        v = v or default
        if v not in options:
            raise ValueError(f"{path}: одно из {', '.join(options)}")
        return v
    check._meta = {"type": "string", "enum": list(options), "default": default}
    return check


def _list(item_schema: dict, max_items: int = 200, required: bool = False):
    def check(v, path):
        v = v or []
        if not isinstance(v, list):
            raise ValueError(f"{path}: ожидается список")
        if required and not v:
            raise ValueError(f"{path}: нужен хотя бы один элемент")
        if len(v) > max_items:
            raise ValueError(f"{path}: не более {max_items} элементов")
        return [_validate_obj(item_schema, it, f"{path}[{i}]") for i, it in enumerate(v)]
    check._meta = {"type": "array", "max_items": max_items, "required": required, "item_schema": item_schema}
    return check


def _int_list(max_items: int = 50):
    def check(v, path):
        v = v or []
        if not isinstance(v, list):
            raise ValueError(f"{path}: ожидается список")
        return [int(x) for x in v][:max_items]
    check._meta = {"type": "array", "items": {"type": "integer"}, "max_items": max_items}
    return check


def _str_list(max_items: int = 30, max_len: int = 500):
    def check(v, path):
        v = v or []
        if not isinstance(v, list):
            raise ValueError(f"{path}: ожидается список строк")
        out: list[str] = []
        for i, x in enumerate(v[:max_items]):
            if x in (None, ""):
                continue
            if not isinstance(x, str):
                raise ValueError(f"{path}[{i}]: ожидается строка")
            if len(x) > max_len:
                raise ValueError(f"{path}[{i}]: длиннее {max_len} символов")
            out.append(x.strip())
        return out
    check._meta = {"type": "array", "items": {"type": "string", "max_length": max_len}, "max_items": max_items}
    return check


def _bool(default: bool = True):
    def check(v, path):
        if v is None:
            return default
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() not in ("0", "false", "no", "")
        return bool(v)
    check._meta = {"type": "boolean", "default": default}
    return check


def _describe_schema_dict(schema: dict) -> dict[str, Any]:
    fields_out: dict[str, Any] = {}
    for key, fn in schema.items():
        raw_meta = dict(getattr(fn, "_meta", {"type": "any"}))
        if "item_schema" in raw_meta:
            sub = raw_meta.pop("item_schema")
            raw_meta["items"] = {"type": "object", "fields": _describe_schema_dict(sub)}
        fields_out[key] = raw_meta
    return fields_out


def _validate_obj(schema: dict, value: Any, path: str = "data") -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{path}: ожидается объект")
    unknown = set(value) - set(schema)
    if unknown:
        raise ValueError(f"{path}: неизвестные поля {sorted(unknown)}")
    return {key: check(value.get(key), f"{path}.{key}") for key, check in schema.items()}


# --- registry --------------------------------------------------------------------

@dataclass
class BlockType:
    key: str
    label: str
    schema: dict
    template: str = ""
    to_text: Callable[[dict], str] = field(default=lambda d: "")
    to_markdown: Callable[[dict], str] | None = None
    media_ids: Callable[[dict], list[int]] = field(default=lambda d: [])
    entity_ids: Callable[[dict], list[int]] = field(default=lambda d: [])
    shape_terms: tuple[str, ...] = ()
    post_validate: Callable[[dict], dict] | None = None

    def markdown(self, data: dict) -> str:
        return (self.to_markdown or self.to_text)(data)


_REGISTRY: dict[str, BlockType] = {}


def register(block_type: BlockType) -> BlockType:
    if not block_type.template:
        block_type.template = f"edw_publisher/blocks/{block_type.key}.html"
    _REGISTRY[block_type.key] = block_type
    return block_type


def get(key: str) -> BlockType:
    try:
        return _REGISTRY[key]
    except KeyError:
        raise ValueError(f"Неизвестный тип блока: {key}") from None


def all_types() -> dict[str, BlockType]:
    return dict(_REGISTRY)


def choices() -> list[tuple[str, str]]:
    return [(k, v.label) for k, v in _REGISTRY.items()]


def validate(key: str, data: Any) -> dict:
    bt = get(key)
    clean = _validate_obj(bt.schema, data or {})
    if bt.post_validate:
        clean = bt.post_validate(clean)
    return clean


def describe_block_type(bt: BlockType) -> dict[str, Any]:
    fields_desc = _describe_schema_dict(bt.schema)
    required_fields = [k for k, m in fields_desc.items() if m.get("required")]
    return {
        "block_type": bt.key,
        "label": bt.label,
        "template": bt.template,
        "shape_terms": list(bt.shape_terms),
        "required_fields": required_fields,
        "fields": fields_desc,
    }


# --- built-in types --------------------------------------------------------------

def _rich_post(d):
    d["html"] = sanitize_html(d["html"])
    return d


def _embed_post(d):
    host = (urlparse(d["url"]).hostname or "").lower()
    allowed = EMBED_PROVIDERS.get(d["provider"], ())
    if not any(host == h or host.endswith("." + h) for h in allowed):
        raise ValueError(f"data.url: домен {host or '?'} не разрешён для {d['provider']}")
    return d


_MEDIA_ITEM = {"file_id": _int(required=True), "caption": _str(500), "author": _str(255), "alt": _str(255)}
_FILE_ITEM = {"file_id": _int(required=True), "title": _str(255), "description": _str(1000)}
_KPI_ITEM = {"value": _str(40, required=True), "unit": _str(40), "label": _str(255, required=True), "note": _str(500)}
_FAQ_ITEM = {"question": _str(500, required=True), "answer": _str(5000, required=True)}

register(BlockType(
    "rich_text", "Текст", {"html": _str(200000, required=True)},
    to_text=lambda d: html_to_text(d["html"]), to_markdown=lambda d: html_to_markdown(d["html"]),
    entity_ids=lambda d: extract_entity_ref_ids(d.get("html", "")),
    post_validate=_rich_post,
))
register(BlockType(
    "markdown", "Текст (Markdown)", {"text": _str(200000, required=True)},
    to_text=lambda d: d["text"], to_markdown=lambda d: d["text"],
))
register(BlockType(
    "figure", "Изображение", {**_MEDIA_ITEM, "align": _choice(("wide", "center", "left", "right"), "center")},
    to_text=lambda d: d.get("caption") or "", to_markdown=lambda d: f"*{d['caption']}*" if d.get("caption") else "",
    media_ids=lambda d: [d["file_id"]], shape_terms=("has-figure",),
))
register(BlockType(
    "gallery", "Галерея", {"title": _str(255), "items": _list(_MEDIA_ITEM, required=True)},
    to_text=lambda d: "\n".join(i["caption"] for i in d["items"] if i.get("caption")),
    media_ids=lambda d: [i["file_id"] for i in d["items"]], shape_terms=("has-gallery",),
))
register(BlockType(
    "file_attachments", "Файлы для скачивания", {"title": _str(255), "items": _list(_FILE_ITEM, required=True)},
    to_text=lambda d: "\n".join(i.get("title") or "" for i in d["items"]),
    to_markdown=lambda d: "\n".join(f"- {i.get('title') or 'Файл'}" for i in d["items"]),
    media_ids=lambda d: [i["file_id"] for i in d["items"]], shape_terms=("has-attachments",),
))
register(BlockType(
    "embed", "Видео / карта", {
        "provider": _choice(tuple(EMBED_PROVIDERS), "rutube"), "url": _str(1000, required=True),
        "title": _str(255), "caption": _str(500),
    },
    to_text=lambda d: d.get("title") or "", to_markdown=lambda d: f"[{d.get('title') or 'Видео'}]({d['url']})",
    shape_terms=("has-video",), post_validate=_embed_post,
))
register(BlockType(
    "metrics_kpi", "Ключевые показатели", {"title": _str(255), "items": _list(_KPI_ITEM, max_items=12, required=True)},
    to_text=lambda d: "\n".join(f"{i['label']}: {i['value']} {i.get('unit') or ''}".strip() for i in d["items"]),
    to_markdown=lambda d: "\n".join(f"- **{i['label']}:** {i['value']} {i.get('unit') or ''}".rstrip()
                                    for i in d["items"]),
    shape_terms=("has-metrics-kpi",),
))
register(BlockType(
    "callout", "Акцентная врезка", {
        "style": _choice(("info", "accent", "warning", "quote"), "info"), "title": _str(255),
        "text": _str(5000, required=True),
    },
    to_text=lambda d: f"{d.get('title') or ''}\n{d['text']}".strip(),
    to_markdown=lambda d: "> " + (f"**{d['title']}** " if d.get("title") else "") + d["text"],
))
register(BlockType(
    "datamart_embed", "Витрина данных", {
        "data_mart_id": _int(required=True), "title": _str(255), "limit": _int(minimum=1),
        "view": _choice(("tile", "list"), "tile"), "ordering": _str(64),
        "template_name": _choice(("data_mart", "data_mart_no_tree", "related", "ssr_list"), "data_mart"),
        "show_tree": _bool(True),
        "grid_class": _str(120),
    },
    shape_terms=("has-datamart",),
))
register(BlockType(
    "faq", "Вопросы и ответы", {"title": _str(255), "items": _list(_FAQ_ITEM, max_items=30, required=True)},
    to_text=lambda d: "\n".join(f"{i['question']}\n{i['answer']}" for i in d["items"]),
    to_markdown=lambda d: "\n\n".join(f"**{i['question']}**\n\n{i['answer']}" for i in d["items"]),
    shape_terms=("has-faq",),
))
register(BlockType(
    "lead_form", "Форма обратной связи", {"title": _str(255), "text": _str(2000), "button": _str(60)},
))
register(BlockType(
    "related_incut", "Врезка «Читайте также»", {
        "publication_ids": _int_list(6), "side": _choice(("auto", "left", "right", "inline"), "auto"),
        "title": _str(255),
    },
    entity_ids=lambda d: d["publication_ids"],
))
register(BlockType(
    "official_comment", "Официальный комментарий", {
        "origin_name": _str(255, required=True), "text": _str(3000, required=True), "origin_url": _str(500),
        "logo_file_id": _int(), "bind_to": _str(2000), "person_id": _int(),
    },
    to_text=lambda d: f"{d['origin_name']}: {d['text']}",
    to_markdown=lambda d: f"> **{d['origin_name']}:** {d['text']}",
    media_ids=lambda d: [d["logo_file_id"]] if d.get("logo_file_id") else [],
    entity_ids=lambda d: [d["person_id"]] if d.get("person_id") else [],
))
register(BlockType(
    "expert_quote", "Цитата эксперта", {
        "text": _str(3000, required=True), "person_id": _int(), "name": _str(255), "position": _str(255),
    },
    to_text=lambda d: d["text"],
    to_markdown=lambda d: f"> {d['text']}" + (f"\n> — {d['name']}" if d.get("name") else ""),
    entity_ids=lambda d: [d["person_id"]] if d.get("person_id") else [],
))
register(BlockType(
    "poll_embed", "Опрос", {"poll_id": _int(required=True), "title": _str(255)},
    shape_terms=("has-poll",),
))
register(BlockType(
    "form_embed", "Форма (Дизайнер форм)", {"form_slug": _str(80, required=True), "title": _str(255)},
))

_CV_EXP_ITEM = {
    "period": _str(120, required=True),
    "role": _str(255, required=True),
    "organization": _str(255),
    "summary": _str(3000),
    "highlights": _str_list(15, max_len=500),
    "project_entity_id": _int(),
    "project_url": _str(500),
    "project_label": _str(255),
}
_CV_CRED_ITEM = {
    "kind": _choice(("software_registry", "rospatent_evm", "patent", "certificate", "award"), "rospatent_evm"),
    "title": _str(400, required=True),
    "number": _str(120),
    "issuer": _str(255),
    "year": _str(32),
    "role": _str(160),
    "url": _str(500),
    "file_id": _int(),
}
_CV_EDU_ITEM = {
    "kind": _choice(("education", "publication", "course"), "education"),
    "title": _str(400, required=True),
    "organization": _str(255),
    "year": _str(40),
    "details": _str(1500),
    "url": _str(500),
}

register(BlockType(
    "cv_experience",
    "CV: Опыт и ключевые роли в проектах",
    {"title": _str(255), "items": _list(_CV_EXP_ITEM, max_items=30, required=True)},
    to_text=lambda d: "\n".join(
        f"{it['period']} — {it['role']} ({it.get('organization') or ''}): {it.get('summary') or ''} "
        + "; ".join(it.get("highlights") or [])
        for it in d["items"]
    ).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "## Опыт и роли в проектах\n\n")
        + "\n\n".join(
            f"### {it['role']}"
            + (f" — {it['organization']}" if it.get("organization") else "")
            + f" ({it['period']})\n"
            + (f"{it['summary']}\n" if it.get("summary") else "")
            + "\n".join(f"- {h}" for h in (it.get("highlights") or []))
            for it in d["items"]
        )
    ).strip(),
    entity_ids=lambda d: [it["project_entity_id"] for it in d["items"] if it.get("project_entity_id")],
))

register(BlockType(
    "cv_credentials",
    "CV: Патенты, свидетельства Реестра ПО и сертификаты",
    {"title": _str(255), "items": _list(_CV_CRED_ITEM, max_items=40, required=True)},
    to_text=lambda d: "\n".join(
        f"{it['title']} ({it.get('number') or ''}, {it.get('issuer') or ''}, {it.get('year') or ''})"
        for it in d["items"]
    ).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "## Патенты, свидетельства ЭВМ / Реестра ПО и сертификаты\n\n")
        + "\n".join(
            f"- **{it['title']}**"
            + (f" — {it['number']}" if it.get("number") else "")
            + (f" ({it['issuer']}" + (f", {it['year']}" if it.get("year") else "") + ")" if it.get("issuer") else (f" ({it['year']})" if it.get("year") else ""))
            + (f" · *{it['role']}*" if it.get("role") else "")
            for it in d["items"]
        )
    ).strip(),
    media_ids=lambda d: [it["file_id"] for it in d["items"] if it.get("file_id")],
))

register(BlockType(
    "cv_education",
    "CV: Образование и научные публикации",
    {"title": _str(255), "items": _list(_CV_EDU_ITEM, max_items=30, required=True)},
    to_text=lambda d: "\n".join(
        f"{it['title']} — {it.get('organization') or ''} ({it.get('year') or ''}) {it.get('details') or ''}"
        for it in d["items"]
    ).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "## Образование и научные публикации\n\n")
        + "\n".join(
            f"- **{it['title']}**"
            + (f" — {it['organization']}" if it.get("organization") else "")
            + (f" ({it['year']})" if it.get("year") else "")
            + (f": {it['details']}" if it.get("details") else "")
            for it in d["items"]
        )
    ).strip(),
))

# --- composite design-system section blocks (Stage 1 AI-Native Page Studio) ------

_FEATURE_CARD_ITEM = {
    "badge": _str(120),
    "icon": _str(60),
    "title": _str(255, required=True),
    "text": _str(3000, required=True),
    "tags": _str_list(10, max_len=80),
    "url": _str(500),
    "link_label": _str(120),
}
_TABLE_ROW_ITEM = {
    "cells": _str_list(12, max_len=1000),
    "highlight": _bool(False),
}
_TIMELINE_STEP_ITEM = {
    "step": _str(40),
    "badge": _str(120),
    "title": _str(255, required=True),
    "text": _str(3000, required=True),
}
_DOC_LINK_ITEM = {
    "title": _str(255, required=True),
    "url": _str(500),
    "file_id": _int(),
    "icon": _str(60),
    "badge": _str(120),
}


def _comparison_table_post(d: dict) -> dict:
    headers = d.get("headers") or []
    if not headers:
        raise ValueError("data.headers: укажите хотя бы один столбец таблицы")
    col_cnt = len(headers)
    for idx, row in enumerate(d.get("rows") or []):
        cells = row.get("cells") or []
        if not cells:
            raise ValueError(f"data.rows[{idx}].cells: строка таблицы не может быть пустой")
        if len(cells) < col_cnt:
            row["cells"] = cells + [""] * (col_cnt - len(cells))
        elif len(cells) > col_cnt:
            row["cells"] = cells[:col_cnt]
    return d


def _comparison_table_md(d: dict) -> str:
    headers = [h.replace("|", "\\|") for h in (d.get("headers") or [])]
    lines: list[str] = []
    if d.get("title"):
        lines += [f"## {d['title']}", ""]
    if headers:
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for row in d.get("rows") or []:
            cells = [str(c).replace("|", "\\|").replace("\n", " ") for c in (row.get("cells") or [])]
            lines.append("| " + " | ".join(cells) + " |")
    if d.get("caption"):
        lines += ["", f"*{d['caption']}*"]
    return "\n".join(lines).strip()


register(BlockType(
    "feature_cards",
    "Секция: Сетка карточек преимуществ",
    {
        "title": _str(255),
        "subtitle": _str(1000),
        "columns": _choice(("2", "3", "4"), "3"),
        "items": _list(_FEATURE_CARD_ITEM, max_items=24, required=True),
    },
    to_text=lambda d: "\n".join(
        f"{it['title']}: {it['text']}" for it in d["items"]
    ).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "")
        + (f"{d['subtitle']}\n\n" if d.get("subtitle") else "")
        + "\n\n".join(
            f"### {it['title']}"
            + (f" ({it['badge']})" if it.get("badge") else "")
            + f"\n{it['text']}"
            + (f"\n- Теги: {', '.join(it['tags'])}" if it.get("tags") else "")
            + (f"\n- [{it.get('link_label') or 'Подробнее'}]({it['url']})" if it.get("url") else "")
            for it in d["items"]
        )
    ).strip(),
    shape_terms=("has-feature-cards",),
))

register(BlockType(
    "comparison_table",
    "Секция: Сравнительная таблица",
    {
        "title": _str(255),
        "caption": _str(500),
        "headers": _str_list(12, max_len=160),
        "rows": _list(_TABLE_ROW_ITEM, max_items=60, required=True),
    },
    to_text=lambda d: (
        (f"{d.get('title') or ''}\n" if d.get("title") else "")
        + " | ".join(d.get("headers") or []) + "\n"
        + "\n".join(" | ".join(r.get("cells") or []) for r in (d.get("rows") or []))
    ).strip(),
    to_markdown=_comparison_table_md,
    shape_terms=("has-comparison-table",),
    post_validate=_comparison_table_post,
))

register(BlockType(
    "step_timeline",
    "Секция: Этапы и процесс",
    {
        "title": _str(255),
        "subtitle": _str(1000),
        "items": _list(_TIMELINE_STEP_ITEM, max_items=24, required=True),
    },
    to_text=lambda d: "\n".join(
        f"{it.get('step') or idx + 1}. {it['title']}: {it['text']}"
        for idx, it in enumerate(d["items"])
    ).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "")
        + (f"{d['subtitle']}\n\n" if d.get("subtitle") else "")
        + "\n".join(
            f"{idx + 1}. **{it['title']}**"
            + (f" [{it['badge']}]" if it.get("badge") else "")
            + f" — {it['text']}"
            for idx, it in enumerate(d["items"])
        )
    ).strip(),
    shape_terms=("has-timeline",),
))

register(BlockType(
    "doc_links",
    "Секция: Документы, репозитории и ссылки",
    {
        "title": _str(255),
        "text": _str(1000),
        "items": _list(_DOC_LINK_ITEM, max_items=24, required=True),
    },
    to_text=lambda d: "\n".join(it["title"] for it in d["items"]).strip(),
    to_markdown=lambda d: (
        (f"## {d['title']}\n\n" if d.get("title") else "")
        + (f"{d['text']}\n\n" if d.get("text") else "")
        + "\n".join(
            (f"- [{it['title']}]({it['url']})" if it.get("url") else f"- {it['title']}")
            + (f" ({it['badge']})" if it.get("badge") else "")
            for it in d["items"]
        )
    ).strip(),
    media_ids=lambda d: [it["file_id"] for it in d["items"] if it.get("file_id")],
    shape_terms=("has-doc-links",),
))
