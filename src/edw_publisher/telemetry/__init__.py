"""Lightweight request telemetry (< 0.1 ms overhead per request).

Per-process buffer → Redis hashes every ``flush_seconds`` (one pipeline) →
hourly rollups in PostgreSQL via automatic throttled rollup and/or
``manage.py publisher_telemetry_rollup``.
No IPs or personal data are stored.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone as dt_timezone
import json
import logging
import threading
import time
from typing import Any

from django.apps import apps
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone

from .. import conf
from ..seo.bots import classify

log = logging.getLogger(__name__)

HIST_BOUNDS = (25, 50, 100, 200, 400, 800, 1600)
HIST_KEYS = tuple(f"le{b}" for b in HIST_BOUNDS) + ("inf",)
REDIS_PREFIX = "edwpub:tm:"
SLOW_KEY = "edwpub:tm:slow"
SLOW_KEEP = 200

# Exclude static assets, i18n catalog, and high-frequency internal pull-worker daemon polling.
IGNORED_PATH_PREFIXES = (
    "/static/",
    "/media/",
    "/admin/jsi18n",
    "/api/publisher/ai/jobs/",
    "/api/publisher/ai/distill/",
    "/api/publisher/ai/models/",
)
IGNORED_ROUTES = frozenset({
    "edw_publisher:ai-next-job",
    "edw_publisher:ai-job-result",
    "edw_publisher:ai-job-status",
    "edw_publisher:ai-distill-bundle",
    "edw_publisher:ai-models-register",
    "edw_publisher:ai-models-report-health",
})

_DRAIN_HASH_LUA = """
local data = redis.call('HGETALL', KEYS[1])
if #data > 0 then
    redis.call('DEL', KEYS[1])
