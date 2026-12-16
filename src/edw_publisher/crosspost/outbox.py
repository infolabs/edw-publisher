"""Transactional Outbox (`on_commit`), DataMart channel filtering and anti-echo sync."""
from __future__ import annotations

import logging
from typing import Any

import httpx
from django.apps import apps
from django.db import transaction

from .. import conf
from ..blocks.loader import load_blocks
from .formatter import format_publication_post
from .max_messenger import MaxConnector
from .vk import CrosspostError, VKConnector

log = logging.getLogger(__name__)

CHANNELS = ("vk", "max")
_TEST_TRANSPORTS: dict[str, httpx.BaseTransport | None] = {}


def set_test_transport(channel: str, transport: httpx.BaseTransport | None) -> None:
    """Inject an ``httpx.MockTransport`` for deterministic connector tests."""
    if transport is None:
        _TEST_TRANSPORTS.pop(channel, None)
    else:
        _TEST_TRANSPORTS[channel] = transport


def _sync_model():
    name = conf.get("EXTERNAL_SYNC_MODEL")
    return apps.get_model(name) if name else None


def _pub_model():
    name = conf.get("PUBLICATION_MODEL")
    return apps.get_model(name) if name else None


def enabled_channels(*, include_forced: list[str] | None = None) -> list[str]:
    cfg = conf.crosspost()
    if include_forced:
        return [c for c in include_forced if c in CHANNELS]
    if not cfg.get("enabled"):
        return []
    return [ch for ch in CHANNELS if (cfg.get(ch) or {}).get("enabled")]


def get_connector(channel: str):
    cfg = conf.crosspost()
    ch_cfg = cfg.get(channel) or {}
    transport = _TEST_TRANSPORTS.get(channel)
    if channel == "vk":
        return VKConnector(
            group_id=ch_cfg.get("group_id", ""),
            access_token=ch_cfg.get("access_token", ""),
            api_version=ch_cfg.get("api_version", "5.199"),
            dry_run=bool(ch_cfg.get("dry_run")),
            upload_cover=bool(ch_cfg.get("upload_cover", False)),
            transport=transport,
        )
    if channel == "max":
        return MaxConnector(
            chat_id=ch_cfg.get("chat_id", ""),
            access_token=ch_cfg.get("access_token", ""),
            base_url=ch_cfg.get("base_url", "https://platform-api2.max.ru"),
            ca_bundle=cfg.get("ca_bundle", ""),
            dry_run=bool(ch_cfg.get("dry_run")),
            transport=transport,
        )
    raise ValueError(f"Неизвестный канал кросспостинга: {channel}")


def should_crosspost_to_channel(pub, channel: str) -> bool:
    """Anti-echo + ``no-syndication`` + ``DataMart`` channel filter."""
    if channel not in CHANNELS:
        return False
    # 1. Anti-echo: never post back to the channel where this publication originated.
    if (getattr(pub, "origin_source", "") or "").strip().lower() == channel:
        return False
    Sync = _sync_model()
    if Sync is not None and Sync.objects.filter(entity_id=pub.pk, channel=channel, direction="in").exists():
        return False
    # 2. Respect ``no-syndication`` EDW term.
    if pub.terms.filter(slug="no-syndication", active=True).exists():
        return False
    # 3. Optional DataMart selection rule for the target channel.
    ch_cfg = (conf.crosspost(channel) or {})
    dm_slug = (ch_cfg.get("data_mart_slug") or "").strip()
    if dm_slug:
        from edw.models.data_mart import DataMartModel

        dm = DataMartModel.objects.filter(slug=dm_slug, active=True).first()
        if dm is not None and (dm.active_terms_ids or dm.active_exclude_terms_ids):
            Pub = _pub_model()
            qs = Pub.objects.filter(pk=pub.pk).semantic_filter(
                dm.active_terms_ids,
                exclude_value=dm.active_exclude_terms_ids or None,
            )
            if not qs.exists():
                return False
    return True


