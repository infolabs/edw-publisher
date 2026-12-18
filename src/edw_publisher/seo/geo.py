"""Markdown mirrors (``*.md`` / ``Accept: text/markdown``), /llms.txt, robots.txt."""
from __future__ import annotations

from django.utils import timezone

from ..blocks.loader import blocks_markdown
from . import bots
from .site import absolute, site_name, site_settings, site_url


def _yaml_escape(value: str) -> str:
    return '"' + (value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def entity_markdown(entity, blocks, url: str, *, authors=(), about=()) -> str:
    title = getattr(entity, "title", "") or entity.entity_name
    lines = ["---", f"title: {_yaml_escape(title)}", f"url: {url}"]
    date = getattr(entity, "date_published", None)
    if date:
        lines.append(f"date_published: {date.isoformat()}")
    if getattr(entity, "updated_at", None):
        lines.append(f"date_modified: {entity.updated_at.isoformat()}")
    if authors:
        lines.append("authors: [" + ", ".join(_yaml_escape(a.name) for a in authors) + "]")
    if about:
        lines.append("topics: [" + ", ".join(_yaml_escape(a) for a in about) + "]")
    erid_val = (getattr(entity, "erid", "") or "").strip()
    if erid_val:
        lines.append(f"erid: {_yaml_escape(erid_val)}")
    lines.append(f"source: {_yaml_escape(site_name())}")
    lines += ["---", "", f"# {title}", ""]
    if erid_val:
        lines += [f"> **Реклама · erid: {erid_val}**", ""]
    if getattr(entity, "subtitle", ""):
        lines += [f"_{entity.subtitle}_", ""]
    elif isinstance(getattr(entity, "position", None), str) and entity.position.strip():
        pos_line = f"**{entity.position.strip()}**"
        if getattr(entity, "experience_years", None):
            exp_txt = getattr(entity, "experience_years_display", "") or f"{entity.experience_years} лет"
            pos_line += f" · Стаж в отрасли: {exp_txt}"
        elif getattr(entity, "is_ai_agent", False):
            pos_line += " · Режим работы: 24/7 в контуре"
            s = site_settings()
            org = (getattr(s, "organization_json", None) or {}) if s else {}
            same_as = org.get("sameAs") or []
            if isinstance(same_as, list) and same_as:
                pos_line += f" · Код: {same_as[0]}"
        lines += [pos_line, ""]
        if getattr(entity, "headline", ""):
            lines += [f"_{entity.headline}_", ""]
    summary = getattr(entity, "geo_summary", "")
    facts = getattr(entity, "key_facts", None) or []
    if summary or facts:
        lines.append("## Кратко")
        if summary:
            lines += ["", summary]
        if facts:
            lines.append("")
            lines += [f"- {f}" if isinstance(f, str) else f"- {f.get('label', '')}: {f.get('value', '')}"
                      for f in facts]
        lines.append("")
    if getattr(entity, "lead", ""):
        lines += [entity.lead, ""]
    if getattr(entity, "bio", "") and getattr(entity, "bio", "") != summary:
        lines += ["## Профиль", "", entity.bio.strip(), ""]
    body = blocks_markdown(blocks)
    if body:
        lines += [body, ""]
    return "\n".join(lines).strip() + "\n"


def llms_txt(pages, publications, request=None, full: bool = False, full_bodies=None, *, persons=()) -> str:
    s = site_settings()
    root = site_url(request)
    out = [f"# {site_name()}", ""]
    intro = getattr(s, "llms_intro", "") if s else ""
    if intro:
        out += [f"> {intro.strip()}", ""]
    out += ["## Разделы", ""]
    for p in pages:
        desc = (p.meta_description or p.lead or "").strip().replace("\n", " ")
        out.append(f"- [{p.title}]({root}{p.path}index.md)" + (f": {desc[:200]}" if desc else ""))
    if persons:
        out += ["", "## Команда и ключевые эксперты (CV)", ""]
        for per in persons:
            md_rel = per.get_markdown_url() if hasattr(per, "get_markdown_url") else ""
            if not md_rel:
                continue
            md_url = absolute(md_rel, request)
            role_part = f"{per.position}. " if getattr(per, "position", "") else ""
            desc = (role_part + (getattr(per, "geo_summary", "") or getattr(per, "bio", "") or "")).replace("\n", " ").strip()
            out.append(f"- [{per.name}]({md_url})" + (f": {desc[:240]}" if desc else ""))
    out += ["", "## Публикации", ""]
    for pub in publications:
        desc = (pub.geo_summary or pub.meta_description or pub.get_short_subtitle(30) or "").replace("\n", " ")
        md_url = absolute(pub.get_detail_url(), request).removesuffix(".html") + ".md"
        out.append(f"- [{pub.title}]({md_url})" + (f": {desc[:240]}" if desc else ""))
    if full and full_bodies:
        out += ["", "---", ""]
        for body in full_bodies:
            out += [body, "", "---", ""]
    out.append("")
    out.append(f"_Сгенерировано {timezone.now():%Y-%m-%d %H:%M} UTC_")
    return "\n".join(out) + "\n"


def robots_txt(request=None, allow_index: bool = True) -> str:
    s = site_settings()
    root = site_url(request)
    lines: list[str] = []
    if not allow_index:
        return "User-agent: *\nDisallow: /\n"
    allow_search = getattr(s, "allow_search_bots", True) if s else True
    allow_training = getattr(s, "allow_training_bots", True) if s else True
    for ua in bots.ANSWER_BOTS + bots.SEARCH_BOTS:
        lines += [f"User-agent: {ua}", "Allow: /" if allow_search else "Disallow: /", ""]
    for ua in bots.TRAINING_BOTS:
        lines += [f"User-agent: {ua}", "Allow: /" if allow_training else "Disallow: /", ""]
    lines += ["User-agent: *", "Allow: /", "Disallow: /admin/", "Disallow: /preview/", "Disallow: /*?*partial=",
              "Disallow: /api/", ""]
    if s and s.robots_extra:
        lines += [s.robots_extra.strip(), ""]
    lines += [f"Sitemap: {root}/sitemap.xml", f"# LLM index: {root}/llms.txt", ""]
    return "\n".join(lines)
