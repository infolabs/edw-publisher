"""Reusable ETL reconstruction helpers for legacy Alder media portals
(``HotTag``, ``PublicationComment``, ``BlockItem.subjects``, ``Poll`` / ``EntityRelatedPoll``).

Used both by ``import_legacy_alder`` (for ``belgorodstroy.ru`` / ``belnovosti.ru``)
and by fixture-driven Stage 3 ETL verification tests.
"""
from __future__ import annotations

import html
import re
from collections import defaultdict
from typing import Any

from django.apps import apps

from . import conf
from .blocks import registry as block_registry

_TAG_TOKEN_RE = re.compile(r"(<[^>]+>)")
_OPEN_CLOSE_RE = re.compile(r"^<\s*(/?)\s*([a-zA-Z0-9]+)\b([^>]*?)(\/?)>$")
_FORBIDDEN_PARENTS = {"a", "h1", "h2", "h3", "h4", "h5", "h6", "code", "pre", "script", "style", "button"}


def apply_hottags_to_html(
    html_text: str,
    hottags: list[dict[str, Any]],
    *,
    exclude_entity_id: int | None = None,
    url_map: dict[int, str] | None = None,
) -> tuple[str, int]:
    """Convert legacy Alder ``HotTag(name, entity_id, active)`` phrases into smart
    ``<a href="..." data-entity-ref="ID" class="entity-ref">...</a>`` links.

    Guarantees:
    - Never touches HTML attributes or text inside ``<a>``, ``<h1..h6>``, ``<code>``, ``<script>``.
    - Replaces at most the first occurrence of each HotTag per article (no link spam).
    - Skips self-links (``entity_id == exclude_entity_id``) and inactive tags.
    """
    if not html_text or not hottags:
        return html_text, 0

    candidates: list[tuple[str, int, re.Pattern[str]]] = []
    seen_phrases: set[str] = set()
    for row in sorted(hottags, key=lambda r: -len((r.get("name") or r.get("phrase") or "").strip())):
        if not row.get("active", True):
            continue
        phrase = (row.get("name") or row.get("phrase") or "").strip()
        target_id = int(row.get("entity_id") or 0)
        if not phrase or not target_id or target_id == exclude_entity_id:
            continue
        norm = phrase.casefold()
        if norm in seen_phrases:
            continue
        seen_phrases.add(norm)
        pat = re.compile(
            r"(?<![\wА-Яа-яЁё])(" + re.escape(phrase) + r")(?![\wА-Яа-яЁё])",
            flags=re.IGNORECASE | re.UNICODE,
        )
        candidates.append((norm, target_id, pat))

    if not candidates:
        return html_text, 0

    urls = url_map or {}
    used: set[str] = set()
    replaced_count = 0
    stack: list[str] = []
    tokens = _TAG_TOKEN_RE.split(html_text)
    out_tokens: list[str] = []

    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("<") and tok.endswith(">"):
            m = _OPEN_CLOSE_RE.match(tok)
            if m:
                is_close, tag_name, _attrs, self_close = m.groups()
                t = tag_name.lower()
                if is_close:
                    for idx in range(len(stack) - 1, -1, -1):
                        if stack[idx] == t:
                            del stack[idx:]
                            break
                elif not self_close and t not in {"br", "img", "hr", "meta", "link", "input"}:
                    stack.append(t)
            out_tokens.append(tok)
            continue

        if any(t in _FORBIDDEN_PARENTS for t in stack):
            out_tokens.append(tok)
            continue

        # Operate on unescaped text segment while avoiding splitting newly injected <a> tags:
        segment = tok
        for norm, target_id, pat in candidates:
            if norm in used:
                continue
            # Split segment by any already-injected <a ...>...</a> in this token
            subparts = re.split(r"(<a\b[^>]*>.*?</a>)", segment, flags=re.DOTALL)
            matched_here = False
            rebuilt: list[str] = []
            for sp in subparts:
                if matched_here or sp.startswith("<a "):
                    rebuilt.append(sp)
                    continue
                m = pat.search(sp)
                if m:
                    href = html.escape(urls.get(target_id) or f"/{target_id}.html", quote=True)
                    anchor = (
                        f'<a href="{href}" data-entity-ref="{target_id}" class="entity-ref">'
                        f"{m.group(1)}</a>"
                    )
                    rebuilt.append(sp[: m.start()] + anchor + sp[m.end() :])
                    matched_here = True
                    used.add(norm)
                    replaced_count += 1
                else:
                    rebuilt.append(sp)
            segment = "".join(rebuilt)
        out_tokens.append(segment)

    return "".join(out_tokens), replaced_count


def import_blockitem_subjects(
    entity_id: int,
    blockitem_id: int,
    subject_ids: list[int],
    *,
    position: int,
    block_model=None,
    valid_entity_ids: set[int] | None = None,
    title: str = "Читайте также",
    side: str = "auto",
):
    """Materialize legacy ``BlockItem.subjects`` M2M into a ``related_incut`` ContentBlock."""
    Block = block_model or apps.get_model(conf.get("BLOCK_MODEL"))
    filtered = [
        int(sid)
        for sid in dict.fromkeys(subject_ids or [])
        if int(sid) != int(entity_id) and (valid_entity_ids is None or int(sid) in valid_entity_ids)
    ]
    if not filtered:
        return None
    data = block_registry.validate(
        "related_incut",
        {
            "publication_ids": filtered,
            "title": title,
            "side": side,
        },
    )
    return Block.objects.create(
        entity_id=entity_id,
        position=position,
        block_type="related_incut",
        data=data,
        legacy_ref=f"blocksubjects:{blockitem_id}",
    )


