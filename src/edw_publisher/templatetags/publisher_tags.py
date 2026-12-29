from __future__ import annotations

import json

from django import template
from django.template.loader import get_template
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from ..blocks import registry as block_registry
from ..seo import jsonld as jsonld_mod
from ..seo.og import person_avatar_url as _build_person_avatar_url, site_branding_urls
from ..seo.site import absolute, is_canonical_host, site_settings

register = template.Library()


@register.simple_tag
def site_branding() -> dict[str, str]:
    """Expose SiteSettings branding file URLs (favicon, logo, logo_inverse, watermark, default_og_image)."""
    return site_branding_urls()


@register.simple_tag
def render_rich_html(html_str, entities=None):
    return mark_safe(block_registry.render_entity_refs(html_str or "", entities or {}))


@register.simple_tag(takes_context=True)
def render_block(context, block):
    try:
        tpl = get_template(block.template)
    except template.TemplateDoesNotExist:
        return ""
    ctx = context.flatten()
    ctx.update({
        "block": block,
        "data": block.data,
        "files": block.files,
        "entities": block.entities,
        "polls": getattr(block, "polls", {}),
        "forms": getattr(block, "forms", {}),
    })
    return tpl.render(ctx, context.get("request"))


@register.simple_tag(takes_context=True)
def render_blocks(context, blocks):
    return mark_safe("".join(render_block(context, b) for b in blocks or []))


@register.simple_tag
def jsonld(graph):
    return jsonld_mod.script_tag(graph) if graph else ""


@register.filter
def file_of(files, file_id):
    try:
        return files.get(int(file_id))
    except (TypeError, ValueError, AttributeError):
        return None


@register.filter
def entity_of(entities, pk):
    try:
        return entities.get(int(pk))
    except (TypeError, ValueError, AttributeError):
        return None


@register.filter
def poll_of(polls, pk):
    try:
        return (polls or {}).get(int(pk))
    except (TypeError, ValueError, AttributeError):
        return None


@register.filter
def form_of(forms_map, slug):
    if not forms_map or not slug:
        return None
    return forms_map.get(str(slug).strip())


_MD_CONSENT_LINK_RE = None
_AUTO_PRIVACY_PHRASE_RE = None


@register.filter
def render_consent_label(value, default_policy_url: str = "/otchety/personal-data/"):
    """Safely render form consent text with clickable Markdown ``[text](/url/)`` or auto-linked privacy policy phrase."""
    import re

    global _MD_CONSENT_LINK_RE, _AUTO_PRIVACY_PHRASE_RE
    if _MD_CONSENT_LINK_RE is None:
        _MD_CONSENT_LINK_RE = re.compile(r"\[([^\]]{2,160})\]\(((?:/|https://)[^\s)\"<>]{1,240})\)")
        _AUTO_PRIVACY_PHRASE_RE = re.compile(
            r"(Политик(?:ой|е|и|у)\s+(?:и\s+условиями\s+)?обработки\s+персональных\s+данных(?:\s*\(152-ФЗ\))?)",
            re.IGNORECASE,
        )

    raw = str(value or "")
    if not raw:
        return ""

    if _MD_CONSENT_LINK_RE.search(raw):
        parts: list[str] = []
        pos = 0
        for m in _MD_CONSENT_LINK_RE.finditer(raw):
            parts.append(escape(raw[pos:m.start()]))
            parts.append(
                str(
                    format_html(
                        '<a href="{}" target="_blank" rel="noopener" style="color:inherit;text-decoration:underline;">{}</a>',
                        m.group(2),
                        m.group(1),
                    )
                )
            )
            pos = m.end()
        parts.append(escape(raw[pos:]))
        return mark_safe("".join(parts))

    m_auto = _AUTO_PRIVACY_PHRASE_RE.search(raw)
    if m_auto and default_policy_url and default_policy_url.startswith("/"):
        before = escape(raw[:m_auto.start()])
        linked = format_html(
            '<a href="{}" target="_blank" rel="noopener" style="color:inherit;text-decoration:underline;">{}</a>',
            default_policy_url,
            m_auto.group(1),
        )
        after = escape(raw[m_auto.end():])
        return mark_safe(f"{before}{linked}{after}")

    return escape(raw)


