"""Ontology-grounded block chunker for Page, Publication, and Person entities.

Extracts clean prose, headings, anchors, verifiable GEO ``key_facts``, publication
year, and active EDW ``Term`` IDs without HTML noise or FormSubmission PII.
"""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from typing import Any

from ..blocks import registry as block_registry

_HEADING_SPLIT_RE = re.compile(r"<h([2-4])\b[^>]*>(.*?)</h\1>", re.I | re.S)
_BLOCK_BREAK_RE = re.compile(r"</(?:p|li|tr|blockquote|div|section|article|figcaption)>|<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")

# UI-only interactive blocks whose chrome must not pollute knowledge chunks.
_SKIP_BLOCK_TYPES = {"form_embed", "lead_form", "poll_embed", "datamart_embed"}

# Internal EDW system term prefixes excluded from human-facing keyword headers.
_SYSTEM_TERM_PREFIXES = (
    "entity",
    "added-year",
    "added-month",
    "added-day",
    "publication_wrapper",
    "system-flags",
)


@dataclass
class ChunkSpec:
    entity_id: int
    entity_kind: str
    block_id: int | None
    block_type: str
    chunk_index: int
    title: str
    heading_path: str
    url: str
    published_year: int | None
    term_ids: list[int] = field(default_factory=list)
    key_facts: list[str] = field(default_factory=list)
    content: str = ""
    content_hash: str = ""


def strip_html_clean(raw: str) -> str:
    if not raw:
        return ""
    s = _BLOCK_BREAK_RE.sub("\n", raw)
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = _WS_RE.sub(" ", s)
    lines = [ln.strip() for ln in s.splitlines()]
    s = "\n".join(ln for ln in lines if ln)
    return _MULTI_NL_RE.sub("\n\n", s).strip()


def _normalize_key_facts(raw_facts: Any) -> list[str]:
    out: list[str] = []
    if not raw_facts:
        return out
    if isinstance(raw_facts, list):
        for item in raw_facts[:16]:
            if isinstance(item, str) and item.strip():
                out.append(item.strip()[:300])
            elif isinstance(item, dict):
                lbl = str(item.get("label") or item.get("name") or item.get("key") or "").strip()
                val = str(item.get("value") or item.get("text") or "").strip()
                if lbl and val:
                    out.append(f"{lbl}: {val}"[:300])
                elif val or lbl:
                    out.append((val or lbl)[:300])
    return out


def _compute_hash(title: str, heading_path: str, content: str) -> str:
    h = hashlib.sha256()
    h.update(title.encode("utf-8"))
    h.update(b"\n")
    h.update(heading_path.encode("utf-8"))
    h.update(b"\n")
    h.update(content.encode("utf-8"))
    return h.hexdigest()


def _split_long_text(text: str, max_chars: int = 1100, overlap_chars: int = 120) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}|\n", clean) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf.strip())
                buf = ""
            start = 0
            step = max(max_chars - overlap_chars, 200)
            while start < len(para):
                piece = para[start : start + max_chars].strip()
                if piece:
                    chunks.append(piece)
                start += step
            continue

        candidate = f"{buf}\n{para}".strip() if buf else para
        if len(candidate) <= max_chars:
            buf = candidate
        else:
            if buf:
                chunks.append(buf.strip())
                tail = buf[-overlap_chars:].strip() if overlap_chars > 0 else ""
                buf = f"{tail}\n{para}".strip() if tail and len(tail) + len(para) + 1 <= max_chars else para
            else:
                buf = para
    if buf:
        chunks.append(buf.strip())
    return chunks


