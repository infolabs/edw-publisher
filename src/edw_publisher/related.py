"""Related publications with 4-level page-wide de-duplication and PG16 FTS smart-link search.

Priority order in ``ShownRegistry``:
1. In-text ``related_incut`` blocks and ``<a data-entity-ref="ID">`` smart links;
2. ``story_relations`` (explicit ``EntityRelation`` links except staff roles);
3. ``read_also`` (GIN ``tags && ...`` overlap, topped up by ``semantic_similar``);
4. ``related_datamart_sections`` (explicit/subjective ``EntityRelatedDataMart``)
   falling back to ``more_in_section``.
"""
from __future__ import annotations

import html
import logging
from typing import Any

from django.apps import apps
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db.models import Q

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


def read_also(pub, registry: ShownRegistry, limit: int = 5, *, exclude_promo: bool = False):
    Pub = publication_model()
    base = Pub.objects.published().exclude(pk__in=registry.ids | {pub.pk})
    if exclude_promo:
        base = base.filter(erid="")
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


def related_datamart_sections(pub, registry: ShownRegistry, per_mart: int = 4) -> list[dict[str, Any]]:
    """Explicit & subjective ``EntityRelatedDataMart`` blocks attached to ``pub``."""
    Pub = publication_model()
    try:
        from edw.models.related import EntityRelatedDataMartModel
    except ImportError:  # pragma: no cover
        return []

    links = list(
        EntityRelatedDataMartModel.objects.filter(entity_id=pub.pk, data_mart__active=True)
        .select_related("data_mart")
        .order_by("id")
    )
    if not links:
        return []

    sections: list[dict[str, Any]] = []
    for link in links:
        dm = link.data_mart
        qs = Pub.objects.published().exclude(pk__in=registry.ids | {pub.pk})
        if dm.active_terms_ids or dm.active_exclude_terms_ids:
            qs = qs.semantic_filter(
                dm.active_terms_ids,
                exclude_value=dm.active_exclude_terms_ids or None,
            )
        # Subjective DataMart support: if DataMartRelation exists with empty fixed subjects,
        # bind the current publication as subject over those relation terms.
        rel_mgr = getattr(dm, "relations", None)
        if rel_mgr is not None:
            subj_rel_term_ids = [
                r.term_id for r in rel_mgr.all() if not r.subjects.exists()
            ]
            if subj_rel_term_ids:
                qs = qs.filter(
                    Q(forward_relations__to_entity_id=pub.pk, forward_relations__term_id__in=subj_rel_term_ids)
                    | Q(backward_relations__from_entity_id=pub.pk, backward_relations__term_id__in=subj_rel_term_ids)
                ).distinct()
        picked = registry.take(list(qs.order_by("-pinned", "-published_at")[: per_mart * 2]), per_mart)
        if picked:
            sections.append({
                "data_mart": dm,
                "title": dm.name,
                "items": picked,
            })
    return sections


def more_in_section(pub, registry: ShownRegistry, limit: int = 4):
    Pub = publication_model()
    if not pub.section_path:
        return []
    qs = (Pub.objects.published().filter(section_path=pub.section_path)
          .exclude(pk__in=registry.ids | {pub.pk}).order_by("-pinned", "-published_at")[: limit * 2])
    return registry.take(list(qs), limit)


def story_relations(pub, registry: ShownRegistry, limit: int = 6):
    """Both forward and backward EntityRelation publications (except staff roles)."""
    Pub = publication_model()
    try:
        from edw.models.related import EntityRelationModel
    except ImportError:  # pragma: no cover
        return []
    fwd_ids = list(
        EntityRelationModel.objects.filter(from_entity_id=pub.pk)
        .exclude(term__slug__in=STAFF_RELATIONS)
        .values_list("to_entity_id", flat=True)
    )
    bwd_ids = list(
        EntityRelationModel.objects.filter(to_entity_id=pub.pk)
        .exclude(term__slug__in=STAFF_RELATIONS)
        .values_list("from_entity_id", flat=True)
    )
    rel_ids = list({*fwd_ids, *bwd_ids} - {pub.pk})
    if not rel_ids:
        return []
    qs = Pub.objects.published().filter(pk__in=rel_ids).order_by("-published_at")
    return registry.take(list(qs), limit)