@register.simple_tag(takes_context=True)
def render_publisher_form(context, form_or_slug, title_override="", is_modal=False):
    from django.conf import settings as dj_settings
    from ..forms_builder import get_form_definition_model, issue_form_challenge

    form_def = None
    if hasattr(form_or_slug, "slug") and hasattr(form_or_slug, "fields"):
        form_def = form_or_slug
    elif form_or_slug:
        Model = get_form_definition_model()
        if Model is not None:
            form_def = Model.objects.prefetch_related("fields").filter(slug=str(form_or_slug), is_active=True).first()
    if form_def is None:
        return ""
    req = context.get("request")
    tpl = get_template("edw_publisher/partials/dynamic_form.html")
    ctx = {
        "request": req,
        "form_def": form_def,
        "fields": list(form_def.fields.all().order_by("position", "id")),
        "challenge": issue_form_challenge(form_def.slug),
        "page_url": getattr(req, "path", "") if req is not None else "",
        "title_override": title_override,
        "is_modal": bool(is_modal),
        "csrf_cookie_name": getattr(dj_settings, "CSRF_COOKIE_NAME", "csrftoken") or "csrftoken",
    }
    return mark_safe(tpl.render(ctx, req))


@register.filter
def with_erid(url, erid):
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    token = (erid or "").strip()
    if not token or not url:
        return url
    parts = urlsplit(str(url))
    q = dict(parse_qsl(parts.query, keep_blank_values=True))
    q.setdefault("erid", token)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


@register.simple_tag(takes_context=True)
def poll_summary(context, poll):
    from ..views.polls import voted_option_ids

    if not poll:
        return {"voted": False, "is_open": False, "total": 0, "options": []}
    req = context.get("request")
    vids = voted_option_ids(req, poll)
    return {
        "voted": bool(vids),
        "voted_ids": vids,
        "is_open": poll.is_open(),
        "total": poll.total_votes(),
        "options": poll.options_summary(vids),
    }


@register.simple_tag(takes_context=True)
def abs_url(context, url):
    return absolute(url, context.get("request"))


@register.simple_tag(takes_context=True)
def verification_meta(context):
    s = site_settings()
    if not s:
        return ""
    out = []
    for name, value in (("yandex-verification", s.yandex_verification),
                        ("google-site-verification", s.google_verification),
                        ("zen-verification", s.zen_verification)):
        if value:
            out.append(format_html('<meta name="{}" content="{}">', name, value))
    return mark_safe("\n".join(out))


@register.simple_tag
def person_avatar_url(person, size=180):
    return _build_person_avatar_url(person, size=int(size or 180))


@register.inclusion_tag("edw_publisher/partials/counters.html", takes_context=True)
def counters(context):
    from django.conf import settings as dj_settings

    request = context.get("request")
    s = site_settings()
    counters_on = bool(getattr(dj_settings, "EDW_PUBLISHER_COUNTERS_ENABLED", True))
    enabled = bool(request and s and counters_on and is_canonical_host(request))
    return {"s": s, "enabled": enabled}


@register.simple_tag(takes_context=True)
def extra_head(context):
    request = context.get("request")
    s = site_settings()
    if not (request and s and s.extra_head_html and is_canonical_host(request)):
        return ""
    return mark_safe(s.extra_head_html)


def _parse_request_date_bounds(request):
    import datetime as _dt

    if request is None or not hasattr(request, "GET"):
        return None, None, ""
    raw_from = str(request.GET.get("date_from") or "").strip()[:10]
    raw_to = str(request.GET.get("date_to") or "").strip()[:10]
    raw_year = str(request.GET.get("year") or "").strip()

    d_from = None
    d_to = None
    try:
        if raw_from:
            d_from = _dt.date.fromisoformat(raw_from)
    except ValueError:
        d_from = None
    try:
        if raw_to:
            d_to = _dt.date.fromisoformat(raw_to)
    except ValueError:
        d_to = None

    if d_from is None and d_to is None and len(raw_year) == 4 and raw_year.isdigit():
        yr = int(raw_year)
        if 1900 <= yr <= 2100:
            d_from = _dt.date(yr, 1, 1)
            d_to = _dt.date(yr, 12, 31)

    if d_from and d_to and d_from > d_to:
        d_from, d_to = d_to, d_from

    label = ""
    if d_from and d_to:
        if d_from.month == 1 and d_from.day == 1 and d_to.month == 12 and d_to.day == 31 and d_from.year == d_to.year:
            label = f"{d_from.year} г."
        else:
            label = f"{d_from.isoformat()} — {d_to.isoformat()}"
    elif d_from:
        label = f"с {d_from.isoformat()}"
    elif d_to:
        label = f"по {d_to.isoformat()}"
    return d_from, d_to, label


