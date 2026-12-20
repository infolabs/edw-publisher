"""Drain Redis hourly request telemetry buckets into PostgreSQL ``TelemetryRollup``."""
from __future__ import annotations

from django.core.management.base import BaseCommand

from edw_publisher.telemetry import rollup_to_db


class Command(BaseCommand):
    help = "Агрегировать накопленные в Redis часовые срезы телеметрии в таблицу TelemetryRollup PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument(
            "--no-prune",
            action="store_true",
            help="Не удалять записи старше retention_days.",
        )

    def handle(self, *args, **options):
        stats = rollup_to_db(flush_local=True, prune=not options["no_prune"])
        self.stdout.write(
            self.style.SUCCESS(
                "Телеметрия агрегирована: "
                f"создано={stats.get('created', 0)}, "
                f"обновлено={stats.get('updated', 0)}, "
                f"запросов={stats.get('hits_rolled_up', 0)}, "
                f"служебных_пропущено={stats.get('ignored', 0)}, "
                f"очищено_истёкших={stats.get('expired_cleaned', 0)}, "
                f"удалено_старых={stats.get('pruned_old_rows', 0)}"
            )
        )
