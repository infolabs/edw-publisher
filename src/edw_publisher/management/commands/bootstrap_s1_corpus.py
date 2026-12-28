"""Bootstrap a Zero-PII System-One training dataset from published editorial archives."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from django.core.management.base import BaseCommand

from edw_publisher.ai.dataset import export_published_corpus_dataset


class Command(BaseCommand):
    help = (
        "Экспортирует Zero-PII датасет System-One (JSONL) напрямую из опубликованного архива "
        "Publication с автофильтрацией календарных/системных фасетов EDW и обогащением описаний рубрик из Page."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            default="-",
            help="Путь к выходному JSONL-файлу (или '-' для вывода в stdout).",
        )
        parser.add_argument(
            "--tag-roots",
            default="",
            help="Список корней Term через запятую (по умолчанию — автообнаружение смысловых осей без Год/Месяц/День).",
        )
        parser.add_argument("--limit", type=int, default=5000)
        parser.add_argument("--max-neg-noul", type=int, default=4)
        parser.add_argument("--track", default="editorial_full")
        parser.add_argument("--entity-id-offset", type=int, default=0)
        parser.add_argument(
            "--no-top-rubric-choice",
            action="store_true",
            help="Не добавлять сводный choice-вопрос по верхнеуровневым рубрикам OR-дерева.",
        )
        parser.add_argument(
            "--seed-traces",
            action="store_true",
            help="Идемпотентно создать эталонные записи AIDecisionTrace для опубликованных статей без трасс.",
        )

    def handle(self, *args, **options):
        raw_roots = str(options.get("tag_roots") or "").strip()
        root_refs = [s.strip() for s in raw_roots.split(",") if s.strip()] if raw_roots else None

        bundle = export_published_corpus_dataset(
            root_refs=root_refs,
            limit=int(options["limit"]),
            max_neg_noul_per_doc=int(options["max_neg_noul"]),
            include_top_rubric_choice=not bool(options["no_top_rubric_choice"]),
            track=str(options["track"]),
            entity_id_offset=int(options["entity_id_offset"]),
            seed_traces=bool(options["seed_traces"]),
        )

        out_target = str(options["output"]).strip()
        if out_target == "-":
            sys.stdout.write(bundle["jsonl"] + ("\n" if bundle["jsonl"] else ""))
        else:
            out_path = Path(out_target)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(bundle["jsonl"] + ("\n" if bundle["jsonl"] else ""), encoding="utf-8")
            self.stderr.write(
                self.style.SUCCESS(
                    f"bootstrap_s1_corpus: exported {bundle['summary']['exported_records']} records "
                    f"({bundle['summary']['total_question_items']} question items) -> {out_path}"
                )
            )
            self.stderr.write(json.dumps(bundle["summary"], ensure_ascii=False))