def _apply_ssr_date_bounds(qs, model_cls, d_from, d_to):
    import datetime as _dt
    from django.conf import settings as dj_settings
    from django.db.models import DateTimeField, Q
    from django.utils import timezone

    if d_from is None and d_to is None:
        return qs

    custom_field = getattr(model_cls, "EDW_DATE_FILTER_FIELD", None)
    field_obj = None
    if custom_field and custom_field != "created_at":
        try:
            field_obj = model_cls._meta.get_field(custom_field)
        except Exception:
            field_obj = None

    def _bound_dt(d_obj, is_end: bool, is_datetime: bool):
        if not is_datetime:
            return d_obj
        dt_val = _dt.datetime.combine(d_obj, _dt.time.max if is_end else _dt.time.min)
        if getattr(dj_settings, "USE_TZ", False):
            dt_val = timezone.make_aware(dt_val, timezone.get_current_timezone())
        return dt_val

    for d_val, lookup, is_end in ((d_from, "gte", False), (d_to, "lte", True)):
        if d_val is None:
            continue
        if field_obj is not None:
            is_dt = isinstance(field_obj, DateTimeField)
            b_val = _bound_dt(d_val, is_end=is_end, is_datetime=is_dt)
            orm_path = (
                f"{model_cls._meta.model_name}__{custom_field}"
                if model_cls != qs.model and issubclass(model_cls, qs.model)
                else custom_field
            )
            if getattr(field_obj, "null", False) or orm_path != custom_field:
                b_fallback = _bound_dt(d_val, is_end=is_end, is_datetime=True)
                qs = qs.filter(
                    Q(**{f"{orm_path}__isnull": False, f"{orm_path}__{lookup}": b_val})
                    | Q(**{f"{orm_path}__isnull": True, f"created_at__{lookup}": b_fallback})
                )
            else:
                qs = qs.filter(**{f"{orm_path}__{lookup}": b_val})
        else:
            b_fallback = _bound_dt(d_val, is_end=is_end, is_datetime=True)
            qs = qs.filter(**{f"created_at__{lookup}": b_fallback})
    return qs


@register.inclusion_tag("edw_publisher/partials/datamart.html", takes_context=True)
def datamart(
    context,
    data_mart_id,
    limit=25,
    title="",
    template_name="data_mart",
    grid_class="",
    ssr=True,
    show_tree=True,
    date_filter="",
    date_label="",
    ordering="",
    view="",
):
    """React data mart (django-edw bundle) + SSR snapshot and ItemList JSON-LD.

    Variant B: React replaces the snapshot on mount; robots and LLM crawlers
    that do not execute JS read the snapshot (including ?year= / ?date_from= slices).
    """
    from edw import settings as edw_settings
    from edw.models.data_mart import DataMartModel

    request = context.get("request")
    dm = DataMartModel.objects.filter(pk=data_mart_id, active=True).first()
    d_from, d_to, active_date_period = _parse_request_date_bounds(request)
    items = []
    if dm is not None and ssr:
        Model = dm.entities_model
        qs = Model.objects.active().semantic_filter(dm.active_terms_ids,
                                                    exclude_value=dm.active_exclude_terms_ids or None)
        if hasattr(qs, "published") and Model.__name__.lower() == "publication":
            qs = qs.published()
        qs = edw_settings.filter_rest_queryset("entity_queryset_filter", qs, request=request, view=None)
        qs = _apply_ssr_date_bounds(qs, Model, d_from, d_to)
        eff_ordering = str(ordering or getattr(dm, "ordering", "") or "").strip()
        if eff_ordering:
            try:
                qs = qs.order_by(*[o.strip() for o in eff_ordering.split(",") if o.strip()])
            except Exception:
                pass
        items = list(qs[: int(limit)])
    no_tree_classes = {"hide-sidebar", "no-sidebar", "no-tree", "no-rubricator"}
    dm_classes = set(str(getattr(dm, "view_class", "") or "").split()) if dm is not None else set()
    explicit_show_tree = True if show_tree is None else bool(show_tree)
    hide_tree = (not explicit_show_tree) or (template_name == "data_mart_no_tree") or bool(dm_classes & no_tree_classes)
    effective_template_name = (
        "data_mart_no_tree"
        if (hide_tree and (not template_name or template_name == "data_mart"))
        else (template_name or "data_mart")
    )

    component_attrs = {}
    norm_df = str(date_filter or "").strip().lower()
    if norm_df in ("auto", "sidebar", "toolbar", "off"):
        component_attrs["data-date-filter"] = norm_df
    clean_dl = str(date_label or "").strip()
    if clean_dl:
        component_attrs["data-date-label"] = clean_dl

    entry_points = {}
    if dm is not None:
        req_params = [f"limit={int(limit)}"]
        if ordering:
            req_params.append(f"ordering={str(ordering).strip()}")
        ep_payload = {
            "name": title or dm.name,
            "url": "",
            "template_name": effective_template_name,
            "show_tree": not hide_tree,
            "request_params": req_params,
        }
        if view in ("tile", "list"):
            ep_payload["view_component"] = view
        entry_points[str(dm.pk)] = ep_payload
    graph = jsonld_mod.item_list(items, request, name=title or (dm.name if dm else "")) if items else None
    return {
        "dm": dm, "items": items, "title": title or (dm.name if dm else ""),
        "template_name": effective_template_name,
        "entry_points_json": json.dumps(entry_points, ensure_ascii=False),
        "component_attrs_json": json.dumps(component_attrs, ensure_ascii=False) if component_attrs else "",
        "active_date_period": active_date_period,
        "show_tree": (not hide_tree) and (effective_template_name not in ("related", "ssr_list")),
        "grid_class": grid_class,
        "itemlist_json": mark_safe(json.dumps({"@context": "https://schema.org", **graph}, ensure_ascii=False)
                                   .replace("</", "<\\/")) if graph else "",
        "request": request,
    }


