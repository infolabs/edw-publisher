"""Export contrastive distillation JSONL dataset and Shadow Agreement Rate metrics."""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand

from edw_publisher.ai.dataset import export_training_dataset


class Command(BaseCommand):
    help = "Экспортирует контрастный JSONL-датасет дообучения Laya и метрики Shadow Agreement Rate."

    def add_arguments(self, parser):
        parser.add_argument("--output", "-o", default="", help="Путь к выходному .jsonl файлу (иначе печать сводки).")
        parser.add_argument("--limit", type=int, default=500, help="Максимум записей.")
        parser.add_argument("--only-paired", action="store_true", help="Выгружать только трассы с парой учитель+студент или gold.")

    def handle(self, *args, **options):
        bundle = export_training_dataset(
            limit=int(options["limit"]),
            only_paired_or_gold=bool(options["only_paired"]),
        )
        summary = bundle["summary"]
        out_path = (options["output"] or "").strip()
        if out_path:
            target = Path(out_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(bundle["jsonl"] + ("\n" if bundle["jsonl"] else ""), encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Записано {len(bundle['records'])} записей в {target}"))
        self.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2))
