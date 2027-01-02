"""Zero-dependency Editorial Command Center Dashboard & Logical Menu Grouping for Django 6.1 Admin."""
from __future__ import annotations

import time
from datetime import datetime, time as dt_time, timedelta
from typing import Any

from django.apps import apps
from django.conf import settings
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.core.cache import cache
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from edw.admin.modern import configure_edw_admin_grouping

from . import conf
from .views.public import preview_url

# Logical grouping of publisher models (matched by concrete model_name lowercase)
_PUBLISHER_SECTION_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "publisher_content",
        "Редакция и контент",
        ("publication", "page", "person", "formdefinition", "formsubmission", "poll"),
    ),
    (
        "publisher_distribution",
        "Шаблоны, дистрибуция и настройки",
        ("layouttemplate", "syndicationfeed", "externalpublicationsync", "sitesettings", "siteportalsettings"),
    ),
    (
        "publisher_observability",
        "ИИ-контур, аудит и телеметрия",
        ("aimodelartifact", "contentrevision", "knowledgechunk", "aidecisiontrace", "aijob", "editorialevent", "telemetryrollup"),
    ),
)


def _opt_model(conf_key: str):
    name = conf.get(conf_key)
    if not name:
        return None
    try:
        return apps.get_model(name)
    except (LookupError, ValueError):
        return None


def _admin_url_if_permitted(admin_site: admin.AdminSite, request, model, action: str = "changelist", args=None) -> str:
    if model is None or model not in admin_site._registry:
        return ""
    ma = admin_site._registry[model]
    if action == "add":
        if not ma.has_add_permission(request):
            return ""
    else:
        if not ma.has_view_or_change_permission(request):
            return ""
    opts = model._meta
    try:
        return reverse(f"{admin_site.name}:{opts.app_label}_{opts.model_name}_{action}", args=args or ())
    except NoReverseMatch:
        return ""


def _resolve_admin_favicon_url() -> str:
    try:
        from .seo.og import site_branding_urls

        fav = site_branding_urls().get("favicon_url") or ""
        if fav:
            return fav
    except Exception:
        pass
    configured = str(conf.get("ADMIN_FAVICON_URL") or "").strip()
    if configured:
        return configured
    base = (getattr(settings, "STATIC_URL", None) or "/static/").rstrip("/")
    return f"{base}/edw_publisher/admin/favicon.svg"


def _resolve_admin_logo_url() -> str:
    try:
        from .seo.og import site_branding_urls

        lg = site_branding_urls().get("logo_url") or ""
        if lg:
            return lg
    except Exception:
        pass
    return str(conf.get("ADMIN_LOGO_URL") or "").strip()


def _resolve_admin_brand_badge() -> str:
    return str(conf.get("ADMIN_BRAND_BADGE") or "").strip()


def _configured_publisher_model_map() -> tuple[str | None, dict[str, tuple[str, int]]]:
    """Map concrete ``model_name`` -> ``(section_key, sort_rank)`` for the host publisher app."""
    key_map: dict[str, str] = {
        "PUBLICATION_MODEL": "publication",
        "PAGE_MODEL": "page",
        "PERSON_MODEL": "person",
        "FORM_DEFINITION_MODEL": "formdefinition",
        "FORM_SUBMISSION_MODEL": "formsubmission",
        "POLL_MODEL": "poll",
        "LAYOUT_MODEL": "layouttemplate",
        "FEED_MODEL": "syndicationfeed",
        "EXTERNAL_SYNC_MODEL": "externalpublicationsync",
        "SITE_SETTINGS_MODEL": "sitesettings",
        "REVISION_MODEL": "contentrevision",
        "KNOWLEDGE_CHUNK_MODEL": "knowledgechunk",
        "AI_MODEL_ARTIFACT_MODEL": "aimodelartifact",
        "AI_TRACE_MODEL": "aidecisiontrace",
        "AI_JOB_MODEL": "aijob",
        "EDITORIAL_EVENT_MODEL": "editorialevent",
        "TELEMETRY_MODEL": "telemetryrollup",
    }
    canonical_to_concrete: dict[str, str] = {}
    host_app_label: str | None = None
    for ckey, canonical in key_map.items():
        mdl = _opt_model(ckey)
        if mdl is not None:
            canonical_to_concrete[canonical] = mdl._meta.model_name
            if host_app_label is None:
                host_app_label = mdl._meta.app_label

    lookup: dict[str, tuple[str, int]] = {}
    for sec_key, _sec_title, canonical_names in _PUBLISHER_SECTION_SPECS:
        for idx, cname in enumerate(canonical_names):
            concrete = canonical_to_concrete.get(cname, cname)
            lookup[concrete] = (sec_key, idx)
    return host_app_label, lookup