def _extract_entity_terms(entity: Any) -> tuple[list[int], list[str]]:
    term_ids: list[int] = []
    term_names: list[str] = []
    if not getattr(entity, "pk", None) or not hasattr(entity, "terms"):
        return term_ids, term_names
    try:
        for t in entity.terms.all():
            if not getattr(t, "active", True):
                continue
            tid = int(t.pk)
            if tid not in term_ids:
                term_ids.append(tid)
            tpath = str(getattr(t, "path", "") or getattr(t, "slug", "") or "")
            tslug = str(getattr(t, "slug", "") or "")
            if tslug.startswith("has-") or any(tpath.startswith(p) for p in _SYSTEM_TERM_PREFIXES):
                continue
            tname = str(getattr(t, "name", "") or "").strip()
            if tname and tname not in term_names:
                term_names.append(tname)
    except Exception:
        pass
    return term_ids, term_names


def _entity_url(real: Any) -> str:
    for attr in ("get_detail_url", "get_absolute_url"):
        fn = getattr(real, attr, None)
        if callable(fn):
            try:
                val = str(fn() or "").strip()
                if val:
                    return val
            except Exception:
                pass
    path = str(getattr(real, "path", "") or "").strip()
    return path or "/"


def _entity_published_year(real: Any, kind: str) -> int | None:
    if kind == "publication":
        dt = (
            getattr(real, "published_at", None)
            or getattr(real, "publish_at", None)
            or getattr(real, "created_at", None)
        )
        if dt is not None and hasattr(dt, "year"):
            return int(dt.year)
    return None


def _extract_rich_text_sections(base_title: str, html_str: str) -> list[tuple[str, str]]:
    """Split ``rich_text`` HTML by ``<h2>..<h4>`` headings so each section carries its heading_path."""
    if not html_str:
        return []
    matches = list(_HEADING_SPLIT_RE.finditer(html_str))
    if not matches:
        txt = strip_html_clean(html_str)
        return [(base_title, txt)] if txt else []

    sections: list[tuple[str, str]] = []
    pre = strip_html_clean(html_str[: matches[0].start()])
    if pre:
        sections.append((base_title, pre))

    for idx, m in enumerate(matches):
        h_text = strip_html_clean(m.group(2))
        end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(html_str)
        body_text = strip_html_clean(html_str[m.end() : end_pos])
        sec_path = f"{base_title} → {h_text}" if h_text else base_title
        combined = f"{h_text}\n{body_text}".strip() if h_text else body_text
        if combined:
            sections.append((sec_path[:500], combined))
    return sections


