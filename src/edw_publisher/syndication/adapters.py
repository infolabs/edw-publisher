"""Syndication feed adapters (RSS 2.0 + Media RSS, Dzen channel, Yandex/Dzen
News, Google News sitemap). Adapters render from typed blocks — no
BeautifulSoup, no per-item queries.
"""
from __future__ import annotations

import datetime as dt
from email.utils import format_datetime
from xml.sax.saxutils import escape, quoteattr

from django.utils import timezone

from ..blocks import registry as block_registry
from ..blocks.loader import RenderedBlock, blocks_text
from ..seo.site import absolute, site_name, site_settings, site_url

_ADAPTERS: dict[str, type["FeedAdapter"]] = {}


def register_feed_adapter(cls):
    _ADAPTERS[cls.key] = cls
    return cls


def get_adapter(key: str) -> "FeedAdapter":
    return _ADAPTERS[key]()


def adapter_choices():
    return [(k, v.label) for k, v in _ADAPTERS.items()]


def cdata(value: str) -> str:
    return "<![CDATA[" + (value or "").replace("]]>", "]]]]><![CDATA[>") + "]]>"


def rfc822(value) -> str:
    value = value or timezone.now()
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return format_datetime(timezone.localtime(value))


def file_url(f) -> str:
    try:
        return f.url
    except Exception:
        return ""


def block_html(b: RenderedBlock, request=None, figure_min_width: int = 0) -> str:
    """Minimal semantic HTML of a block for <content:encoded> / <yandex:full-text>."""
    d = b.data
    if b.block_type == "rich_text":
        return block_registry.render_entity_refs(d["html"], b.entities)
    if b.block_type == "markdown":
        return "".join(f"<p>{escape(p)}</p>" for p in d["text"].split("\n\n") if p.strip())
    if b.block_type == "figure":
        f = b.files.get(d["file_id"])
        if not f or (figure_min_width and (getattr(f, "width", 0) or 0) < figure_min_width):
            return ""
        cap = escape(d.get("caption") or "")
        return f'<figure><img src={quoteattr(absolute(file_url(f), request))}/>' + \
               (f"<figcaption>{cap}</figcaption>" if cap else "") + "</figure>"
    if b.block_type == "gallery":
        imgs = "".join(f'<img src={quoteattr(absolute(file_url(b.files[i["file_id"]]), request))}/>'
                       for i in d["items"] if i["file_id"] in b.files)
        return f"<figure>{imgs}</figure>" if imgs else ""
    if b.block_type == "metrics_kpi":
        rows = "".join(f"<li><b>{escape(i['value'])} {escape(i.get('unit') or '')}</b> — {escape(i['label'])}</li>"
                       for i in d["items"])
        return f"<ul>{rows}</ul>"
    if b.block_type in ("callout", "expert_quote"):
        return f"<blockquote>{escape(d['text'])}</blockquote>"
    if b.block_type == "faq":
        return "".join(f"<h3>{escape(i['question'])}</h3><p>{escape(i['answer'])}</p>" for i in d["items"])
    if b.block_type == "embed":
        return f'<p><a href={quoteattr(d["url"])}>{escape(d.get("title") or "Видео")}</a></p>'
    return ""


class FeedAdapter:
    key = ""
    label = ""
    content_type = "application/rss+xml; charset=utf-8"

    def render(self, feed, items, blocks_map, request=None) -> str:  # pragma: no cover
        raise NotImplementedError

    # helpers
    def enclosure(self, pub, blocks):
        for b in blocks:
            if b.block_type in ("figure", "gallery"):
                fid = b.data["file_id"] if b.block_type == "figure" else (b.data["items"] or [{}])[0].get("file_id")
                f = b.files.get(fid)
                if f:
                    mime = getattr(f, "mime_type", "") or "image/jpeg"
                    return absolute(file_url(f), None), mime, getattr(f, "_file_size", 0) or 0
        return None

    def channel_head(self, feed, request, extra_ns: str = "") -> list[str]:
        root = site_url(request)
        return [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" '
            f'xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom"{extra_ns}>',
            "<channel>",
            f"<title>{escape(feed.title or site_name())}</title>",
            f"<link>{escape(root)}/</link>",
            f"<description>{escape(feed.options.get('description') or site_name())}</description>",
            "<language>ru</language>",
            f'<atom:link href={quoteattr(root + feed.path)} rel="self" type="application/rss+xml"/>',
        ]


@register_feed_adapter
class Rss2MediaAdapter(FeedAdapter):
    key = "rss2_media"
    label = "RSS 2.0 + Media RSS"

    def render(self, feed, items, blocks_map, request=None):
        out = self.channel_head(feed, request)
        for pub in items:
            blocks = blocks_map.get(pub.pk, [])
            url = absolute(pub.get_detail_url(), request)
            body = "".join(block_html(b, request) for b in blocks)
            out += ["<item>", f"<title>{escape(pub.title)}</title>", f"<link>{escape(url)}</link>",
                    f'<guid isPermaLink="true">{escape(url)}</guid>',
                    f"<pubDate>{rfc822(pub.date_published)}</pubDate>",
                    f"<description>{escape(pub.lead or pub.get_short_subtitle(40))}</description>",
                    f"<content:encoded>{cdata(body)}</content:encoded>"]
            for tag in pub.tags:
                out.append(f"<category>{escape(tag)}</category>")
            enc = self.enclosure(pub, blocks)
            if enc:
                out.append(f'<enclosure url={quoteattr(enc[0])} type={quoteattr(enc[1])} length="{enc[2]}"/>')
                out.append(f'<media:content url={quoteattr(enc[0])} medium="image"/>')
            out.append("</item>")
        out += ["</channel>", "</rss>"]
        return "\n".join(out)


