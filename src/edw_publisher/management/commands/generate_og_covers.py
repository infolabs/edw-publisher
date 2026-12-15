"""Pre-generate branded 1200x630 OG social covers for publications."""
from __future__ import annotations

from django.apps import apps
from django.core.management.base import BaseCommand

from edw_publisher import conf
from edw_publisher.seo.og import ensure_og_cover


class Command(BaseCommand):
    help = "Генерирует брендированные OG-обложки (1200x630 PNG) для публикаций."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Перерисовать обложки даже если файл уже существует.")
        parser.add_argument("--all", action="store_true", help="Включить черновики (по умолчанию все активные статьи).")

    def handle(self, *args, **options):
        Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
        qs = Pub.objects.all() if options["all"] else Pub.objects.filter(active=True)
        count = 0
        for pub in qs.order_by("id"):
            url = ensure_og_cover(pub, force=bool(options["force"]))
            if url:
                count += 1
        self.stdout.write(self.style.SUCCESS(f"Сгенерировано / проверено OG-обложек: {count}."))
