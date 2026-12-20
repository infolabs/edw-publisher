"""Schema.org ``@graph`` builder.

Organization ↔ WebSite ↔ BreadcrumbList ↔ main object (Article / NewsArticle /
TechArticle / WebPage / CollectionPage + ItemList / Person) ↔ FAQPage ↔
VideoObject ↔ Quotation. Types follow schema.org core (no non-existent types
like ``CaseStudy``).
"""
from __future__ import annotations

import json

from django.utils.html import escape
from django.utils.safestring import mark_safe

from .site import absolute, site_name, site_settings, site_url


def _iso(dt):
    return dt.isoformat() if dt else None


def organization(request=None) -> dict:
    s = site_settings()
    data = dict(getattr(s, "organization_json", None) or {})
    data.setdefault("@type", "Organization")
    data.setdefault("name", site_name())
    data.setdefault("url", site_url(request) + "/")
    data["@id"] = site_url(request) + "/#organization"
    return data


def website(request=None) -> dict:
    root = site_url(request)
    return {
        "@type": "WebSite", "@id": f"{root}/#website", "url": f"{root}/", "name": site_name(),
        "inLanguage": "ru-RU", "publisher": {"@id": f"{root}/#organization"},
    }


def breadcrumbs(items: list[tuple[str, str]], request=None) -> dict | None:
    if not items:
        return None
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": absolute(url, request)}
            for i, (name, url) in enumerate(items, start=1)
        ],
    }


def person(p, request=None, *, blocks=(), competencies=(), image_url: str = "") -> dict:
    url = absolute(p.get_detail_url(), request) if hasattr(p, "get_detail_url") else None
    desc = getattr(p, "geo_summary", "") or getattr(p, "headline", "") or getattr(p, "bio", "")
    if getattr(p, "is_ai_agent", False):
        root_url = site_url(request)
        s_cfg = site_settings()
        org_cfg = (getattr(s_cfg, "organization_json", None) or {}) if s_cfg else {}
        same_as = org_cfg.get("sameAs") or []
        repo_url = same_as[0] if (isinstance(same_as, list) and same_as) else (
            "https://github.com/infolabs" if "infolabs.ru" in root_url else ""
        )
        data: dict = {
            "@type": "SoftwareApplication",
            "name": p.name,
            "applicationCategory": "DeveloperApplication",
            "operatingSystem": "Linux, macOS, Docker",
            "creator": {"@id": root_url + "/#organization"},
            "provider": {"@id": root_url + "/#organization"},
        }
        if repo_url:
            data["codeRepository"] = repo_url
        if url:
            data["@id"] = url.rstrip("/") + "/#software" if not url.endswith("/") else url + "#software"
            data["url"] = url
        if desc:
            data["description"] = desc[:400]
        if image_url:
            data["image"] = absolute(image_url, request)
        if competencies:
            data["featureList"] = list(competencies)
        return data

    data = {"@type": "Person", "name": p.name}
    if url:
        data["@id"] = url.rstrip("/") + "/#person" if not url.endswith("/") else url + "#person"
        data["url"] = url
    if getattr(p, "position", ""):
        data["jobTitle"] = p.position
    if desc:
        data["description"] = desc[:400]
    if image_url:
        data["image"] = absolute(image_url, request)
    elif getattr(p, "photo_id", None) and getattr(p, "photo", None):
        try:
            data["image"] = absolute(p.photo.url, request)
        except Exception:
            pass
    if competencies:
        data["knowsAbout"] = list(competencies)
    data["worksFor"] = {"@id": site_url(request) + "/#organization"}

    creds = []
    alumni = []
    for b in blocks or ():
        if b.block_type == "cv_credentials":
            for it in b.data.get("items", []):
                cred: dict = {
                    "@type": "EducationalOccupationalCredential",
                    "name": it["title"],
                }
                if it.get("number"):
                    cred["identifier"] = it["number"]
                if it.get("issuer"):
                    cred["recognizedBy"] = {"@type": "Organization", "name": it["issuer"]}
                if it.get("url"):
                    cred["url"] = absolute(it["url"], request)
                creds.append(cred)
        elif b.block_type == "cv_education":
            for it in b.data.get("items", []):
                if it.get("kind", "education") == "education" and (it.get("organization") or it.get("title")):
                    alumni.append({
                        "@type": "EducationalOrganization",
                        "name": it.get("organization") or it["title"],
                    })
    if creds:
        data["hasCredential"] = creds
    if alumni:
        data["alumniOf"] = alumni
    return data


