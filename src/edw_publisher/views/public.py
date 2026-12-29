"""Public site views: pages, publications, Markdown mirrors, feeds, robots,
llms.txt, sitemaps, preview and feedback. One catch-all router keeps legacy
Alder URLs (``/<section>/<pk>.html``) intact.
"""
from __future__ import annotations

import re

from django.apps import apps
from django.conf import settings as dj_settings
from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import index as sitemap_index
from django.contrib.sitemaps.views import sitemap as sitemap_view
from django.core import signing
from django.core.cache import cache
from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponsePermanentRedirect, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template import TemplateDoesNotExist
from django.template.loader import select_template
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST

from .. import conf, related, roles
from ..blocks.loader import blocks_text, load_blocks, referenced_publication_ids
from ..feedback import FeedbackForm
from ..seo import geo, jsonld
from ..seo.bots import classify
from ..seo.og import (
    HEIGHT as OG_HEIGHT,
    WIDTH as OG_WIDTH,
    _resolve_default_og_fallback,
    ensure_og_cover,
    person_avatar_url,
    resolve_page_og_image,
    resolve_publication_raw_image,
)
from ..seo.site import absolute, site_name, site_settings
from ..syndication import render_feed

PUB_RE = re.compile(r"^(?P<section>/(?:[\w\-]+/)*)(?P<pk>\d+)\.(?P<ext>html|md)$")
PERSON_MD_RE = re.compile(r"^(?P<section>/(?:[\w\-]+/)*)(?P<slug>[a-z0-9][a-z0-9\-]*)\.md$")
PERSON_SLUG_RE = re.compile(r"^(?P<section>/(?:[\w\-]+/)*)(?P<slug>[a-z0-9][a-z0-9\-]*)/$")


def _model(key):
    return apps.get_model(conf.get(key))


def _wants_markdown(request) -> bool:
    accept = request.META.get("HTTP_ACCEPT", "")
    return "text/markdown" in accept and "text/html" not in accept


def _can_staff_preview(request) -> bool:
    user = getattr(request, "user", None)
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and (getattr(user, "is_staff", False) or roles.has_role(user, roles.JOURNALIST))
    )


def _markdown_response(text: str, *, private_preview: bool = False) -> HttpResponse:
    resp = HttpResponse(text, content_type="text/markdown; charset=utf-8")
    patch_vary_headers(resp, ["Accept", "Cookie"] if private_preview else ["Accept"])
    resp["X-Robots-Tag"] = "noindex, nofollow" if private_preview else "noindex"
    if private_preview:
        resp["Cache-Control"] = "private, no-store"
    return resp


def _count_view(request, pub):
    if classify(request.META.get("HTTP_USER_AGENT")) != "human":
        return
    key = f"edwpub:views:{pub.pk}"
    if cache.add(key, 1, None) is False:
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, None)


def _term_names(entity, limit=8):
    return list(entity.terms.filter(active=True).exclude(slug__startswith="shape-")
                .exclude(slug__startswith="has-").values_list("name", flat=True)[:limit])


def _first_image_url(blocks):
    for b in blocks:
        if b.block_type == "figure" and b.data["file_id"] in b.files:
            return b.files[b.data["file_id"]].url
        if b.block_type == "gallery" and b.data["items"]:
            f = b.files.get(b.data["items"][0]["file_id"])
            if f:
                return f.url
        if b.block_type == "video" and b.data.get("poster_file_id"):
            pf = b.files.get(b.data["poster_file_id"])
            if pf:
                return pf.url
    return ""


def _layout_template(kind: str, key: str):
    from ..template_sandbox import resolve_layout_template

    return resolve_layout_template(kind, key)


def _page_for_path(path):
    Page = _model("PAGE_MODEL")
    return Page.objects.filter(path=path, active=True).first()


def _ensure_home_crumb(crumbs: list[tuple[str, str]], *, is_home: bool = False) -> list[tuple[str, str]]:
    if is_home or not crumbs:
        return crumbs
    if crumbs[0][1] != "/":
        return [("Главная", "/"), *crumbs]
    return [("Главная", "/"), *crumbs[1:]]


def _nav_roots():
    Page = _model("PAGE_MODEL")
    home = Page.objects.filter(path="/").first()
    if home is not None:
        kids = list(home.get_navigation_children())
        if kids:
            return kids
    return list(
        Page.objects.filter(parent__isnull=True, in_navigation=True, is_published=True, active=True)
        .exclude(path="/")
        .order_by("position", "title")
    )


def base_context(request) -> dict:
    return {"site_settings": site_settings(), "site_name": site_name(), "nav_roots": _nav_roots(),
            "feedback_form": FeedbackForm(request=request)}


