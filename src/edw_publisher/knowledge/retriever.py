"""Editorial visibility filter & delegation to `edw.knowledge.retriever`."""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.apps import apps
from django.db.models import Q, Subquery

import edw.knowledge.retriever as _core_retriever
from edw.knowledge.embedders import get_embedder as _default_get_embedder
from edw.knowledge.retriever import (
    QueryTerm,
    _build_query_term,
    _build_snippet,
    _parse_query_terms,
    find_semantic_crosslink_candidates,
    search_knowledge as _core_search_knowledge,
)

from .. import conf

get_embedder = _default_get_embedder


def search_knowledge(*args: Any, **kwargs: Any) -> dict[str, Any]:
    if get_embedder is not _default_get_embedder:
        with patch.object(_core_retriever, "get_embedder", get_embedder):
            return _core_search_knowledge(*args, **kwargs)
    return _core_search_knowledge(*args, **kwargs)


def _live_visibility_q(*, include_drafts: bool = False) -> Q:
    """Build a zero-stale-draft visibility filter over Page, Publication, and Person."""
    clauses = Q(pk__in=[])
    has_any = False

    page_model_name = conf.get("PAGE_MODEL")
    if page_model_name:
        try:
            PageModel = apps.get_model(page_model_name)
            p_qs = PageModel.objects.filter(active=True)
            if not include_drafts:
                p_qs = p_qs.filter(is_published=True, no_index=False)
            clauses |= Q(entity_kind="page", entity_id__in=Subquery(p_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    pub_model_name = conf.get("PUBLICATION_MODEL")
    if pub_model_name:
        try:
            from ..models.publication import live_q

            PubModel = apps.get_model(pub_model_name)
            pub_qs = PubModel.objects.filter(active=True)
            if not include_drafts:
                pub_qs = pub_qs.filter(live_q(), no_index=False)
            clauses |= Q(entity_kind="publication", entity_id__in=Subquery(pub_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    person_model_name = conf.get("PERSON_MODEL")
    if person_model_name:
        try:
            PersonModel = apps.get_model(person_model_name)
            per_qs = PersonModel.objects.filter(active=True, is_anonymous=False)
            if not include_drafts:
                per_qs = per_qs.filter(is_published=True, no_index=False)
            clauses |= Q(entity_kind="person", entity_id__in=Subquery(per_qs.values("pk")))
            has_any = True
        except Exception:
            pass

    return clauses if has_any else Q(pk__in=[])


def publisher_live_visibility_filter(
    base_qs: Any,
    *,
    request: Any = None,
    user: Any = None,
    include_drafts: bool = False,
) -> Any:
    return base_qs.filter(_live_visibility_q(include_drafts=include_drafts))


__all__ = [
    "QueryTerm",
    "_build_query_term",
    "_build_snippet",
    "_live_visibility_q",
    "_parse_query_terms",
    "find_semantic_crosslink_candidates",
    "get_embedder",
    "publisher_live_visibility_filter",
    "search_knowledge",
]
