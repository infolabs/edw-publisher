"""Targeted cache invalidation (no self-HTTP warmers, unlike Alder)."""
from __future__ import annotations

from django.core.cache import cache

FRAGMENT_PREFIX = "edwpub:frag:"
FEED_PREFIX = "edwpub:feed:"
SEO_PREFIX = "edwpub:seo:"
LAYOUT_PREFIX = "edwpub:layout:"


def entity_key(entity_id: int, kind: str) -> str:
    return f"{FRAGMENT_PREFIX}{kind}:{entity_id}"


def _delete_pattern(pattern: str):
    try:
        cache.delete_pattern(pattern)  # django-redis
    except AttributeError:
        cache.clear()


def invalidate_entity(entity):
    pk = getattr(entity, "pk", entity)
    cache.delete_many([entity_key(pk, k) for k in ("html", "md", "jsonld", "related")])
    invalidate_site_wide()


def invalidate_site_wide():
    _delete_pattern(f"{FEED_PREFIX}*")
    _delete_pattern(f"{SEO_PREFIX}*")


def invalidate_layout(key: str = ""):
    if key:
        cache.delete_many([
            f"{LAYOUT_PREFIX}code:publication:{key}",
            f"{LAYOUT_PREFIX}code:page:{key}",
            f"{LAYOUT_PREFIX}code::{key}",
        ])
    _delete_pattern(f"{LAYOUT_PREFIX}*")
    _delete_pattern(f"{FRAGMENT_PREFIX}*")
    invalidate_site_wide()
