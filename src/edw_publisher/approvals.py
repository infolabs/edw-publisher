"""Stage 3: Event-Driven Editorial Approval Loop (One-Tap Review & Messenger Webhooks).

Whenever an AI webmaster operating under ``draft_only`` creates a ``staged``
Shadow Draft revision, this module:
1. Mints a time-bounded cryptographic 1-tap review token (``/editorial/review/<token>/``);
2. Builds a structured approval card payload (entity title, diff summary, preview URL,
   1-tap approve/reject review URL);
3. Dispatches outbound notifications to configured Generic Webhook (DSH / Matrix / Slack),
   Telegram Bot API (inline keyboard buttons), and MAX Bot API channels without
   requiring editors to log into Django Admin on a mobile phone.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from typing import Any

import httpx
from django.core import signing
from django.utils import timezone

from . import conf, editorial, revisions
from .seo.site import absolute

log = logging.getLogger(__name__)


def approvals_config() -> dict[str, Any]:
    cfg = conf.get("APPROVALS") or {}
    # Allow zero-code environment variable overrides for operational deployments
    env_wh = os.environ.get("EDW_APPROVAL_WEBHOOK_URL", "").strip()
    if env_wh:
        cfg["webhook_url"] = env_wh
    env_wh_sec = os.environ.get("EDW_APPROVAL_WEBHOOK_SECRET", "").strip()
    if env_wh_sec:
        cfg["webhook_secret"] = env_wh_sec

    tg = dict(cfg.get("telegram") or {})
    if os.environ.get("EDW_APPROVAL_TELEGRAM_BOT_TOKEN"):
        tg["bot_token"] = os.environ["EDW_APPROVAL_TELEGRAM_BOT_TOKEN"].strip()
        tg["enabled"] = True
    if os.environ.get("EDW_APPROVAL_TELEGRAM_CHAT_ID"):
        tg["chat_id"] = os.environ["EDW_APPROVAL_TELEGRAM_CHAT_ID"].strip()
    cfg["telegram"] = tg

    mx = dict(cfg.get("max") or {})
    if os.environ.get("EDW_APPROVAL_MAX_ACCESS_TOKEN"):
        mx["access_token"] = os.environ["EDW_APPROVAL_MAX_ACCESS_TOKEN"].strip()
        mx["enabled"] = True
    if os.environ.get("EDW_APPROVAL_MAX_CHAT_ID"):
        mx["chat_id"] = os.environ["EDW_APPROVAL_MAX_CHAT_ID"].strip()
    cfg["max"] = mx
    return cfg


def approval_token(revision) -> str:
    cfg = approvals_config()
    salt = str(cfg.get("salt") or "edw-publisher-approval-v1")
    return signing.dumps(
        {
            "rev_id": int(revision.pk),
            "entity_id": int(revision.entity_id),
            "entity_kind": str(revision.entity_kind),
            "rev_num": int(revision.revision_number),
        },
        salt=salt,
    )


def verify_approval_token(token: str) -> dict[str, Any]:
    cfg = approvals_config()
    salt = str(cfg.get("salt") or "edw-publisher-approval-v1")
    max_age = int(cfg.get("max_age_seconds") or (7 * 24 * 3600))
    data = signing.loads(token, salt=salt, max_age=max_age)
    if not isinstance(data, dict) or "rev_id" not in data:
        raise signing.BadSignature("Некорректный токен ревизии.")
    return data


def approval_review_path(revision) -> str:
    return f"/editorial/review/{approval_token(revision)}/"


def approval_review_url(revision, request=None) -> str:
    return absolute(approval_review_path(revision), request)


def entity_display_title(entity) -> str:
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    return (
        getattr(real, "title", "")
        or getattr(real, "name", "")
        or getattr(real, "entity_name", "")
        or f"#{getattr(real, 'pk', '?')}"
    )


def entity_public_path(kind: str, entity) -> str:
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    if kind == "page":
        return getattr(real, "path", "/") or "/"
    if hasattr(real, "get_detail_url"):
        return real.get_detail_url()
    return "/"


def build_approval_card(revision, request=None) -> dict[str, Any]:
    kind, real = revisions.resolve_real_entity(revision.entity)
    title = entity_display_title(real)
    pub_url = absolute(entity_public_path(kind, real), request)
    prev_url = absolute(revisions.revision_preview_url(revision), request)
    prev_md_url = absolute(revisions.revision_preview_markdown_url(revision), request)
    rev_url = approval_review_url(revision, request)
    diff = revision.diff_summary or {}
    changed_fields = diff.get("changed_fields") or []
    changed_pos = diff.get("changed_block_positions") or []

    diff_parts: list[str] = []
    if changed_fields:
        diff_parts.append("поля: " + ", ".join(str(f) for f in changed_fields[:8]))
    if changed_pos:
        diff_parts.append(f"блоки #{', #'.join(str(p) for p in changed_pos[:8])} (всего {diff.get('new_blocks_count', 0)})")
    if diff.get("terms_changed"):
        diff_parts.append("обновлены термины EDW")
    human_diff = "; ".join(diff_parts) if diff_parts else "точечное обновление контента"

    text_summary = (
        f"📝 Новая теневая ревизия #{revision.pk} (Rev #{revision.revision_number})\n"
        f"Объект: [{kind}] {title} (#{real.pk})\n"
        f"Операция: {revision.operation} ({revision.actor_name}, via={revision.via})\n"
        f"Изменения: {human_diff}\n"
        + (f"Комментарий: {revision.comment}\n" if revision.comment else "")
        + f"Превью: {prev_url}\n"
        + f"Утвердить / вернуть в 1 тап: {rev_url}"
    )
    return {
        "event": "publisher.revision.staged",
        "timestamp": timezone.now().isoformat(),
        "revision_id": revision.pk,
        "revision_number": revision.revision_number,
        "state": revision.state,
        "operation": revision.operation,
        "actor_name": revision.actor_name,
        "via": revision.via,
        "comment": revision.comment,
        "entity": {
            "id": real.pk,
            "kind": kind,
            "title": title,
            "public_url": pub_url,
        },
        "diff_summary": diff,
        "human_diff": human_diff,
        "urls": {
            "preview_url": prev_url,
            "preview_markdown_url": prev_md_url,
            "review_url": rev_url,
        },
        "text": text_summary,
    }


def dispatch_approval_notification(
    revision,
    *,
    request=None,
    dry_run: bool | None = None,
) -> dict[str, Any]:
    """Send 1-tap approval card to configured Webhook, Telegram, and/or MAX channels."""
    cfg = approvals_config()
    card = build_approval_card(revision, request=request)
    is_dry = bool(cfg.get("dry_run")) if dry_run is None else bool(dry_run)
    deliveries: list[dict[str, Any]] = []

    if not cfg.get("enabled", True):
        return {"enabled": False, "dry_run": is_dry, "card": card, "deliveries": deliveries}

    # 1. Generic signed JSON webhook (DSH / Matrix / Slack / n8n)
    wh_url = str(cfg.get("webhook_url") or "").strip()
    if wh_url:
        raw_body = json.dumps(card, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "edw-publisher-approvals/0.1",
            "X-EDW-Event": "publisher.revision.staged",
        }
        secret = str(cfg.get("webhook_secret") or "").strip()
        if secret:
            sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
            headers["X-EDW-Signature-256"] = f"sha256={sig}"
        if is_dry:
            deliveries.append({"channel": "webhook", "status": "dry_run", "target": wh_url})
        else:
            try:
                resp = httpx.post(wh_url, content=raw_body, headers=headers, timeout=8.0)
                deliveries.append({
                    "channel": "webhook",
                    "status": "sent" if resp.status_code < 300 else "http_error",
                    "http_status": resp.status_code,
                })
            except Exception as exc:
                log.warning("Approval webhook delivery failed: %s", exc)
                deliveries.append({"channel": "webhook", "status": "error", "error": str(exc)[:300]})

    # 2. Telegram Bot API with inline preview & 1-tap review buttons
    tg = cfg.get("telegram") or {}
    if tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id"):
        tg_api = str(tg.get("api_base") or "https://api.telegram.org").rstrip("/")
        tg_url = f"{tg_api}/bot{tg['bot_token']}/sendMessage"
        tg_payload = {
            "chat_id": tg["chat_id"],
            "text": card["text"],
            "disable_web_page_preview": False,
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "👁 Открыть превью", "url": card["urls"]["preview_url"]},
                    {"text": "✅ Утвердить / Отклонить", "url": card["urls"]["review_url"]},
                ]],
            },
        }
        if is_dry:
            deliveries.append({"channel": "telegram", "status": "dry_run", "chat_id": str(tg["chat_id"])})
        else:
            try:
                resp = httpx.post(tg_url, json=tg_payload, timeout=8.0)
                deliveries.append({
                    "channel": "telegram",
                    "status": "sent" if resp.status_code < 300 else "http_error",
                    "http_status": resp.status_code,
                })
            except Exception as exc:
                log.warning("Approval Telegram delivery failed: %s", exc)
                deliveries.append({"channel": "telegram", "status": "error", "error": str(exc)[:300]})

    # 3. MAX Bot API notification
    mx = cfg.get("max") or {}
    if mx.get("enabled") and mx.get("access_token") and mx.get("chat_id"):
        mx_base = str(mx.get("base_url") or "https://platform-api2.max.ru").rstrip("/")
        mx_url = f"{mx_base}/messages?chat_id={mx['chat_id']}"
        mx_payload = {"text": card["text"]}
        if is_dry:
            deliveries.append({"channel": "max", "status": "dry_run", "chat_id": str(mx["chat_id"])})
        else:
            try:
                resp = httpx.post(
                    mx_url,
                    json=mx_payload,
                    headers={"Authorization": str(mx["access_token"])},
                    timeout=8.0,
                )
                deliveries.append({
                    "channel": "max",
                    "status": "sent" if resp.status_code < 300 else "http_error",
                    "http_status": resp.status_code,
                })
            except Exception as exc:
                log.warning("Approval MAX delivery failed: %s", exc)
                deliveries.append({"channel": "max", "status": "error", "error": str(exc)[:300]})

    return {
        "enabled": True,
        "dry_run": is_dry,
        "channels_configured": len(deliveries),
        "deliveries": deliveries,
        "card": card,
    }


def apply_approval_decision(
    revision,
    *,
    decision: str,
    comment: str = "",
    user=None,
    via: str = "1tap",
) -> dict[str, Any]:
    """Execute atomic ``approve`` or ``reject`` decision on a ``staged`` revision."""
    act = str(decision or "").strip().lower()
    if act not in ("approve", "reject"):
        raise ValueError("Параметр 'decision' должен быть 'approve' или 'reject'.")
    if revision.state != "staged":
        raise ValueError(f"Ревизия #{revision.pk} уже обработана (текущий статус: '{revision.state}').")

    kind, real = revisions.resolve_real_entity(revision.entity)
    clean_comment = (comment or "").strip()[:500]

    if act == "approve":
        note = clean_comment or f"Утверждена теневая ревизия #{revision.pk} (Rev #{revision.revision_number})"
        updated_entity, applied_rev = revisions.apply_snapshot_to_entity(
            real,
            revision.snapshot,
            user=user,
            via=via,
            operation="approve_staged",
            comment=note,
            source_revision=revision,
        )
        return {
            "decision": "approve",
            "revision_id": revision.pk,
            "state": applied_rev.state if applied_rev is not None else "applied",
            "entity_kind": kind,
            "entity_id": updated_entity.pk,
            "comment": note,
        }

    # Reject / return to AI webmaster with editorial feedback
    note = clean_comment or "Возвращено редактором на доработку"
    revision.state = "rejected"
    revision.comment = note
    revision.save(update_fields=["state", "comment"])
    editorial.log_event(
        real,
        user,
        "reject_staged",
        kind,
        "rejected",
        comment=note,
        via=via[:10],
        changed_fields={"revision_id": revision.pk, "revision_number": revision.revision_number},
    )
    return {
        "decision": "reject",
        "revision_id": revision.pk,
        "state": "rejected",
        "entity_kind": kind,
        "entity_id": real.pk,
        "comment": note,
    }