def import_publication_comments(
    entity_id: int,
    comments: list[dict[str, Any]],
    *,
    start_position: int = 0,
    block_model=None,
    valid_file_ids: set[int] | None = None,
    valid_person_ids: set[int] | None = None,
) -> list[Any]:
    """Materialize legacy ``PublicationComment`` rows into ``official_comment`` ContentBlocks."""
    Block = block_model or apps.get_model(conf.get("BLOCK_MODEL"))
    created: list[Any] = []
    pos = start_position
    for c in comments or []:
        text = (c.get("text") or c.get("comment") or "").strip()
        origin_name = (c.get("origin_name") or c.get("author_name") or "").strip()
        if not text or not origin_name:
            continue
        logo_id = c.get("logo_id") or c.get("image_id")
        if logo_id and valid_file_ids is not None and int(logo_id) not in valid_file_ids:
            logo_id = None
        person_id = c.get("person_id")
        if person_id and valid_person_ids is not None and int(person_id) not in valid_person_ids:
            person_id = None
        data = block_registry.validate(
            "official_comment",
            {
                "origin_name": origin_name[:255],
                "text": text[:3000],
                "origin_url": (c.get("origin_url") or c.get("url") or "").strip(),
                "logo_file_id": int(logo_id) if logo_id else None,
                "bind_to": (c.get("bind_to") or "").strip()[:500],
                "person_id": int(person_id) if person_id else None,
            },
        )
        cid = c.get("id") or pos
        blk = Block.objects.create(
            entity_id=entity_id,
            position=pos,
            block_type="official_comment",
            data=data,
            legacy_ref=f"pubcomment:{cid}",
        )
        created.append(blk)
        pos += 1
    return created


def import_legacy_polls_and_embeds(
    polls_rows: list[dict[str, Any]],
    choices_rows: list[dict[str, Any]],
    related_poll_rows: list[dict[str, Any]],
    *,
    block_model=None,
    valid_entity_ids: set[int] | None = None,
) -> dict[str, int]:
    """Import legacy Alder ``Poll`` + ``PollChoice`` + ``EntityRelatedPoll(key)`` into
    ``Poll`` / ``PollOption`` and ``poll_embed`` ContentBlocks.
    """
    poll_model_name = conf.get("POLL_MODEL")
    opt_model_name = conf.get("POLL_OPTION_MODEL")
    if not (poll_model_name and opt_model_name):
        return {"polls": 0, "options": 0, "poll_embeds": 0}

    Poll = apps.get_model(poll_model_name)
    PollOption = apps.get_model(opt_model_name)
    Block = block_model or apps.get_model(conf.get("BLOCK_MODEL"))

    choices_by_poll: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for ch in choices_rows or []:
        pid = int(ch.get("poll_id") or 0)
        if pid:
            choices_by_poll[pid].append(ch)

    legacy_to_poll: dict[int, Any] = {}
    polls_created = 0
    options_created = 0

    for row in polls_rows or []:
        leg_id = int(row["id"])
        title = (row.get("title") or row.get("question") or f"Опрос #{leg_id}").strip()[:300]
        poll_obj, was_created = Poll.objects.update_or_create(
            legacy_id=leg_id,
            defaults={
                "title": title,
                "description": (row.get("description") or "").strip(),
                "is_active": bool(row.get("active", row.get("is_active", True))),
                "allow_multiple": bool(row.get("allow_multiple", False)),
                "closes_at": row.get("closes_at"),
            },
        )
        if was_created:
            polls_created += 1
        PollOption.objects.filter(poll=poll_obj).delete()
        sorted_choices = sorted(
            choices_by_poll.get(leg_id, []),
            key=lambda r: (int(r.get("position", r.get("order", 0)) or 0), int(r.get("id") or 0)),
        )
        for idx, ch in enumerate(sorted_choices):
            txt = (ch.get("text") or ch.get("choice_text") or ch.get("title") or "").strip()[:255]
            if not txt:
                continue
            PollOption.objects.create(
                poll=poll_obj,
                text=txt,
                position=int(ch.get("position", ch.get("order", idx)) or idx),
                votes_count=max(0, int(ch.get("votes", ch.get("votes_count", 0)) or 0)),
            )
            options_created += 1
        legacy_to_poll[leg_id] = poll_obj

    embeds_created = 0
    for rel in related_poll_rows or []:
        eid = int(rel.get("entity_id") or 0)
        leg_pid = int(rel.get("poll_id") or 0)
        if not eid or eid not in (valid_entity_ids or {eid}):
            continue
        poll_obj = legacy_to_poll.get(leg_pid)
        if poll_obj is None:
            poll_obj = Poll.objects.filter(legacy_id=leg_pid).first() or Poll.objects.filter(pk=leg_pid).first()
        if poll_obj is None:
            continue
        key = str(rel.get("key") or "").strip()
        existing_blocks = list(Block.objects.filter(entity_id=eid).order_by("position", "id"))
        insert_pos = len(existing_blocks)
        if key and key not in ("0", "None"):
            for idx, b in enumerate(existing_blocks):
                if b.legacy_ref == f"blockitem:{key}":
                    insert_pos = b.position + 1
                    for tail in existing_blocks[idx + 1 :]:
                        if tail.position >= insert_pos:
                            Block.objects.filter(pk=tail.pk).update(position=tail.position + 1)
                    break
        Block.objects.create(
            entity_id=eid,
            position=insert_pos,
            block_type="poll_embed",
            data=block_registry.validate("poll_embed", {"poll_id": poll_obj.pk, "title": poll_obj.title}),
            legacy_ref=f"entitypoll:{rel.get('id') or f'{eid}:{poll_obj.pk}'}",
        )
        embeds_created += 1

    return {"polls": polls_created, "options": options_created, "poll_embeds": embeds_created}