@register.filter
def thumb_url(f, size="800x600"):
    """easy-thumbnails URL for a filer file; falls back to the original."""
    if not f:
        return ""
    try:
        from easy_thumbnails.files import get_thumbnailer

        w, h = (int(x) for x in str(size).split("x"))
        return get_thumbnailer(f.file).get_thumbnail({"size": (w, h), "crop": False, "upscale": False}).url
    except Exception:
        try:
            return f.url
        except Exception:
            return ""


@register.filter
def clean_media_caption(value):
    """Suppress technical camera filenames, Elementor %postname% placeholders, and hash captions."""
    import re

    txt = " ".join(str(value or "").split()).strip()
    if not txt:
        return ""
    low = txt.lower()
    if "% postname%" in low or "%postname%" in low:
        return ""
    if re.match(r"^(?:снимок экрана|screenshot)\b", low):
        return ""
    if re.search(r"\.(?:jpe?g|png|webp|gif|bmp|tiff?|svg)(?:__.*)?$", low):
        return ""
    if re.match(r"^(?:img|dsc|dscn|photo|image|pic|frame|mycollages|whatsapp|viber|telegram)[-_ ]?\d", low):
        return ""
    if re.match(r"^\d+(?:[-x_]\d+)*$", low):
        return ""
    if " " not in txt and not re.search(r"[а-яёА-ЯЁ]", txt):
        return ""
    if not re.search(r"[a-zA-Zа-яёА-ЯЁ]", txt):
        return ""
    return txt


@register.simple_tag
def resolve_gallery_items(data, files):
    """Hydrate valid gallery items with stage/thumb URLs, orientation, and smart fit hints."""
    raw_items = (data or {}).get("items") or []
    resolved = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        f = file_of(files, raw.get("file_id"))
        if not f:
            continue
        try:
            full_u = f.url
        except Exception:
            full_u = ""
        if not full_u:
            continue
        w = int(getattr(f, "width", 0) or 0)
        h = int(getattr(f, "height", 0) or 0)
        if w > 0 and h > 0:
            ratio = w / float(h)
            if ratio >= 1.65:
                orientation = "wide"
                fit = "contain"
            elif ratio < 1.20:
                orientation = "portrait" if h > w * 1.05 else "square"
                fit = "contain"
            else:
                orientation = "landscape"
                fit = "cover"
        else:
            orientation = "landscape"
            fit = "contain"
        cap = clean_media_caption(raw.get("caption"))
        author = " ".join(str(raw.get("author") or "").split()).strip()
        alt = clean_media_caption(raw.get("alt")) or cap
        idx = len(resolved)
        resolved.append({
            "idx": idx,
            "index": idx + 1,
            "file": f,
            "full_url": full_u,
            "stage_url": thumb_url(f, "1600x1200") or full_u,
            "thumb_url": thumb_url(f, "320x240") or full_u,
            "width": w,
            "height": h,
            "orientation": orientation,
            "fit": fit,
            "caption": cap,
            "author": author,
            "alt": alt,
        })
    return resolved


