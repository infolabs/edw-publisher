"""Related publications with page-wide de-duplication.

Priority: in-text incuts/refs → story relations → «Читайте также» (tags GIN
overlap, topped up by ``semantic_similar``) → «Ещё в разделе».
"""
from __future__ import annotations

import logging

from django.apps import apps

from . import conf
from .editorial import REL_CHIEF, REL_EDITOR, REL_JOURNALIST, REL_OWNER

log = logging.getLogger(__name__)

STAFF_RELATIONS = {REL_OWNER, REL_JOURNALIST, REL_EDITOR, REL_CHIEF}


def publication_model():
    return apps.get_model(conf.get("PUBLICATION_MODEL"))


class ShownRegistry:
    """Page-wide set of already shown publication ids."""

    def __init__(self, *initial):
        self.ids: set[int] = {int(i) for i in initial if i}

    def add(self, *ids):
        self.ids.update(int(i) for i in ids if i)

    def take(self, items, limit):
        out = []
        for it in items:
            if it.pk in self.ids:
                continue
            out.append(it)
            self.ids.add(it.pk)
            if len(out) >= limit:
                break
        return out


def adaptive_readalso_limit(text_len: int, has_media: bool, available: int) -> int:
    """Alder `_readalso`: one card per ~400 chars of text (+media), at least 1."""
    n = max(1, text_len // 400 + (4 if has_media else 0))
    return max(1, min(n, available, 6))


def read_also(pub, registry: ShownRegistry, limit: int = 5):
    Pub = publication_model()
    base = Pub.objects.published().exclude(pk__in=registry.ids | {pub.pk})
    items = []
    if pub.tags:
        items = list(base.filter(tags__overlap=pub.tags).order_by("-published_at")[: limit * 2])
    chosen = registry.take(items, limit)
    if len(chosen) < limit:
        try:
            ranked = base.semantic_similar(similar_to=pub.pk, mode="similarity", limit=limit * 2)
            extra = [row["entity"] for row in ranked]
            chosen += registry.take(extra, limit - len(chosen))
        except Exception as exc:
            log.info("semantic_similar for read_also skipped: %s", exc)
    return chosen


def more_in_section(pub, registry: ShownRegistry, limit: int = 4):
    Pub = publication_model()
    if not pub.section_path:
        return []
    qs = (Pub.objects.published().filter(section_path=pub.section_path)
          .exclude(pk__in=registry.ids | {pub.pk}).order_by("-pinned", "-published_at")[: limit * 2])
    return registry.take(list(qs), limit)


def story_relations(pub, registry: ShownRegistry, limit: int = 6):
    """Forward EntityRelation targets that are publications, except staff roles."""
    Pub = publication_model()
    try:
        from edw.models.related import EntityRelationModel
    except ImportError:  # pragma: no cover
        return []
    rel_ids = list(
        EntityRelationModel.objects.filter(from_entity_id=pub.pk)
        .exclude(term__slug__in=STAFF_RELATIONS)
        .values_list("to_entity_id", flat=True)
    )
    if not rel_ids:
        return []
    qs = Pub.objects.published().filter(pk__in=rel_ids).order_by("-published_at")
    return registry.take(list(qs), limit)


def authors(pub):
    from .roles import person_model

    Person = person_model()
    if Person is None:
        return []
    people = pub.get_forward_related_entities(REL_JOURNALIST)
    return [p for p in people if isinstance(p, Person) and not p.is_anonymous]