def _effective_allow_index(request) -> bool:
    if getattr(dj_settings, "EDW_PUBLISHER_ALLOW_INDEX", True):
        return True
    canon = str(getattr(dj_settings, "CANONICAL_PRODUCTION_HOST", "") or "").strip().lower()
    req_host = (request.get_host() or "").split(":", 1)[0].strip().lower() if request is not None else ""
    return bool(canon and req_host == canon)


# --- publication -----------------------------------------------------------------

def publication_context(request, pub, preview: bool = False, *, blocks_override=None) -> dict:
    blocks = blocks_override if blocks_override is not None else load_blocks([pub.pk], live_only=not preview).get(pub.pk, [])
    url = absolute(pub.get_detail_url(), request)
    authors = related.authors(pub)
    section = _page_for_path(pub.section_path) if pub.section_path else None
    crumbs = [(p.menu_title or p.title, p.path) for p in (section.breadcrumbs if section else [])]
    crumbs.append((pub.title, pub.get_detail_url()))
    crumbs = _ensure_home_crumb(crumbs)

    registry = related.ShownRegistry(pub.pk, *referenced_publication_ids(blocks))
    story = related.story_relations(pub, registry)
    text_len = len(blocks_text(blocks))
    has_media = any(b.block_type in ("figure", "gallery", "embed") for b in blocks)
    read_also = related.read_also(pub, registry, limit=6)
    read_also = read_also[: related.adaptive_readalso_limit(text_len, has_media, len(read_also))]
    related_datamarts = related.related_datamart_sections(pub, registry, per_mart=4)
    more = [] if related_datamarts else related.more_in_section(pub, registry, limit=4)

    about = _term_names(pub)
    raw_photo_url, _, _ = resolve_publication_raw_image(pub)
    article_schema_image = raw_photo_url or _first_image_url(blocks)

    stored_og = getattr(pub, "og_image_path", "") or ""
    if stored_og:
        media_root = getattr(dj_settings, "MEDIA_ROOT", None)
        media_url = (getattr(dj_settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
        if media_root and stored_og.startswith(media_url):
            if not (apps and __import__("pathlib").Path(media_root) / stored_og.removeprefix(media_url)).is_file():
                stored_og = ""
    if not stored_og and not preview:
        stored_og = ensure_og_cover(pub)

    og_w: int | None = None
    og_h: int | None = None
    if stored_og:
        effective_og = stored_og
        if "/og_covers/" in stored_og:
            og_w, og_h = OG_WIDTH, OG_HEIGHT
    elif article_schema_image:
        effective_og = article_schema_image
    else:
        effective_og, og_w, og_h = _resolve_default_og_fallback()

    from edw.models.related import AdditionalEntityCharacteristicOrMarkModel

    project_url = (
        AdditionalEntityCharacteristicOrMarkModel.objects
        .filter(entity_id=pub.pk, term__slug__in=("redirect-url", "adres-sajta"))
        .values_list("value", flat=True)
        .first()
    ) or ""
    article_type = conf.get("ARTICLE_TYPE") or "Article"
    up_iso = pub.published_at.isoformat() if getattr(pub, "published_at", None) else ""
    graph = jsonld.graph(
        jsonld.breadcrumbs(crumbs, request),
        jsonld.article(pub, url, article_type=article_type, authors=authors, image_url=article_schema_image, about=about,
                       request=request),
        jsonld.faq_page(blocks), jsonld.videos(blocks, request=request, page_url=url, default_upload_date=up_iso),
        jsonld.quotations(blocks, request=request),
        request=request,
    )
    return {
        **base_context(request),
        "object": pub, "publication": pub, "blocks": blocks, "authors": authors, "section": section,
        "breadcrumbs": crumbs, "story": story, "read_also": read_also,
        "related_datamarts": related_datamarts, "more_in_section": more,
        "about": about, "project_url": project_url, "canonical_url": url,
        "markdown_url": absolute(pub.get_markdown_url(), request),
        "og_image": absolute(effective_og, request),
        "og_image_width": og_w,
        "og_image_height": og_h,
        "jsonld": graph, "preview": preview,
        "meta_title": pub.seo_title or f"{pub.title} — {site_name()}",
        "meta_description": pub.meta_description or pub.get_short_subtitle(30),
        "robots": (
            "noindex, nofollow"
            if (preview or not _effective_allow_index(request))
            else ("noindex, follow" if pub.no_index else "index, follow")
        ),
    }


def render_publication(request, pub, preview=False, *, template_override=None, layout_key_override=None, blocks_override=None):
    ctx = publication_context(request, pub, preview=preview, blocks_override=blocks_override)
    layout_key = layout_key_override if layout_key_override is not None else pub.effective_layout
    template = template_override or _layout_template("publication", layout_key)
    resp = HttpResponse(template.render(ctx, request))
    patch_vary_headers(resp, ["Accept", "Cookie"] if preview else ["Accept"])
    if preview:
        resp["X-Robots-Tag"] = "noindex, nofollow"
        resp["Cache-Control"] = "private, no-store"
    return resp


def publication_markdown(request, pub, *, preview: bool = False, blocks_override=None):
    blocks = blocks_override if blocks_override is not None else load_blocks([pub.pk], live_only=not preview).get(pub.pk, [])
    return geo.entity_markdown(pub, blocks, absolute(pub.get_detail_url(), request),
                               authors=related.authors(pub), about=_term_names(pub))


# --- page ------------------------------------------------------------------------

def page_context(request, page, *, blocks_override=None) -> dict:
    blocks = blocks_override if blocks_override is not None else load_blocks([page.pk]).get(page.pk, [])
    page_has_h1 = any("<h1" in str(b.data.get("html", "")).lower() for b in blocks)
    url = absolute(page.path, request)
    crumbs = _ensure_home_crumb(
        [(p.menu_title or p.title, p.path) for p in page.breadcrumbs],
        is_home=page.is_home,
    )
    page_up_iso = page.updated_at.isoformat() if getattr(page, "updated_at", None) else ""
    nodes = [jsonld.breadcrumbs(crumbs, request) if not page.is_home else None,
             {"@type": "WebPage", "@id": url + "#webpage", "url": url, "name": page.seo_title or page.title,
              "description": page.meta_description or page.lead, "inLanguage": "ru-RU",
              "isPartOf": {"@id": absolute("/", request).rstrip("/") + "/#website"}},
             jsonld.faq_page(blocks),
             jsonld.videos(blocks, request=request, page_url=url, default_upload_date=page_up_iso)]
    return {
        **base_context(request),
        "object": page, "page": page, "blocks": blocks, "breadcrumbs": crumbs, "canonical_url": url,
        "markdown_url": absolute(f"{page.path}index.md", request), "jsonld": jsonld.graph(*nodes, request=request),
        "meta_title": page.seo_title or (site_name() if page.is_home else f"{page.title} — {site_name()}"),
        "meta_description": page.meta_description or page.lead,
        "meta_keywords": page.meta_keywords,
        "robots": (
            "noindex, nofollow"
            if not _effective_allow_index(request)
            else ("noindex, follow" if page.no_index else "index, follow")
        ),
        "children": list(page.get_navigation_children()),
        "page_has_h1": page_has_h1,
        **_page_og_meta(request, page, blocks),
    }


def _page_og_meta(request, page, blocks) -> dict:
    og_url, og_w, og_h = resolve_page_og_image(
        page,
        first_block_image=_first_image_url(blocks),
        allow_generate=True,
    )
    return {
        "og_image": absolute(og_url, request),
        "og_image_width": og_w,
        "og_image_height": og_h,
    }


def render_page(request, page, preview=False, *, template_override=None, layout_key_override=None, blocks_override=None):
    ctx = page_context(request, page, blocks_override=blocks_override)
    ctx["preview"] = preview
    layout_key = (
        layout_key_override
        if layout_key_override is not None
        else (page.layout_key or ("home" if page.is_home else ""))
    )
    template = template_override or _layout_template("page", layout_key)
    resp = HttpResponse(template.render(ctx, request))
    patch_vary_headers(resp, ["Accept", "Cookie"] if preview else ["Accept"])
    if preview:
        resp["X-Robots-Tag"] = "noindex, nofollow"
        resp["Cache-Control"] = "private, no-store"
    return resp


def page_markdown(request, page, *, blocks_override=None):
    blocks = blocks_override if blocks_override is not None else load_blocks([page.pk]).get(page.pk, [])
    return geo.entity_markdown(page, blocks, absolute(page.path, request))


# --- person / CV -----------------------------------------------------------------

def _person_competency_terms(person, limit: int = 24) -> list:
    return list(
        person.terms.filter(active=True)
        .exclude(path__startswith="entity/")
        .exclude(path__startswith="person-group")
        .exclude(path__startswith="content-shape")
        .exclude(path__startswith="added-")
        .order_by("path", "name")[:limit]
    )


def _lookup_person_by_slug(slug: str, *, allow_preview: bool = False):
    person_model_name = conf.get("PERSON_MODEL")
    if not person_model_name or not slug:
        return None, False
    Person = apps.get_model(person_model_name)
    base_qs = Person.objects.filter(slug=slug, is_anonymous=False, is_service_agent=False)
    live = base_qs.filter(active=True, is_published=True).first()
    if live is not None:
        return live, False
    if allow_preview:
        draft = base_qs.first()
        if draft is not None:
            return draft, True
    return None, False


def person_context(request, person, preview: bool = False, *, blocks_override=None) -> dict:
    blocks = blocks_override if blocks_override is not None else load_blocks([person.pk], live_only=not preview).get(person.pk, [])
    url = absolute(person.get_detail_url(), request)
    section = _page_for_path(person.effective_section_path)
    crumbs = [(p.menu_title or p.title, p.path) for p in (section.breadcrumbs if section else [])]
    crumbs.append((person.name, person.get_detail_url()))
    crumbs = _ensure_home_crumb(crumbs)

    comp_terms = _person_competency_terms(person)
    comp_names = [t.name for t in comp_terms]
    related_pubs = related.person_related_publications(person, blocks=blocks, limit=12)

    photo_url = ""
    og_photo_url = ""
    if getattr(person, "photo_id", None) and getattr(person, "photo", None):
        try:
            photo_url = person_avatar_url(person, size=240) or person.photo.url
            og_photo_url = person_avatar_url(person, size=512) or photo_url
        except Exception:
            photo_url = ""
            og_photo_url = ""
    effective_img = og_photo_url or _first_image_url(blocks)

    per_up_iso = person.updated_at.isoformat() if getattr(person, "updated_at", None) else ""
    graph = jsonld.graph(
        jsonld.breadcrumbs(crumbs, request),
        jsonld.profile_page(
            person, url, blocks=blocks, competencies=comp_names, image_url=effective_img, request=request
        ),
        jsonld.faq_page(blocks),
        jsonld.videos(blocks, request=request, page_url=url, default_upload_date=per_up_iso),
        request=request,
    )
    meta_desc = (
        person.meta_description
        or person.geo_summary
        or person.headline
        or person.get_short_subtitle(30)
    )
    title_suffix = f" — {person.position}" if person.position else ""
    social_og_img = effective_img
    social_og_w: int | None = 512 if og_photo_url else None
    social_og_h: int | None = 512 if og_photo_url else None
    if not social_og_img:
        social_og_img, social_og_w, social_og_h = _resolve_default_og_fallback()
        if not social_og_img:
            home_page = _page_for_path("/")
            if home_page is not None:
                social_og_img, social_og_w, social_og_h = resolve_page_og_image(home_page, allow_generate=not preview)

    return {
        **base_context(request),
        "object": person,
        "person": person,
        "blocks": blocks,
        "competency_terms": comp_terms,
        "competencies": comp_names,
        "related_publications": related_pubs,
        "section": section,
        "breadcrumbs": crumbs,
        "canonical_url": url,
        "markdown_url": absolute(person.get_markdown_url(), request) if person.get_markdown_url() else "",
        "og_image": absolute(social_og_img, request) if social_og_img else "",
        "og_image_width": social_og_w,
        "og_image_height": social_og_h,
        "photo_url": photo_url,
        "jsonld": graph,
        "preview": preview,
        "meta_title": person.seo_title or f"{person.name}{title_suffix} — CV · {site_name()}",
        "meta_description": meta_desc,
        "robots": (
            "noindex, nofollow"
            if (preview or not _effective_allow_index(request))
            else ("noindex, follow" if person.no_index else "index, follow")
        ),
    }


def render_person(request, person, preview: bool = False, *, template_override=None, layout_key_override=None, blocks_override=None):
    ctx = person_context(request, person, preview=preview, blocks_override=blocks_override)
    layout_key = layout_key_override if layout_key_override is not None else person.effective_layout
    template = template_override or _layout_template("person", layout_key)
    resp = HttpResponse(template.render(ctx, request))
    patch_vary_headers(resp, ["Accept", "Cookie"] if preview else ["Accept"])
    if preview:
        resp["X-Robots-Tag"] = "noindex, nofollow"
        resp["Cache-Control"] = "private, no-store"
    return resp


def person_markdown(request, person, *, preview: bool = False, blocks_override=None) -> str:
    blocks = blocks_override if blocks_override is not None else load_blocks([person.pk], live_only=not preview).get(person.pk, [])
    comp_names = [t.name for t in _person_competency_terms(person)]
    md = geo.entity_markdown(
        person,
        blocks,
        absolute(person.get_detail_url(), request),
        about=comp_names,
    )
    rel_pubs = related.person_related_publications(person, blocks=blocks, limit=12)
    if rel_pubs:
        extra = ["", "## Связанные проекты и публикации", ""]
        for pub in rel_pubs:
            extra.append(f"- [{pub.title}]({absolute(pub.get_detail_url(), request)})")
        md = md.rstrip() + "\n" + "\n".join(extra) + "\n"
    return md


# --- router ----------------------------------------------------------------------

def _legacy_redirect_model():
    mname = conf.get("LEGACY_REDIRECT_MODEL")
    return apps.get_model(mname) if mname else None


def _build_redirect_response(dest: str, status_code: int = 301) -> HttpResponse:
    if int(status_code) == 302:
        return HttpResponseRedirect(dest)
    return HttpResponsePermanentRedirect(dest)


def _resolve_legacy_redirect(request, path: str) -> HttpResponse | None:
    """Resolve many-to-one ``BaseLegacyRedirect`` entries, WP ``/?p=<id>`` links, and ``legacy_url`` fields."""
    from urllib.parse import quote, unquote

    RedirectModel = _legacy_redirect_model()

    # 1. WordPress query-string links on root: /?p=10536, /?page_id=6228, /?attachment_id=77
    if RedirectModel is not None and path == "/":
        for qparam, prefix in (("p", "wp:post:"), ("page_id", "wp:page:"), ("attachment_id", "wp:media:")):
            raw_id = (request.GET.get(qparam) or "").strip()
            if raw_id.isdigit():
                candidates = [f"{prefix}{raw_id}", f"wp:post:{raw_id}", f"wp:page:{raw_id}", f"wp:media:{raw_id}", f"wp:{raw_id}"]
                hit = (
                    RedirectModel.objects.filter(is_active=True, legacy_source_id__in=candidates)
                    .select_related("target_entity", "target_file")
                    .first()
                )
                if hit is not None:
                    if hit.http_status == 410:
                        RedirectModel.objects.filter(pk=hit.pk).update(hits_count=F("hits_count") + 1)
                        return HttpResponse("Gone", status=410)
                    dest = hit.resolve_destination()
                    if dest:
                        RedirectModel.objects.filter(pk=hit.pk).update(hits_count=F("hits_count") + 1)
                        return _build_redirect_response(dest, hit.http_status)

    # 2. Path-based lookup (exact, trailing-slash normalized, decoded UTF-8, and upper/lower percent-encoded)
    decoded_path = unquote(path)
    stripped = decoded_path.rstrip("/")
    pct_upper = quote(stripped, safe="/:@!$&'()*+,;=-._~") if stripped else ""
    pct_lower = re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), pct_upper) if pct_upper else ""
    variants: list[str] = []
    for cand in (
        path,
        decoded_path,
        f"{stripped}/" if stripped else "/",
        stripped or "/",
        f"{pct_upper}/" if pct_upper else "",
        pct_upper,
        f"{pct_lower}/" if pct_lower else "",
        pct_lower,
    ):
        if cand and cand not in variants:
            variants.append(cand)

    if RedirectModel is not None:
        rows = list(
            RedirectModel.objects.filter(is_active=True, old_path__in=variants)
            .select_related("target_entity", "target_file")
        )
        by_old = {r.old_path: r for r in rows}
        for v in variants:
            hit = by_old.get(v)
            if hit is None:
                continue
            if hit.http_status == 410:
                RedirectModel.objects.filter(pk=hit.pk).update(hits_count=F("hits_count") + 1)
                return HttpResponse("Gone", status=410)
            dest = hit.resolve_destination()
            if dest and dest != path:
                RedirectModel.objects.filter(pk=hit.pk).update(hits_count=F("hits_count") + 1)
                return _build_redirect_response(dest, hit.http_status)

    # 3. Built-in single-string legacy_url on Publication and Page (slash-insensitive)
    Pub = _model("PUBLICATION_MODEL")
    Page = _model("PAGE_MODEL")
    pub_legacy = Pub.objects.published().filter(legacy_url__in=variants).first()
    if pub_legacy is not None and pub_legacy.get_absolute_url() != path:
        return HttpResponsePermanentRedirect(pub_legacy.get_absolute_url())
    page_legacy = Page.objects.filter(legacy_url__in=variants, active=True, is_published=True).first()
    if page_legacy is not None and page_legacy.get_absolute_url() != path:
        return HttpResponsePermanentRedirect(page_legacy.get_absolute_url())
    return None


