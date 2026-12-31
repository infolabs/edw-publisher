"""Stage 3: Semantic Graph Gardener (`data-entity-ref` auto-linking & `key_facts` drift detector).

Operates directly over materialized ``django-edw`` / ``edw-publisher`` entities with
zero `N+1` queries:
1. Discovers unlinked plain-text mentions of live ``Person``, ``Page``, and ``Publication``
   entities inside ``rich_text`` blocks (never inside ``<a>``, ``<h1>..<h6>``, ``<code>``,
   ``<pre>``, ``<script>``, or HTML tag attributes) and can wrap first-mention occurrences
   into ``<a href="..." data-entity-ref="<ID>">...</a>`` governed by ``ContentRevision``
   (Shadow Draft under ``draft_only``, applied snapshot under ``allow_publish``).
2. Audits existing ``data-entity-ref`` attributes pointing to archived/unpublished/missing
   entities.
3. Detects cross-entity ``key_facts`` & ``geo_summary`` numeric/registry drift (for example,
   conflicting block/MCP-tool counts across pages).
"""
from __future__ import annotations

import re
from typing import Any

from django.apps import apps

from . import conf
from .blocks import registry as block_registry
from .models import live_q

try:
    import edw_accel as _edw_accel
except Exception:  # pragma: no cover
    _edw_accel = None


def _rust_autolinker_enabled() -> bool:
    return bool(
        _edw_accel is not None
        and hasattr(_edw_accel, "SurfaceAutolinker")
        and bool(conf.get("USE_RUST_ACCEL"))
    )


class _CatalogEntryDict(dict):
    """Catalog dict that compiles its Python word-boundary `re.Pattern` lazily only if needed."""

    def __getitem__(self, key: str) -> Any:
        if key == "regex" and not dict.__contains__(self, "regex"):
            clean = str(dict.__getitem__(self, "phrase"))
            pat = re.compile(r"(?<![\wа-яА-ЯёЁ-])" + re.escape(clean) + r"(?![\wа-яА-ЯёЁ-])", re.I)
            dict.__setitem__(self, "regex", pat)
            return pat
        return dict.__getitem__(self, key)


class _SurfaceCatalogList(list):
    """`list` subclass carrying a lazily compiled `edw_accel.SurfaceAutolinker` DFA across blocks."""

    _rust_linker: Any = None

    def get_rust_autolinker(self) -> Any | None:
        if self._rust_linker is not None:
            return self._rust_linker
        if _edw_accel is None or not hasattr(_edw_accel, "SurfaceAutolinker"):
            return None
        self._rust_linker = _edw_accel.SurfaceAutolinker(
            [
                (
                    str(e["phrase"]),
                    int(e["entity_id"]),
                    str(e["kind"]),
                    str(e["url"]),
                    str(e["title"]),
                )
                for e in self
            ]
        )
        return self._rust_linker

_GENERIC_NAV_TITLES = frozenset({
    "главная",
    "контакты",
    "команда",
    "создаем",
    "создаём",
    "портфолио",
    "заметки о нас",
    "реестр по",
    "реквизиты",
    "о компании",
    "документация",
    "новости",
    "статьи",
})

_HTML_TOKEN_RE = re.compile(r"(<[^>]+>)")
_TAG_NAME_RE = re.compile(r"^<\s*(/?)\s*([a-zA-Z0-9]+)")
_FORBIDDEN_WRAP_TAGS = frozenset({"a", "h1", "h2", "h3", "h4", "h5", "h6", "code", "pre", "script", "style", "button"})
_ENTITY_REF_ATTR_RE = re.compile(r'\bdata-entity-ref=["\'](\d+)["\']', re.I)

# Metric claims monitored across key_facts / geo_summary / rich_text for cross-page drift
_METRIC_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "content_block_types_count",
        "Число типов блоков ContentBlock",
        re.compile(r"\b(\d{2})\s+(?:тип(?:а|ов)?\s+)?(?:валидируем\w+\s+|типизирован\w+\s+)?(?:JSON-)?блок(?:а|ов)\b", re.I),
    ),
    (
        "mcp_tools_count",
        "Общее число MCP-инструментов",
        re.compile(r"\b(\d{2}\+?)\s+MCP-инструмент(?:а|ов)?\b", re.I),
    ),
)