def _extract_block_sections(base_title: str, block: Any) -> tuple[list[tuple[str, str]], list[str], str]:
    """Return ``([(heading_path, text), ...], block_facts, anchor)`` for a ContentBlock."""
    btype = str(getattr(block, "block_type", "") or "").strip()
    if not btype or btype in _SKIP_BLOCK_TYPES:
        return [], [], ""
    data = getattr(block, "data", None) or {}
    if not isinstance(data, dict):
        return [], [], ""

    anchor = str(data.get("anchor") or "").strip().lstrip("#")
    b_title = strip_html_clean(str(data.get("title") or ""))
    heading_path = f"{base_title} → {b_title}"[:500] if b_title else base_title
    facts: list[str] = []

    if btype == "rich_text":
        return _extract_rich_text_sections(base_title, str(data.get("html") or "")), facts, anchor

    if btype == "faq":
        lines: list[str] = []
        if b_title:
            lines.append(b_title)
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            q = strip_html_clean(str(it.get("question") or ""))
            a = strip_html_clean(str(it.get("answer") or ""))
            if q and a:
                lines.append(f"Вопрос: {q}\nОтвет: {a}")
                facts.append(f"{q} — {a}"[:300])
        txt = "\n\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts[:8], anchor

    if btype == "metrics_kpi":
        lines = [b_title] if b_title else []
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            val = str(it.get("value") or "").strip()
            unit = str(it.get("unit") or "").strip()
            lbl = str(it.get("label") or "").strip()
            note = str(it.get("note") or "").strip()
            full_val = f"{val} {unit}".strip()
            if lbl and full_val:
                entry = f"{lbl}: {full_val}" + (f" ({note})" if note else "")
                lines.append(entry)
                facts.append(f"{lbl}: {full_val}"[:300])
        txt = "\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts[:10], anchor

    if btype == "comparison_table":
        headers = [strip_html_clean(str(h)) for h in (data.get("headers") or []) if h]
        lines = [b_title] if b_title else []
        if data.get("caption"):
            lines.append(strip_html_clean(str(data["caption"])))
        for row in (data.get("rows") or []):
            cells = [strip_html_clean(str(c)) for c in ((row or {}).get("cells") or [])]
            if not any(cells):
                continue
            if headers and len(headers) == len(cells):
                lines.append(" · ".join(f"{h}: {c}" for h, c in zip(headers, cells) if c))
            else:
                lines.append(" · ".join(c for c in cells if c))
        txt = "\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts, anchor

    if btype in ("feature_cards", "step_timeline"):
        lines = [b_title] if b_title else []
        if data.get("subtitle"):
            lines.append(strip_html_clean(str(data["subtitle"])))
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            t = strip_html_clean(str(it.get("title") or ""))
            tx = strip_html_clean(str(it.get("text") or ""))
            tags = ", ".join(str(x) for x in (it.get("tags") or []) if x)
            piece = " — ".join(p for p in (t, tx) if p)
            if tags:
                piece = f"{piece} ({tags})"
            if piece:
                lines.append(piece)
        txt = "\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts, anchor

    if btype == "cv_experience":
        lines = [b_title or "Опыт работы и проекты"]
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            head = " · ".join(
                p for p in (
                    str(it.get("period") or "").strip(),
                    str(it.get("role") or "").strip(),
                    str(it.get("organization") or "").strip(),
                ) if p
            )
            summ = strip_html_clean(str(it.get("summary") or ""))
            hls = "; ".join(strip_html_clean(str(h)) for h in (it.get("highlights") or []) if h)
            row_txt = "\n".join(p for p in (head, summ, hls) if p)
            if row_txt:
                lines.append(row_txt)
        txt = "\n\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts, anchor

    if btype in ("cv_credentials", "cv_education"):
        default_lbl = "Свидетельства, патенты и реестр ПО" if btype == "cv_credentials" else "Образование и публикации"
        lines = [b_title or default_lbl]
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            t = strip_html_clean(str(it.get("title") or ""))
            num = str(it.get("number") or "").strip()
            issuer = str(it.get("issuer") or it.get("organization") or "").strip()
            yr = str(it.get("year") or "").strip()
            det = strip_html_clean(str(it.get("details") or it.get("role") or ""))
            meta = ", ".join(p for p in (f"№ {num}" if num else "", issuer, yr, det) if p)
            entry = f"{t} ({meta})" if (t and meta) else (t or meta)
            if entry:
                lines.append(entry)
                if btype == "cv_credentials":
                    facts.append(entry[:300])
        txt = "\n".join(lines).strip()
        return ([(heading_path, txt)] if txt else []), facts[:10], anchor

    # Fallback to block registry's clean text extractor
    try:
        bt = block_registry.get(btype)
        clean_data = block_registry.validate(btype, data)
        raw_txt = strip_html_clean(bt.to_text(clean_data))
    except Exception:
        raw_txt = strip_html_clean(str(data.get("text") or data.get("title") or ""))

    return ([(heading_path, raw_txt)] if raw_txt else []), facts, anchor


