"""Inbound webhooks for ``VK Callback API`` and ``MAX Bot API`` -> System-One AI & EDW."""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import re
from typing import Any

from django.apps import apps
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .. import conf
from ..ai import service as ai_service
from ..blocks import registry as block_registry
from ..cache import invalidate_entity
from .outbox import schedule_outbound_sync

log = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _models():
    pub_m = conf.get("PUBLICATION_MODEL")
    blk_m = conf.get("BLOCK_MODEL")
    sync_m = conf.get("EXTERNAL_SYNC_MODEL")
    page_m = conf.get("PAGE_MODEL")
    return (
        apps.get_model(pub_m) if pub_m else None,
        apps.get_model(blk_m) if blk_m else None,
        apps.get_model(sync_m) if sync_m else None,
        apps.get_model(page_m) if page_m else None,
    )


def split_external_text(raw_text: str) -> tuple[str, str, str]:
    """Extract ``(title, lead, rich_html)`` from a raw VK/MAX post text."""
    cleaned = (raw_text or "").replace("\r\n", "\n").strip()
    if not cleaned:
        return "Внешняя публикация", "", "<p></p>"

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    first_line = paragraphs[0].splitlines()[0].strip().lstrip("#* ").strip()

    if len(first_line) <= 130 and (len(paragraphs) > 1 or "\n" in paragraphs[0]):
        title = first_line
        rest_first = "\n".join(paragraphs[0].splitlines()[1:]).strip()
        body_paras = ([rest_first] if rest_first else []) + paragraphs[1:]
    else:
        sentences = _SENTENCE_SPLIT_RE.split(first_line, maxsplit=1)
        cand = sentences[0].strip()
        if len(cand) > 140:
            cand = cand[:137].rsplit(" ", 1)[0] + "…"
        title = cand or first_line[:140]
        body_paras = paragraphs

    if not body_paras:
        body_paras = [cleaned]

    lead_source = body_paras[0].replace("\n", " ").strip()
    lead = lead_source[:360]
    html_parts = [
        "<p>" + "<br>".join(html.escape(line) for line in para.splitlines() if line.strip()) + "</p>"
        for para in body_paras
        if para.strip()
    ]
    return title[:255], lead, "".join(html_parts) or f"<p>{html.escape(title)}</p>"


def _default_inbound_section(Page) -> str:
    cfg_sec = (conf.crosspost("inbound_section_path") or "").strip()
    if cfg_sec:
        return cfg_sec if cfg_sec.endswith("/") else cfg_sec + "/"
    if Page is not None:
        news_page = Page.objects.filter(slug__in=("news", "zametki-o-nas", "novosti"), active=True).first()
        if news_page is not None:
            return news_page.path
    return "/"


def ingest_external_post(
    *,
    channel: str,
    external_id: str,
    external_url: str = "",
    raw_text: str = "",
) -> dict[str, Any]:
    """Idempotently create or update a ``Publication`` from an inbound VK/MAX post."""
    Pub, Block, Sync, Page = _models()
    if not (Pub and Block and Sync):
        raise RuntimeError("Модели кросспостинга не сконфигурированы.")

    ext_id = str(external_id or "").strip()
    if not ext_id:
        return {"action": "ignored", "reason": "empty_external_id"}

    text_hash = hashlib.sha256((raw_text or "").encode("utf-8")).hexdigest()
    existing = Sync.objects.filter(channel=channel, external_id=ext_id).first()
    if existing is not None and existing.direction == "out":
        # Anti-echo: webhook notification about our own outbound post.
        return {"action": "ignored_echo", "publication_id": existing.entity_id}

    title, lead, rich_html = split_external_text(raw_text)
    inbound_status = (conf.crosspost("inbound_default_status") or "on_editing").strip()
    if inbound_status not in ("draft", "on_editing", "on_approval", "published"):
        inbound_status = "on_editing"

    now = timezone.now()
    created = False
    with transaction.atomic():
        if existing is not None:
            pub = Pub.objects.filter(pk=existing.entity_id).first()
            if pub is None:
                return {"action": "ignored", "reason": "missing_entity"}
            if existing.synced_hash == text_hash and existing.sync_state == "synced":
                return {"action": "unchanged", "publication_id": pub.pk}
            pub.title = title
            pub.lead = lead
            pub.geo_summary = lead[:500]
            pub.active = True
            pub.archived_at = None
            pub.save()
            Block.objects.filter(entity_id=pub.pk).delete()
            Block.objects.create(
                entity_id=pub.pk,
                position=0,
                block_type="rich_text",
                data=block_registry.validate("rich_text", {"html": rich_html}),
                legacy_ref=f"{channel}:{ext_id}",
            )
            existing.synced_hash = text_hash
            existing.sync_state = "synced"
            if external_url:
                existing.external_url = external_url
            existing.save()
        else:
            created = True
            pub = Pub.objects.create(
                title=title,
                lead=lead,
                geo_summary=lead[:500],
                status=inbound_status,
                published_at=now if inbound_status == "published" else None,
                publish_at=now if inbound_status == "published" else None,
                origin_source=channel,
                section_path=_default_inbound_section(Page),
            )
            Block.objects.create(
                entity_id=pub.pk,
                position=0,
                block_type="rich_text",
                data=block_registry.validate("rich_text", {"html": rich_html}),
                legacy_ref=f"{channel}:{ext_id}",
            )
            Sync.objects.create(
                entity_id=pub.pk,
                channel=channel,
                external_id=ext_id,
                external_url=external_url,
                direction="in",
                synced_hash=text_hash,
                sync_state="synced",
            )

    # Map onto EDW terms & pick LayoutTemplate via System-One (Laya / Jev) + structural tagger
    try:
        ai_service.analyze_publication(pub, apply=True)
    except Exception as exc:
        log.warning("inbound %s AI classification warning for pub #%s: %s", channel, pub.pk, exc)

    pub.refresh_from_db()
    invalidate_entity(pub)

    # Transitive crossposting (e.g. MAX -> Site -> VK, skipping origin_source == channel)
    if pub.is_live():
        schedule_outbound_sync(pub)

    return {
        "action": "created" if created else "updated",
        "publication_id": pub.pk,
        "status": pub.status,
        "layout_key": pub.effective_layout,
    }


