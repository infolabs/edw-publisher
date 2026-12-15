"""Feed selection + rendering with Redis caching."""
from __future__ import annotations

import datetime as dt

from django.apps import apps
from django.core.cache import cache
from django.utils import timezone

from .. import conf
from ..blocks.loader import load_blocks
from ..cache import FEED_PREFIX
from .adapters import adapter_choices, get_adapter, register_feed_adapter  # noqa: F401


def select_items(feed):
    Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
    qs = Pub.objects.published().filter(no_index=False)
    if feed.data_mart_id:
        dm = feed.data_mart
        qs = qs.semantic_filter(dm.active_terms_ids, exclude_value=dm.active_exclude_terms_ids or None)
    if feed.max_age_days:
        qs = qs.filter(published_at__gte=timezone.now() - dt.timedelta(days=feed.max_age_days))
    return list(qs.order_by("-published_at")[: feed.limit])


def render_feed(feed, request=None) -> tuple[str, str]:
    key = f"{FEED_PREFIX}{feed.slug}"
    cached = cache.get(key)
    adapter = get_adapter(feed.adapter_key)
    if cached is None:
        items = select_items(feed)
        if feed.adapter_key == "yandex_news" and items:
            from ..related import populate_feed_related

            populate_feed_related(items, limit=10)
        blocks_map = load_blocks([p.pk for p in items])
        cached = adapter.render(feed, items, blocks_map, request)
        cache.set(key, cached, 600)
    return cached, adapter.content_type