def schedule_outbound_sync(
    pub,
    *,
    channels: list[str] | None = None,
    immediate: bool = False,
) -> dict[str, Any]:
    """Durably enqueue outbound sync rows in the current DB transaction and dispatch via ``on_commit``."""
    Sync = _sync_model()
    if Sync is None or pub is None or not getattr(pub, "pk", None):
        return {"scheduled": [], "results": {}}

    active_chs = enabled_channels(include_forced=channels)
    if not active_chs:
        return {"scheduled": [], "results": {}}

    is_live = bool(hasattr(pub, "is_live") and pub.is_live())
    scheduled: list[str] = []

    with transaction.atomic():
        for ch in active_chs:
            existing = (
                Sync.objects.filter(entity_id=pub.pk, channel=ch, direction="out")
                .order_by("-id")
                .first()
            )
            if is_live:
                if not should_crosspost_to_channel(pub, ch):
                    continue
                if existing is None:
                    Sync.objects.create(
                        entity_id=pub.pk,
                        channel=ch,
                        direction="out",
                        sync_state="pending",
                    )
                elif existing.sync_state != "synced":
                    existing.sync_state = "pending"
                    existing.save(update_fields=["sync_state", "updated_at"])
                scheduled.append(ch)
            else:
                # Unpublish / archive / deactivate: only schedule deletion if an external post exists
                if existing is not None and existing.external_id and existing.sync_state != "deleted":
                    existing.sync_state = "pending"
                    existing.save(update_fields=["sync_state", "updated_at"])
                    scheduled.append(ch)

        if scheduled and not immediate:
            pub_id = int(pub.pk)
            chs_copy = list(scheduled)
            transaction.on_commit(lambda: process_publication_outbox(pub_id, channels=chs_copy))

    results = {}
    if scheduled and immediate:
        results = process_publication_outbox(int(pub.pk), channels=scheduled)
    return {"scheduled": scheduled, "results": results}


def process_publication_outbox(pub_id: int, *, channels: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Execute outbound ``publish`` / ``update`` / ``delete`` operations for ``pub_id``."""
    Sync = _sync_model()
    Pub = _pub_model()
    if Sync is None or Pub is None:
        return {}

    pub = Pub.objects.filter(pk=pub_id).first()
    if pub is None:
        return {}

    target_channels = enabled_channels(include_forced=channels)
    if not target_channels:
        return {}

    is_live = bool(hasattr(pub, "is_live") and pub.is_live())
    blocks = load_blocks([pub.pk], live_only=False).get(pub.pk, []) if is_live else []
    post = format_publication_post(pub, blocks) if is_live else None

    report: dict[str, dict[str, Any]] = {}
    for ch in target_channels:
        rec = (
            Sync.objects.filter(entity_id=pub.pk, channel=ch, direction="out")
            .order_by("-id")
            .first()
        )
        if is_live:
            if not should_crosspost_to_channel(pub, ch):
                report[ch] = {"action": "skipped_policy", "state": "skipped"}
                continue
            if rec is None:
                rec = Sync.objects.create(entity_id=pub.pk, channel=ch, direction="out", sync_state="pending")
            connector = get_connector(ch)
            try:
                with transaction.atomic():
                    if not rec.external_id or rec.sync_state == "deleted":
                        res = connector.publish(pub, post)
                        rec.external_id = res.external_id
                        rec.external_url = res.external_url
                        rec.synced_hash = post.content_hash
                        rec.sync_state = "synced"
                        rec.last_error = ""
                        rec.save()
                        report[ch] = {
                            "action": "published",
                            "state": "synced",
                            "external_id": rec.external_id,
                            "external_url": rec.external_url,
                        }
                    elif rec.synced_hash != post.content_hash or rec.sync_state != "synced":
                        res = connector.update(rec, pub, post)
                        rec.external_id = res.external_id
                        rec.external_url = res.external_url or rec.external_url
                        rec.synced_hash = post.content_hash
                        rec.sync_state = "synced"
                        rec.last_error = ""
                        rec.save()
                        report[ch] = {
                            "action": "updated",
                            "state": "synced",
                            "external_id": rec.external_id,
                            "external_url": rec.external_url,
                        }
                    else:
                        report[ch] = {
                            "action": "unchanged",
                            "state": "synced",
                            "external_id": rec.external_id,
                            "external_url": rec.external_url,
                        }
            except Exception as exc:
                log.warning("crosspost %s failed for pub #%s: %s", ch, pub.pk, exc)
                rec.sync_state = "failed"
                rec.last_error = str(exc)[:2000]
                rec.save(update_fields=["sync_state", "last_error", "updated_at"])
                report[ch] = {"action": "error", "state": "failed", "error": str(exc)}
        else:
            if rec is None or not rec.external_id or rec.sync_state == "deleted":
                report[ch] = {"action": "noop", "state": rec.sync_state if rec else "none"}
                continue
            connector = get_connector(ch)
            try:
                connector.delete(rec)
                rec.sync_state = "deleted"
                rec.synced_hash = ""
                rec.last_error = ""
                rec.save(update_fields=["sync_state", "synced_hash", "last_error", "updated_at"])
                report[ch] = {"action": "deleted", "state": "deleted", "external_id": rec.external_id}
            except (CrosspostError, Exception) as exc:
                log.warning("crosspost delete %s failed for pub #%s: %s", ch, pub.pk, exc)
                rec.sync_state = "failed"
                rec.last_error = str(exc)[:2000]
                rec.save(update_fields=["sync_state", "last_error", "updated_at"])
                report[ch] = {"action": "error", "state": "failed", "error": str(exc)}
    return report
