"""Batch System-One (Laya) EDW auto-tagging command for Persons, Publications, and Pages."""
from __future__ import annotations

from django.apps import apps
from django.core.management.base import BaseCommand

from edw_publisher import conf
from edw_publisher.ai import service as ai_service


class Command(BaseCommand):
    help = "Пакетная ИИ-авторазметка терминов EDW моделью Laya (System-One) для персоналий, публикаций и страниц."

    def add_arguments(self, parser):
        parser.add_argument(
            "--kind",
            choices=("person", "publication", "page", "all"),
            default="person",
            help="Тип объектов для пакетной разметки (по умолчанию: person — работники и родители).",
        )
        parser.add_argument(
            "--section-path",
            default="",
            help="Ограничить выборку разделом (например /o-nas/komanda/ или /proekty/spasibo/).",
        )
        parser.add_argument(
            "--mode",
            choices=("add", "replace"),
            default="add",
            help="add — дополнить существующие термины (по умолчанию); replace — перезаписать ИИ-ветки.",
        )
        parser.add_argument(
            "--min-confidence",
            type=float,
            default=None,
            help="Порог уверенности S1 (0.30..0.99); по умолчанию — калиброванный порог модели.",
        )
        parser.add_argument("--apply-layout", action="store_true", help="Также обновлять layout_key по маршрутизатору S1.")
        parser.add_argument("--dry-run", action="store_true", help="Показать предлагаемые термины Laya без записи в БД.")
        parser.add_argument("--workers", type=int, default=4, help="Число параллельных потоков очереди S1 (по умолчанию 4).")

    def _collect_pks(self, kind: str, section_path: str) -> list[int]:
        pks: list[int] = []
        mapping = []
        if kind in ("person", "all") and conf.get("PERSON_MODEL"):
            mapping.append(("person", apps.get_model(conf.get("PERSON_MODEL"))))
        if kind in ("publication", "all") and conf.get("PUBLICATION_MODEL"):
            mapping.append(("publication", apps.get_model(conf.get("PUBLICATION_MODEL"))))
        if kind in ("page", "all") and conf.get("PAGE_MODEL"):
            mapping.append(("page", apps.get_model(conf.get("PAGE_MODEL"))))

        for k_name, Model in mapping:
            qs = Model.objects.filter(active=True).order_by("pk")
            if k_name == "person":
                qs = qs.filter(is_service_agent=False)
            if section_path:
                if hasattr(Model, "section_path"):
                    qs = qs.filter(section_path=section_path)
                elif hasattr(Model, "path"):
                    qs = qs.filter(path__startswith=section_path)
            pks.extend(qs.values_list("pk", flat=True))
        return pks

    def handle(self, *args, **opts):
        kind = opts["kind"]
        section_path = (opts.get("section_path") or "").strip()
        pks = self._collect_pks(kind, section_path)
        if not pks:
            self.stdout.write(self.style.WARNING("[autotag_s1] Подходящие объекты не найдены."))
            return

        rep = ai_service.bulk_autotag_entities(
            pks,
            replace_branches=(opts["mode"] == "replace"),
            min_confidence=opts.get("min_confidence"),
            apply_layout=bool(opts.get("apply_layout")),
            dry_run=bool(opts.get("dry_run")),
            via="cli_autotag_s1",
            max_workers=max(1, int(opts.get("workers") or 4)),
        )

        for row in rep["per_entity"]:
            if row.get("error"):
                self.stdout.write(self.style.ERROR(f"  #{row['id']} {row['name']}: ОШИБКА {row['error']}"))
            elif row.get("added_terms"):
                self.stdout.write(
                    f"  #{row['id']} {row['name']} -> +{len(row['added_terms'])}: {', '.join(row['added_terms'])}"
                )

        prefix = "[autotag_s1 DRY-RUN]" if rep["dry_run"] else "[autotag_s1]"
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix} Завершено ({', '.join(rep['backends']) or 'S1'}): "
                f"обработано={rep['processed']}, обновлено={rep['updated_entities']}, "
                f"добавлено_терминов=+{rep['added_terms_total']}, ошибок={rep['errors']}."
            )
        )