def search_entity_refs(query: str, *, exclude_pk: int | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """Find live publications for ``entity_ref`` / ``related_incut`` via PG16 FTS + ``semantic_similar``."""
    Pub = publication_model()
    q = (query or "").strip()
    base = Pub.objects.published()
    if exclude_pk:
        base = base.exclude(pk=exclude_pk)

    results = []
    seen: set[int] = set()

    if q:
        vector = (
            SearchVector("title", weight="A", config="russian")
            + SearchVector("subtitle", weight="B", config="russian")
            + SearchVector("lead", weight="C", config="russian")
        )
        sq = SearchQuery(q, search_type="websearch", config="russian")
        fts_qs = (
            base.annotate(_rank=SearchRank(vector, sq))
            .filter(Q(_rank__gt=0.01) | Q(title__icontains=q) | Q(subtitle__icontains=q))
            .order_by("-_rank", "-published_at")[:limit]
        )
        for p in fts_qs:
            if p.pk not in seen:
                seen.add(p.pk)
                results.append((p, "fts"))

    if len(results) < limit and exclude_pk:
        try:
            ranked = base.exclude(pk__in=seen).semantic_similar(
                similar_to=exclude_pk, mode="similarity", limit=limit - len(results)
            )
            for row in ranked:
                p = row["entity"]
                if p.pk not in seen:
                    seen.add(p.pk)
                    results.append((p, "semantic"))
        except Exception:
            pass

    anchor_text = q or "Подробнее"
    out: list[dict[str, Any]] = []
    for p, source in results[:limit]:
        url = p.get_detail_url()
        out.append({
            "id": p.pk,
            "title": p.title,
            "url": url,
            "section_path": p.section_path or "/",
            "source": source,
            "html_snippet": (
                f'<a href="{html.escape(url, quote=True)}" data-entity-ref="{p.pk}" '
                f'class="entity-ref">{html.escape(anchor_text)}</a>'
            ),
        })
    return out


def populate_feed_related(items, limit: int = 10) -> None:
    """Attach ``_feed_related`` (top-N non-promo related articles) for ``<yandex:related>``."""
    for pub in items:
        reg = ShownRegistry(pub.pk)
        pub._feed_related = read_also(pub, reg, limit=limit, exclude_promo=True)


def authors(pub):
    from .roles import person_model

    Person = person_model()
    if Person is None:
        return []
    people = pub.get_forward_related_entities(REL_JOURNALIST)
    return [p for p in people if isinstance(p, Person) and not p.is_anonymous]


def person_related_publications(person, *, blocks=(), limit: int = 12):
    """Return live publications/cases linked to ``person`` via EDW relations or CV blocks."""
    Pub = publication_model()
    rel_ids: set[int] = set()
    try:
        from edw.models.related import EntityRelationModel

        rel_ids.update(
            EntityRelationModel.objects.filter(from_entity_id=person.pk).values_list("to_entity_id", flat=True)
        )
        rel_ids.update(
            EntityRelationModel.objects.filter(to_entity_id=person.pk).values_list("from_entity_id", flat=True)
        )
    except ImportError:  # pragma: no cover
        pass

    for b in blocks or ():
        if b.block_type == "cv_experience":
            for it in b.data.get("items", []):
                if it.get("project_entity_id"):
                    rel_ids.add(int(it["project_entity_id"]))

    rel_ids.discard(person.pk)
    if not rel_ids:
        return []
    return list(Pub.objects.published().filter(pk__in=rel_ids).order_by("-pinned", "-published_at")[:limit])