def router(request, path=""):
    path = "/" + path.lstrip("/")
    Pub = _model("PUBLICATION_MODEL")
    Page = _model("PAGE_MODEL")

    # Early check for WordPress /?p=<id> or /?page_id=<id> query redirects on root '/'
    if path == "/" and any(k in request.GET for k in ("p", "page_id", "attachment_id")):
        wp_q_redir = _resolve_legacy_redirect(request, path)
        if wp_q_redir is not None:
            request._edwpub_route = "legacy_redirect"
            return wp_q_redir

    feed_name = conf.get("FEED_MODEL")
    if feed_name:
        feed = apps.get_model(feed_name).objects.filter(path=path, is_active=True).first()
        if feed is not None:
            request._edwpub_route = f"feed:{feed.adapter_key}"
            body, ctype = render_feed(feed, request)
            return HttpResponse(body, content_type=ctype)

    m = PUB_RE.match(path)
    if m:
        pk = int(m["pk"])
        pub = Pub.objects.published().filter(pk=pk).first()
        is_preview = False
        if pub is None and _can_staff_preview(request):
            pub = Pub.objects.filter(pk=pk).first()
            is_preview = True
        if pub is None or path not in (pub.get_detail_url(), pub.get_markdown_url()):
            legacy_pub_redir = _resolve_legacy_redirect(request, path)
            if legacy_pub_redir is not None:
                request._edwpub_route = "legacy_redirect"
                return legacy_pub_redir
        if pub is None:
            raise Http404
        canonical = pub.get_detail_url()
        canonical_md = pub.get_markdown_url()
        if m["ext"] == "md":
            if not is_preview and path != canonical_md:
                return HttpResponsePermanentRedirect(canonical_md)
            request._edwpub_route = "preview:md" if is_preview else "publication:md"
            return _markdown_response(
                publication_markdown(request, pub, preview=is_preview),
                private_preview=is_preview,
            )
        if not is_preview and path != canonical:
            return HttpResponsePermanentRedirect(canonical)
        if not is_preview:
            _count_view(request, pub)
        if _wants_markdown(request):
            request._edwpub_route = "preview:md" if is_preview else "publication:md"
            return _markdown_response(
                publication_markdown(request, pub, preview=is_preview),
                private_preview=is_preview,
            )
        if not is_preview:
            redir_target = pub.get_redirect_url()
            if redir_target:
                request._edwpub_route = "publication:redirect"
                return HttpResponseRedirect(pub.with_erid_url(redir_target))
        request._edwpub_route = "preview" if is_preview else "publication"
        return render_publication(request, pub, preview=is_preview)

    if path.endswith("/index.md"):
        page_path = path.removesuffix("index.md")
        page = Page.objects.filter(path=page_path, active=True, is_published=True).first()
        is_preview = False
        if page is None and _can_staff_preview(request):
            page = Page.objects.filter(path=page_path).first()
            is_preview = True
        if page is None:
            raise Http404
        request._edwpub_route = "preview:md" if is_preview else "page:md"
        return _markdown_response(page_markdown(request, page), private_preview=is_preview)

    if not path.endswith("/"):
        pm_md = PERSON_MD_RE.match(path)
        if pm_md and pm_md["slug"] != "index":
            person_obj, is_preview = _lookup_person_by_slug(pm_md["slug"], allow_preview=_can_staff_preview(request))
            if person_obj is not None:
                canonical_md = person_obj.get_markdown_url()
                if not is_preview and canonical_md and path != canonical_md:
                    return HttpResponsePermanentRedirect(canonical_md)
                request._edwpub_route = "preview:md" if is_preview else "person:md"
                return _markdown_response(
                    person_markdown(request, person_obj, preview=is_preview),
                    private_preview=is_preview,
                )

        from django.urls import Resolver404, resolve

        try:
            match = resolve(path + "/")
            if match.view_name != "edw_publisher:router":
                qs = request.META.get("QUERY_STRING", "")
                target = f"{path}/?{qs}" if qs else f"{path}/"
                return HttpResponsePermanentRedirect(target)
        except Resolver404:
            pass
        if Page.objects.filter(path=path + "/", active=True, is_published=True).exists():
            return HttpResponsePermanentRedirect(path + "/")
        pm_slash = PERSON_SLUG_RE.match(path + "/")
        if pm_slash:
            person_obj, _ = _lookup_person_by_slug(pm_slash["slug"], allow_preview=_can_staff_preview(request))
            if person_obj is not None:
                return HttpResponsePermanentRedirect(person_obj.get_detail_url())
    page = Page.objects.filter(path=path, active=True, is_published=True).first()
    if page is not None:
        if _wants_markdown(request):
            request._edwpub_route = "page:md"
            return _markdown_response(page_markdown(request, page))
        request._edwpub_route = "page"
        return render_page(request, page)

    pm = PERSON_SLUG_RE.match(path)
    if pm:
        person_obj, is_preview = _lookup_person_by_slug(pm["slug"], allow_preview=_can_staff_preview(request))
        if person_obj is not None:
            canonical_url = person_obj.get_detail_url()
            if not is_preview and path != canonical_url:
                return HttpResponsePermanentRedirect(canonical_url)
            if _wants_markdown(request):
                request._edwpub_route = "preview:md" if is_preview else "person:md"
                return _markdown_response(
                    person_markdown(request, person_obj, preview=is_preview),
                    private_preview=is_preview,
                )
            request._edwpub_route = "preview" if is_preview else "person"
            return render_person(request, person_obj, preview=is_preview)

    # Legacy redirects (BaseLegacyRedirect N->1 table + Publication/Page legacy_url, only for live objects).
    legacy_resp = _resolve_legacy_redirect(request, path)
    if legacy_resp is not None:
        request._edwpub_route = "legacy_redirect"
        return legacy_resp
    raise Http404


