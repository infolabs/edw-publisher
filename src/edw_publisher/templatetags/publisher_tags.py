from __future__ import annotations

import json

from django import template
from django.template.loader import get_template
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from ..blocks import registry as block_registry
from ..seo import jsonld as jsonld_mod
from ..seo.og import person_avatar_url as _build_person_avatar_url
from ..seo.site import absolute, is_canonical_host, site_settings

register = template.Library()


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


@register.simple_tag(takes_context=True)
def render_publisher_form(context, form_or_slug, title_override="", is_modal=False):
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


@register.inclusion_tag("edw_publisher/partials/datamart.html", takes_context=True)
def datamart(context, data_mart_id, limit=25, title="", template_name="data_mart", grid_class="", ssr=True, show_tree=True):
    """React data mart (django-edw bundle) + SSR snapshot and ItemList JSON-LD.

    Variant B: React replaces the snapshot on mount; robots and LLM crawlers
    that do not execute JS read the snapshot.
    """
    from edw import settings as edw_settings
    from edw.models.data_mart import DataMartModel

    request = context.get("request")
    dm = DataMartModel.objects.filter(pk=data_mart_id, active=True).first()
    items = []
    if dm is not None and ssr:
        Model = dm.entities_model
        qs = Model.objects.active().semantic_filter(dm.active_terms_ids,
                                                    exclude_value=dm.active_exclude_terms_ids or None)
        if hasattr(qs, "published") and Model.__name__.lower() == "publication":
            qs = qs.published()
        qs = edw_settings.filter_rest_queryset("entity_queryset_filter", qs, request=request, view=None)
        ordering = getattr(dm, "ordering", None)
        if ordering:
            try:
                qs = qs.order_by(*[o.strip() for o in ordering.split(",") if o.strip()])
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

    entry_points = {}
    if dm is not None:
        entry_points[str(dm.pk)] = {
            "name": title or dm.name,
            "url": "",
            "template_name": effective_template_name,
            "show_tree": not hide_tree,
            "request_params": [f"limit={int(limit)}"],
        }
    graph = jsonld_mod.item_list(items, request, name=title or (dm.name if dm else "")) if items else None
    return {
        "dm": dm, "items": items, "title": title or (dm.name if dm else ""),
        "template_name": effective_template_name,
        "entry_points_json": json.dumps(entry_points, ensure_ascii=False),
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
