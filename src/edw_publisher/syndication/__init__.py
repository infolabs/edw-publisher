"""Feed selection + rendering with Redis caching (zero N+1 queries)."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from django.apps import apps
from django.core.cache import cache
from django.utils import timezone

from .. import conf
from ..blocks.loader import load_blocks
from ..cache import FEED_PREFIX
from ..editorial import REL_JOURNALIST
from .adapters import DEFAULT_YANDEX_GENRE_MAP, adapter_choices, get_adapter, register_feed_adapter  # noqa: F401


def select_items(feed):
    from edw.models.term import TermModel

    Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
    qs = Pub.objects.published().filter(no_index=False)
    no_synd_ids = list(
        TermModel.objects.filter(slug="no-syndication", active=True).values_list("id", flat=True)
    )
    if no_synd_ids:
        qs = qs.exclude(terms__id__in=no_synd_ids)
    opts = feed.options or {}
    if feed.adapter_key == "yandex_news" and not opts.get("include_ads"):
        qs = qs.filter(erid="")
    if feed.data_mart_id:
        dm = feed.data_mart
        qs = qs.semantic_filter(dm.active_terms_ids, exclude_value=dm.active_exclude_terms_ids or None)
    if feed.max_age_days:
        qs = qs.filter(published_at__gte=timezone.now() - dt.timedelta(days=feed.max_age_days))
    return list(qs.distinct().order_by("-published_at")[: feed.limit])


def _populate_feed_metadata(items) -> None:
    """Batch-attach ``_genre_slug`` and ``_author_names`` without per-item SQL."""
    if not items:
        return
    from edw.models.entity import EntityModel
    from edw.models.related import EntityRelationModel
    from edw.models.term import TermModel

    from ..roles import person_model

    pks = [p.pk for p in items]

    # 1. Batch resolve genre term slugs (children of publication-genre or known genre keys).
    genre_root = TermModel.objects.filter(slug="publication-genre").first()
    known_genres = set(DEFAULT_YANDEX_GENRE_MAP.keys())
    through = EntityModel._meta.get_field("terms").remote_field.through
    rows = (
        through.objects.filter(entity_id__in=pks)
        .select_related("term")
        .values_list("entity_id", "term__slug", "term__path")
    )
    genre_by_pub: dict[int, str] = {}
    root_path = genre_root.path if genre_root else ""
    for eid, tslug, tpath in rows:
        if eid in genre_by_pub:
            continue
        if (root_path and tpath and tpath.startswith(root_path) and tslug != "publication-genre") or (
            tslug in known_genres
        ):
            genre_by_pub[eid] = tslug

    # 2. Batch resolve non-anonymous journalist authors.
    Person = person_model()
    authors_by_pub: dict[int, list[str]] = defaultdict(list)
    if Person is not None:
        rels = list(
            EntityRelationModel.objects.filter(from_entity_id__in=pks, term__slug=REL_JOURNALIST)
            .values_list("from_entity_id", "to_entity_id")
        )
        if rels:
            person_ids = {to_id for _, to_id in rels}
            persons = {
                p.pk: p
                for p in Person.objects.filter(pk__in=person_ids, active=True, is_anonymous=False)
            }
            for from_id, to_id in rels:
                p = persons.get(to_id)
                if p and p.name not in authors_by_pub[from_id]:
                    authors_by_pub[from_id].append(p.name)

    for pub in items:
        if not getattr(pub, "_genre_slug", ""):
            pub._genre_slug = genre_by_pub.get(pub.pk, "") or getattr(pub, "effective_layout", "")
        pub._author_names = authors_by_pub.get(pub.pk, [])


def render_feed(feed, request=None) -> tuple[str, str]:
    key = f"{FEED_PREFIX}{feed.slug}"
    cached = cache.get(key)
    adapter = get_adapter(feed.adapter_key)
    if cached is None:
        items = select_items(feed)
        _populate_feed_metadata(items)
        if feed.adapter_key == "yandex_news" and items:
            from ..related import populate_feed_related

            populate_feed_related(items, limit=10)
        blocks_map = load_blocks([p.pk for p in items])
        cached = adapter.render(feed, items, blocks_map, request)
        cache.set(key, cached, 600)
    return cached, adapter.content_type