# --- preview ---------------------------------------------------------------------

def preview_token(pub) -> str:
    return signing.dumps({"pk": pub.pk, "kind": "publication"}, salt=conf.get("PREVIEW_SALT"))


def preview_url(pub) -> str:
    return f"/preview/{preview_token(pub)}/"


def preview_markdown_url(pub) -> str:
    return f"/preview/{preview_token(pub)}.md"


def person_preview_token(person) -> str:
    return signing.dumps({"pk": person.pk, "kind": "person"}, salt=conf.get("PREVIEW_SALT"))


def person_preview_url(person) -> str:
    return f"/preview/{person_preview_token(person)}/"


def person_preview_markdown_url(person) -> str:
    return f"/preview/{person_preview_token(person)}.md"


def page_preview_token(page) -> str:
    return signing.dumps({"pk": page.pk, "kind": "page"}, salt=conf.get("PREVIEW_SALT"))


def page_preview_url(page) -> str:
    return f"/preview/{page_preview_token(page)}/"


def page_preview_markdown_url(page) -> str:
    return f"/preview/{page_preview_token(page)}.md"


def preview(request, token, as_markdown: bool = False):
    try:
        data = signing.loads(token, salt=conf.get("PREVIEW_SALT"), max_age=conf.get("PREVIEW_MAX_AGE"))
    except signing.BadSignature:
        raise Http404 from None

    from ..preview_access import attach_preview_access_cookie

    want_md = bool(as_markdown or request.GET.get("format") == "md" or _wants_markdown(request))
    rev_id = data.get("rev_id")
    if rev_id:
        from .. import revisions

        Rev = revisions.revision_model()
        if Rev is None:
            raise Http404
        rev = get_object_or_404(Rev, pk=int(rev_id))
        rkind, virtual_obj, vblocks = revisions.build_virtual_preview(rev)
        if rkind == "page":
            if want_md:
                request._edwpub_route = "preview:md"
                resp = _markdown_response(page_markdown(request, virtual_obj, blocks_override=vblocks), private_preview=True)
            else:
                request._edwpub_route = "preview"
                resp = render_page(request, virtual_obj, preview=True, blocks_override=vblocks)
        elif rkind == "person":
            if want_md:
                request._edwpub_route = "preview:md"
                resp = _markdown_response(person_markdown(request, virtual_obj, preview=True, blocks_override=vblocks), private_preview=True)
            else:
                request._edwpub_route = "preview"
                resp = render_person(request, virtual_obj, preview=True, blocks_override=vblocks)
        else:
            if want_md:
                request._edwpub_route = "preview:md"
                resp = _markdown_response(publication_markdown(request, virtual_obj, preview=True, blocks_override=vblocks), private_preview=True)
            else:
                request._edwpub_route = "preview"
                resp = render_publication(request, virtual_obj, preview=True, blocks_override=vblocks)
        return attach_preview_access_cookie(request, resp, entity_id=rev.entity_id, rev_id=rev.pk)

    kind = data.get("kind", "publication")
    target_pk = int(data["pk"])
    if kind == "page":
        page_obj = get_object_or_404(_model("PAGE_MODEL"), pk=target_pk)
        if want_md:
            request._edwpub_route = "preview:md"
            resp = _markdown_response(page_markdown(request, page_obj), private_preview=True)
        else:
            request._edwpub_route = "preview"
            resp = render_page(request, page_obj, preview=True)
        return attach_preview_access_cookie(request, resp, entity_id=page_obj.pk)
    if kind == "person":
        person_obj = get_object_or_404(_model("PERSON_MODEL"), pk=target_pk)
        if want_md:
            request._edwpub_route = "preview:md"
            resp = _markdown_response(person_markdown(request, person_obj, preview=True), private_preview=True)
        else:
            request._edwpub_route = "preview"
            resp = render_person(request, person_obj, preview=True)
        return attach_preview_access_cookie(request, resp, entity_id=person_obj.pk)
    pub = get_object_or_404(_model("PUBLICATION_MODEL"), pk=target_pk)
    if want_md:
        request._edwpub_route = "preview:md"
        resp = _markdown_response(publication_markdown(request, pub, preview=True), private_preview=True)
    else:
        request._edwpub_route = "preview"
        resp = render_publication(request, pub, preview=True)
    return attach_preview_access_cookie(request, resp, entity_id=pub.pk)


