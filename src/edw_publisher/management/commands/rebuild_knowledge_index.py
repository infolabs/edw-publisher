"""Management command: ``python manage.py rebuild_knowledge_index``."""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from edw_publisher.knowledge.indexer import rebuild_knowledge_index


class Command(BaseCommand):
    help = "Rebuild the edw_publisher.knowledge Hybrid RAG index (PostgreSQL FTS + optional ONNX embeddings)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--lexical-only",
            action="store_true",
            help="Skip ONNX vector generation and build PostgreSQL FTS chunks only.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Recompute dense embeddings even when chunk SHA-256 hashes have not changed.",
        )
        parser.add_argument(
            "--kind",
            action="append",
            dest="kinds",
            choices=("page", "publication", "person"),
            help="Restrict indexing to specific entity kinds (can be specified multiple times).",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=2,
            help="Embedding batch size (default: 2 to bound CPU ONNX arena memory).",
        )

    def handle(self, *args, **options) -> None:
        stats = rebuild_knowledge_index(
            entity_kinds=options.get("kinds") or None,
            embed=not bool(options.get("lexical_only")),
            force=bool(options.get("force")),
            batch_size=int(options.get("batch_size") or 8),
        )
        self.stdout.write(json.dumps(stats, ensure_ascii=False, indent=2))