@register_feed_adapter
class DzenChannelAdapter(FeedAdapter):
    key = "dzen_channel"
    label = "Дзен (Студия, канал)"

    def render(self, feed, items, blocks_map, request=None):
        out = self.channel_head(feed, request)
        for pub in items:
            blocks = blocks_map.get(pub.pk, [])
            url = absolute(pub.get_detail_url(), request)
            body = f"<p>{escape(pub.lead)}</p>" if pub.lead else ""
            body += "".join(block_html(b, request, figure_min_width=700) for b in blocks)
            out += ["<item>", f"<title>{escape(pub.title)}</title>", f"<link>{escape(url)}</link>",
                    f"<guid>{escape(url)}</guid>", f"<pubDate>{rfc822(pub.date_published)}</pubDate>",
                    "<media:rating scheme=\"urn:simple\">nonadult</media:rating>",
                    f"<description>{escape(pub.lead or pub.get_short_subtitle(40))}</description>",
                    f"<content:encoded>{cdata(body)}</content:encoded>"]
            enc = self.enclosure(pub, blocks)
            if enc:
                out.append(f'<enclosure url={quoteattr(enc[0])} type={quoteattr(enc[1])}/>')
            out.append("</item>")
        out += ["</channel>", "</rss>"]
        return "\n".join(out)


@register_feed_adapter
class YandexNewsAdapter(FeedAdapter):
    """Dzen News / СМИ2 / Rambler protocol (``xmlns:yandex``). For registered media."""

    key = "yandex_news"
    label = "Дзен Новости / Яндекс-формат (СМИ)"

    def render(self, feed, items, blocks_map, request=None):
        out = self.channel_head(feed, request, extra_ns=' xmlns:yandex="http://news.yandex.ru"')
        s = site_settings()
        if s and s.yandex_metrika_id:
            out.append(f'<yandex:analytics type="Yandex" id="{escape(s.yandex_metrika_id)}"/>')
        if s and s.liveinternet:
            out.append('<yandex:analytics type="LiveInternet"/>')
        for pub in items:
            blocks = blocks_map.get(pub.pk, [])
            url = absolute(pub.get_detail_url(), request)
            full = (pub.lead + "\n\n" if pub.lead else "") + blocks_text(blocks)
            out += ["<item>", f"<title>{escape(pub.title.rstrip('.'))}</title>", f"<link>{escape(url)}</link>",
                    f"<pubDate>{rfc822(pub.date_published)}</pubDate>",
                    f"<description>{escape(pub.lead)}</description>",
                    f"<yandex:full-text>{escape(full)}</yandex:full-text>"]
            genre = feed.options.get("genre_map", {}).get(str(getattr(pub, "_genre_slug", "")), "message")
            out.append(f"<yandex:genre>{escape(genre)}</yandex:genre>")
            for b in blocks:
                if b.block_type == "official_comment":
                    d = b.data
                    attrs = f' origin-name={quoteattr(d["origin_name"])}'
                    if d.get("origin_url"):
                        attrs += f" origin={quoteattr(d['origin_url'])}"
                    out += ["<yandex:official-comment>", f"<yandex:comment-text{attrs}>{escape(d['text'])}"
                            "</yandex:comment-text>"]
                    for line in (d.get("bind_to") or "").splitlines():
                        if line.strip():
                            out.append(f"<yandex:bind-to>{escape(line.strip())}</yandex:bind-to>")
                    out.append("</yandex:official-comment>")
            related = getattr(pub, "_feed_related", [])[:10]
            if related:
                out.append("<yandex:related>")
                for r in related:
                    out.append(f'<link url={quoteattr(absolute(r.get_detail_url(), request))}>'
                               f"{escape(r.title)}</link>")
                out.append("</yandex:related>")
            enc = self.enclosure(pub, blocks)
            if enc:
                out.append(f'<enclosure url={quoteattr(enc[0])} type={quoteattr(enc[1])}/>')
            out.append("</item>")
        out += ["</channel>", "</rss>"]
        return "\n".join(out)


@register_feed_adapter
class GoogleNewsSitemapAdapter(FeedAdapter):
    key = "google_news_sitemap"
    label = "Google News Sitemap (48 часов)"
    content_type = "application/xml; charset=utf-8"

    def render(self, feed, items, blocks_map, request=None):
        cutoff = timezone.now() - dt.timedelta(hours=48)
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
               'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">']
        for pub in items:
            if pub.date_published and pub.date_published < cutoff:
                continue
            out += ["<url>", f"<loc>{escape(absolute(pub.get_detail_url(), request))}</loc>", "<news:news>",
                    f"<news:publication><news:name>{escape(site_name())}</news:name>"
                    "<news:language>ru</news:language></news:publication>",
                    f"<news:publication_date>{timezone.localtime(pub.date_published).isoformat()}"
                    "</news:publication_date>",
                    f"<news:title>{escape(pub.title)}</news:title>", "</news:news>", "</url>"]
        out.append("</urlset>")
        return "\n".join(out)