def remove_external_post(*, channel: str, external_id: str) -> dict[str, Any]:
    """Handle inbound post deletion from VK / MAX."""
    Pub, _Block, Sync, _Page = _models()
    if not (Pub and Sync):
        return {"action": "ignored"}
    ext_id = str(external_id or "").strip()
    existing = Sync.objects.filter(channel=channel, external_id=ext_id, direction="in").first()
    if existing is None:
        return {"action": "ignored"}
    pub = Pub.objects.filter(pk=existing.entity_id).first()
    if pub is not None:
        pub.archived_at = timezone.now()
        pub.active = False
        pub.save(update_fields=["archived_at", "active"])
        existing.sync_state = "deleted"
        existing.save(update_fields=["sync_state", "updated_at"])
        invalidate_entity(pub)
        schedule_outbound_sync(pub)
        return {"action": "deleted", "publication_id": pub.pk}
    return {"action": "ignored"}


@csrf_exempt
@require_POST
def vk_webhook(request: HttpRequest) -> HttpResponse:
    """VK Callback API endpoint (`/api/publisher/webhooks/vk/`)."""
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)

    vk_cfg = conf.crosspost("vk") or {}
    expected_secret = (vk_cfg.get("secret") or "").strip()
    if expected_secret:
        got_secret = str(payload.get("secret") or "")
        if not hmac.compare_digest(got_secret, expected_secret):
            return JsonResponse({"ok": False, "error": "invalid_secret"}, status=403)

    event_type = str(payload.get("type") or "")
    if event_type == "confirmation":
        code = str(vk_cfg.get("confirmation_code") or "")
        return HttpResponse(code, content_type="text/plain; charset=utf-8")

    obj = payload.get("object") if isinstance(payload.get("object"), dict) else {}
    group_id = abs(int(payload.get("group_id") or vk_cfg.get("group_id") or 0))

    if event_type in ("wall_post_new", "wall_post_edit"):
        if obj.get("copy_history"):
            return HttpResponse("ok", content_type="text/plain; charset=utf-8")
        post_id = obj.get("id")
        owner_id = obj.get("owner_id") or (-group_id if group_id else 0)
        text = (obj.get("text") or "").strip()
        if post_id and text:
            ext_id = f"{owner_id}_{post_id}"
            ext_url = f"https://vk.com/wall{ext_id}"
            ingest_external_post(
                channel="vk",
                external_id=ext_id,
                external_url=ext_url,
                raw_text=text,
            )

    return HttpResponse("ok", content_type="text/plain; charset=utf-8")


@csrf_exempt
@require_POST
def max_webhook(request: HttpRequest) -> JsonResponse:
    """MAX Bot API webhook endpoint (`/api/publisher/webhooks/max/`)."""
    max_cfg = conf.crosspost("max") or {}
    expected_secret = (max_cfg.get("webhook_secret") or "").strip()
    if expected_secret:
        header_secret = (
            request.headers.get("X-Max-Bot-Api-Secret")
            or request.headers.get("X-Webhook-Secret")
            or request.GET.get("secret")
            or ""
        )
        if header_secret.startswith("Bearer "):
            header_secret = header_secret[7:].strip()
        if not hmac.compare_digest(str(header_secret), expected_secret):
            return JsonResponse({"ok": False, "error": "invalid_secret"}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)

    update_type = str(payload.get("update_type") or payload.get("type") or "message_created")
    msg = payload.get("message") if isinstance(payload.get("message"), dict) else payload
    body = msg.get("body") if isinstance(msg.get("body"), dict) else msg
    mid = str(body.get("mid") or msg.get("mid") or payload.get("message_id") or "").strip()
    text = str(body.get("text") or msg.get("text") or "").strip()
    chat_id = str(
        (msg.get("recipient") or {}).get("chat_id")
        or max_cfg.get("chat_id")
        or ""
    ).strip()
    ext_url = payload.get("url") or (f"https://max.ru/chats/{chat_id}/{mid}" if (chat_id and mid) else "")

    if update_type in ("message_removed", "message_deleted") and mid:
        res = remove_external_post(channel="max", external_id=mid)
        return JsonResponse({"ok": True, **res})

    if update_type in ("message_created", "message_edited") and mid and text:
        res = ingest_external_post(
            channel="max",
            external_id=mid,
            external_url=ext_url,
            raw_text=text,
        )
        return JsonResponse({"ok": True, **res})

    return JsonResponse({"ok": True, "action": "ignored"})