def profile_page(p, url: str, *, blocks=(), competencies=(), image_url: str = "", request=None) -> list[dict]:
    person_node = person(p, request=request, blocks=blocks, competencies=competencies, image_url=image_url)
    is_ai = bool(getattr(p, "is_ai_agent", False))
    page_node: dict = {
        "@type": "WebPage" if is_ai else "ProfilePage",
        "@id": f"{url}#{'webpage' if is_ai else 'profilepage'}",
        "url": url,
        "name": f"{p.name} — {getattr(p, 'position', '')}".strip(" —"),
        "inLanguage": "ru-RU",
        "isPartOf": {"@id": site_url(request) + "/#website"},
        "mainEntity": {"@id": person_node["@id"]} if "@id" in person_node else person_node,
    }
    if getattr(p, "updated_at", None):
        page_node["dateModified"] = _iso(p.updated_at)
    return [page_node, person_node]


def article(pub, url: str, *, article_type: str = "Article", authors=(), image_url: str = "", about=(),
            request=None) -> dict:
    data = {
        "@type": article_type,
        "@id": f"{url}#article",
        "mainEntityOfPage": url,
        "url": url,
        "headline": pub.title[:110],
        "description": pub.meta_description or pub.get_short_subtitle(40),
        "datePublished": _iso(pub.date_published),
        "dateModified": _iso(pub.updated_at),
        "inLanguage": "ru-RU",
        "publisher": {"@id": site_url(request) + "/#organization"},
        "isPartOf": {"@id": site_url(request) + "/#website"},
    }
    if authors:
        data["author"] = [person(a, request) for a in authors]
    else:
        data["author"] = {"@id": site_url(request) + "/#organization"}
    if image_url:
        data["image"] = absolute(image_url, request)
    if about:
        data["about"] = [{"@type": "Thing", "name": n} for n in about]
    if pub.tags:
        data["keywords"] = ", ".join(pub.tags)
    if getattr(pub, "geo_summary", ""):
        data["abstract"] = pub.geo_summary
    if getattr(pub, "erid", ""):
        data["disambiguatingDescription"] = f"Реклама. erid: {pub.erid}"
    return data


def faq_page(blocks) -> dict | None:
    import re

    md_pat = re.compile(r"\[([^\[\]]{1,240})\]\((?:/(?!/)[^\s()]+|https?://[^\s()]+|mailto:[^\s()]+|tel:[^\s()]+)\)")
    items = []
    for b in blocks:
        if b.block_type == "faq":
            for it in b.data.get("items", []):
                clean_ans = md_pat.sub(r"\1", str(it.get("answer") or ""))
                items.append({"@type": "Question", "name": it["question"],
                              "acceptedAnswer": {"@type": "Answer", "text": clean_ans}})
    return {"@type": "FAQPage", "mainEntity": items} if items else None


