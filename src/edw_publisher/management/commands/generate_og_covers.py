"""Pre-generate branded 1200x630 OG social covers for publications and section pages."""
from __future__ import annotations

from django.apps import apps
from django.core.management.base import BaseCommand

from edw_publisher import conf
from edw_publisher.seo.og import ensure_og_cover, ensure_page_og_cover


class Command(BaseCommand):
    help = "Генерирует брендированные OG-обложки (1200x630) для публикаций и опорных страниц (Page)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Перерисовать обложки даже если файл уже существует.")
        parser.add_argument("--all", action="store_true", help="Включить черновики (по умолчанию все активные записи).")
        parser.add_argument("--pages-only", action="store_true", help="Сгенерировать только для опорных страниц (Page).")
        parser.add_argument("--pubs-only", action="store_true", help="Сгенерировать только для публикаций.")

    def handle(self, *args, **options):
        force = bool(options["force"])
        include_all = bool(options["all"])
        pub_count = 0
        page_count = 0

        if not options["pages_only"] and conf.get("PUBLICATION_MODEL"):
            Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
            qs = Pub.objects.all() if include_all else Pub.objects.filter(active=True)
            for pub in qs.order_by("id"):
                if ensure_og_cover(pub, force=force):
                    pub_count += 1

        if not options["pubs_only"] and conf.get("PAGE_MODEL"):
            Page = apps.get_model(conf.get("PAGE_MODEL"))
            p_qs = Page.objects.all() if include_all else Page.objects.filter(active=True, is_published=True)
            for page in p_qs.order_by("id"):
                if ensure_page_og_cover(page, force=force):
                    page_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Сгенерировано / проверено OG-обложек: публикации={pub_count}, опорные страницы={page_count}."
            )
        )
