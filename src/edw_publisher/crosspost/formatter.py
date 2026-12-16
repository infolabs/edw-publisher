"""Native social/messenger post formatter from ``Publication`` + ``GEO Answer Capsule``."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ..blocks.loader import RenderedBlock, blocks_text, load_blocks
from ..seo.site import absolute


@dataclass
class FormattedPost:
    title: str
    text: str
    link_url: str
    button_label: str
    image_path: str
    erid: str
    content_hash: str


def _clean_hashtag(tag: str) -> str:
    cleaned = re.sub(r"[^\wА-Яа-яЁё0-9]+", "_", (tag or "").strip()).strip("_")
    return f"#{cleaned}" if cleaned else ""


def _primary_image_path(pub, blocks: list[RenderedBlock]) -> str:
    for b in blocks:
        if b.block_type == "figure" and b.data.get("file_id") in b.files:
            f = b.files[b.data["file_id"]]
            return getattr(getattr(f, "file", None), "path", "") or getattr(f, "url", "") or ""
        if b.block_type == "gallery" and b.data.get("items"):
            fid = b.data["items"][0].get("file_id")
            f = b.files.get(fid)
            if f:
                return getattr(getattr(f, "file", None), "path", "") or getattr(f, "url", "") or ""
    return getattr(pub, "og_image_path", "") or ""


def format_publication_post(
    pub,
    blocks: list[RenderedBlock] | None = None,
    *,
    max_body_chars: int = 900,
    button_label: str = "Читать на сайте",
) -> FormattedPost:
    """Fold a full publication into a native VK / MAX post using its GEO Answer Capsule."""
    if blocks is None:
        blocks = load_blocks([pub.pk], live_only=False).get(pub.pk, [])

    title = (pub.title or "").strip()
    summary = (getattr(pub, "geo_summary", "") or pub.lead or "").strip()
    if not summary:
        raw_body = blocks_text(blocks).strip()
        if len(raw_body) > 420:
            summary = raw_body[:417].rsplit(" ", 1)[0] + "…"
        else:
            summary = raw_body

    if len(summary) > max_body_chars:
        summary = summary[: max_body_chars - 1].rsplit(" ", 1)[0] + "…"

    lines: list[str] = [title]
    if summary and summary != title:
        lines += ["", summary]

    facts = list(getattr(pub, "key_facts", None) or [])[:4]
    if facts:
        lines.append("")
        for f in facts:
            if isinstance(f, dict):
                lbl = (f.get("label") or "").strip()
                val = (f.get("value") or "").strip()
                if lbl or val:
                    lines.append(f"• {lbl}: {val}" if (lbl and val) else f"• {lbl or val}")
            elif str(f).strip():
                lines.append(f"• {str(f).strip()}")

    raw_url = absolute(pub.get_detail_url())
    link_url = pub.with_erid_url(raw_url) if hasattr(pub, "with_erid_url") else raw_url

    hashtags = [h for h in (_clean_hashtag(t) for t in (pub.tags or [])[:5]) if h]
    if hashtags:
        lines += ["", " ".join(hashtags)]

    erid = (getattr(pub, "erid", "") or "").strip()
    if erid:
        lines += ["", f"Реклама · erid: {erid}"]

    lines += ["", f"Подробнее: {link_url}"]
    full_text = "\n".join(lines).strip()
    image_path = _primary_image_path(pub, blocks)

    digest_input = f"{title}\n{full_text}\n{link_url}\n{image_path}\n{erid}".encode("utf-8")
    content_hash = hashlib.sha256(digest_input).hexdigest()

    return FormattedPost(
        title=title,
        text=full_text,
        link_url=link_url,
        button_label=button_label,
        image_path=image_path,
        erid=erid,
        content_hash=content_hash,
    )