end
redis.call('SREM', KEYS[2], KEYS[1])
return data
"""

_lock = threading.Lock()
_buffer: dict[tuple, dict] = defaultdict(lambda: defaultdict(float))
_last_flush = [time.monotonic()]


def _prefix() -> str:
    """Isolate pytest / test databases from live Redis telemetry buckets."""
    try:
        db_name = str(connection.settings_dict.get("NAME") or "")
    except Exception:
        db_name = ""
    if db_name.startswith("test_") or ":memory:" in db_name:
        return f"{REDIS_PREFIX}test:"
    return REDIS_PREFIX


def _slow_key(pfx: str | None = None) -> str:
    p = pfx if pfx is not None else _prefix()
    return SLOW_KEY if p == REDIS_PREFIX else f"{p}slow"


def _rollup_model():
    name = conf.get("TELEMETRY_MODEL")
    if not name:
        return None
    try:
        return apps.get_model(name)
    except Exception:
        return None


def _redis():
    try:
        from django_redis import get_redis_connection

        return get_redis_connection((conf.get("TELEMETRY") or {}).get("redis_alias", "default"))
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


def _parse_hour_utc(hour_str: str) -> datetime | None:
    try:
        return datetime.strptime(hour_str, "%Y%m%d%H").replace(tzinfo=dt_timezone.utc)
    except ValueError:
        return None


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
        cfg = conf.get("TELEMETRY") or {}
        self.enabled = cfg.get("enabled", True)
        self.flush_seconds = cfg.get("flush_seconds", 5)
        self.slow_ms = cfg.get("slow_ms", 200)

    def __call__(self, request):
        if not self.enabled or request.path.startswith(IGNORED_PATH_PREFIXES):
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
        if route in IGNORED_ROUTES:
            return
        audience = classify(request.META.get("HTTP_USER_AGENT"))
        if request.path.startswith("/api/publisher/mcp/") and audience == "human":
            audience = "other"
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
            flush(schedule_bg_rollup=True)

    def _slow(self, route, path, total_ms, timer, status):
        r = _redis()
        if r is None:
            return
        sk = _slow_key()
        item = json.dumps({
            "t": timezone.now().isoformat(timespec="seconds"),
            "route": route,
            "path": path[:200],
            "ms": round(total_ms, 1),
            "db_ms": round(timer.ms, 1),
            "q": timer.count,
            "s": status,
        })
        try:
            pipe = r.pipeline()
            pipe.lpush(sk, item)
            pipe.ltrim(sk, 0, SLOW_KEEP - 1)
            pipe.execute()
        except Exception:
            pass


def _bg_rollup_worker():
    try:
        close_old_connections()
        rollup_to_db(flush_local=False, prune=True)
    except Exception:
        log.debug("Background telemetry rollup failed", exc_info=True)
    finally:
        try:
            close_old_connections()
        except Exception:
            pass


def flush(*, schedule_bg_rollup: bool = False):
    with _lock:
        items = list(_buffer.items())
        _buffer.clear()
        _last_flush[0] = time.monotonic()
    if not items:
        return
    r = _redis()
    if r is None:
        # Fallback for Redis-less deployments (LocMemCache / SQLite / dev): persist directly to DB.
        Rollup = _rollup_model()
        if Rollup is None:
            return
        for (hour, route, audience, fmt), row in items:
            if route in IGNORED_ROUTES:
                continue
            bucket_dt = _parse_hour_utc(hour)
            if bucket_dt is None:
                continue
            if route.startswith("edw_publisher:mcp-") and audience == "human":
                audience = "other"
            try:
                _upsert_rollup_row(
                    Rollup,
                    bucket_dt=bucket_dt,
                    route=route,
                    audience=audience,
                    fmt=fmt,
                    data=dict(row),
                )
            except Exception:
                pass
        return
    pfx = _prefix()
    keys_set = f"{pfx}keys"
    try:
        pipe = r.pipeline()
        for (hour, route, audience, fmt), row in items:
            if route in IGNORED_ROUTES:
                continue
            h = f"{pfx}{hour}|{route}|{audience}|{fmt}"
            for field, value in row.items():
                if isinstance(value, float) and not value.is_integer():
                    pipe.hincrbyfloat(h, field, value)
                else:
                    pipe.hincrby(h, field, int(value))
            pipe.expire(h, 3 * 24 * 3600)
            pipe.sadd(keys_set, h)
        pipe.execute()

        # Opportunistic background persistence every 3 minutes in non-test environments
        if schedule_bg_rollup and pfx == REDIS_PREFIX:
            rollup_sec = int((conf.get("TELEMETRY") or {}).get("rollup_seconds", 180) or 180)
            if r.set(f"{pfx}auto_rollup_due", "1", nx=True, ex=max(30, rollup_sec)):
                threading.Thread(target=_bg_rollup_worker, name="edwpub-tm-rollup", daemon=True).start()
    except Exception:
        pass


def _restore_redis_bucket(r, h_key: str, keys_set: str, data: dict[str, float]) -> None:
    try:
        pipe = r.pipeline()
        for field, value in data.items():
            if isinstance(value, float) and not value.is_integer():
                pipe.hincrbyfloat(h_key, field, value)
            else:
                pipe.hincrby(h_key, field, int(value))
        pipe.expire(h_key, 3 * 24 * 3600)
        pipe.sadd(keys_set, h_key)
        pipe.execute()
    except Exception:
        pass


def _upsert_rollup_row(
    Rollup,
    *,
    bucket_dt: datetime,
    route: str,
    audience: str,
    fmt: str,
    data: dict[str, float],
) -> str:
    hits_d = max(0, int(round(data.get("hits", 0))))
    if hits_d <= 0:
        return "empty"
    e4_d = max(0, int(round(data.get("errors_4xx", 0))))
    e5_d = max(0, int(round(data.get("errors_5xx", 0))))
    total_ms_d = max(0.0, float(data.get("total_ms", 0.0)))
    db_ms_d = max(0.0, float(data.get("db_ms", 0.0)))
    db_q_d = max(0, int(round(data.get("db_queries", 0))))
    delta_hist = {
        hk: int(round(data[hk]))
        for hk in HIST_KEYS
        if int(round(data.get(hk, 0))) > 0
    }

    route_clean = route[:120]
    aud_clean = audience[:20]
    fmt_clean = fmt[:10]

    with transaction.atomic():
        obj = (
            Rollup.objects.select_for_update()
            .filter(bucket=bucket_dt, route=route_clean, audience=aud_clean, fmt=fmt_clean)
            .first()
        )
        if obj is None:
            try:
                with transaction.atomic():
                    Rollup.objects.create(
                        bucket=bucket_dt,
                        route=route_clean,
                        audience=aud_clean,
                        fmt=fmt_clean,
                        hits=hits_d,
                        errors_4xx=e4_d,
                        errors_5xx=e5_d,
                        total_ms=total_ms_d,
                        db_ms=db_ms_d,
                        db_queries=db_q_d,
                        hist=delta_hist,
                    )
                    return "created"
            except IntegrityError:
                obj = Rollup.objects.select_for_update().get(
                    bucket=bucket_dt, route=route_clean, audience=aud_clean, fmt=fmt_clean
                )

        merged_hist = dict(obj.hist or {})
        for hk, hv in delta_hist.items():
            merged_hist[hk] = int(merged_hist.get(hk, 0)) + hv

        obj.hits = int(obj.hits or 0) + hits_d
        obj.errors_4xx = int(obj.errors_4xx or 0) + e4_d
        obj.errors_5xx = int(obj.errors_5xx or 0) + e5_d
        obj.total_ms = float(obj.total_ms or 0.0) + total_ms_d
        obj.db_ms = float(obj.db_ms or 0.0) + db_ms_d
        obj.db_queries = int(obj.db_queries or 0) + db_q_d
        obj.hist = merged_hist
        obj.save(
            update_fields=[
                "hits",
                "errors_4xx",
                "errors_5xx",
                "total_ms",
                "db_ms",
                "db_queries",
                "hist",
            ]
        )
        return "updated"


def rollup_to_db(*, flush_local: bool = True, prune: bool = True) -> dict:
    """Atomically drain Redis telemetry hashes into PostgreSQL ``TelemetryRollup``."""
    if flush_local:
        flush(schedule_bg_rollup=False)
    Rollup = _rollup_model()
    r = _redis()
    stats = {
        "created": 0,
        "updated": 0,
        "ignored": 0,
        "expired_cleaned": 0,
        "hits_rolled_up": 0,
        "pruned_old_rows": 0,
    }
    if Rollup is None or r is None:
        return stats

    pfx = _prefix()
    keys_set = f"{pfx}keys"
    lock_key = f"{pfx}rollup_lock"
    try:
        acquired = r.set(lock_key, "1", nx=True, ex=30)
    except Exception:
        return stats
    if not acquired:
        stats["skipped"] = "locked"
        return stats

    try:
        members = list(r.smembers(keys_set) or ())
        for raw_member in members:
            h_key = raw_member.decode() if isinstance(raw_member, bytes) else str(raw_member)
            if not h_key.startswith(pfx):
                r.srem(keys_set, h_key)
                continue

            flat = r.eval(_DRAIN_HASH_LUA, 2, h_key, keys_set)
            if not flat:
                stats["expired_cleaned"] += 1
                continue

            data: dict[str, float] = {}
            it = iter(flat)
            for k_raw, v_raw in zip(it, it):
                k_str = k_raw.decode() if isinstance(k_raw, bytes) else str(k_raw)
                try:
                    data[k_str] = float(v_raw)
                except (TypeError, ValueError):
                    continue

            parts = h_key[len(pfx):].split("|", 3)
            if len(parts) != 4:
                continue
            hour_str, route, audience, fmt = parts
            if route in IGNORED_ROUTES:
                stats["ignored"] += 1
                continue
            if route.startswith("edw_publisher:mcp-") and audience == "human":
                audience = "other"

            bucket_dt = _parse_hour_utc(hour_str)
            if bucket_dt is None:
                continue

            try:
                outcome = _upsert_rollup_row(
                    Rollup,
                    bucket_dt=bucket_dt,
                    route=route,
                    audience=audience,
                    fmt=fmt,
                    data=data,
                )
            except Exception:
                _restore_redis_bucket(r, h_key, keys_set, data)
                raise

            if outcome == "created":
                stats["created"] += 1
                stats["hits_rolled_up"] += int(round(data.get("hits", 0)))
            elif outcome == "updated":
                stats["updated"] += 1
                stats["hits_rolled_up"] += int(round(data.get("hits", 0)))

        # Also clean internal pull-worker entries from slow-query ring if present
        sk = _slow_key(pfx)
        slow_raw = r.lrange(sk, 0, SLOW_KEEP - 1) or []
        if slow_raw:
            kept_slow = []
            dirty_slow = False
            for item_raw in slow_raw:
                try:
                    parsed = json.loads(item_raw)
                except Exception:
                    dirty_slow = True
                    continue
                if parsed.get("route") in IGNORED_ROUTES:
                    dirty_slow = True
                    continue
                kept_slow.append(item_raw)
            if dirty_slow:
                pipe = r.pipeline()
                pipe.delete(sk)
                if kept_slow:
                    pipe.rpush(sk, *kept_slow)
                pipe.execute()

        if prune:
            retention_days = int((conf.get("TELEMETRY") or {}).get("retention_days", 90) or 90)
            if retention_days > 0 and r.set(f"{pfx}prune_daily_due", "1", nx=True, ex=3600):
                cutoff = timezone.now() - timedelta(days=retention_days)
                deleted, _ = Rollup.objects.filter(bucket__lt=cutoff).delete()
                stats["pruned_old_rows"] = int(deleted or 0)
    except Exception:
        log.warning("Telemetry rollup encountered an error", exc_info=True)
    finally:
        try:
            r.delete(lock_key)
        except Exception:
            pass
    return stats


def maybe_rollup(interval_seconds: int = 30) -> dict:
    """Throttled synchronous rollup for Admin Dashboard / Telemetry changelist views."""
    flush(schedule_bg_rollup=False)
    r = _redis()
    if r is None:
        return {"rolled_up": 0}
    pfx = _prefix()
    try:
        if interval_seconds > 0 and not r.set(f"{pfx}sync_throttle", "1", nx=True, ex=interval_seconds):
            return {"skipped": "throttled"}
    except Exception:
        return {"rolled_up": 0}
    return rollup_to_db(flush_local=False, prune=False)


def live_snapshot(minutes_hours: int = 24) -> dict:
    """Aggregate PostgreSQL rollups + pending Redis buckets over ``minutes_hours`` hours."""
    flush(schedule_bg_rollup=False)
    hours = max(1, int(minutes_hours or 24))
    cutoff = timezone.now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours)
    routes_map: dict[str, dict[str, Any]] = {}
    audiences_map: dict[str, int] = {}
    formats_map: dict[str, int] = {}
    slow_list: list[Any] = []
    total_hits = 0

    def _accumulate(route: str, audience: str, fmt: str, hits: float, total_ms: float, db_ms: float, db_q: float):
        nonlocal total_hits
        if not hits or route in IGNORED_ROUTES:
            return
        if route.startswith("edw_publisher:mcp-") and audience == "human":
            audience = "other"
        h_int = int(round(hits))
        total_hits += h_int
        rt = routes_map.setdefault(route, {"hits": 0, "total_ms": 0.0, "db_ms": 0.0, "db_queries": 0})
        rt["hits"] += h_int
        rt["total_ms"] += float(total_ms)
        rt["db_ms"] += float(db_ms)
        rt["db_queries"] += int(round(db_q))
        audiences_map[audience] = audiences_map.get(audience, 0) + h_int
        formats_map[fmt] = formats_map.get(fmt, 0) + h_int

    Rollup = _rollup_model()
    if Rollup is not None:
        try:
            for row in Rollup.objects.filter(bucket__gte=cutoff).values(
                "route", "audience", "fmt", "hits", "total_ms", "db_ms", "db_queries"
            ):
                _accumulate(
                    row["route"],
                    row["audience"],
                    row["fmt"],
                    row["hits"],
                    row["total_ms"],
                    row["db_ms"],
                    row["db_queries"],
                )
        except Exception:
            pass

    r = _redis()
    if r is not None:
        pfx = _prefix()
        try:
            for raw_h in r.smembers(f"{pfx}keys") or ():
                h = raw_h.decode() if isinstance(raw_h, bytes) else str(raw_h)
                if not h.startswith(pfx):
                    continue
                parts = h[len(pfx):].split("|", 3)
                if len(parts) != 4:
                    continue
                hour_str, route, audience, fmt = parts
                bucket_dt = _parse_hour_utc(hour_str)
                if bucket_dt is not None and bucket_dt < cutoff:
                    continue
                data = {
                    (k.decode() if isinstance(k, bytes) else str(k)): float(v)
                    for k, v in (r.hgetall(h) or {}).items()
                }
                if not data:
                    continue
                _accumulate(
                    route,
                    audience,
                    fmt,
                    data.get("hits", 0),
                    data.get("total_ms", 0.0),
                    data.get("db_ms", 0.0),
                    data.get("db_queries", 0),
                )
            slow_items = []
            for raw_s in r.lrange(_slow_key(pfx), 0, 39) or ():
                try:
                    parsed = json.loads(raw_s)
                except Exception:
                    continue
                if parsed.get("route") in IGNORED_ROUTES:
                    continue
                slow_items.append(parsed)
                if len(slow_items) >= 20:
                    break
            slow_list = slow_items
        except Exception:
            pass

    for rt in routes_map.values():
        rt["total_ms"] = round(rt["total_ms"], 1)
        rt["db_ms"] = round(rt["db_ms"], 1)
        rt["avg_ms"] = round(rt["total_ms"] / rt["hits"], 1) if rt["hits"] else 0.0
        rt["avg_queries"] = round(rt["db_queries"] / rt["hits"], 1) if rt["hits"] else 0.0
    return {
        "routes": routes_map,
        "audiences": audiences_map,
        "formats": formats_map,
        "hits": total_hits,
        "slow": slow_list,
        "window_hours": hours,
    }