@register.filter
def pretty_size(num):
    try:
        num = float(num)
    except (TypeError, ValueError):
        return ""
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if num < 1024:
            return f"{num:.0f} {unit}" if unit == "Б" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} ТБ"


@register.simple_tag
def embed_src(data):
    """Normalise watch URLs to embeddable player URLs."""
    import re

    url = data.get("url", "")
    provider = data.get("provider")
    if provider == "youtube":
        m = re.search(r"(?:v=|youtu\.be/|embed/)([\w-]{11})", url)
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}" if m else url
    if provider == "rutube":
        m = re.search(r"rutube\.ru/(?:video|play/embed)/([0-9a-f]{32})", url)
        return f"https://rutube.ru/play/embed/{m.group(1)}" if m else url
    return url


@register.simple_tag
def esc(value):
    return escape(value)


@register.filter
def accent_quotes(value):
    """Wrap quoted «…» phrases inside display headlines in <em class='bb-title-accent'> for editorial serif contrast."""
    import re

    raw = str(value or "").strip()
    if not raw:
        return ""
    escaped = escape(raw)
    if raw.startswith("«") and raw.endswith("»") and raw.count("«") == 1:
        return mark_safe(escaped)
    accented = re.sub(
        r"(«[^«»]{2,120}»)",
        r'<em class="bb-title-accent">\1</em>',
        escaped,
    )
    return mark_safe(accented)


@register.simple_tag
def knowledge_search_config():
    from ..knowledge import get_portal_knowledge_settings

    return get_portal_knowledge_settings()


def _linkify_escaped_line(raw_line: str) -> str:
    import re

    md_pat = re.compile(r"\[([^\[\]]{1,240})\]\(((?:/(?!/)[^\s()]+|https?://[^\s()]+|mailto:[^\s()]+|tel:[^\s()]+))\)")
    bare_pat = re.compile(
        r"(?<![a-zA-Z0-9=/\"'])(https?://[^\s<>()]+|/(?:[a-z0-9][a-z0-9._-]*/)+[a-z0-9._-]*)"
    )

    def _anchor(href: str, label: str) -> str:
        ext = ' target="_blank" rel="noopener"' if href.startswith(("http://", "https://")) else ""
        return f'<a href="{escape(href)}"{ext}>{escape(label)}</a>'

    tokens: list[str] = []
    pos = 0
    for m in md_pat.finditer(raw_line):
        if m.start() > pos:
            tokens.append(_linkify_bare_chunk(raw_line[pos:m.start()], bare_pat, _anchor))
        tokens.append(_anchor(m.group(2), m.group(1)))
        pos = m.end()
    if pos < len(raw_line):
        tokens.append(_linkify_bare_chunk(raw_line[pos:], bare_pat, _anchor))
    return "".join(tokens)


def _linkify_bare_chunk(chunk: str, bare_pat, anchor_fn) -> str:
    out: list[str] = []
    pos = 0
    for m in bare_pat.finditer(chunk):
        if m.start() > pos:
            out.append(escape(chunk[pos:m.start()]))
        url = m.group(1)
        trail = ""
        while url and url[-1] in ".,;:!?)":
            trail = url[-1] + trail
            url = url[:-1]
        out.append(anchor_fn(url, url))
        if trail:
            out.append(escape(trail))
        pos = m.end()
    if pos < len(chunk):
        out.append(escape(chunk[pos:]))
    return "".join(out)


@register.filter
def inline_links_br(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    lines = [_linkify_escaped_line(line) for line in raw.splitlines()]
    return mark_safe("<br>".join(lines))


@register.filter
def inline_links_p(value):
    import re

    raw = str(value or "").strip()
    if not raw:
        return ""
    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    rendered = ["<p>" + "<br>".join(_linkify_escaped_line(line) for line in p.splitlines()) + "</p>" for p in paras]
    return mark_safe("".join(rendered))