def videos(blocks, request=None, *, page_url: str = "", default_upload_date: str = "") -> list[dict]:
    from ..blocks.registry import format_iso_duration, parse_timecode_seconds

    out = []
    for b in blocks:
        if b.block_type == "embed" and b.data.get("provider") in ("rutube", "vk_video", "youtube"):
            out.append({"@type": "VideoObject", "name": b.data.get("title") or "Видео",
                        "embedUrl": b.data["url"], "description": b.data.get("caption") or b.data.get("title") or ""})
        elif b.block_type == "video":
            d = b.data or {}
            files_map = getattr(b, "files", None) or {}
            vf = files_map.get(int(d["file_id"])) if d.get("file_id") else None
            pf = files_map.get(int(d["poster_file_id"])) if d.get("poster_file_id") else None
            content_url = (
                absolute(vf.url, request)
                if (vf is not None and getattr(vf, "url", ""))
                else (absolute(d["video_url"], request) if d.get("video_url") else "")
            )
            embed_url = d.get("vk_url") or d.get("rutube_url") or d.get("youtube_url") or ""
            thumb_url = absolute(pf.url, request) if (pf is not None and getattr(pf, "url", "")) else ""
            node: dict = {
                "@type": "VideoObject",
                "name": d.get("title") or (getattr(vf, "name", "") if vf else "") or "Видеодемонстрация",
                "description": d.get("subtitle") or d.get("caption") or d.get("title") or "Видеодемонстрация",
            }
            if content_url:
                node["contentUrl"] = content_url
            if embed_url:
                node["embedUrl"] = embed_url
            if thumb_url:
                node["thumbnailUrl"] = thumb_url
            iso_dur = format_iso_duration(d.get("duration") or "")
            if iso_dur:
                node["duration"] = iso_dur
            up_dt = (d.get("upload_date") or default_upload_date or "").strip()
            if up_dt:
                node["uploadDate"] = up_dt
            chapters = d.get("chapters") or []
            if chapters:
                total_sec = None
                if d.get("duration"):
                    try:
                        total_sec = parse_timecode_seconds(str(d["duration"]))
                    except ValueError:
                        total_sec = None
                clips = []
                anchor = d.get("anchor") or "video"
                base_clip_url = page_url or content_url
                for idx, ch in enumerate(chapters):
                    start_s = int(ch.get("seconds") if ch.get("seconds") is not None else parse_timecode_seconds(ch["time"]))
                    next_s = None
                    if idx + 1 < len(chapters):
                        nxt = chapters[idx + 1]
                        next_s = int(nxt.get("seconds") if nxt.get("seconds") is not None else parse_timecode_seconds(nxt["time"]))
                    elif total_sec and total_sec > start_s:
                        next_s = total_sec
                    clip: dict = {
                        "@type": "Clip",
                        "name": ch["title"],
                        "startOffset": start_s,
                    }
                    if next_s is not None and next_s > start_s:
                        clip["endOffset"] = next_s
                    if base_clip_url:
                        clip["url"] = f"{base_clip_url}#{anchor}&t={start_s}"
                    clips.append(clip)
                if clips:
                    node["hasPart"] = clips
            out.append(node)
    return out


def quotations(blocks, request=None) -> list[dict]:
    out = []
    for b in blocks:
        if b.block_type == "official_comment":
            org = {"@type": "Organization", "name": b.data["origin_name"]}
            if b.data.get("origin_url"):
                org["url"] = b.data["origin_url"]
            node = {
                "@type": "Quotation",
                "text": b.data["text"],
                "spokenByCharacter": org,
            }
            if b.data.get("origin_url"):
                node["isBasedOn"] = b.data["origin_url"]
            pid = b.data.get("person_id")
            spk = b.entities.get(int(pid)) if pid and getattr(b, "entities", None) else None
            if spk is not None:
                node["creator"] = person(spk, request)
            out.append(node)
        elif b.block_type == "expert_quote":
            out.append({"@type": "Quotation", "text": b.data["text"],
                        "spokenByCharacter": {"@type": "Person", "name": b.data.get("name") or ""}})
    return out


def item_list(entities, request=None, name: str = "") -> dict:
    elements = []
    for i, e in enumerate(entities, start=1):
        url = absolute(e.get_detail_url(), request) if hasattr(e, "get_detail_url") else ""
        elements.append({"@type": "ListItem", "position": i, "url": url, "name": e.entity_name})
    return {"@type": "ItemList", "name": name, "numberOfItems": len(elements), "itemListElement": elements}


def graph(*nodes, request=None) -> dict:
    items = [organization(request), website(request)]
    for n in nodes:
        if not n:
            continue
        if isinstance(n, list):
            items.extend(x for x in n if x)
        else:
            items.append(n)
    return {"@context": "https://schema.org", "@graph": items}


def script_tag(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/")
    return mark_safe(f'<script type="application/ld+json">{payload}</script>')


__all__ = ["graph", "script_tag", "article", "breadcrumbs", "faq_page", "item_list", "person", "videos",
           "quotations", "escape"]