def _model(key: str):
    name = conf.get(key)
    return apps.get_model(name) if name else None


def build_live_surface_catalog(*, max_publications: int | None = None) -> tuple[list[dict[str, Any]], set[int]]:
    """Return ``(surface_entries_longest_first, all_live_entity_ids)`` in 3 bounded queries."""
    Page = _model("PAGE_MODEL")
    Person = _model("PERSON_MODEL")
    Pub = _model("PUBLICATION_MODEL")

    pub_cap = (
        int(max_publications)
        if max_publications is not None
        else (50000 if _rust_autolinker_enabled() else 300)
    )

    entries: list[dict[str, Any]] = _SurfaceCatalogList()
    live_ids: set[int] = set()
    seen_phrases: set[str] = set()

    def _add(phrase: str, entity_id: int, kind: str, url: str, canonical_title: str) -> None:
        clean = " ".join((phrase or "").split()).strip(" «»\"'")
        low = clean.lower()
        if len(clean) < 5 or low in _GENERIC_NAV_TITLES or low in seen_phrases:
            return
        seen_phrases.add(low)
        entries.append(
            _CatalogEntryDict(
                phrase=clean,
                phrase_lower=low,
                entity_id=int(entity_id),
                kind=kind,
                url=url,
                title=canonical_title,
            )
        )

    if Person is not None:
        for per in Person.objects.filter(active=True, is_published=True, is_anonymous=False, is_service_agent=False):
            live_ids.add(per.pk)
            if getattr(per, "slug", "") and len((per.name or "").split()) >= 2:
                _add(per.name, per.pk, "person", per.get_detail_url(), per.name)

    if Page is not None:
        for pg in Page.objects.filter(active=True, is_published=True):
            live_ids.add(pg.pk)
            if getattr(pg, "is_home", False) or pg.path == "/":
                continue
            title = (pg.title or "").strip()
            if len(title.split()) >= 2 or len(title) >= 6:
                _add(title, pg.pk, "page", pg.path, title)

    if Pub is not None:
        pub_qs = Pub.objects.filter(active=True).filter(live_q()).only("id", "title", "section_path")
        if pub_cap > 0:
            pub_qs = pub_qs[:pub_cap]
        for pub in pub_qs:
            live_ids.add(pub.pk)
            title = (pub.title or "").strip()
            if 10 <= len(title) <= 90 and len(title.split()) >= 2:
                _add(title, pub.pk, "publication", pub.get_detail_url(), title)

    # Match longer, more specific phrases first
    entries.sort(key=lambda e: len(e["phrase"]), reverse=True)
    return entries, live_ids


