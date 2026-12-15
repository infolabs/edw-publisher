"""Lightweight request telemetry (< 0.1 ms overhead per request).

Per-process buffer → Redis hashes every ``flush_seconds`` (one pipeline) →
hourly rollups in PostgreSQL via ``manage.py publisher_telemetry_rollup``.
No IPs or personal data are stored.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict

from django.db import connection
from django.utils import timezone

from .. import conf
from ..seo.bots import classify

HIST_BOUNDS = (25, 50, 100, 200, 400, 800, 1600)
REDIS_PREFIX = "edwpub:tm:"
SLOW_KEY = "edwpub:tm:slow"
SLOW_KEEP = 200

_lock = threading.Lock()
_buffer: dict[tuple, dict] = defaultdict(lambda: defaultdict(float))
_last_flush = [time.monotonic()]


def _redis():
    try:
        from django_redis import get_redis_connection

        return get_redis_connection(conf.get("TELEMETRY").get("redis_alias", "default"))
    except Exception:
        return None


def _hist_bucket(ms: float) -> str:
    for b in HIST_BOUNDS:
        if ms <= b:
            return f"le{b}"
    return "inf"


def _fmt(request, response) -> str:
    ctype = response.get("Content-Type", "")
    if "markdown" in ctype:
        return "md"
    if request.path.startswith("/llms"):
        return "llms"
    if "rss" in ctype or "xml" in ctype:
        return "feed"
    if "json" in ctype:
        return "api"
    return "html"


class _QueryTimer:
    def __init__(self):
        self.count = 0
        self.ms = 0.0

    def __call__(self, execute, sql, params, many, context):
        start = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.count += 1
            self.ms += (time.perf_counter() - start) * 1000


class TelemetryMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        cfg = conf.get("TELEMETRY")
        self.enabled = cfg.get("enabled", True)
        self.flush_seconds = cfg.get("flush_seconds", 5)
        self.slow_ms = cfg.get("slow_ms", 200)

    def __call__(self, request):
        if not self.enabled or request.path.startswith(("/static/", "/media/", "/admin/jsi18n")):
            return self.get_response(request)
        timer = _QueryTimer()
        start = time.perf_counter()
        with connection.execute_wrapper(timer):
            response = self.get_response(request)
        total_ms = (time.perf_counter() - start) * 1000
        try:
            self._record(request, response, total_ms, timer)
        except Exception:
            pass
        return response

    def _record(self, request, response, total_ms, timer):
        route = getattr(request, "_edwpub_route", None)
        if route is None:
            match = getattr(request, "resolver_match", None)
            route = (match.view_name or match.route) if match else "unresolved"
        audience = classify(request.META.get("HTTP_USER_AGENT"))
        fmt = _fmt(request, response)
        status = response.status_code
        key = (timezone.now().strftime("%Y%m%d%H"), route[:120], audience, fmt)
        with _lock:
            row = _buffer[key]
            row["hits"] += 1
            row["total_ms"] += total_ms
            row["db_ms"] += timer.ms
            row["db_queries"] += timer.count
            row[_hist_bucket(total_ms)] += 1
            if 400 <= status < 500:
                row["errors_4xx"] += 1
            elif status >= 500:
                row["errors_5xx"] += 1
            slow = total_ms >= self.slow_ms
            due = time.monotonic() - _last_flush[0] >= self.flush_seconds
        if slow:
            self._slow(route, request.path, total_ms, timer, status)
        if due:
            flush()

    def _slow(self, route, path, total_ms, timer, status):
        r = _redis()
        if r is None:
            return
        item = json.dumps({"t": timezone.now().isoformat(timespec="seconds"), "route": route, "path": path[:200],
                           "ms": round(total_ms, 1), "db_ms": round(timer.ms, 1), "q": timer.count, "s": status})
        pipe = r.pipeline()
        pipe.lpush(SLOW_KEY, item)
        pipe.ltrim(SLOW_KEY, 0, SLOW_KEEP - 1)
        pipe.execute()


def flush():
    with _lock:
        items = list(_buffer.items())
        _buffer.clear()
        _last_flush[0] = time.monotonic()
    r = _redis()
    if r is None or not items:
        return
    pipe = r.pipeline()
    for (hour, route, audience, fmt), row in items:
        h = f"{REDIS_PREFIX}{hour}|{route}|{audience}|{fmt}"
        for field, value in row.items():
            if isinstance(value, float) and not value.is_integer():
                pipe.hincrbyfloat(h, field, value)
            else:
                pipe.hincrby(h, field, int(value))
        pipe.expire(h, 3 * 24 * 3600)
        pipe.sadd(f"{REDIS_PREFIX}keys", h)
    pipe.execute()


def live_snapshot(minutes_hours: int = 24) -> dict:
    """Aggregate Redis buckets (not yet rolled up) for reports."""
    flush()
    r = _redis()
    out = {"routes": {}, "audiences": {}, "formats": {}, "hits": 0, "slow": []}
    if r is None:
        return out
    for h in r.smembers(f"{REDIS_PREFIX}keys"):
        h = h.decode() if isinstance(h, bytes) else h
        data = {k.decode(): float(v) for k, v in r.hgetall(h).items()}
        if not data:
            continue
        _, route, audience, fmt = h.removeprefix(REDIS_PREFIX).split("|", 3)
        hits = data.get("hits", 0)
        out["hits"] += hits
        rt = out["routes"].setdefault(route, {"hits": 0, "total_ms": 0, "db_ms": 0, "db_queries": 0})
        for k in rt:
            rt[k] += data.get(k, 0)
        out["audiences"][audience] = out["audiences"].get(audience, 0) + hits
        out["formats"][fmt] = out["formats"].get(fmt, 0) + hits
    out["slow"] = [json.loads(x) for x in r.lrange(SLOW_KEY, 0, 19)]
    for rt in out["routes"].values():
        rt["avg_ms"] = round(rt["total_ms"] / rt["hits"], 1) if rt["hits"] else 0
        rt["avg_queries"] = round(rt["db_queries"] / rt["hits"], 1) if rt["hits"] else 0
    return out