def build_entity_chunks(
    entity: Any,
    *,
    blocks: list[Any] | None = None,
    max_chunk_chars: int = 1100,
    overlap_chars: int = 120,
) -> list[ChunkSpec]:
    """Compile an entity (`Page`, `Publication`, `Person`) and its `ContentBlock`s into chunks."""
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    kind = real._meta.model_name.lower()
    if kind not in ("page", "publication", "person"):
        return []
    if kind == "person" and getattr(real, "is_anonymous", False):
        return []

    title = strip_html_clean(
        str(getattr(real, "title", "") or getattr(real, "name", "") or f"#{real.pk}")
    )[:300]
    base_url = _entity_url(real)
    pub_year = _entity_published_year(real, kind)
    term_ids, term_names = _extract_entity_terms(real)
    entity_facts = _normalize_key_facts(getattr(real, "key_facts", None))

    # 1. Header / Overview / GEO Capsule chunk (chunk_index = 0)
    header_parts: list[str] = [title]
    if kind == "person":
        pos_parts = [
            str(getattr(real, "position", "") or "").strip(),
            str(getattr(real, "headline", "") or "").strip(),
        ]
        exp_years = getattr(real, "experience_years", None)
        if exp_years:
            pos_parts.append(f"Стаж в ИТ: {exp_years} лет")
        pos_line = " · ".join(p for p in pos_parts if p)
        if pos_line:
            header_parts.append(pos_line)
        for fld in ("bio", "geo_summary"):
            val = strip_html_clean(str(getattr(real, fld, "") or ""))
            if val and val not in header_parts:
                header_parts.append(val)
    else:
        sub = strip_html_clean(str(getattr(real, "subtitle", "") or ""))
        if sub:
            header_parts.append(sub)
        for fld in ("lead", "geo_summary", "meta_description"):
            val = strip_html_clean(str(getattr(real, fld, "") or ""))
            if val and val not in header_parts:
                header_parts.append(val)
        tags = getattr(real, "tags", None) or []
        if tags:
            header_parts.append("Теги: " + ", ".join(str(t) for t in tags if t))

    if term_names:
        header_parts.append("Рубрики и компетенции: " + ", ".join(term_names[:20]))
    if entity_facts:
        header_parts.append("Ключевые факты:\n" + "\n".join(f"- {f}" for f in entity_facts))

    specs: list[ChunkSpec] = []
    idx = 0
    header_text = "\n".join(p for p in header_parts if p).strip()
    for piece in _split_long_text(header_text, max_chars=max_chunk_chars, overlap_chars=overlap_chars):
        specs.append(
            ChunkSpec(
                entity_id=int(real.pk),
                entity_kind=kind,
                block_id=None,
                block_type="header",
                chunk_index=idx,
                title=title,
                heading_path=title,
                url=base_url,
                published_year=pub_year,
                term_ids=term_ids,
                key_facts=entity_facts[:8],
                content=piece,
                content_hash=_compute_hash(title, title, piece),
            )
        )
        idx += 1

    # 2. Typed ContentBlock chunks
    if blocks is None:
        try:
            blocks = list(real.content_blocks.all().order_by("position", "id"))
        except Exception:
            blocks = []

    for blk in blocks:
        sections, blk_facts, anchor = _extract_block_sections(title, blk)
        blk_url = f"{base_url}#{anchor}" if anchor and "#" not in base_url else base_url
        merged_facts = blk_facts if blk_facts else entity_facts[:4]
        for sec_heading, sec_text in sections:
            # Prefix chunk text with entity title context if not already present, improving dense embedding recall
            contextualized = (
                sec_text
                if title.lower() in sec_text[:160].lower()
                else f"{sec_heading}\n{sec_text}"
            )
            for piece in _split_long_text(contextualized, max_chars=max_chunk_chars, overlap_chars=overlap_chars):
                if len(piece) < 16:
                    continue
                specs.append(
                    ChunkSpec(
                        entity_id=int(real.pk),
                        entity_kind=kind,
                        block_id=int(blk.pk) if getattr(blk, "pk", None) else None,
                        block_type=str(blk.block_type),
                        chunk_index=idx,
                        title=title,
                        heading_path=sec_heading[:500],
                        url=blk_url[:500],
                        published_year=pub_year,
                        term_ids=term_ids,
                        key_facts=merged_facts[:8],
                        content=piece,
                        content_hash=_compute_hash(title, sec_heading[:500], piece),
                    )
                )
                idx += 1

    return specs