def scan_and_link_html(
    html_str: str,
    catalog: list[dict[str, Any]],
    *,
    self_entity_id: int,
    already_linked_ids: set[int],
    mutate: bool = False,
    max_new_links: int = 8,
    use_rust_accel: bool | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Scan HTML text nodes safely outside anchors/headings and optionally inject `<a data-entity-ref>`."""
    if not html_str:
        return html_str, []

    want_rust = _rust_autolinker_enabled() if use_rust_accel is None else (
        bool(use_rust_accel) and _edw_accel is not None and hasattr(_edw_accel, "SurfaceAutolinker")
    )
    if want_rust:
        if isinstance(catalog, _SurfaceCatalogList):
            linker = catalog.get_rust_autolinker()
        elif catalog:
            linker = _edw_accel.SurfaceAutolinker(
                [
                    (
                        str(e["phrase"]),
                        int(e["entity_id"]),
                        str(e["kind"]),
                        str(e["url"]),
                        str(e["title"]),
                    )
                    for e in catalog
                ]
            )
        else:
            linker = None

        if linker is not None:
            raw_html, raw_hits, updated_linked = linker.scan_html(
                html_str,
                int(self_entity_id),
                [int(x) for x in already_linked_ids],
                bool(mutate),
                max(0, int(max_new_links)),
            )
            already_linked_ids.update(int(x) for x in updated_linked)
            suggestions_out = [
                {
                    "target_entity_id": int(tid),
                    "target_kind": tkind,
                    "target_title": ttitle,
                    "target_url": turl,
                    "matched_text": mtxt,
                }
                for tid, tkind, ttitle, turl, mtxt in raw_hits
            ]
            if mutate and suggestions_out:
                raw_html = block_registry.sanitize_html(raw_html)
            return raw_html, suggestions_out

    # Pre-seed already_linked_ids with any existing data-entity-ref in this HTML
    for existing_id in _ENTITY_REF_ATTR_RE.findall(html_str):
        already_linked_ids.add(int(existing_id))

    tokens = _HTML_TOKEN_RE.split(html_str)
    open_forbidden: list[str] = []
    suggestions: list[dict[str, Any]] = []
    out_tokens: list[str] = []

    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("<") and tok.endswith(">"):
            m = _TAG_NAME_RE.match(tok)
            if m:
                is_close = bool(m.group(1))
                tname = m.group(2).lower()
                if tname in _FORBIDDEN_WRAP_TAGS and not tok.rstrip().endswith("/>"):
                    if not is_close:
                        open_forbidden.append(tname)
                    else:
                        for i in range(len(open_forbidden) - 1, -1, -1):
                            if open_forbidden[i] == tname:
                                del open_forbidden[i]
                                break
            out_tokens.append(tok)
            continue

        if open_forbidden or len(suggestions) >= max_new_links:
            out_tokens.append(tok)
            continue

        segment = tok
        for entry in catalog:
            if len(suggestions) >= max_new_links:
                break
            tid = entry["entity_id"]
            if tid == self_entity_id or tid in already_linked_ids:
                continue
            # Avoid matching inside an injected <a ...> from an earlier iteration on the same text chunk
            sub_parts = _HTML_TOKEN_RE.split(segment)
            replaced = False
            new_sub: list[str] = []
            in_anchor = False
            for sp in sub_parts:
                if sp.startswith("<") and sp.endswith(">"):
                    low_tag = sp.lower()
                    if low_tag.startswith("<a "):
                        in_anchor = True
                    elif low_tag.startswith("</a"):
                        in_anchor = False
                    new_sub.append(sp)
                    continue
                if not replaced and not in_anchor:
                    m_hit = entry["regex"].search(sp)
                    if m_hit:
                        matched_txt = m_hit.group(0)
                        already_linked_ids.add(tid)
                        suggestions.append({
                            "target_entity_id": tid,
                            "target_kind": entry["kind"],
                            "target_title": entry["title"],
                            "target_url": entry["url"],
                            "matched_text": matched_txt,
                        })
                        if mutate:
                            anchor_html = (
                                f'<a href="{entry["url"]}" data-entity-ref="{tid}">{matched_txt}</a>'
                            )
                            sp = sp[: m_hit.start()] + anchor_html + sp[m_hit.end() :]
                        replaced = True
                new_sub.append(sp)
            if replaced and mutate:
                segment = "".join(new_sub)

        out_tokens.append(segment)

    final_html = "".join(out_tokens)
    if mutate and suggestions:
        final_html = block_registry.sanitize_html(final_html)
    return final_html, suggestions


def audit_portal_or_entity(
    *,
    target_entity=None,
    target_kind: str = "",
    max_links_per_entity: int = 8,
    include_s1_facets: bool = False,
    s1_term_roots: list[str] | None = None,
    s1_min_confidence: float = 0.85,
    s1_limit: int = 12,
) -> dict[str, Any]:
    """Audit unlinked entity mentions, stale `data-entity-ref` IDs, metric drift, and optional S1 missing facets."""
    Block = _model("BLOCK_MODEL")
    Page = _model("PAGE_MODEL")
    Person = _model("PERSON_MODEL")
    Pub = _model("PUBLICATION_MODEL")

    catalog, live_ids = build_live_surface_catalog()
    entities_to_scan: list[tuple[str, Any]] = []
    if target_entity is not None:
        entities_to_scan.append((target_kind, target_entity))
    else:
        if Page is not None:
            entities_to_scan.extend(("page", p) for p in Page.objects.filter(active=True, is_published=True))
        if Person is not None:
            entities_to_scan.extend(("person", p) for p in Person.objects.filter(active=True, is_published=True))
        if Pub is not None:
            entities_to_scan.extend(("publication", p) for p in Pub.objects.filter(active=True).filter(live_q())[:150])

    ent_ids = [e.pk for _, e in entities_to_scan]
    blocks_by_eid: dict[int, list[Any]] = {eid: [] for eid in ent_ids}
    if Block is not None and ent_ids:
        for b in Block.objects.filter(entity_id__in=ent_ids).order_by("entity_id", "position", "id"):
            blocks_by_eid.setdefault(b.entity_id, []).append(b)

    link_opportunities: list[dict[str, Any]] = []
    stale_refs: list[dict[str, Any]] = []
    metric_sightings: dict[str, dict[str, list[str]]] = {}

    for kind, ent in entities_to_scan:
        label = getattr(ent, "title", "") or getattr(ent, "name", "") or f"#{ent.pk}"
        linked_ids: set[int] = set()
        ent_suggestions: list[dict[str, Any]] = []

        # Collect text for metric drift audit
        text_blobs: list[str] = [
            str(getattr(ent, "geo_summary", "") or ""),
            " ".join(str(f) for f in (getattr(ent, "key_facts", None) or [])),
        ]

        for blk in blocks_by_eid.get(ent.pk, []):
            bdata = blk.data or {}
            if blk.block_type == "rich_text" and bdata.get("html"):
                html_val = str(bdata["html"])
                text_blobs.append(block_registry.html_to_text(html_val))
                for ref_str in _ENTITY_REF_ATTR_RE.findall(html_val):
                    ref_id = int(ref_str)
                    if ref_id not in live_ids:
                        stale_refs.append({
                            "entity_kind": kind,
                            "entity_id": ent.pk,
                            "entity_title": label,
                            "block_id": blk.pk,
                            "position": blk.position,
                            "dead_target_entity_id": ref_id,
                        })
                _, hits = scan_and_link_html(
                    html_val,
                    catalog,
                    self_entity_id=ent.pk,
                    already_linked_ids=linked_ids,
                    mutate=False,
                    max_new_links=max(0, max_links_per_entity - len(ent_suggestions)),
                )
                for h in hits:
                    ent_suggestions.append({
                        **h,
                        "block_id": blk.pk,
                        "position": blk.position,
                    })

        if ent_suggestions:
            link_opportunities.append({
                "entity_kind": kind,
                "entity_id": ent.pk,
                "entity_title": label,
                "suggestions_count": len(ent_suggestions),
                "suggestions": ent_suggestions,
            })

        joined_txt = "\n".join(text_blobs)
        for m_key, _m_label, pat in _METRIC_PATTERNS:
            for val in pat.findall(joined_txt):
                bucket = metric_sightings.setdefault(m_key, {})
                locs = bucket.setdefault(str(val), [])
                tag = f"{kind}#{ent.pk} ({label})"
                if tag not in locs:
                    locs.append(tag)

    metric_conflicts: list[dict[str, Any]] = []
    label_map = {k: lbl for k, lbl, _ in _METRIC_PATTERNS}
    for m_key, by_val in metric_sightings.items():
        if len(by_val) > 1:
            metric_conflicts.append({
                "metric": m_key,
                "label": label_map.get(m_key, m_key),
                "observed_values": by_val,
            })

    total_suggestions = sum(item["suggestions_count"] for item in link_opportunities)
    out_report: dict[str, Any] = {
        "scanned_entities": len(entities_to_scan),
        "catalog_phrases_count": len(catalog),
        "total_link_suggestions": total_suggestions,
        "link_opportunities": link_opportunities,
        "stale_entity_refs": stale_refs,
        "metric_conflicts": metric_conflicts,
    }
    try:
        from .knowledge.retriever import find_semantic_crosslink_candidates

        sem_neighbors = find_semantic_crosslink_candidates(
            entity_id=int(target_entity.pk) if target_entity is not None else None,
            min_similarity=0.72,
            limit=10,
        )
        if sem_neighbors:
            out_report["semantic_neighbors"] = sem_neighbors
    except Exception:
        pass
    if include_s1_facets:
        from .ai import s1_coprocessor

        out_report["s1_facet_audit"] = s1_coprocessor.audit_missing_s1_facets(
            entities_to_scan,
            blocks_by_eid,
            term_roots=s1_term_roots,
            min_confidence=s1_min_confidence,
            limit=s1_limit,
        )
    return out_report
