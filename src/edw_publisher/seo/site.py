"""Site-level settings access and URL helpers."""
from __future__ import annotations

from django.apps import apps
from django.core.cache import cache

from .. import conf

SETTINGS_CACHE_KEY = "edwpub:seo:site_settings"


def site_settings():
    name = conf.get("SITE_SETTINGS_MODEL")
    if not name:
        return None
    obj = cache.get(SETTINGS_CACHE_KEY)
    if obj is None:
        Model = apps.get_model(name)
        obj = Model.objects.first()
        if obj is None:
            obj = Model.objects.create(site_name=conf.get("SITE_NAME") or "", site_url=conf.get("SITE_URL") or "")
        cache.set(SETTINGS_CACHE_KEY, obj, 300)
    return obj


def site_url(request=None) -> str:
    s = site_settings()
    url = (getattr(s, "site_url", "") or conf.get("SITE_URL") or "").rstrip("/")
    if url:
        return url
    if request is not None:
        return f"{request.scheme}://{request.get_host()}"
    return ""


def site_name() -> str:
    s = site_settings()
    return getattr(s, "site_name", "") or conf.get("SITE_NAME") or ""


def absolute(url: str, request=None) -> str:
    if not url:
        return ""
    if url.startswith(("http://", "https://")):
        return url
    return f"{site_url(request)}{url if url.startswith('/') else '/' + url}"


def is_canonical_host(request) -> bool:
    """Production counters render only on configured canonical hosts and never in DEBUG."""
    from django.conf import settings as dj

    if getattr(dj, "DEBUG", False):
        return False
    s = site_settings()
    hosts = list(getattr(s, "canonical_hosts", None) or [])
    if not hosts:
        return False
    return request.get_host().split(":")[0] in hosts
