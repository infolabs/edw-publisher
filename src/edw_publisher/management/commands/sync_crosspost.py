"""Management command ``sync_crosspost``: process pending/failed Outbox rows or sync a publication."""
from __future__ import annotations

import json

from django.apps import apps
from django.core.management.base import BaseCommand

from ... import conf
from ...crosspost.outbox import CHANNELS, process_publication_outbox


class Command(BaseCommand):
    help = "Синхронизирует исходящий Outbox кросспостинга (VK / MAX) или конкретную публикацию."

    def add_arguments(self, parser):
        parser.add_argument("--publication-id", type=int, default=0, help="ID конкретной публикации")
        parser.add_argument(
            "--channels",
            default="",
            help="Каналы через запятую (vk,max). По умолчанию — включённые в EDW_PUBLISHER['CROSSPOST'].",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Повторить также записи в статусе failed.",
        )

    def handle(self, *args, **opts):
        Sync = apps.get_model(conf.get("EXTERNAL_SYNC_MODEL"))
        chs = [c.strip() for c in (opts["channels"] or "").split(",") if c.strip() in CHANNELS] or None

        if opts["publication_id"]:
            pub_ids = [int(opts["publication_id"])]
        else:
            states = ["pending", "failed"] if opts["retry_failed"] else ["pending"]
            qs = Sync.objects.filter(direction="out", sync_state__in=states)
            if chs:
                qs = qs.filter(channel__in=chs)
            pub_ids = sorted(set(qs.values_list("entity_id", flat=True)))

        summary = {}
        for pid in pub_ids:
            summary[str(pid)] = process_publication_outbox(pid, channels=chs)

        self.stdout.write(json.dumps({"processed": len(pub_ids), "results": summary}, ensure_ascii=False, indent=2))