# --- GEO / robots / sitemaps -------------------------------------------------------

def robots(request):
    allow = getattr(dj_settings, "EDW_PUBLISHER_ALLOW_INDEX", True)
    return HttpResponse(geo.robots_txt(request, allow_index=allow), content_type="text/plain; charset=utf-8")


def llms(request, full=False):
    key = f"edwpub:seo:llms:{int(full)}"
    body = cache.get(key)
    if body is None:
        Page = _model("PAGE_MODEL")
        Pub = _model("PUBLICATION_MODEL")
        person_model_name = conf.get("PERSON_MODEL")
        Person = apps.get_model(person_model_name) if person_model_name else None
        pages = list(Page.objects.filter(active=True, is_published=True, no_index=False).order_by("path"))
        pubs = list(Pub.objects.published().filter(no_index=False).order_by("-published_at")[:500])
        persons = (
            list(
                Person.objects.filter(
                    active=True, is_published=True, no_index=False, is_anonymous=False, is_service_agent=False
                )
                .exclude(slug="")
                .order_by("sort_order", "name")
            )
            if Person is not None
            else []
        )
        bodies = None
        if full:
            bmap = load_blocks([p.pk for p in pubs] + [p.pk for p in pages] + [p.pk for p in persons])
            bodies = [geo.entity_markdown(p, bmap.get(p.pk, []), absolute(p.path, request)) for p in pages]
            bodies += [
                geo.entity_markdown(
                    p, bmap.get(p.pk, []), absolute(p.get_detail_url(), request),
                    about=[t.name for t in _person_competency_terms(p)],
                )
                for p in persons
            ]
            bodies += [geo.entity_markdown(p, bmap.get(p.pk, []), absolute(p.get_detail_url(), request))
                       for p in pubs]
        body = geo.llms_txt(pages, pubs, request, full=full, full_bodies=bodies, persons=persons)
        cache.set(key, body, 900)
    request._edwpub_route = "llms"
    return HttpResponse(body, content_type="text/plain; charset=utf-8")


class PagesSitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.6

    def items(self):
        return _model("PAGE_MODEL").objects.filter(active=True, is_published=True, no_index=False).order_by("path")

    def location(self, obj):
        return obj.path

    def lastmod(self, obj):
        return obj.updated_at


class PersonsSitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.6

    def items(self):
        person_model_name = conf.get("PERSON_MODEL")
        if not person_model_name:
            return []
        Person = apps.get_model(person_model_name)
        return (
            Person.objects.filter(
                active=True, is_published=True, no_index=False, is_anonymous=False, is_service_agent=False
            )
            .exclude(slug="")
            .order_by("sort_order", "name")
        )

    def location(self, obj):
        return obj.get_detail_url()

    def lastmod(self, obj):
        return obj.updated_at


class PublicationsSitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.5
    limit = 5000

    def items(self):
        return _model("PUBLICATION_MODEL").objects.published().filter(no_index=False).order_by("-published_at")

    def lastmod(self, obj):
        return obj.updated_at


class LatestPublicationsSitemap(PublicationsSitemap):
    changefreq = "hourly"
    priority = 0.8

    def items(self):
        return super().items()[:100]


SITEMAPS = {"pages": PagesSitemap, "persons": PersonsSitemap, "last-publications": LatestPublicationsSitemap,
            "publications": PublicationsSitemap}