def regroup_publisher_app_list(apps_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split a flat 15-model host app into logical editorial sections for sidebar & dashboard."""
    host_app_label, model_lookup = _configured_publisher_model_map()
    if not host_app_label:
        return apps_list

    buckets: dict[str, list[tuple[int, dict[str, Any]]]] = {k: [] for k, _, _ in _PUBLISHER_SECTION_SPECS}
    edw_section: dict[str, Any] | None = None
    other_apps: list[dict[str, Any]] = []
    leftover_host_models: list[dict[str, Any]] = []
    host_template: dict[str, Any] | None = None

    for app_dict in apps_list:
        alabel = app_dict.get("app_label")
        if alabel == "edw":
            edw_section = app_dict
            continue
        if alabel != host_app_label:
            other_apps.append(app_dict)
            continue
        host_template = app_dict
        for m in app_dict.get("models", ()):
            mname = str(m.get("object_name") or "").lower()
            spec = model_lookup.get(mname)
            if spec is not None:
                sec_key, rank = spec
                buckets[sec_key].append((rank, m))
            else:
                leftover_host_models.append(m)

    built_sections: dict[str, dict[str, Any]] = {}
    for sec_key, sec_title, _ in _PUBLISHER_SECTION_SPECS:
        items = buckets.get(sec_key) or []
        if not items:
            continue
        items.sort(key=lambda pair: (pair[0], str(pair[1].get("name") or "")))
        ordered_models = [pair[1] for pair in items]
        built_sections[sec_key] = {
            "name": sec_title,
            "app_label": sec_key,
            "app_url": ordered_models[0].get("admin_url") or "/admin/",
            "has_module_perms": True,
            "models": ordered_models,
        }

    # Final intuitive top-to-bottom order:
    # 1) Редакция и контент -> 2) Хранилище данных (EDW) -> 3) Шаблоны/дистрибуция -> 4) ИИ-контур/телеметрия -> 5) Filer / Auth / etc.
    result: list[dict[str, Any]] = []
    if "publisher_content" in built_sections:
        result.append(built_sections["publisher_content"])
    if edw_section is not None:
        result.append(edw_section)
    if "publisher_distribution" in built_sections:
        result.append(built_sections["publisher_distribution"])
    if "publisher_observability" in built_sections:
        result.append(built_sections["publisher_observability"])
    if leftover_host_models and host_template is not None:
        rem = dict(host_template)
        rem["models"] = leftover_host_models
        result.append(rem)
    result.extend(other_apps)
    return result


def build_dashboard_context(request, admin_site: admin.AdminSite) -> dict[str, Any]:
    """Assemble fast, Zero-PII live KPIs, S1 telemetry, GEO traffic, and queues for `/admin/`."""
    now = timezone.now()
    current_tz = timezone.get_current_timezone()
    local_today = timezone.localdate(now)
    start_day = local_today - timedelta(days=6)
    # Align 7-day KPIs with the exact 7 calendar days shown in the daily bar chart (00:00 local of start_day .. now)
    since_7d = timezone.make_aware(datetime.combine(start_day, dt_time.min), current_tz)
    # Hourly buckets store HH:00:00 UTC: include the current partial hour + previous 23 full hours (rolling 24h)
    since_24h = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    since_30d = now - timedelta(days=30)

    Pub = _opt_model("PUBLICATION_MODEL")
    Page = _opt_model("PAGE_MODEL")
    Person = _opt_model("PERSON_MODEL")
    FormDef = _opt_model("FORM_DEFINITION_MODEL")
    FormSub = _opt_model("FORM_SUBMISSION_MODEL")
    Revision = _opt_model("REVISION_MODEL")
    Telemetry = _opt_model("TELEMETRY_MODEL")
    Trace = _opt_model("AI_TRACE_MODEL")
    Job = _opt_model("AI_JOB_MODEL")
    SiteSettings = _opt_model("SITE_SETTINGS_MODEL")
    ExtSync = _opt_model("EXTERNAL_SYNC_MODEL")

    # 1. Publications & Editorial FSM Funnel
    pub_url = _admin_url_if_permitted(admin_site, request, Pub, "changelist")
    pub_add_url = _admin_url_if_permitted(admin_site, request, Pub, "add")
    pub_stats = {"total": 0, "published": 0, "on_approval": 0, "on_editing": 0, "draft": 0, "views_total": 0}
    if Pub is not None:
        agg = Pub.objects.aggregate(
            total=Count("id"),
            published=Count("id", filter=Q(status="published", active=True)),
            on_approval=Count("id", filter=Q(status="on_approval")),
            on_editing=Count("id", filter=Q(status="on_editing")),
            draft=Count("id", filter=Q(status="draft")),
            views_total=Sum("statistic"),
        )
        pub_stats = {k: int(agg.get(k) or 0) for k in pub_stats}

    # 2. Pages & Team Persons
    page_url = _admin_url_if_permitted(admin_site, request, Page, "changelist")
    page_tree_url = f"{page_url}?view=tree" if page_url else ""
    page_add_url = _admin_url_if_permitted(admin_site, request, Page, "add")
    page_stats = {"total": 0, "published": 0, "in_nav": 0}
    if Page is not None:
        p_agg = Page.objects.aggregate(
            total=Count("id"),
            published=Count("id", filter=Q(is_published=True, active=True)),
            in_nav=Count("id", filter=Q(is_published=True, active=True, in_navigation=True)),
        )
        page_stats = {k: int(p_agg.get(k) or 0) for k in page_stats}

    person_url = _admin_url_if_permitted(admin_site, request, Person, "changelist")
    person_add_url = _admin_url_if_permitted(admin_site, request, Person, "add")
    person_stats = {"total": 0, "published": 0}
    if Person is not None:
        pe_qs = Person.objects.filter(is_service_agent=False, is_anonymous=False)
        pe_agg = pe_qs.aggregate(
            total=Count("id"),
            published=Count("id", filter=Q(is_published=True, active=True)),
        )
        person_stats = {k: int(pe_agg.get(k) or 0) for k in person_stats}

    # 3. EDW Semantic Warehouse & Filer Media
    warehouse_stats = {
        "terms_active": 0,
        "datamarts_active": 0,
        "filer_files": 0,
        "terms_url": "",
        "datamarts_url": "",
        "filer_url": "",
    }
    try:
        from edw.models.data_mart import DataMartModel
        from edw.models.term import TermModel

        TermM = TermModel.materialized
        DataMartM = DataMartModel.materialized
        warehouse_stats["terms_active"] = int(TermM.objects.filter(active=True).count())
        warehouse_stats["datamarts_active"] = int(DataMartM.objects.filter(active=True).count())
        warehouse_stats["terms_url"] = _admin_url_if_permitted(admin_site, request, TermM, "changelist")
        warehouse_stats["datamarts_url"] = _admin_url_if_permitted(admin_site, request, DataMartM, "changelist")
    except Exception:
        pass
    try:
        from filer.models import File as FilerFile, Folder as FilerFolder

        warehouse_stats["filer_files"] = int(FilerFile.objects.count())
        warehouse_stats["filer_url"] = _admin_url_if_permitted(admin_site, request, FilerFolder, "changelist")
    except Exception:
        pass

    # 4. Revisions, Crosspost Outbox & Site Settings Singleton
    rev_url = _admin_url_if_permitted(admin_site, request, Revision, "changelist")
    staged_revisions = int(Revision.objects.filter(state="staged").count()) if Revision is not None else 0

    sync_url = _admin_url_if_permitted(admin_site, request, ExtSync, "changelist")
    sync_failed = int(ExtSync.objects.filter(sync_state="failed").count()) if ExtSync is not None else 0

    settings_url = _admin_url_if_permitted(admin_site, request, SiteSettings, "changelist")
    mcp_policy = str(conf.get("MCP_PUBLISH_POLICY") or "draft_only")
    site_public_url = str(conf.get("SITE_URL") or "/").strip() or "/"
    if SiteSettings is not None:
        ss_obj = SiteSettings.objects.order_by("id").first()
        if ss_obj is not None:
            mcp_policy = getattr(ss_obj, "mcp_publish_policy", mcp_policy) or mcp_policy
            if getattr(ss_obj, "site_url", ""):
                site_public_url = ss_obj.site_url
            edit_ss = _admin_url_if_permitted(admin_site, request, SiteSettings, "change", args=[ss_obj.pk])
            if edit_ss:
                settings_url = edit_ss

    # 5. Forms & Local System-One Anti-Spam (Strictly Zero-PII Aggregates)
    forms_url = _admin_url_if_permitted(admin_site, request, FormDef, "changelist")
    subs_url = _admin_url_if_permitted(admin_site, request, FormSub, "changelist")
    forms_s1 = {
        "active_forms": 0,
        "s1_forms": 0,
        "total_all": 0,
        "new_count": 0,
        "clean_30d": 0,
        "quarantined_30d": 0,
        "delivery_errors": 0,
        "spam_share_pct": 0,
        "forms_url": forms_url,
        "journal_url": subs_url,
        "new_url": f"{subs_url}?status__exact=new" if subs_url else "",
        "quarantine_url": f"{subs_url}?status__exact=spam_quarantine" if subs_url else "",
    }
    if FormDef is not None:
        fd_agg = FormDef.objects.aggregate(
            active=Count("id", filter=Q(is_active=True)),
            s1=Count("id", filter=Q(is_active=True, ai_triage_enabled=True)),
        )
        forms_s1["active_forms"] = int(fd_agg.get("active") or 0)
        forms_s1["s1_forms"] = int(fd_agg.get("s1") or 0)
    if FormSub is not None:
        fs_agg = FormSub.objects.aggregate(
            total_all=Count("id"),
            new_count=Count("id", filter=Q(status="new")),
            clean_30d=Count(
                "id",
                filter=Q(created_at__gte=since_30d, status__in=("new", "delivered", "processed")),
            ),
            quarantined_30d=Count(
                "id",
                filter=Q(created_at__gte=since_30d, status__in=("spam", "spam_quarantine")),
            ),
            delivery_errors=Count(
                "id",
                filter=~Q(delivery_error="") & Q(status__in=("new", "delivered", "processed")),
            ),
        )
        for k in ("total_all", "new_count", "clean_30d", "quarantined_30d", "delivery_errors"):
            forms_s1[k] = int(fs_agg.get(k) or 0)
        tot_30 = forms_s1["clean_30d"] + forms_s1["quarantined_30d"]
        if tot_30 > 0:
            forms_s1["spam_share_pct"] = int(round((forms_s1["quarantined_30d"] * 100.0) / tot_30))

    # 6. Traffic & GEO Audience Telemetry (`TelemetryRollup` 24h & 7d)
    telemetry_url = _admin_url_if_permitted(admin_site, request, Telemetry, "changelist")
    telemetry = {
        "has_data": False,
        "url": telemetry_url,
        "hits_24h": 0,
        "hits_7d": 0,
        "md_hits_7d": 0,
        "avg_ms_24h": 0.0,
        "errors_5xx_24h": 0,
        "errors_4xx_24h": 0,
        "audiences_7d": [],
        "formats_7d": [],
        "top_contours_7d": [],
        "daily_bars": [],
    }
    if Telemetry is not None:
        from .telemetry import maybe_rollup

        maybe_rollup(interval_seconds=15)
        t24 = Telemetry.objects.filter(bucket__gte=since_24h).aggregate(
            hits=Sum("hits"),
            total_ms=Sum("total_ms"),
            e4=Sum("errors_4xx"),
            e5=Sum("errors_5xx"),
        )
        hits_24h = int(t24.get("hits") or 0)
        total_ms_24h = float(t24.get("total_ms") or 0.0)
        telemetry["hits_24h"] = hits_24h
        telemetry["avg_ms_24h"] = round(total_ms_24h / hits_24h, 1) if hits_24h > 0 else 0.0
        telemetry["errors_4xx_24h"] = int(t24.get("e4") or 0)
        telemetry["errors_5xx_24h"] = int(t24.get("e5") or 0)

        aud_rows = {
            r["audience"]: int(r["h"] or 0)
            for r in Telemetry.objects.filter(bucket__gte=since_7d)
            .values("audience")
            .annotate(h=Sum("hits"))
        }
        fmt_rows = {
            r["fmt"]: int(r["h"] or 0)
            for r in Telemetry.objects.filter(bucket__gte=since_7d)
            .values("fmt")
            .annotate(h=Sum("hits"))
        }
        telemetry["md_hits_7d"] = int(fmt_rows.get("md", 0) + fmt_rows.get("llms", 0))

        total_7d = sum(aud_rows.values())
        telemetry["hits_7d"] = total_7d
        telemetry["has_data"] = total_7d > 0 or hits_24h > 0

        aud_specs = (
            ("human", "Люди (браузеры)", "is-human"),
            ("search", "Поисковые боты", "is-search"),
            ("llm", "ИИ-агенты и LLM (GEO)", "is-llm"),
            ("rss", "RSS и синдикация", "is-rss"),
        )
        known_sum = 0
        for akey, alabel, acls in aud_specs:
            cnt = aud_rows.get(akey, 0)
            known_sum += cnt
            raw_pct = (cnt * 100.0) / total_7d if total_7d > 0 else 0.0
            pct = round(raw_pct, 1)
            if cnt > 0 or akey in ("human", "search", "llm"):
                telemetry["audiences_7d"].append({
                    "key": akey,
                    "label": alabel,
                    "hits": cnt,
                    "pct": pct,
                    "css_width": f"{max(0.8, raw_pct):.2f}" if cnt > 0 else "0",
                    "cls": acls,
                })
        other_cnt = max(0, total_7d - known_sum)
        if other_cnt > 0:
            raw_pct = (other_cnt * 100.0) / total_7d if total_7d > 0 else 0.0
            pct = round(raw_pct, 1)
            telemetry["audiences_7d"].append({
                "key": "other",
                "label": "API и служебные клиенты",
                "hits": other_cnt,
                "pct": pct,
                "css_width": f"{max(0.8, raw_pct):.2f}",
                "cls": "is-other",
            })

        fmt_specs = (
            ("html", "HTML"),
            ("api", "JSON API"),
            ("md", "Markdown (.md)"),
            ("llms", "llms.txt"),
            ("feed", "RSS / XML"),
        )
        for fkey, flabel in fmt_specs:
            fcnt = int(fmt_rows.get(fkey, 0))
            if fcnt > 0:
                telemetry["formats_7d"].append({"key": fkey, "label": flabel, "hits": fcnt})

        # Group 7-day routes into human-readable portal contours so the middle of the card is informative
        def _contour_name(route_val: str, fmt_val: str) -> str:
            rv = (route_val or "").strip()
            if fmt_val in ("md", "llms") or rv.endswith(":md") or rv == "edw_publisher:llms":
                return "GEO: Markdown (.md) и llms.txt"
            if fmt_val == "feed" or "feed" in rv or "rss" in rv:
                return "RSS и фиды синдикации"
            if rv == "page":
                return "Страницы портала"
            if rv == "publication":
                return "Публикации и кейсы"
            if rv == "person":
                return "Карточки команды (CV)"
            if rv == "edw_publisher:router":
                return "Маршрутизатор разделов"
            if rv.startswith("edw:") or rv.startswith("/edw/api/"):
                return "API витрин данных EDW"
            if rv.startswith("edw_publisher:mcp-"):
                return "MCP-контур ИИ-агентов"
            if rv in ("edw_publisher:robots", "edw_publisher:sitemap", "sitemap", "edw_publisher:sitemap-section"):
                return "Индексация (robots / sitemap)"
            if rv.startswith("edw_publisher:form-") or "feedback" in rv or "poll" in rv:
                return "Формы и опросы"
            if rv.startswith("admin:") or rv.startswith("/admin/") or rv.startswith("edw_publisher:block-editor") or rv.startswith("edw_publisher:ai-"):
                return "Редакция и S1-виджеты"
            return rv[:38] or "Прочие маршруты"

        contour_agg: dict[str, list[float]] = {}
        for rrow in (
            Telemetry.objects.filter(bucket__gte=since_7d)
            .values("route", "fmt")
            .annotate(h=Sum("hits"), ms=Sum("total_ms"))
        ):
            cname = _contour_name(rrow["route"], rrow["fmt"])
            slot = contour_agg.setdefault(cname, [0.0, 0.0])
            slot[0] += float(rrow["h"] or 0)
            slot[1] += float(rrow["ms"] or 0.0)

        sorted_contours = sorted(contour_agg.items(), key=lambda kv: kv[1][0], reverse=True)[:5]
        max_contour_hits = max([1.0, *(v[0] for _, v in sorted_contours)])
        for cname, (chits_f, cms_f) in sorted_contours:
            chits = int(round(chits_f))
            if chits <= 0:
                continue
            avg_c_ms = int(round(cms_f / chits))
            rel_w = max(4.0, (chits_f * 100.0) / max_contour_hits)
            telemetry["top_contours_7d"].append({
                "label": cname,
                "hits": chits,
                "avg_ms": avg_c_ms,
                "css_width": f"{min(100.0, rel_w):.1f}",
            })

        day_map: dict[Any, int] = {}
        day_aud_map: dict[Any, dict[str, int]] = {}
        for r in (
            Telemetry.objects.filter(bucket__gte=since_7d)
            .annotate(day=TruncDate("bucket", tzinfo=current_tz))
            .values("day", "audience")
            .annotate(h=Sum("hits"))
        ):
            d_key = r["day"]
            cnt_val = int(r["h"] or 0)
            day_map[d_key] = day_map.get(d_key, 0) + cnt_val
            slot_aud = day_aud_map.setdefault(d_key, {})
            slot_aud[str(r["audience"] or "other")] = slot_aud.get(str(r["audience"] or "other"), 0) + cnt_val

        max_day_hits = max([1, *(day_map.get(start_day + timedelta(days=i), 0) for i in range(7))])
        for offset in range(7):
            d = start_day + timedelta(days=offset)
            dh = day_map.get(d, 0)
            aud_br = day_aud_map.get(d, {})
            is_today = d == local_today
            bar_pct = max(10, int(round((dh * 100.0) / max_day_hits))) if dh > 0 else 0
            day_lbl = d.strftime("%d.%m")
            if dh > 0:
                tip = (
                    f"{day_lbl}{' (сегодня с 00:00 МСК)' if is_today else ''}: {dh} запр. "
                    f"(люди: {aud_br.get('human', 0)}, поиск: {aud_br.get('search', 0)}, "
                    f"ИИ/LLM: {aud_br.get('llm', 0)}, API/мониторинг: {aud_br.get('other', 0)})"
                )
            else:
                tip = f"{day_lbl}: нет накопленных срезов за эти сутки"
            telemetry["daily_bars"].append({
                "label": day_lbl,
                "hits": dh,
                "height_pct": bar_pct,
                "is_zero": dh == 0,
                "is_today": is_today,
                "tooltip": tip,
            })
        telemetry["today_hits"] = day_map.get(local_today, 0)
        telemetry["tz_label"] = timezone.get_current_timezone_name()

    # 7. System-One (`Laya S1`) Pull-Worker, ONNX Registry & MCP Status
    hb = cache.get("edwpub:ai:worker_heartbeat")
    ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
    hb_age = (time.time() - float(hb.get("ts") or 0.0)) if isinstance(hb, dict) and hb.get("ts") else None
    worker_online = bool(hb_age is not None and hb_age <= ttl)
    ArtifactM = _opt_model("AI_MODEL_ARTIFACT_MODEL")
    models_url = _admin_url_if_permitted(admin_site, request, ArtifactM, "changelist")
    traces_url = _admin_url_if_permitted(admin_site, request, Trace, "changelist")
    jobs_url = _admin_url_if_permitted(admin_site, request, Job, "changelist")

    active_model_tag = (hb.get("active_model") if isinstance(hb, dict) else "") or ""
    new_gold_traces = 0
    auto_distill_threshold = int(conf.ai("auto_distill_threshold") or 25)
    auto_distill_enabled = True
    inflight_training = ""
    if ArtifactM is not None:
        try:
            from .ai import dataset as ai_dataset, registry as ai_registry

            active_art = ai_registry.get_active_artifact()
            if not active_model_tag and active_art is not None:
                active_model_tag = active_art.version_tag
            pol = ai_registry.distill_policy_settings()
            auto_distill_threshold = int(pol["auto_distill_threshold"])
            auto_distill_enabled = bool(pol["auto_distill_enabled"])
            cur_stats = ai_dataset.gold_trace_cursor_stats(ai_registry.latest_trained_cursor())
            new_gold_traces = int(cur_stats.get("new_gold_traces") or 0)
            busy, infl = ai_registry.has_inflight_distillation()
            if busy and infl is not None:
                inflight_training = getattr(infl, "version_tag", None) or f"job#{getattr(infl, 'pk', '')}"
        except Exception:
            pass

    ai_stats = {
        "worker_online": worker_online,
        "worker_name": (hb.get("worker") if isinstance(hb, dict) else "") or "pull-worker",
        "active_model_version": active_model_tag,
        "heartbeat_age_s": int(round(hb_age)) if hb_age is not None else None,
        "decision_chain": " → ".join(conf.ai("decision_chain") or ()),
        "mcp_policy": mcp_policy,
        "mcp_policy_label": (
            "Прямая публикация (allow_publish)" if mcp_policy == "allow_publish" else "Через черновик (draft_only)"
        ),
        "settings_url": settings_url,
        "traces_total": 0,
        "traces_gold": 0,
        "traces_form": 0,
        "new_gold_traces": new_gold_traces,
        "auto_distill_threshold": auto_distill_threshold,
        "auto_distill_enabled": auto_distill_enabled,
        "inflight_training": inflight_training,
        "avg_agreement_pct": None,
        "queued_jobs": 0,
        "models_url": models_url,
        "traces_url": traces_url,
        "jobs_url": jobs_url,
        "revisions_url": rev_url,
        "staged_revisions": staged_revisions,
    }
    if Trace is not None:
        tr_agg = Trace.objects.aggregate(
            total=Count("id"),
            gold=Count("id", filter=Q(gold_at__isnull=False)),
            forms=Count("id", filter=Q(trace_kind="form_triage")),
            avg_agr=Avg("agreement"),
        )
        ai_stats["traces_total"] = int(tr_agg.get("total") or 0)
        ai_stats["traces_gold"] = int(tr_agg.get("gold") or 0)
        ai_stats["traces_form"] = int(tr_agg.get("forms") or 0)
        if tr_agg.get("avg_agr") is not None:
            ai_stats["avg_agreement_pct"] = round(float(tr_agg["avg_agr"]) * 100.0, 1)
    if Job is not None:
        ai_stats["queued_jobs"] = int(Job.objects.filter(state__in=("queued", "taken")).count())

    # 8. Attention Queue Banners
    attention_items: list[dict[str, Any]] = []
    if apps.is_installed("edw_intelligence"):
        try:
            ProposalM = apps.get_model("edw_intelligence", "EditorialPolicyProposal")
            prop_url = _admin_url_if_permitted(admin_site, request, ProposalM, "changelist")
            pending_props = int(ProposalM.objects.filter(status="pending_approval").count())
            if pending_props > 0 and prop_url:
                attention_items.append({
                    "tone": "warn",
                    "label": f"Предложения ИИ по редполитике: {pending_props}",
                    "url": f"{prop_url}?status__exact=pending_approval",
                })
        except Exception:
            pass
    if pub_stats["on_approval"] > 0 and pub_url:
        attention_items.append({
            "tone": "warn",
            "label": f"Ожидают утверждения главреда: {pub_stats['on_approval']}",
            "url": f"{pub_url}?status__exact=on_approval",
        })
    if staged_revisions > 0 and rev_url:
        attention_items.append({
            "tone": "warn",
            "label": f"Теневые ревизии ИИ на приёмке: {staged_revisions}",
            "url": f"{rev_url}?state__exact=staged",
        })
    if forms_s1["new_count"] > 0 and forms_s1["new_url"]:
        attention_items.append({
            "tone": "info",
            "label": f"Новые заявки из форм: {forms_s1['new_count']}",
            "url": forms_s1["new_url"],
        })
    if forms_s1["delivery_errors"] > 0 and subs_url:
        attention_items.append({
            "tone": "danger",
            "label": f"Ошибки доставки заявок: {forms_s1['delivery_errors']}",
            "url": subs_url,
        })
    if sync_failed > 0 and sync_url:
        attention_items.append({
            "tone": "danger",
            "label": f"Ошибки кросспостинга: {sync_failed}",
            "url": f"{sync_url}?sync_state__exact=failed",
        })

    # 9. Quick Actions Bar
    quick_actions: list[dict[str, str]] = []
    if pub_add_url:
        quick_actions.append({"label": "+ Новая публикация", "url": pub_add_url, "primary": "1"})
    if page_tree_url:
        quick_actions.append({"label": "Дерево страниц", "url": page_tree_url, "primary": ""})
    if person_add_url:
        quick_actions.append({"label": "+ Персона", "url": person_add_url, "primary": ""})
    if warehouse_stats["filer_url"]:
        quick_actions.append({"label": "Медиатека Filer", "url": warehouse_stats["filer_url"], "primary": ""})
    if forms_url:
        quick_actions.append({"label": "Дизайнер форм", "url": forms_url, "primary": ""})
    if settings_url:
        quick_actions.append({"label": "Настройки сайта", "url": settings_url, "primary": ""})

    # 10. Recent Materials (`Publication`, `Page`, and `Person` combined by `updated_at DESC`)
    recent_materials: list[dict[str, Any]] = []
    status_tones = {
        "published": "ok",
        "on_approval": "warn",
        "on_editing": "info",
        "draft": "muted",
    }
    if Pub is not None and pub_url:
        for p in Pub.objects.order_by("-updated_at", "-id")[:6]:
            is_live = p.is_live()
            recent_materials.append({
                "id": p.pk,
                "kind": "Публикация",
                "title": p.title,
                "path": p.get_detail_url(),
                "status_label": p.get_status_display(),
                "tone": status_tones.get(p.status, "muted"),
                "updated_at": p.updated_at,
                "edit_url": _admin_url_if_permitted(admin_site, request, Pub, "change", args=[p.pk]),
                "view_url": p.get_detail_url() if is_live else preview_url(p),
            })
    if Page is not None and page_url:
        for pg in Page.objects.order_by("-updated_at", "-id")[:5]:
            is_live = bool(pg.is_published and pg.active)
            recent_materials.append({
                "id": pg.pk,
                "kind": "Страница",
                "title": pg.title,
                "path": pg.path,
                "status_label": "Опубликована" if is_live else "Скрыта",
                "tone": "ok" if is_live else "muted",
                "updated_at": pg.updated_at,
                "edit_url": _admin_url_if_permitted(admin_site, request, Page, "change", args=[pg.pk]),
                "view_url": pg.path if is_live else preview_url(pg),
            })
    if Person is not None and person_url:
        for per in (
            Person.objects.filter(is_service_agent=False, is_anonymous=False)
            .exclude(slug="")
            .order_by("-updated_at", "-id")[:5]
        ):
            is_live = bool(per.is_published and per.active)
            det_url = per.get_detail_url() if hasattr(per, "get_detail_url") else f"/komanda/{per.slug}.html"
            recent_materials.append({
                "id": per.pk,
                "kind": "Персона",
                "title": per.name,
                "path": det_url,
                "status_label": "Опубликована" if is_live else "Скрыта",
                "tone": "ok" if is_live else "muted",
                "updated_at": per.updated_at,
                "edit_url": _admin_url_if_permitted(admin_site, request, Person, "change", args=[per.pk]),
                "view_url": det_url if is_live else preview_url(per),
            })
    recent_materials.sort(key=lambda item: item["updated_at"], reverse=True)
    recent_materials = recent_materials[:7]

    # 11. Unified Recent Editorial / MCP / RNI / Matrix Events + Django Admin Log Entries
    from .editorial import TRANSITION_LABELS

    def _resolve_event_badge(via_val: str, cf_dict: dict[str, Any], comment_txt: str = "") -> tuple[str, str]:
        v = (via_val or "").strip().lower()
        mcp_node = str(cf_dict.get("mcp_client") or "").strip()
        bus_node = str(cf_dict.get("bus_node") or "").strip()
        src_slug = str(cf_dict.get("source_slug") or "").strip()
        if v.startswith("matrix") or bus_node or src_slug.startswith("bus-"):
            node_lbl = bus_node or src_slug.removeprefix("bus-")
            return (f"Matrix · {node_lbl}" if node_lbl else "Matrix", "matrix")
        if v in ("rni", "mcp-intel") or "edw-intelligence" in comment_txt:
            return (f"RNI · {mcp_node}" if mcp_node else "RNI", "rni")
        if v.startswith("mcp"):
            return (f"MCP · {mcp_node}" if mcp_node else "MCP", "mcp")
        return ("", "")

    Event = _opt_model("EDITORIAL_EVENT_MODEL")
    events_url = _admin_url_if_permitted(admin_site, request, Event, "changelist")
    intel_logs_url = ""
    combined_actions: list[dict[str, Any]] = []
    seen_event_slots: set[tuple[str, str, int]] = set()
    seen_pub_windows: set[tuple[str, int]] = set()

    if Event is not None:
        for ev in Event.objects.select_related("actor", "entity").order_by("-created_at", "-id")[:12]:
            real = (
                ev.entity.get_real_instance()
                if ev.entity is not None and hasattr(ev.entity, "get_real_instance")
                else ev.entity
            )
            repr_txt = str(real or "").strip() if real is not None else ""
            if repr_txt == "/":
                repr_txt = "Главная страница (/)"
            real_cls = type(real) if real is not None else None
            model_name = (
                str(real_cls._meta.verbose_name).capitalize()
                if real_cls is not None
                else "Материал"
            )
            admin_link = (
                _admin_url_if_permitted(admin_site, request, real_cls, "change", args=[real.pk])
                if real_cls is not None and real is not None
                else ""
            )
            actor_name = getattr(ev.actor, "username", "") or ""
            cf = ev.changed_fields if isinstance(ev.changed_fields, dict) else {}
            comment_str = str(ev.comment or "").strip()
            via_badge, via_tone = _resolve_event_badge(str(ev.via or ""), cf, comment_str)
            tr_code = str(ev.transition or "").strip()
            tr_label = TRANSITION_LABELS.get(tr_code, tr_code)
            act_kind = (
                "add"
                if tr_code in ("create", "insert_block", "attach_media", "bus_send")
                else ("delete" if tr_code in ("delete_block", "retract", "retract_alert") else "change")
            )
            epoch_min = int(ev.created_at.timestamp() // 60)
            for delta in (-1, 0, 1):
                seen_event_slots.add((actor_name, str(ev.entity_id), epoch_min + delta))
                seen_pub_windows.add((str(ev.entity_id), epoch_min + delta))
            combined_actions.append({
                "title": repr_txt or f"Объект #{ev.entity_id}",
                "model_name": model_name,
                "actor": actor_name,
                "via_badge": via_badge,
                "via_tone": via_tone,
                "transition_label": tr_label,
                "comment": comment_str[:110],
                "action_time": ev.created_at,
                "kind": act_kind,
                "url": admin_link,
            })

    if apps.is_installed("edw_intelligence"):
        try:
            IntelLog = apps.get_model("edw_intelligence", "IntelOperationLog")
            intel_logs_url = _admin_url_if_permitted(admin_site, request, IntelLog, "changelist")
            cat_labels = {
                "ingest": ("Ингест RNI", "Сбор потока"),
                "s1_triage": ("Триаж S1", "Оценка"),
                "llm_arbiter": ("Арбитр RNI", "Вердикт LLM"),
                "adaptation": ("Адаптация RNI", "Черновик"),
                "policy": ("Политика RNI", "Версия"),
                "matrix_bus": ("Шина Matrix", "Синхронизация"),
                "governor": ("Супервизор", "Control Plane"),
            }
            for op in IntelLog.objects.order_by("-created_at", "-id")[:12]:
                op_min = int(op.created_at.timestamp() // 60)
                if (
                    op.target_model == "publication"
                    and op.target_object_id
                    and op.category == "adaptation"
                    and (str(op.target_object_id), op_min) in seen_pub_windows
                ):
                    continue
                target_link = intel_logs_url
                if op.target_model and op.target_object_id:
                    try:
                        if op.target_model == "publication" and Pub is not None:
                            target_link = (
                                _admin_url_if_permitted(admin_site, request, Pub, "change", args=[op.target_object_id])
                                or intel_logs_url
                            )
                        elif "." in op.target_model:
                            t_cls = apps.get_model(op.target_model)
                            target_link = (
                                _admin_url_if_permitted(admin_site, request, t_cls, "change", args=[op.target_object_id])
                                or intel_logs_url
                            )
                    except Exception:
                        target_link = intel_logs_url
                if op.target_object_id:
                    for delta in (-1, 0, 1):
                        seen_event_slots.add((op.actor_label, str(op.target_object_id), op_min + delta))
                m_lbl, tr_lbl = cat_labels.get(op.category, ("RNI", op.action))
                if op.category == "policy":
                    if op.action == "policy_proposal_staged":
                        tr_lbl = "Заявка ИИ"
                    elif op.action == "policy_proposal_approved":
                        tr_lbl = "Утверждено"
                    elif op.action == "policy_proposal_rejected":
                        tr_lbl = "Отклонено"
                    elif "blocked" in op.action:
                        tr_lbl = "Защита"
                if op.level in ("error", "security") or any(
                    w in op.action for w in ("reject", "retract", "blocked")
                ):
                    op_kind = "delete"
                elif any(w in op.action for w in ("ingest", "accept", "out", "update", "draft")):
                    op_kind = "add"
                else:
                    op_kind = "change"
                combined_actions.append({
                    "title": op.target_repr or op.summary[:70],
                    "model_name": m_lbl,
                    "actor": (op.actor_label or "").split(":")[0].removeprefix("@"),
                    "via_badge": op.via_badge or "RNI",
                    "via_tone": op.via_tone or "rni",
                    "transition_label": tr_lbl,
                    "comment": (op.summary or "")[:115],
                    "action_time": op.created_at,
                    "kind": op_kind,
                    "url": target_link,
                })
        except Exception:
            pass

    log_qs = (
        LogEntry.objects.select_related("content_type", "user")
        .order_by("-action_time")[:12]
    )
    for entry in log_qs:
        actor_name = getattr(entry.user, "username", "") or ""
        epoch_min = int(entry.action_time.timestamp() // 60)
        if (actor_name, str(entry.object_id), epoch_min) in seen_event_slots:
            continue
        repr_txt = str(entry.object_repr or "").strip()
        if repr_txt == "/":
            repr_txt = "Главная страница (/)"
        action_kind = "add" if entry.is_addition() else ("delete" if entry.is_deletion() else "change")
        admin_link = ""
        if not entry.is_deletion():
            try:
                admin_link = entry.get_admin_url() or ""
            except Exception:
                admin_link = ""
        raw_msg = str(entry.change_message or "").strip()
        via_badge = ""
        via_tone = "mcp"
        comment_preview = ""
        if raw_msg.startswith(("[MCP", "[RNI", "[Matrix")):
            rb_end = raw_msg.find("]")
            if rb_end > 0:
                via_badge = raw_msg[1:rb_end].strip()
                comment_preview = raw_msg[rb_end + 1:].strip()[:110]
                if via_badge.startswith("Matrix"):
                    via_tone = "matrix"
                elif via_badge.startswith("RNI"):
                    via_tone = "rni"
        elif raw_msg and not raw_msg.startswith("["):
            comment_preview = raw_msg[:110]
        elif actor_name == "mcp_agent":
            via_badge = "MCP"
        combined_actions.append({
            "title": repr_txt or f"Объект #{entry.object_id}",
            "model_name": (entry.content_type.name if entry.content_type else "").capitalize(),
            "actor": actor_name,
            "via_badge": via_badge,
            "via_tone": via_tone if via_badge else "",
            "transition_label": "",
            "comment": comment_preview,
            "action_time": entry.action_time,
            "kind": action_kind,
            "url": admin_link,
        })

    combined_actions.sort(key=lambda item: item["action_time"], reverse=True)
    recent_actions = combined_actions[:7]

    return {
        "quick_actions": quick_actions,
        "site_public_url": site_public_url,
        "attention_items": attention_items,
        "publications": {
            **pub_stats,
            "url_all": pub_url,
            "url_published": f"{pub_url}?status__exact=published" if pub_url else "",
            "url_approval": f"{pub_url}?status__exact=on_approval" if pub_url else "",
            "url_editing": f"{pub_url}?status__exact=on_editing" if pub_url else "",
            "url_draft": f"{pub_url}?status__exact=draft" if pub_url else "",
        },
        "pages": {**page_stats, "url": page_url, "tree_url": page_tree_url},
        "persons": {**person_stats, "url": person_url},
        "warehouse": warehouse_stats,
        "forms_s1": forms_s1,
        "telemetry": telemetry,
        "ai_system": ai_stats,
        "recent_materials": recent_materials,
        "recent_actions": recent_actions,
        "events_url": events_url,
        "intel_logs_url": intel_logs_url,
    }


def configure_publisher_admin_dashboard(
    admin_site: admin.AdminSite | None = None,
    *,
    app_label: str | None = None,
) -> None:
    """Install the zero-dependency Editorial Command Center Dashboard, menu grouping & favicon context."""
    site = admin_site or admin.site
    configure_edw_admin_grouping(site, app_label=app_label)
    if getattr(site, "_edw_publisher_dashboard_configured", False):
        return

    site.index_template = "admin/edw_publisher/dashboard.html"

    orig_get_app_list = site.get_app_list

    def get_app_list(request, app_label_arg=None):
        apps_list = orig_get_app_list(request, app_label_arg)
        if app_label_arg is not None:
            return apps_list
        return regroup_publisher_app_list(apps_list)

    orig_each_context = site.each_context

    def each_context(request):
        ctx = orig_each_context(request)
        ctx["publisher_admin_favicon_url"] = _resolve_admin_favicon_url()
        ctx["publisher_admin_logo_url"] = _resolve_admin_logo_url()
        ctx["publisher_admin_brand_badge"] = _resolve_admin_brand_badge()
        return ctx

    orig_index = site.index

    def index(request, extra_context=None):
        extra = dict(extra_context or {})
        try:
            extra["publisher_dashboard"] = build_dashboard_context(request, site)
        except Exception:
            extra.setdefault("publisher_dashboard", None)
        return orig_index(request, extra_context=extra)

    site.get_app_list = get_app_list
    site.each_context = each_context
    site.index = index
    _install_site_branding_bridge(site)
    site._edw_publisher_dashboard_configured = True


def _install_site_branding_bridge(admin_site: admin.AdminSite) -> None:
    """Add a 1-click shortcut from django.contrib.sites.Site admin to SiteSettings branding."""
    if not apps.is_installed("django.contrib.sites"):
        return
    try:
        Site = apps.get_model("sites", "Site")
    except Exception:
        return
    site_ma = admin_site._registry.get(Site)
    if site_ma is None or getattr(site_ma, "_edw_publisher_branding_bridge", False):
        return

    from django.utils.html import format_html

    def branding_settings_shortcut(obj):
        SiteSettingsModel = _opt_model("SITE_SETTINGS_MODEL")
        if SiteSettingsModel is None or SiteSettingsModel not in admin_site._registry:
            return "—"
        opts = SiteSettingsModel._meta
        first_row = SiteSettingsModel.objects.order_by("id").first()
        try:
            if first_row is not None:
                target_url = reverse(f"{admin_site.name}:{opts.app_label}_{opts.model_name}_change", args=(first_row.pk,))
            else:
                target_url = reverse(f"{admin_site.name}:{opts.app_label}_{opts.model_name}_changelist")
        except NoReverseMatch:
            return "—"
        return format_html(
            '<div style="padding:10px 14px;border-radius:8px;background:#f0f7ff;border:1px solid #bfdbfe;'
            'display:inline-flex;align-items:center;gap:12px;flex-wrap:wrap;">'
            '<span>Логотип, favicon, водяной знак и карточки Open Graph теперь настраиваются централизованно '
            'в разделе <strong>«Настройки сайта»</strong>.</span>'
            '<a class="button" href="{}" style="padding:6px 12px;text-decoration:none;">'
            'Перейти в «Настройки сайта» →</a></div>',
            target_url,
        )

    branding_settings_shortcut.short_description = "Брендинг и Open Graph"

    orig_get_readonly = site_ma.get_readonly_fields
    orig_get_fields = site_ma.get_fields

    def get_readonly_fields(request, obj=None):
        ro = list(orig_get_readonly(request, obj))
        if "branding_settings_shortcut" not in ro:
            ro.append("branding_settings_shortcut")
        return tuple(ro)

    def get_fields(request, obj=None):
        flds = list(orig_get_fields(request, obj))
        if "branding_settings_shortcut" not in flds:
            flds.append("branding_settings_shortcut")
        return flds

    site_ma.branding_settings_shortcut = branding_settings_shortcut
    site_ma.get_readonly_fields = get_readonly_fields
    site_ma.get_fields = get_fields
    site_ma._edw_publisher_branding_bridge = True
