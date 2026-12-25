"""Verify `edw_publisher.knowledge` domain bridge delegates cleanly to `edw.knowledge`."""
from __future__ import annotations

from django.test import TestCase, override_settings

from edw.knowledge import conf as edw_kb_conf
from edw_publisher.apps import _publisher_edw_knowledge_settings_provider
from edw_publisher.knowledge import (
    embedders as pub_embedders,
    get_chunk_model,
    get_portal_knowledge_settings,
    indexer as pub_indexer,
    retriever as pub_retriever,
    signals as pub_signals,
)


class EdwPublisherKnowledgeBridgeTests(TestCase):
    def setUp(self):
        edw_kb_conf.register_domain_settings_provider(_publisher_edw_knowledge_settings_provider)

    def test_settings_provider_bridges_edw_publisher_knowledge_dict(self):
        with override_settings(
            EDW_KNOWLEDGE={},
            EDW_PUBLISHER={
                "KNOWLEDGE_CHUNK_MODEL": "edw_ai_test.KnowledgeChunk",
                "KNOWLEDGE": {
                    "enabled": True,
                    "mode": "lexical",
                    "public_ui": True,
                    "embedding_dim": 384,
                },
            },
        ):
            cfg = get_portal_knowledge_settings()
            self.assertTrue(cfg["enabled"])
            self.assertEqual(cfg["mode"], "lexical")
            self.assertEqual(cfg["embedding_dim"], 384)
            self.assertIsNotNone(get_chunk_model())

            status_rep = pub_indexer.get_knowledge_status()
            self.assertTrue(status_rep["enabled"])
            self.assertEqual(status_rep["mode"], "lexical")

            empty_rep = pub_retriever.search_knowledge("")
            self.assertTrue(empty_rep["ok"])
            self.assertEqual(empty_rep["total_candidates"], 0)

    def test_reexports_preserve_backward_compatible_symbols(self):
        self.assertTrue(callable(pub_embedders.pack_vector_f16))
        self.assertTrue(callable(pub_embedders.batch_cosine_scores))
        self.assertTrue(callable(pub_indexer.rebuild_knowledge_index))
        self.assertTrue(callable(pub_retriever.find_semantic_crosslink_candidates))
        self.assertTrue(callable(pub_signals.suspend_knowledge_signals))