def sitemap_root(request):
    request._edwpub_route = "sitemap"
    return sitemap_index(request, sitemaps=SITEMAPS, sitemap_url_name="edw_publisher:sitemap-section")


def sitemap_section(request, section):
    if section not in SITEMAPS:
        feed_name = conf.get("FEED_MODEL")
        if feed_name:
            feed = apps.get_model(feed_name).objects.filter(path=f"/sitemap-{section}.xml", is_active=True).first()
            if feed is not None:
                request._edwpub_route = f"feed:{feed.adapter_key}"
                body, ctype = render_feed(feed, request)
                return HttpResponse(body, content_type=ctype)
        if section == "news":
            import datetime as dt

            from ..syndication.adapters import get_adapter

            request._edwpub_route = "sitemap:news"
            cache_key = "edwpub:seo:sitemap-news"
            body = cache.get(cache_key)
            adapter = get_adapter("google_news_sitemap")
            if body is None:
                cutoff = timezone.now() - dt.timedelta(hours=48)
                Pub = _model("PUBLICATION_MODEL")
                items = list(
                    Pub.objects.published()
                    .filter(no_index=False, published_at__gte=cutoff)
                    .order_by("-published_at")[:1000]
                )
                body = adapter.render(None, items, {}, request)
                cache.set(cache_key, body, 300)
            return HttpResponse(body, content_type=adapter.content_type)
    request._edwpub_route = "sitemap"
    return sitemap_view(request, sitemaps=SITEMAPS, section=section)


# --- feedback --------------------------------------------------------------------

@require_POST
def feedback(request):
    form = FeedbackForm(request.POST, request=request)
    if form.is_valid():
        sent = form.send()
        return JsonResponse({"ok": True, "sent": sent})
    return JsonResponse({"ok": False, "errors": form.errors.get_json_data()}, status=400)


def not_found(request, exception=None):
    try:
        return render(request, "404.html", base_context(request), status=404)
    except TemplateDoesNotExist:
        return HttpResponse("Not found", status=404)
