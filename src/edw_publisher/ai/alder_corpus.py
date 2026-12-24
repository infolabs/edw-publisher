"""Streaming Zero-PII System-One (S1) corpus builder for open-source online media archives.

Reads `.tar.gz`, `.tgz`, `.tar`, `.sql.gz`, or `.sql` exports of Alder / EDW online media
publications (such as `open_media_corpus.tar.gz`) on the fly **without** importing into
MySQL/PostgreSQL and **without** touching PII/bloat tables (`auth_user`, `alder_customer`,
`django_session`, `django_admin_log`, `easy_thumbnails_*`, `form_designer_*`, author/editor
relation tables). Датасет взят из открытых источников СМИ (compiled from open-source online
media publications).

Outputs a stratified multi-task JSONL dataset aligned with `edw.ai.compiler` ontological
breadcrumb & attribute (`ATTR_CHARACTERISTIC`, `ATTR_MARK`) prompts for `Laya` S1 fine-tuning:
1. `editorial_full` — full newsroom articles supervised on hierarchical EDW `OR` / `XOR`
   rubrics (`путь иерархии: «Корень › Раздел»`), genre marks/choices, special-project
   characteristics, municipal geo-routing (when populated), commercial ad/PR (`erid`),
   TV-guide hard-negative abstentions (`teleprogramma`), and factual quality score;
2. `short_intake_routing` — short 1–4 sentence leads, Q&A/utility appeals, incident reports,
   and commercial promos mapped onto the unified `form_triage` S1 questionnaire (`spam_class`,
   `intent`, departmental/geo `routing_terms`, `priority_quality`);
3. `form_triage_contrastive` — contrastive Zero-PII form submissions (B2B/B2G IT portal leads
   for ОСК / ДЖИНН / Сетевые СМИ / Госпорталы, citizen appeals, news tips, vs SEO link-spam,
   casino/crypto promos, database spam, bot gibberish/flood, and toxic abuse).

CLI usage:
    python3 -m edw_publisher.ai.alder_corpus \
        --archive "/path/to/open_media_corpus.tar.gz" \
        --out "/tmp/open_media_s1_dataset.jsonl" \
        --summary "/tmp/open_media_s1_summary.json"
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import html
import json
from pathlib import Path
import random
import re
import subprocess
from typing import Any, Iterator

from .form_triage import (
    INTENT_CRITERIA,
    INTENT_QUESTION_KEY,
    PRIORITY_LEVELS,
    PRIORITY_QUESTION_KEY,
    SPAM_CRITERIA,
    SPAM_QUESTION_KEY,
    redact_pii_text,
)

QUALITY_KEY = "quality"
QUALITY_LEVELS = [
    "Нет проверяемых фактов, общие слова",
    "Есть отдельные факты без цифр",
    "Есть конкретные цифры, сроки и результат",
]

_INSERT_RE = re.compile(rb"^INSERT\s+(?:IGNORE\s+)?INTO\s+`([^`]+)`")
_IF0_RE = re.compile(r"(?:<!--\s*)?\{%\s*if\s+0\s*%\}(?:\s*-->)?.*?(?:<!--\s*)?\{%\s*endif\s*%\}(?:\s*-->)?", re.S)
_ADDTOBLOCK_RE = re.compile(r"\{%\s*addtoblock\b.*?%\}.*?\{%\s*endaddtoblock\s*%\}", re.S)
_DJTAG_RE = re.compile(r"\{%.*?%\}", re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_STYLE_RE = re.compile(r"<style[^>]*>.*?</style>", re.I | re.S)
_SCRIPT_RE = re.compile(r"<script[^>]*>.*?</script>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_INLINE_ERID_RE = re.compile(r"\berid\s*[:=]|\bтокен\s+реклам|на\s+правах\s+рекламы", re.I)
_BYLINE_CREDIT_RE = re.compile(
    r"(?:^|[\s.;()])(?:Фото|Текст|Видео|Репортаж|Автор(?:ы)?|Подготовил[аи]?|Беседовал[аи]?|Корреспондент)"
    r"\s*[:—–-]\s*[А-ЯЁ][а-яё\-]{1,24}(?:\s+[А-ЯЁ][а-яё\-]{1,24}){1,2}"
    r"(?:,\s*[А-ЯЁ][а-яё\-]{1,24}(?:\s+[А-ЯЁ][а-яё\-]{1,24}){1,2})*",
    re.U,
)
_NUM_FACT_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|млн|млрд|тыс|руб|год|лет|км|м²|чел|тонн)", re.I)

WANTED_TABLES = frozenset({
    "django_content_type",
    "alder_entity",
    "alder_publication",
    "alder_entity_terms",
    "alder_term",
    "fluent_contents_contentitem",
    "contentitem_alder_blockitem",
    "contentitem_rawhtml_rawhtmlitem",
    "contentitem_text_textitem",
})

# Legacy Alder semantic_rule integer codes: 10 = OR, 20 = XOR, 30 = AND
OR_RULE = "10"
XOR_RULE = "20"

# Legacy Alder / EDW Term attribute & system_flag bits
ATTR_CHARACTERISTIC = 1
ATTR_MARK = 2
ATTR_RELATION = 4
FLAG_EXTERNAL_TAGGING_RESTRICTION = 32

_SKIP_ROOT_SLUGS = frozenset({
    "old",
    "added-year",
    "added-month",
    "added-day",
    "entity",
    "view-layout",
    "sluzhebnye-harakteristiki",
})
_CATCHALL_OTHER_SLUGS = frozenset({"drugoe", "other", "other-obshestvo", "other-economica"})


def strip_html_zero_pii(raw: str | None, max_chars: int = 2600) -> str:
    """Sanitize legacy Alder / page_builder HTML and scrub PII & journalist bylines."""
    if not raw:
        return ""
    s = _IF0_RE.sub(" ", raw)
    s = _ADDTOBLOCK_RE.sub(" ", s)
    s = _DJTAG_RE.sub(" ", s)
    s = _COMMENT_RE.sub(" ", s)
    s = _STYLE_RE.sub(" ", s)
    s = _SCRIPT_RE.sub(" ", s)
    unescaped = html.unescape(s)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    no_bylines = _BYLINE_CREDIT_RE.sub(" ", no_tags)
    clean = " ".join(no_bylines.split())
    if len(clean) > max_chars:
        clean = clean[:max_chars]
    return redact_pii_text(clean)


def parse_mysql_values(stmt_bytes: bytes) -> Iterator[list[str | None]]:
    """Fast streaming MySQL `INSERT [IGNORE] INTO ... VALUES (...),(...);` tuple parser."""
    idx = stmt_bytes.find(b"VALUES (")
    offset = 7
    if idx < 0:
        idx = stmt_bytes.find(b"VALUES(")
        offset = 6
    if idx < 0:
        return
    s = stmt_bytes[idx + offset :].decode("utf-8", "replace").rstrip().rstrip(";")
    in_str = False
    esc = False
    depth = 0
    buf: list[str] = []
    row: list[str | None] = []
    was_quoted = False

    for ch in s:
        if esc:
            if ch == "n":
                buf.append("\n")
            elif ch == "r":
                buf.append("\r")
            elif ch == "t":
                buf.append("\t")
            else:
                buf.append(ch)
            esc = False
            continue
        if ch == "\\" and in_str:
            esc = True
            continue
        if ch == "'":
            in_str = not in_str
            if in_str:
                was_quoted = True
            continue
        if not in_str:
            if ch == "(":
                if depth == 0:
                    row = []
                    buf = []
                    was_quoted = False
                else:
                    buf.append(ch)
                depth += 1
                continue
            if ch == ")":
                depth -= 1
                if depth == 0:
                    val = "".join(buf)
                    if not was_quoted:
                        val = val.strip()
                        row.append(None if val == "NULL" else val)
                    else:
                        row.append(val)
                    yield row
                    buf = []
                    was_quoted = False
                else:
                    buf.append(ch)
                continue
            if ch == "," and depth == 1:
                val = "".join(buf)
                if not was_quoted:
                    val = val.strip()
                    row.append(None if val == "NULL" else val)
                else:
                    row.append(val)
                buf = []
                was_quoted = False
                continue
        if depth >= 1:
            buf.append(ch)


def open_sql_stream(archive_path: str | Path) -> tuple[Any, Any]:
    """Open `.tar.gz`, `.tgz`, `.tar`, `.sql.gz`, or `.sql` as a binary line stream."""
    p = Path(archive_path)
    low = p.name.lower()
    if low.endswith(".tar.gz") or low.endswith(".tgz"):
        proc = subprocess.Popen(["tar", "-xOzf", str(p)], stdout=subprocess.PIPE)
        assert proc.stdout is not None
        return proc.stdout, proc
    if low.endswith(".tar"):
        proc = subprocess.Popen(["tar", "-xOf", str(p)], stdout=subprocess.PIPE)
        assert proc.stdout is not None
        return proc.stdout, proc
    if low.endswith(".gz"):
        fh = gzip.open(p, "rb")
        return fh, fh
    fh_raw = open(p, "rb")
    return fh_raw, fh_raw


def extract_alder_graph(
    archive_path: str | Path,
    *,
    include_archived_published: bool = True,
) -> dict[str, Any]:
    """Order-independent streaming extraction of taxonomy, published articles, blocks, and term links.

    Buffers `contentitem_*` blocks by `contentitem_id` before joining with `fluent_contents_contentitem`,
    because alphabetical `mysqldump` emits `contentitem_*` prior to `fluent_contents_contentitem` and
    `django_content_type`. Also supports `--insert-ignore` dumps (`INSERT  IGNORE INTO`).
    """
    stream, handle = open_sql_stream(archive_path)
    cols: dict[str, list[str]] = {}
    cur_schema: str | None = None

    pub_ctype_id: str | None = None
    entity_meta: dict[int, tuple[bool, int]] = {}  # eid -> (is_active, created_year)
    terms: dict[int, dict[str, Any]] = {}
    raw_pubs: dict[int, dict[str, Any]] = {}
    raw_entity_terms: dict[int, set[int]] = defaultdict(set)
    citem_links: dict[int, tuple[str, int, int]] = {}  # cid -> (parent_type_id, parent_id, sort_order)
    citem_payloads: dict[int, tuple[str, bool]] = {}  # cid -> (clean_text, has_inline_erid)

    try:
        for line in stream:
            if line.startswith(b"CREATE TABLE `"):
                tname = line.split(b"`", 2)[1].decode("ascii", "replace")
                if tname in WANTED_TABLES:
                    cur_schema = tname
                    cols[tname] = []
                else:
                    cur_schema = None
                continue

            if cur_schema is not None:
                if line.startswith(b")"):
                    cur_schema = None
                else:
                    st = line.lstrip()
                    if st.startswith(b"`"):
                        cols[cur_schema].append(st.split(b"`", 2)[1].decode("ascii", "replace"))
                continue

            if not line.startswith(b"INSERT"):
                continue
            m_ins = _INSERT_RE.match(line)
            if m_ins is None:
                continue

            tname = m_ins.group(1).decode("ascii", "replace")
            if tname not in WANTED_TABLES:
                continue

            cnames = cols.get(tname) or []
            if not cnames:
                continue

            if tname == "django_content_type":
                idx_id = cnames.index("id")
                idx_app = cnames.index("app_label")
                idx_mod = cnames.index("model")
                for r in parse_mysql_values(line):
                    if r[idx_app] == "alder" and r[idx_mod] == "publication":
                        pub_ctype_id = str(r[idx_id] or "")

            elif tname == "alder_entity":
                idx_id = cnames.index("id")
                idx_dt = cnames.index("created_at") if "created_at" in cnames else -1
                idx_act = cnames.index("active") if "active" in cnames else -1
                for r in parse_mysql_values(line):
                    raw_id = r[idx_id]
                    if not raw_id:
                        continue
                    is_act = (r[idx_act] == "1") if idx_act >= 0 else True
                    if not is_act and not include_archived_published:
                        continue
                    yr = 2020
                    dt_val = r[idx_dt] if idx_dt >= 0 else None
                    if dt_val and len(dt_val) >= 4 and dt_val[:4].isdigit():
                        yr = int(dt_val[:4])
                    entity_meta[int(raw_id)] = (is_act, yr)

            elif tname == "alder_term":
                for r in parse_mysql_values(line):
                    d = dict(zip(cnames, r))
                    raw_tid = d.get("id")
                    if not raw_tid:
                        continue
                    tid = int(raw_tid)
                    raw_parent = d.get("parent_id")
                    terms[tid] = {
                        "id": tid,
                        "name": (d.get("name") or "").strip(),
                        "slug": (d.get("slug") or f"t{tid}").strip(),
                        "path": (d.get("path") or "").strip(),
                        "semantic_rule": str(d.get("semantic_rule") or OR_RULE),
                        "attributes": int(d.get("attributes") or 0),
                        "system_flags": int(d.get("system_flags") or 0),
                        "description": (d.get("description") or "").strip(),
                        "active": d.get("active") == "1",
                        "parent_id": int(raw_parent) if raw_parent else None,
                    }

            elif tname == "alder_publication":
                idx_id = cnames.index("entity_ptr_id") if "entity_ptr_id" in cnames else cnames.index("id")
                idx_title = cnames.index("title")
                idx_sub = cnames.index("subtitle") if "subtitle" in cnames else -1
                idx_lead = cnames.index("lead") if "lead" in cnames else -1
                idx_st = cnames.index("status") if "status" in cnames else -1
                idx_erid = cnames.index("erid") if "erid" in cnames else -1
                idx_pub_at = cnames.index("published_at") if "published_at" in cnames else -1
                for r in parse_mysql_values(line):
                    if idx_st >= 0 and r[idx_st] != "published":
                        continue
                    raw_eid = r[idx_id]
                    if not raw_eid:
                        continue
                    eid = int(raw_eid)
                    pub_yr = 0
                    pub_at_val = r[idx_pub_at] if idx_pub_at >= 0 else None
                    if pub_at_val and len(pub_at_val) >= 4 and pub_at_val[:4].isdigit():
                        pub_yr = int(pub_at_val[:4])
                    lead_raw = r[idx_lead] if idx_lead >= 0 else ""
                    has_erid = bool((r[idx_erid] or "").strip()) if idx_erid >= 0 else False
                    if not has_erid and lead_raw and _INLINE_ERID_RE.search(lead_raw):
                        has_erid = True
                    raw_pubs[eid] = {
                        "id": eid,
                        "pub_year": pub_yr,
                        "title": strip_html_zero_pii(r[idx_title], 300),
                        "subtitle": strip_html_zero_pii(r[idx_sub], 300) if idx_sub >= 0 else "",
                        "lead": strip_html_zero_pii(lead_raw, 800),
                        "erid": has_erid,
                    }

            elif tname == "alder_entity_terms":
                idx_eid = cnames.index("entity_id")
                idx_tid = cnames.index("term_id")
                for r in parse_mysql_values(line):
                    eid_val = r[idx_eid]
                    tid_val = r[idx_tid]
                    if eid_val and tid_val:
                        raw_entity_terms[int(eid_val)].add(int(tid_val))

            elif tname == "fluent_contents_contentitem":
                idx_id = cnames.index("id")
                idx_pid = cnames.index("parent_id")
                idx_so = cnames.index("sort_order") if "sort_order" in cnames else -1
                idx_pt = cnames.index("parent_type_id")
                for r in parse_mysql_values(line):
                    cid_val = r[idx_id]
                    pid_val = r[idx_pid]
                    if cid_val and pid_val:
                        citem_links[int(cid_val)] = (
                            str(r[idx_pt] or ""),
                            int(pid_val),
                            int(r[idx_so] or 0) if idx_so >= 0 else 0,
                        )

            elif tname == "contentitem_alder_blockitem":
                idx_cid = cnames.index("contentitem_ptr_id")
                idx_txt = cnames.index("text_final") if "text_final" in cnames else cnames.index("text")
                idx_raw = cnames.index("text")
                for r in parse_mysql_values(line):
                    cid_val = r[idx_cid]
                    if not cid_val:
                        continue
                    src = r[idx_txt] or r[idx_raw] or ""
                    if not src:
                        continue
                    has_erid = bool(_INLINE_ERID_RE.search(src))
                    txt = strip_html_zero_pii(src, 1400)
                    if txt:
                        citem_payloads[int(cid_val)] = (txt, has_erid)

            elif tname in ("contentitem_rawhtml_rawhtmlitem", "contentitem_text_textitem"):
                idx_cid = cnames.index("contentitem_ptr_id")
                idx_h = cnames.index("html") if "html" in cnames else cnames.index("text")
                for r in parse_mysql_values(line):
                    cid_val = r[idx_cid]
                    if not cid_val:
                        continue
                    src = r[idx_h] or ""
                    if not src:
                        continue
                    has_erid = bool(_INLINE_ERID_RE.search(src))
                    txt = strip_html_zero_pii(src, 1100)
                    if txt:
                        citem_payloads[int(cid_val)] = (txt, has_erid)
    finally:
        if hasattr(handle, "wait"):
            handle.wait()
        elif hasattr(handle, "close"):
            handle.close()

    pubs: dict[int, dict[str, Any]] = {}
    for eid, pdata in raw_pubs.items():
        if entity_meta and eid not in entity_meta:
            continue
        is_act, ent_yr = entity_meta.get(eid, (True, 2020))
        pubs[eid] = {
            "id": eid,
            "is_active": is_act,
            "year": pdata["pub_year"] or ent_yr,
            "title": pdata["title"],
            "subtitle": pdata["subtitle"],
            "lead": pdata["lead"],
            "erid": pdata["erid"],
        }

    pub_blocks: dict[int, list[tuple[int, int, str]]] = defaultdict(list)
    for cid, (pt_id, pid, so) in citem_links.items():
        if pub_ctype_id and pt_id != pub_ctype_id:
            continue
        if pid not in pubs:
            continue
        payload = citem_payloads.get(cid)
        if payload is None:
            continue
        txt, blk_erid = payload
        if blk_erid:
            pubs[pid]["erid"] = True
        pub_blocks[pid].append((so, cid, txt))

    for pid, blks in pub_blocks.items():
        blks.sort(key=lambda x: (x[0], x[1]))
        pubs[pid]["text"] = "\n\n".join(b[2] for b in blks[:6])[:2800]

    entity_terms: dict[int, set[int]] = {
        eid: tset for eid, tset in raw_entity_terms.items() if eid in pubs
    }

    return {
        "terms": terms,
        "pubs": pubs,
        "entity_terms": entity_terms,
    }


def _format_bcrumb(parts: tuple[str, ...]) -> str:
    cleaned = [p.strip() for p in parts if p and p.strip()]
    return " › ".join(cleaned)


def _is_catchall_other(term: dict[str, Any]) -> bool:
    slug = (term.get("slug") or "").lower()
    name = (term.get("name") or "").strip().lower()
    return slug in _CATCHALL_OTHER_SLUGS or slug.startswith("other-") or name in ("другое", "прочее", "не определен")


def _is_ad_term(term: dict[str, Any]) -> bool:
    slug = (term.get("slug") or "").lower()
    name = (term.get("name") or "").lower()
    return "advertising" in slug or "reklama" in slug or "реклам" in name


def _compile_alder_taxonomy_catalog(
    terms: dict[int, dict[str, Any]],
    entity_terms: dict[int, set[int]] | None = None,
) -> dict[str, Any]:
    """Compile ontological S1 `choice` and `noul` questions aligned with `edw.ai.compiler`."""
    by_parent: dict[int | None, list[dict[str, Any]]] = defaultdict(list)
    by_slug: dict[str, dict[str, Any]] = {}
    support: Counter[int] = Counter()
    if entity_terms:
        for tset in entity_terms.values():
            for tid in tset:
                support[tid] += 1

    for t in terms.values():
        if not t["active"]:
            continue
        if (int(t.get("system_flags") or 0) & FLAG_EXTERNAL_TAGGING_RESTRICTION) != 0:
            continue
        if (int(t.get("attributes") or 0) & ATTR_RELATION) != 0 and int(t.get("attributes") or 0) == ATTR_RELATION:
            continue
        by_parent[t["parent_id"]].append(t)
        by_slug.setdefault(t["slug"], t)

    for lst in by_parent.values():
        lst.sort(key=lambda x: x["id"])

    def _desc(t: dict[str, Any], prefix: str = "") -> str:
        d = (t.get("description") or "").strip()
        lbl = f"[{prefix}] {t['name']}" if prefix else t["name"]
        return f"{lbl}. {d}" if d else lbl

    def _all_descendant_ids(tid: int) -> set[int]:
        out = {tid}
        stack = list(by_parent.get(tid, []))
        while stack:
            cur = stack.pop()
            out.add(cur["id"])
            stack.extend(by_parent.get(cur["id"], []))
        return out

    def _topic_q_pair(t: dict[str, Any], bcrumb: str) -> tuple[dict[str, Any], dict[str, Any]]:
        desc_s = _desc(t)
        return (
            {
                "type": "noul",
                "instructions": f"Материал относится к теме «{desc_s}» (путь иерархии: «{bcrumb}»)?",
            },
            {
                "type": "noul",
                "instructions": f"Соответствует ли материалу значение характеристики «{desc_s}» (путь иерархии: «{bcrumb}»)?",
            },
        )

    # 1. Subject hierarchy (`publication-subject`: L1, L2, and supported L3 sub-rubrics)
    subj_root = by_slug.get("publication-subject")
    noul_topics: list[dict[str, Any]] = []
    ad_term_ids: set[int] = set()
    if subj_root and subj_root["slug"] not in _SKIP_ROOT_SLUGS:
        root_name = subj_root["name"] or "Тематика"
        for l1 in by_parent.get(subj_root["id"], []):
            if _is_ad_term(l1):
                ad_term_ids.update(_all_descendant_ids(l1["id"]))
                continue
            l2_kids = by_parent.get(l1["id"], [])
            l1_desc_ids = {l1["id"]}
            l1_bcrumb = _format_bcrumb((root_name,))
            l2_bcrumb = _format_bcrumb((root_name, l1["name"]))

            for l2 in l2_kids:
                l2_tree_ids = _all_descendant_ids(l2["id"])
                if _is_ad_term(l2):
                    ad_term_ids.update(l2_tree_ids)
                    continue
                l1_desc_ids.update(l2_tree_ids)
                if _is_catchall_other(l2) or any(y in l2["slug"] for y in ("2014", "2020", "2021", "2022")):
                    continue

                # Also supervise L3 leaves when they have meaningful editorial support (>= 20 articles)
                l3_kids = by_parent.get(l2["id"], [])
                l3_bcrumb = _format_bcrumb((root_name, l1["name"], l2["name"]))
                for l3 in l3_kids:
                    if _is_ad_term(l3) or _is_catchall_other(l3):
                        continue
                    l3_ids = _all_descendant_ids(l3["id"])
                    if not entity_terms or sum(support[i] for i in l3_ids) >= 20:
                        q_top, q_chr = _topic_q_pair(l3, l3_bcrumb)
                        noul_topics.append({
                            "qkey": f"t{l3['id']}",
                            "term_id": l3["id"],
                            "match_ids": l3_ids,
                            "parent_slug": l2["slug"],
                            "slug": l3["slug"],
                            "name": l3["name"],
                            "question": q_top,
                            "question_char": q_chr,
                        })

                if not entity_terms or sum(support[i] for i in l2_tree_ids) >= 10:
                    q_top, q_chr = _topic_q_pair(l2, l2_bcrumb)
                    noul_topics.append({
                        "qkey": f"t{l2['id']}",
                        "term_id": l2["id"],
                        "match_ids": l2_tree_ids,
                        "parent_slug": l1["slug"],
                        "slug": l2["slug"],
                        "name": l2["name"],
                        "question": q_top,
                        "question_char": q_chr,
                    })

            if not entity_terms or sum(support[i] for i in l1_desc_ids) >= 10:
                q_top, q_chr = _topic_q_pair(l1, l1_bcrumb)
                noul_topics.append({
                    "qkey": f"t{l1['id']}",
                    "term_id": l1["id"],
                    "match_ids": l1_desc_ids,
                    "parent_slug": "root",
                    "slug": l1["slug"],
                    "name": l1["name"],
                    "question": q_top,
                    "question_char": q_chr,
                })

    # 2. Municipal / Regional XOR choice (`region` -> only if >= 2 leaves actually have positive support!)
    region_choice = None
    reg_root = by_slug.get("region")
    if reg_root:
        reg_leaves: list[dict[str, Any]] = []
        for l1 in by_parent.get(reg_root["id"], []):
            l2s = by_parent.get(l1["id"], [])
            if not l2s:
                reg_leaves.append(l1)
            else:
                for l2 in l2s:
                    l3s = by_parent.get(l2["id"], [])
                    reg_leaves.extend(l3s or [l2])
        if entity_terms:
            supported_reg = [lf for lf in reg_leaves if support[lf["id"]] >= 5]
        else:
            supported_reg = reg_leaves
        if len(supported_reg) >= 2:
            crit = {lf["slug"]: _desc(lf) for lf in supported_reg}
            region_choice = {
                "qkey": f"t{reg_root['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {lf["id"]: lf["slug"] for lf in supported_reg},
                "question": {
                    "type": "choice",
                    "instructions": f"Выбери вариант для «{reg_root['name']}»",
                    "criteria": crit,
                },
            }

    # 3. Genre: XOR `choice` when folder has `XOR_RULE` (e.g. `news-type`), or `ATTR_MARK` `noul` when `OR_RULE` (`zhanr`)
    genre_choice = None
    genre_mark_nouls: list[dict[str, Any]] = []
    genre_folder = by_slug.get("news-type") or by_slug.get("zhanr")
    if genre_folder:
        gkids = [
            g for g in by_parent.get(genre_folder["id"], [])
            if not entity_terms or support[g["id"]] >= 5
        ]
        parent_term = terms.get(genre_folder["parent_id"]) if genre_folder.get("parent_id") else None
        g_anc = (parent_term["name"], genre_folder["name"]) if parent_term else (genre_folder["name"],)
        g_bcrumb = _format_bcrumb(g_anc)
        if genre_folder["semantic_rule"] == XOR_RULE and len(gkids) >= 2:
            crit = {g["slug"]: _desc(g) for g in gkids}
            p_ctx = f" (путь иерархии: «{parent_term['name']}»)" if parent_term else ""
            genre_choice = {
                "qkey": f"t{genre_folder['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {g["id"]: g["slug"] for g in gkids},
                "question": {
                    "type": "choice",
                    "instructions": f"Выбери вариант для «{genre_folder['name']}»{p_ctx}",
                    "criteria": crit,
                },
            }
        elif len(gkids) >= 2:
            # Distinct non-default editorial format marks (`Фоторепортаж`, `Видео`, `Интервью`, `Анонс`, `Статья`, `Репортаж`, `Подкаст`)
            for g in gkids:
                if g["slug"] == "news":
                    continue
                genre_mark_nouls.append({
                    "qkey": f"t{g['id']}",
                    "term_id": g["id"],
                    "match_ids": {g["id"]},
                    "slug": g["slug"],
                    "name": g["name"],
                    "question": {
                        "type": "noul",
                        "instructions": f"Применима ли к материалу метка (особенность) «{_desc(g)}» (путь иерархии: «{g_bcrumb}»)?",
                    },
                })

    # 4. Print/online edition XOR choice (`magazine`)
    mag_choice = None
    mag_folder = by_slug.get("magazine")
    if mag_folder:
        mkids = [
            m for m in by_parent.get(mag_folder["id"], [])
            if not entity_terms or support[m["id"]] >= 5
        ]
        if len(mkids) >= 2:
            crit = {m["slug"]: _desc(m) for m in mkids}
            mag_choice = {
                "qkey": f"t{mag_folder['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {m["id"]: m["slug"] for m in mkids},
                "question": {
                    "type": "choice",
                    "instructions": f"Выбери вариант для «{mag_folder['name']}»",
                    "criteria": crit,
                },
            }

    # 5. Editorial Special Projects / Characteristics (`projects`, `ATTR_CHARACTERISTIC`)
    project_char_nouls: list[dict[str, Any]] = []
    proj_root = by_slug.get("projects")
    if proj_root:
        p_bcrumb = _format_bcrumb((proj_root["name"] or "Проекты",))
        for pr in by_parent.get(proj_root["id"], []):
            if entity_terms and support[pr["id"]] < 20:
                continue
            project_char_nouls.append({
                "qkey": f"t{pr['id']}",
                "term_id": pr["id"],
                "match_ids": {pr["id"]},
                "slug": pr["slug"],
                "name": pr["name"],
                "question": {
                    "type": "noul",
                    "instructions": f"Соответствует ли материалу значение характеристики «{_desc(pr)}» (путь иерархии: «{p_bcrumb}»)?",
                },
            })

    # 6. TV-program hard-negative abstention marker (`teleprogramma`)
    tv_term = by_slug.get("teleprogramma")
    tv_guide_spec = None
    if tv_term and (not entity_terms or support[tv_term["id"]] >= 20):
        tv_parent = terms.get(tv_term["parent_id"]) if tv_term.get("parent_id") else None
        tv_bcrumb = _format_bcrumb((tv_parent["name"],)) if tv_parent else "Категория"
        tv_guide_spec = {
            "qkey": f"t{tv_term['id']}",
            "term_id": tv_term["id"],
            "slug": tv_term["slug"],
            "question": {
                "type": "noul",
                "instructions": f"Применима ли к материалу метка (особенность) «{_desc(tv_term)}» (путь иерархии: «{tv_bcrumb}»)?",
            },
        }

    qa_term_ids: set[int] = set()
    for qa_slug in ("voprosotvet", "yuridicheskij-likbez", "finansovyj-likbez", "zhkh"):
        if qa_slug in by_slug:
            qa_term_ids.update(_all_descendant_ids(by_slug[qa_slug]["id"]))

    return {
        "noul_topics": noul_topics,
        "ad_term_ids": ad_term_ids,
        "region_choice": region_choice,
        "genre_choice": genre_choice,
        "genre_mark_nouls": genre_mark_nouls,
        "project_char_nouls": project_char_nouls,
        "tv_guide_spec": tv_guide_spec,
        "mag_choice": mag_choice,
        "qa_term_ids": qa_term_ids,
        "longread_term_id": by_slug.get("longread", {}).get("id"),
    }


def _build_synthetic_form_triage_records(rng: random.Random, start_id: int = 9_000_000) -> list[dict[str, Any]]:
    """Generate diverse Zero-PII contrastive form submissions (IT B2B/B2G leads, media tips, appeals, spam).

    Product directions are supervised as independent open-world `noul` questions so the model
    learns crisp abstention (`routed_terms = []`) on general HR/partner inquiries, test pings, and spam.
    """
    product_noul_variants: dict[str, tuple[str, str]] = {
        "osk": (
            "ОСК. Омниканальная система коммуникаций",
            "ОСК. Омниканальная система коммуникаций, защищённый корпоративный мессенджер, ВКС и телефония",
        ),
        "jinn": (
            "ДЖИНН. Омниканальная диалоговая система",
            "ДЖИНН. Омниканальная диалоговая система, аналитика обращений граждан и граф знаний",
        ),
        "smi": (
            "СМИ. Веб-порталы для средств массовой информации",
            "СМИ. Платформа сетевых СМИ, редакционный конвейер, фиды и кросспостинг",
        ),
        "gosportaly": (
            "Госпорталы",
            "Госпорталы. Официальные сайты министерств, ведомств и муниципалитетов",
        ),
        "portaly-dlya-zastrojshikov": (
            "Порталы для застройщиков",
            "Порталы для застройщиков. Цифровые витрины объектов недвижимости и девелоперов",
        ),
        "ai_edw": (
            "Агентный ИИ и семантическое ядро EDW",
            "Агентный ИИ и семантическое ядро EDW. Локальные S1-модели, MCP-инструменты и автоматизация",
        ),
    }
    prod_opts = list(product_noul_variants.keys())

    templates: list[tuple[str, str, str | None, int, list[str]]] = [
        (
            "legitimate",
            "project_lead",
            "osk",
            2,
            [
                "Добрый день! Планируем миграцию с зарубежного мессенджера на отечественную платформу ВКС и чатов на 1500 сотрудников с установкой в закрытом контуре. Просим провести демонстрацию ОСК и прислать КП.",
                "Здравствуйте, интересует внедрение Объединённой системы коммуникаций (ОСК) с интеграцией Active Directory и корпоративной SIP-АТС для регионального ведомства на 600 рабочих мест.",
                "Коллеги, подбираем реестровое ПО из реестра Минцифры для защищённых видеоконференций и обмена файлами внутри холдинга. Как записаться на пилотный стенд ОСК?",
                "Нужен расчёт лицензий ОСК on-premise на 350 пользователей с мобильными клиентами Android/iOS и шлюзом телефонии. Срок закупки — следующий квартал.",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "jinn",
            2,
            [
                "Здравствуйте! Ищем платформу MDM и фасетных аналитических витрин для объединения медицинских и лабораторных реестров региона без выгрузки ПДн. Хотим обсудить пилот на базе ДЖИНН.",
                "Добрый день, необходима разработка аналитического хранилища и интерактивных витрин показателей для ситуационного центра на стеке Python/PostgreSQL. Заинтересовал ваш продукт ДЖИНН.",
                "Просим организовать показ платформы ДЖИНН: требуется нечёткий семантический поиск похожих карточек, графовая аналитика связей и 2D-срезы по 400 тыс. записей.",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "smi",
            2,
            [
                "Здравствуйте! Наш издательский дом объединяет 14 районных газет и областной портал. Планируем перевод редакции с устаревшей CMS на новую Платформу сетевых СМИ с кросспостингом в ВК и MAX и маркировкой erid.",
                "Добрый день, интересует модернизация новостного портала медиахолдинга: нужен рабочий стол главреда, фиды Яндекс Новостей и Дзена, защита форм от спама и поддержка GEO / Markdown.",
                "Хотим обсудить внедрение Платформы сетевых СМИ и миграцию архива из 80 тысяч публикаций с сохранением всех старых URL и рубрикатора.",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "gosportaly",
            2,
            [
                "Добрый день! Министерству требуется модернизация официального портала и подведомственных сайтов с версией для слабовидящих, интернет-приёмной граждан по 59-ФЗ и реестром документов.",
                "Здравствуйте, готовим ТЗ на единую мультипортальную систему официальных сайтов органов местного самоуправления области. Просим направить презентацию решений Инфолабс по госпорталам.",
                "Интересует разработка портала регионального ведомства с интерактивными витринами открытых данных, опросами жителей и защитой форм обратной связи без зарубежных сервисов.",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "ai_edw",
            2,
            [
                "Здравствуйте! Изучили ваши открытые репозитории django-edw и edw-publisher на GitHub. Хотим подключить вашу команду к внедрению локального MCP-контура и S1-классификатора во внутреннем портале знаний.",
                "Добрый день, интересует заказная разработка предметных MCP-инструментов и обучение компактной локальной модели маршрутизации заявок без передачи данных во внешние облака.",
            ],
        ),
        (
            "legitimate",
            "news_tip",
            "smi",
            2,
            [
                "Предлагаю новость в редакцию: сегодня утром на улице Щорса открыли новый детский технопарк на 300 мест, есть фотографии с открытия и комментарий директора.",
                "Сообщение от очевидца: в Старом Осколе в микрорайоне Олимпийский прорвало магистральный водопровод, коммунальные службы уже перекрыли участок дороги.",
                "Пресс-релиз: белгородские аграрии завершили уборку озимых с рекордной урожайностью 58 ц/га, готовы предоставить комментарии агрономов и фоторепортаж.",
                "Хочу поделиться поводом для репортажа: школьная команда из Губкина заняла первое место на всероссийской олимпиаде по робототехнике.",
            ],
        ),
        (
            "legitimate",
            "appeal_support",
            "gosportaly",
            1,
            [
                "Здравствуйте! Не открывается раздел с графиком приёма граждан и не приходит подтверждение регистрации обращения на портале управления ЖКХ, проверьте, пожалуйста.",
                "Добрый день, подскажите, куда подать заявление на перерасчёт платы за вывоз ТКО в Белгородском районе? В форме на сайте не выбирается наш населённый пункт.",
                "Обращение жителя: во дворе дома уже неделю не горит уличное освещение вдоль школьного маршрута, просим передать заявку в профильную службу благоустройства.",
                "Технический вопрос: после обновления браузера перестало воспроизводиться видео в карточке проекта, страница загружается нормально.",
            ],
        ),
        (
            "legitimate",
            "partnership_general",
            None,
            1,
            [
                "Добрый день! Я Python/Django разработчик с опытом 4 года (PostgreSQL, Docker, REST), хотел бы откликнуться на вакансию в команду Инфолабс. Куда можно направить резюме?",
                "Здравствуйте, представляем системного интегратора, хотели бы обсудить партнёрское соглашение по тиражированию ваших реестровых продуктов в регионах Урала и Сибири.",
                "Коллеги, приглашаем спикера от Инфолабс выступить на профильной ИТ-конференции с докладом об опыте применения агентного ИИ и локальных моделей.",
                "Здравствуйте! Подскажите, пожалуйста, на какой адрес направить резюме на вакансию backend-инженера?",
                "Добрый день, с кем в вашей компании можно обсудить информационное партнёрство и участие в отраслевом форуме?",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "osk",
            1,
            [
                "Здравствуйте, подскажите ориентировочную стоимость лицензий ОСК на 120 пользователей?",
                "Добрый день! Можно записаться на короткую онлайн-демонстрацию мессенджера и ВКС ОСК на этой неделе?",
            ],
        ),
        (
            "legitimate",
            "project_lead",
            "portaly-dlya-zastrojshikov",
            2,
            [
                "Добрый день! Девелоперской группе нужен корпоративный портал застройщика с интерактивным выбором квартир, шахматкой корпусов и ипотечным калькулятором.",
                "Здравствуйте, интересует разработка сайта жилого комплекса и личного кабинета дольщика для строительной компании.",
            ],
        ),
        (
            "commercial_promo",
            "partnership_general",
            None,
            0,
            [
                "Топовое SEO-продвижение вашего сайта в ТОП-3 Яндекса и Google за 14 дней! Прогон по 50 000 трастовым каталогам, покупка вечных обратных ссылок [URL:seo-boost-fast.biz] со скидкой 70%!",
                "Свежие базы предприятий и ЛПР РФ и СНГ 2026 года с мобильными телефонами директоров и email для холодных рассылок! Скачать демо прайс: [URL:baza-leads24.ru]",
                "Лицензионное онлайн казино с моментальным выводом на карту! Бонус 250% на первый депозит и 200 фриспинов по промокоду WIN777 на зеркале [URL:lucky-slots-vip.xyz]",
                "Пассивный заработок от 5000 USDT в неделю на арбитраже криптовалют и автоматических торговых ботах без вложений! Подробности в канале [URL:crypto-pump-signals.io]",
                "Массовая рассылка сообщений по формам обратной связи сайтов и мессенджерам — 1 миллион доставленных заявок всего за 3900 рублей! Заказать трафик: [URL:xrumer-blast.net]",
                "Займы на карту без отказа с любой кредитной историей под 0% за 5 минут круглосуточно! Одобрение 99% по паспорту [URL:fast-money-loan.click]",
                "Buy high DA backlinks and guest posts for infolabs! Rank #1 on Google fast with 10,000 PBN links only 49 USD at [URL:rankbooster-seo.com]",
            ],
        ),
        (
            "flood_gibberish",
            "partnership_general",
            None,
            0,
            [
                "krTDfFuDDYWmGQanYVcn DCilipEYDyMIgHbRzl qXzLpWmNvB 123456",
                "фывапролджэ ячсмитьбю тест тест 11111 аааааааааа бббббб",
                "asdfghjkl qwertyuiop zxcvbnm test post check bot scan 000",
                "894375983475 ??? !!! ...... ---- a1b2c3d4e5f6g7",
                "Проверка формы 123 тест отправка пустого сообщения йцукен",
                "Тестовое сообщение! Проверяю как работает спам-фильтр на форме обратной связи, отвечать не нужно.",
                "Проверка спам фильтра! Это тестовый спам для проверки карантина заявок.",
                "Тест отправки заявки с сайта, просто проверяем работу кнопки и уведомлений.",
                "Коллеги, просто проверяю доходят ли уведомления с формы на сайте, не отвечайте.",
                "Тестируем доставку писем с веб-формы администратором, просьба игнорировать заявку.",
                "Привет! Просто тест, проверка связи раз-два-три, ничего не нужно.",
                "Spam test! Checking form anti-spam filter and delivery, please ignore.",
                "тест",
                "проверка",
                "Аууу есть кто живой??? просто тыкаю кнопки на сайте хаха",
            ],
        ),
        (
            "toxic_abuse",
            "appeal_support",
            None,
            0,
            [
                "Вы все там криворукие идиоты и бездельники, закрывайте свою шарашку немедленно, уроды!",
                "Ненавижу вас, дебилы, чтоб у вас все сервера сгорели к чертям, мрази!",
                "Полный отстой а не контора, тупые клоуны ничего делать не умеют только бесят!",
            ],
        ),
    ]

    prefixes = ["", "Здравствуйте. ", "Добрый день! ", "Сообщение с сайта: ", "Тема: обращение. "]
    suffixes = [
        "",
        " Контакт для связи: [EMAIL], тел. [PHONE].",
        " Прошу ответить на почту [EMAIL].",
        " Телефон: [PHONE].",
        " Организация: ООО «ТехПроект», контакт [EMAIL].",
    ]

    spam_opts = list(SPAM_CRITERIA.keys())
    intent_opts = list(INTENT_CRITERIA.keys())
    out: list[dict[str, Any]] = []
    cur_id = start_id

    for round_idx in range(48):
        for spam_cls, intent_cls, prod_slug, prio_idx, variants in templates:
            base_txt = variants[round_idx % len(variants)]
            if spam_cls == "legitimate":
                txt = f"{rng.choice(prefixes)}{base_txt}{rng.choice(suffixes)}".strip()
            elif spam_cls == "commercial_promo":
                txt = f"{base_txt} {rng.choice(['Спешите!', 'Акция до конца недели!', 'Контакт: [EMAIL]', ''])}".strip()
            else:
                txt = base_txt

            questions: dict[str, Any] = {
                SPAM_QUESTION_KEY: {
                    "type": "choice",
                    "instructions": "Определи класс входящего сообщения из веб-формы (легитимное обращение или тип спама/злоупотребления)",
                    "criteria": dict(SPAM_CRITERIA),
                },
                INTENT_QUESTION_KEY: {
                    "type": "choice",
                    "instructions": "Определи основное намерение (тип запроса) автора обращения",
                    "criteria": dict(INTENT_CRITERIA),
                },
                PRIORITY_QUESTION_KEY: {
                    "type": "score",
                    "instructions": "Оцени предметность, информационную полноту и приоритет обращения для редакции или команды",
                    "criteria": list(PRIORITY_LEVELS),
                },
            }

            spam_idx = spam_opts.index(spam_cls)
            intent_idx = intent_opts.index(intent_cls)
            prio_dist = [0.02, 0.02, 0.02]
            prio_dist[prio_idx] = 0.96

            q_targets: dict[str, Any] = {
                SPAM_QUESTION_KEY: {
                    "type": "choice",
                    "options": spam_opts,
                    "target": [0.94 if i == spam_idx else 0.02 for i in range(len(spam_opts))],
                    "label": spam_idx,
                    "weight": 1.6 if spam_cls != "legitimate" else 1.25,
                },
                PRIORITY_QUESTION_KEY: {
                    "type": "score",
                    "target": prio_dist,
                    "label": prio_idx,
                    "weight": 1.0,
                },
            }
            positives: list[dict[str, Any]] = [
                {"question": SPAM_QUESTION_KEY, "kind": "choice", "option": spam_cls, "slug": spam_cls},
            ]

            if spam_cls == "legitimate":
                q_targets[INTENT_QUESTION_KEY] = {
                    "type": "choice",
                    "options": intent_opts,
                    "target": [0.94 if i == intent_idx else 0.02 for i in range(len(intent_opts))],
                    "label": intent_idx,
                    "weight": 1.3,
                }
                positives.append({"question": INTENT_QUESTION_KEY, "kind": "choice", "option": intent_cls, "slug": intent_cls})

            neg_candidates = [s for s in prod_opts if s != prod_slug]
            rng.shuffle(neg_candidates)
            supervised_prods: list[str] = []
            if spam_cls == "legitimate" and prod_slug in prod_opts:
                supervised_prods.append(prod_slug)
                supervised_prods.extend(neg_candidates[:3])
            else:
                supervised_prods.extend(neg_candidates[:4])

            for p_slug in supervised_prods:
                qk = f"t_prod_{p_slug}"
                is_hit = bool(spam_cls == "legitimate" and p_slug == prod_slug)
                desc_pair = product_noul_variants[p_slug]
                chosen_desc = desc_pair[round_idx % len(desc_pair)]
                questions[qk] = {
                    "type": "noul",
                    "instructions": (
                        f"Материал относится к теме «{chosen_desc}» "
                        "(путь иерархии: «Тематика › Направления и продукты»)?"
                        if round_idx % 2 == 0
                        else f"В обращении явно запрашивается продукт, решение или тематическое направление «{chosen_desc}»?"
                    ),
                }
                q_targets[qk] = {
                    "type": "noul",
                    "target": [0.02, 0.98] if is_hit else [0.98, 0.02],
                    "label": 1 if is_hit else 0,
                    "weight": 1.45 if is_hit else 1.25,
                }
                if is_hit:
                    positives.append({"question": qk, "kind": "noul", "slug": p_slug})

            out.append({
                "entity_id": cur_id,
                "track": "form_triage_contrastive",
                "target_layout": "form",
                "label_source": f"form_triage:{spam_cls}",
                "anchor": {
                    "title": "Обращение через веб-форму сайта",
                    "subtitle": "",
                    "lead": "",
                    "text": txt,
                },
                "questions": questions,
                "question_targets": q_targets,
                "positives": positives,
            })
            cur_id += 1

    return out


def _build_synthetic_b2b_and_layout_records(rng: random.Random, start_id: int = 9_500_000) -> list[dict[str, Any]]:
    """Generate Zero-PII B2B/B2G editorial & `add_layout_folder` template routing records."""
    b2b_subj_full = {
        "osk": "ОСК. Омниканальная система коммуникаций граждан и госструктур (ОСК), обратная связь жителей, активный электронный гражданин, голосования и инициативное бюджетирование.",
        "smi": "СМИ. Мультиредакционная платформа региональных и муниципальных сетевых изданий, медиапорталы, выпуск новостей и кросспостинг ВК и MAX.",
        "proekty": "Проекты. Заказные высоконагруженные ИТ-проекты, диалоговая ИИ-система ДЖИНН, интеллектуальные помощники и региональные внедрения в портфолио.",
        "gosportaly": "Госпорталы. Единая платформа официальных сайтов органов государственной власти и местного самоуправления (госпорталы).",
        "portaly-dlya-zastrojshikov": "Порталы для застройщиков. Цифровые порталы и витрины недвижимости для застройщиков и девелоперов, каталоги жилых комплексов.",
    }
    b2b_subj_short = {
        "osk": "ОСК. Омниканальная система коммуникаций",
        "smi": "СМИ. Веб-порталы для средств массовой информации",
        "proekty": "Проекты",
        "gosportaly": "Госпорталы",
        "portaly-dlya-zastrojshikov": "Порталы для застройщиков",
    }
    b2b_opts = list(b2b_subj_full.keys())

    b2b_cats = [
        ("t176", "news", "Новость", "Оперативные новости компании, короткие заметки, пресс-релизы, победы в конкурсах, события и анонсы.", "Категория"),
        ("t245", "info-portal", "Информационный портал", "Проектные кейсы внедрения информационных систем и порталов, региональные цифровые решения из портфолио.", "Категория"),
        ("t278", "dokumentaciya-osk", "Документация ОСК", "Документация, инструкции модератора и руководства пользователя по Омниканальной системе коммуникаций (ОСК).", "Категория › Документация"),
        ("t279", "dokumentaciya-smi", "Документация СМИ", "Документация и руководства редакции, журналиста и вебмастера по работе с платформой сетевых СМИ.", "Категория › Документация"),
    ]

    b2b_templates: list[tuple[str, str, int, str, str]] = [
        (
            "osk",
            "dokumentaciya-osk",
            1,
            "Руководство модератора модуля «Инициативное бюджетирование» в ОСК",
            "Инструкция по настройке этапов приёма заявок жителей, проверке проектов инициативного бюджетирования и публикации итогов народного голосования в Омниканальной системе коммуникаций.",
        ),
        (
            "osk",
            "info-portal",
            2,
            "Платформа обратной связи жителей и электронных петиций региона",
            "Внедрение Омниканальной системы коммуникаций для обработки 180 тыс. обращений граждан в год, проведения муниципальных опросов и контроля сроков ответов ведомств.",
        ),
        (
            "smi",
            "dokumentaciya-smi",
            1,
            "Инструкция выпускающего редактора: маркировка рекламы erid и фиды Яндекс Новостей",
            "Порядок создания публикации на платформе сетевых СМИ, заполнения токена erid, настройки RSS-фидов Дзена и автокросспостинга в сообщества ВКонтакте и MAX.",
        ),
        (
            "smi",
            "news",
            2,
            "Тарифы и обновление мультиредакционной платформы сетевых СМИ 2026",
            "Вышло обновление издательской платформы для региональных медиахолдингов: ускорена сборка 24 контент-блоков, добавлен рабочий стол главреда и защита форм от спама за 45 мс.",
        ),
        (
            "proekty",
            "info-portal",
            2,
            "Интеллектуальная диалоговая система ДЖИНН и аналитические витрины данных",
            "Заказной проект внедрения нейро-символьного графа знаний ДЖИНН и фасетных витрин для ситуационного центра: объединение 420 тыс. карточек и семантический поиск.",
        ),
        (
            "proekty",
            "news",
            2,
            "Команда представила доклад об агентном ИИ и MCP-контуре на профильном форуме",
            "Инженеры рассказали о применении компактных локальных моделей System-One и аналитических витрин ДЖИНН в высоконагруженных корпоративных хранилищах данных.",
        ),
        (
            "gosportaly",
            "info-portal",
            2,
            "Единая система официальных сайтов министерств и муниципалитетов области",
            "Разработка и перевод 65 официальных госпорталов органов власти на отечественную реестровую платформу с интернет-приёмной по 59-ФЗ и версией для слабовидящих.",
        ),
        (
            "portaly-dlya-zastrojshikov",
            "info-portal",
            2,
            "Цифровой портал девелопера с интерактивным каталогом квартир и шахматкой",
            "Запуск витрины жилых комплексов для строительного холдинга: подбор планировок по параметрам, расчёт ипотеки, онлайн-бронирование на 12 объектах застройщика.",
        ),
    ]

    out: list[dict[str, Any]] = []
    cur_id = start_id

    for rep in range(12):
        for subj_slug, cat_slug, q_lvl, title_s, body_s in b2b_templates:
            use_char = (rep % 2 == 0)
            use_full_desc = (rep % 3 != 2)
            crit_map = dict(b2b_subj_full if use_full_desc else b2b_subj_short)
            s_idx = b2b_opts.index(subj_slug)
            rem = 0.06 / max(1, len(b2b_opts) - 1)
            questions: dict[str, Any] = {
                "t136": {
                    "type": "choice",
                    "instructions": (
                        "Выбери подходящее значение характеристики «Тематика»"
                        if use_char
                        else "Выбери вариант для «Тематика»"
                    ),
                    "criteria": crit_map,
                },
            }
            q_targets: dict[str, Any] = {
                "t136": {
                    "type": "choice",
                    "options": b2b_opts,
                    "target": [0.94 if i == s_idx else rem for i in range(len(b2b_opts))],
                    "label": s_idx,
                    "weight": 1.4,
                },
            }
            positives: list[dict[str, Any]] = [
                {"question": "t136", "kind": "choice", "option": subj_slug, "slug": subj_slug},
            ]
            for c_qk, c_slug, c_name, c_desc, c_bcrumb in b2b_cats:
                lbl_s = f"{c_name}. {c_desc}" if use_full_desc else c_name
                is_hit = c_slug == cat_slug
                questions[c_qk] = {
                    "type": "noul",
                    "instructions": (
                        f"Соответствует ли материалу значение характеристики «{lbl_s}» (путь иерархии: «{c_bcrumb}»)?"
                        if use_char
                        else f"Материал относится к теме «{lbl_s}» (путь иерархии: «{c_bcrumb}»)?"
                    ),
                }
                q_targets[c_qk] = {
                    "type": "noul",
                    "target": [0.02, 0.98] if is_hit else [0.98, 0.02],
                    "label": 1 if is_hit else 0,
                    "weight": 1.35 if is_hit else 1.1,
                }
                if is_hit:
                    positives.append({"question": c_qk, "kind": "noul", "slug": c_slug})

            q_dist = [0.02, 0.06, 0.92] if q_lvl == 2 else [0.05, 0.88, 0.07]
            questions[QUALITY_KEY] = {
                "type": "score",
                "instructions": "Насколько текст содержит проверяемые измеримые факты (для цитирования в поиске)?",
                "criteria": list(QUALITY_LEVELS),
            }
            q_targets[QUALITY_KEY] = {"type": "score", "target": q_dist, "label": q_lvl, "weight": 0.9}

            out.append({
                "entity_id": cur_id,
                "track": "editorial_full",
                "target_layout": "article",
                "label_source": "b2b_product_gold",
                "anchor": {"title": title_s, "subtitle": "", "lead": "", "text": body_s},
                "questions": questions,
                "question_targets": q_targets,
                "positives": positives,
            })
            cur_id += 1

    view_crit = {
        "page-layout": "Страница: Шаблон представления для постоянных разделов и посадочных страниц портала",
        "person-layout": "Персона: Шаблон персональной карточки и корпоративного резюме сотрудника, эксперта",
        "publication-layout": "Публикация: Шаблон представления для публикаций: статей, новостей, заметок",
    }
    view_opts = list(view_crit.keys())
    len_crit = {
        "shape-short": "Короткая заметка (до 1500 знаков): Короткие оперативные новости, пресс-релизы, анонсы, заметки о компании и",
        "shape-article": "Статья (1500–8000 знаков): Стандартные статьи, методические обзоры, проектные описания и материалы",
        "shape-longread": "Лонгрид (больше 8000 знаков): Крупные развёрнутые лонгриды, подробные руководства, техническая и",
    }
    len_opts = list(len_crit.keys())
    feat_crit = {
        "has-faq": "Есть FAQ: Продуктовые лендинги и справочные страницы с блоком часто задаваемых",
        "has-poll": "Есть опрос: Интерактивные материалы и страницы со встроенным голосованием или опросом",
        "has-video": "Есть видео: Страницы и публикации со встроенным видеороликом, вертикальной 9:16 или",
        "has-figure": "Есть иллюстрации: Материалы с ведущей фотографией, иллюстрацией, скриншотом интерфейса или",
        "has-gallery": "Есть галерея: Материалы и кейсы с фотогалереей, каруселью слайдов, серией экранов",
        "has-datamart": "Есть витрина: Главные, каталожные и продуктовые страницы со встроенными динамическими",
        "has-attachments": "Есть файлы: Материалы с прикреплёнными документами и файлами для скачивания",
        "has-metrics-kpi": "Есть ключевые показатели: Кейсы внедрения, продуктовые и главные страницы с блоками измеримых",
    }
    feat_opts = list(feat_crit.keys())

    layout_specs: list[tuple[str, str, str, list[str] | None, list[str], bool]] = [
        (
            "Новость / заметка о компании (news)",
            "Компактный шаблон оперативной новости и пресс-релиза с ведущей иллюстрацией и фотогалереей.",
            "publication-layout",
            ["shape-short"],
            ["has-figure", "has-gallery"],
            False,
        ),
        (
            "Статья / кейс портфолио с показателями (case-study)",
            "Шаблон проектного кейса и обзорной статьи со скриншотами, галереей и блоком измеримых KPI.",
            "publication-layout",
            ["shape-article"],
            ["has-figure", "has-gallery", "has-metrics-kpi"],
            False,
        ),
        (
            "Техническая документация и лонгрид (docs-longread)",
            "Развёрнутый шаблон руководства пользователя с оглавлением, прикреплёнными файлами и FAQ.",
            "publication-layout",
            ["shape-longread"],
            ["has-faq", "has-attachments"],
            False,
        ),
        (
            "Посадочная страница продукта с витриной и FAQ (product-landing)",
            "Шаблон продуктового раздела сайта со встроенными динамическими витринами, показателями и FAQ.",
            "page-layout",
            None,
            ["has-datamart", "has-faq", "has-metrics-kpi"],
            False,
        ),
        (
            "Профиль сотрудника / эксперта (CV) (person)",
            "Персональная карточка специалиста, руководителя и участника команды с опытом и компетенциями.",
            "person-layout",
            None,
            [],
            True,
        ),
    ]

    def _multi_target(opts: list[str], gold_slugs: list[str]) -> tuple[list[float], list[int], int]:
        n_o = len(opts)
        g_idxs = [opts.index(s) for s in gold_slugs if s in opts]
        if not g_idxs:
            return [round(1.0 / n_o, 4)] * n_o, [], 0
        pos_mass = 0.90 / len(g_idxs)
        neg_mass = 0.10 / max(1, n_o - len(g_idxs)) if len(g_idxs) < n_o else 0.0
        vec = [pos_mass if i in g_idxs else neg_mass for i in range(n_o)]
        return vec, g_idxs, g_idxs[0]

    for _rep in range(10):
        for l_title, l_desc, v_slug, len_slugs, feat_slugs, is_person_ly in layout_specs:
            v_idx = view_opts.index(v_slug)
            v_rem = 0.06 / max(1, len(view_opts) - 1)
            l_qs: dict[str, Any] = {
                "t190": {
                    "type": "choice",
                    "instructions": "Какой тип представления портала лучше всего соответствует этому шаблону вёрстки?",
                    "criteria": dict(view_crit),
                },
                "tm287": {
                    "type": "choice",
                    "instructions": "Какие структурные блоки и медиа-элементы характерны для этого шаблона вёрстки?",
                    "criteria": dict(feat_crit),
                },
            }
            f_vec, f_gold, f_lbl = _multi_target(feat_opts, feat_slugs)
            l_tgts: dict[str, Any] = {
                "t190": {
                    "type": "choice",
                    "options": view_opts,
                    "target": [0.94 if i == v_idx else v_rem for i in range(len(view_opts))],
                    "label": v_idx,
                    "weight": 1.4,
                },
                "tm287": {
                    "type": "choice",
                    "multi_hot": True,
                    "gold_labels": f_gold,
                    "allow_empty": True,
                    "options": feat_opts,
                    "target": f_vec,
                    "label": f_lbl,
                    "weight": 1.4 if f_gold else 0.75,
                },
            }
            if len_slugs is not None:
                ln_vec, ln_gold, ln_lbl = _multi_target(len_opts, len_slugs)
                l_qs["tm286"] = {
                    "type": "choice",
                    "instructions": "Для материалов какого объёма предназначен этот шаблон вёрстки?",
                    "criteria": dict(len_crit),
                }
                l_tgts["tm286"] = {
                    "type": "choice",
                    "multi_hot": True,
                    "gold_labels": ln_gold,
                    "allow_empty": False,
                    "options": len_opts,
                    "target": ln_vec,
                    "label": ln_lbl,
                    "weight": 1.4,
                }
            if is_person_ly:
                l_qs["t313"] = {
                    "type": "noul",
                    "instructions": "Предназначен ли этот шаблон вёрстки для карточек и резюме раздела «Команда» (ветвь «Группы персоналий»)?",
                }
                l_tgts["t313"] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}

            out.append({
                "entity_id": cur_id,
                "track": "portal_layout_gold",
                "target_layout": "layout",
                "label_source": "synthetic_layout_gold",
                "anchor": {"title": l_title, "subtitle": "", "lead": "", "text": l_desc},
                "questions": l_qs,
                "question_targets": l_tgts,
                "positives": [{"question": "t190", "kind": "choice", "option": v_slug, "slug": v_slug}],
            })
            cur_id += 1

    rng.shuffle(out)
    return out


def build_multitask_s1_dataset(
    graph: dict[str, Any],
    *,
    max_editorial_docs: int = 10000,
    max_short_intake_docs: int = 3200,
    negatives_per_doc: int = 5,
    include_synthetic_forms: bool = True,
    include_synthetic_b2b_layouts: bool = True,
    entity_id_offset: int = 0,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compile stratified multi-task System-One training records from an extracted Alder graph."""
    rng = random.Random(seed)
    pubs = graph["pubs"]
    entity_terms = graph["entity_terms"]
    cat = _compile_alder_taxonomy_catalog(graph["terms"], entity_terms)

    noul_topics = cat["noul_topics"]
    ad_term_ids = cat["ad_term_ids"]
    reg_ch = cat["region_choice"]
    gen_ch = cat["genre_choice"]
    gen_marks = cat["genre_mark_nouls"]
    proj_chars = cat["project_char_nouls"]
    tv_spec = cat["tv_guide_spec"]
    mag_ch = cat["mag_choice"]
    qa_term_ids = cat["qa_term_ids"]

    by_bucket: dict[str, list[int]] = defaultdict(list)
    ad_pub_ids: list[int] = []
    qa_pub_ids: list[int] = []
    tv_pub_ids: list[int] = []

    for eid, pub in pubs.items():
        tset = entity_terms.get(eid)
        if not tset or not (pub.get("title") and (pub.get("text") or pub.get("lead"))):
            continue
        if tv_spec and tv_spec["term_id"] in tset:
            tv_pub_ids.append(eid)
            by_bucket["tv_guide_abstention"].append(eid)
            continue

        is_ad = bool(pub.get("erid") or (tset & ad_term_ids))
        if is_ad:
            ad_pub_ids.append(eid)
            by_bucket["ad_promo"].append(eid)
        if qa_term_ids and (tset & qa_term_ids):
            qa_pub_ids.append(eid)

        matched_any = False
        for tp in noul_topics:
            if tset & tp["match_ids"]:
                by_bucket[tp["slug"]].append(eid)
                matched_any = True
        for gm in gen_marks:
            if tset & gm["match_ids"]:
                by_bucket[f"mark_{gm['slug']}"].append(eid)
                matched_any = True
        for pc in proj_chars:
            if tset & pc["match_ids"]:
                by_bucket[f"proj_{pc['slug']}"].append(eid)
                matched_any = True
        if not matched_any and reg_ch:
            if any(tid in reg_ch["id_to_slug"] for tid in tset):
                by_bucket["regional_only"].append(eid)

    # Prioritize active & recent (2022–2026) articles while drawing stratified historical support for rare buckets
    for b_key, id_list in by_bucket.items():
        id_list.sort(
            key=lambda i: (bool(pubs[i].get("is_active", True)), pubs[i]["year"] >= 2022, pubs[i]["year"], i),
            reverse=True,
        )

    selected_editorial: list[int] = []
    seen_ed: set[int] = set()
    bucket_keys = sorted(by_bucket.keys())
    per_bucket_cap = max(80, (max_editorial_docs // max(1, len(bucket_keys))) + 60)

    for b_key in bucket_keys:
        cands = by_bucket[b_key]
        eff_cap = min(per_bucket_cap, 160) if b_key == "tv_guide_abstention" else per_bucket_cap
        head_n = min(len(cands), int(eff_cap * 0.7))
        pool = cands[:head_n]
        if len(cands) > head_n:
            tail = cands[head_n:]
            rng.shuffle(tail)
            pool.extend(tail[: eff_cap - head_n])
        for eid in pool:
            if eid not in seen_ed:
                seen_ed.add(eid)
                selected_editorial.append(eid)
                if len(selected_editorial) >= max_editorial_docs:
                    break
        if len(selected_editorial) >= max_editorial_docs:
            break

    rng.shuffle(selected_editorial)
    selected_editorial = selected_editorial[:max_editorial_docs]

    topics_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tp in noul_topics:
        topics_by_parent[tp["parent_slug"]].append(tp)

    ad_noul_q = {
        "type": "noul",
        "instructions": "Материал является рекламным, коммерческим PR-размещением или партнёрской промо-публикацией?",
    }

    records: list[dict[str, Any]] = []

    # --- Track A: Full Editorial Rubric, Marks, Characteristics, Municipal Geo, Ad & Quality ---
    for eid in selected_editorial:
        pub = pubs[eid]
        tset = entity_terms[eid]
        is_tv = bool(tv_spec and tv_spec["term_id"] in tset)
        is_ad = bool(pub.get("erid") or (tset & ad_term_ids))

        questions: dict[str, Any] = {}
        q_targets: dict[str, Any] = {}
        positives: list[dict[str, Any]] = []

        if is_tv and tv_spec:
            # TV program schedules: positive `teleprogramma` mark + strict negative abstention on news topics!
            tv_qk = tv_spec["qkey"]
            questions[tv_qk] = tv_spec["question"]
            q_targets[tv_qk] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}
            positives.append({"question": tv_qk, "kind": "noul", "term_id": tv_spec["term_id"], "slug": tv_spec["slug"]})
            decoy_topics = list(noul_topics)
            rng.shuffle(decoy_topics)
            q_field = "question_char" if (eid % 3 == 0) else "question"
            for tp in decoy_topics[: min(4, negatives_per_doc)]:
                qk = tp["qkey"]
                questions[qk] = tp.get(q_field) or tp["question"]
                q_targets[qk] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.15}
        else:
            pos_topics = [tp for tp in noul_topics if tset & tp["match_ids"]]
            neg_topics_siblings: list[dict[str, Any]] = []
            pos_qkeys = {tp["qkey"] for tp in pos_topics}
            active_parents = {tp["parent_slug"] for tp in pos_topics if tp["parent_slug"] != "root"}
            for pslug in active_parents:
                for sib in topics_by_parent.get(pslug, []):
                    if sib["qkey"] not in pos_qkeys:
                        neg_topics_siblings.append(sib)
            other_negs = [tp for tp in noul_topics if tp["qkey"] not in pos_qkeys and tp not in neg_topics_siblings]
            rng.shuffle(neg_topics_siblings)
            rng.shuffle(other_negs)
            chosen_negs = (neg_topics_siblings[:3] + other_negs)[:negatives_per_doc]
            q_field = "question_char" if (eid % 3 == 0) else "question"

            for tp in pos_topics[:6]:
                qk = tp["qkey"]
                questions[qk] = tp.get(q_field) or tp["question"]
                q_targets[qk] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}
                positives.append({"question": qk, "kind": "noul", "term_id": tp["term_id"], "slug": tp["slug"]})

            for tp in chosen_negs:
                qk = tp["qkey"]
                questions[qk] = tp.get(q_field) or tp["question"]
                is_sib = tp in neg_topics_siblings
                q_targets[qk] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.25 if is_sib else 0.9}

            if tv_spec and rng.random() < 0.15:
                tv_qk = tv_spec["qkey"]
                questions[tv_qk] = tv_spec["question"]
                q_targets[tv_qk] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 0.95}

            # Supervise OR genre marks (`ATTR_MARK`: Фоторепортаж, Видео, Интервью, Анонс, Статья, Подкаст)
            if gen_marks:
                pos_gm = [gm for gm in gen_marks if tset & gm["match_ids"]]
                neg_gm = [gm for gm in gen_marks if not (tset & gm["match_ids"])]
                if pos_gm:
                    for gm in pos_gm[:2]:
                        questions[gm["qkey"]] = gm["question"]
                        q_targets[gm["qkey"]] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}
                        positives.append({"question": gm["qkey"], "kind": "noul", "term_id": gm["term_id"], "slug": gm["slug"]})
                    rng.shuffle(neg_gm)
                    for gm in neg_gm[:1]:
                        questions[gm["qkey"]] = gm["question"]
                        q_targets[gm["qkey"]] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.0}
                elif neg_gm and rng.random() < 0.20:
                    gm = rng.choice(neg_gm)
                    questions[gm["qkey"]] = gm["question"]
                    q_targets[gm["qkey"]] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 0.95}

            # Supervise special-project characteristics (`ATTR_CHARACTERISTIC`)
            if proj_chars:
                pos_pc = [pc for pc in proj_chars if tset & pc["match_ids"]]
                if pos_pc:
                    neg_pc = [pc for pc in proj_chars if not (tset & pc["match_ids"])]
                    rng.shuffle(neg_pc)
                    for pc in pos_pc[:1]:
                        questions[pc["qkey"]] = pc["question"]
                        q_targets[pc["qkey"]] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}
                        positives.append({"question": pc["qkey"], "kind": "noul", "term_id": pc["term_id"], "slug": pc["slug"]})
                    for pc in neg_pc[:2]:
                        questions[pc["qkey"]] = pc["question"]
                        q_targets[pc["qkey"]] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.05}

            # Commercial / Ad noul flag
            if is_ad or rng.random() < 0.25:
                questions["t_ad_promo"] = ad_noul_q
                q_targets["t_ad_promo"] = {
                    "type": "noul",
                    "target": [0.02, 0.98] if is_ad else [0.98, 0.02],
                    "label": 1 if is_ad else 0,
                    "weight": 1.5 if is_ad else 1.0,
                }
                if is_ad:
                    positives.append({"question": "t_ad_promo", "kind": "noul", "term_id": 456, "slug": "category-advertising"})

            # XOR choices: Region / Municipality, Genre (when XOR), Magazine (when populated)
            for ch_spec in (reg_ch, gen_ch, mag_ch):
                if not ch_spec:
                    continue
                hit_slugs = [ch_spec["id_to_slug"][tid] for tid in tset if tid in ch_spec["id_to_slug"]]
                if len(hit_slugs) == 1:
                    win_slug = hit_slugs[0]
                    opts = ch_spec["options"]
                    win_idx = opts.index(win_slug)
                    n_o = len(opts)
                    rem = 0.06 / max(1, n_o - 1)
                    qk = ch_spec["qkey"]
                    questions[qk] = ch_spec["question"]
                    q_targets[qk] = {
                        "type": "choice",
                        "options": opts,
                        "target": [0.94 if i == win_idx else rem for i in range(n_o)],
                        "label": win_idx,
                        "weight": 1.4,
                    }
                    positives.append({"question": qk, "kind": "choice", "option": win_slug, "slug": win_slug})

        # Quality / factual density score
        full_body = f"{pub.get('lead', '')} {pub.get('text', '')}"
        num_hits = len(_NUM_FACT_RE.findall(full_body))
        if num_hits >= 2 and len(full_body) >= 600:
            q_lvl, q_dist = 2, [0.02, 0.06, 0.92]
        elif len(full_body) >= 250:
            q_lvl, q_dist = 1, [0.05, 0.88, 0.07]
        else:
            q_lvl, q_dist = 0, [0.88, 0.10, 0.02]
        questions[QUALITY_KEY] = {
            "type": "score",
            "instructions": "Насколько текст содержит проверяемые измеримые факты (для цитирования в поиске)?",
            "criteria": list(QUALITY_LEVELS),
        }
        q_targets[QUALITY_KEY] = {"type": "score", "target": q_dist, "label": q_lvl, "weight": 0.85}

        if len(q_targets) <= 1:
            continue

        layout_hint = "longread" if (cat["longread_term_id"] and cat["longread_term_id"] in tset) else (
            "news" if len(pub.get("text") or "") < 1200 else "article"
        )
        records.append({
            "entity_id": entity_id_offset + eid,
            "track": "editorial_full",
            "target_layout": layout_hint,
            "label_source": f"open_media_gold:{pub['year']}",
            "anchor": {
                "title": pub["title"],
                "subtitle": pub["subtitle"],
                "lead": pub["lead"],
                "text": pub.get("text") or pub["lead"],
            },
            "questions": questions,
            "question_targets": q_targets,
            "positives": positives,
        })

    # --- Track B: Short-Form Reader Intake / News Tips / Q&A Appeals / Promo Triage ---
    short_pool: list[int] = []
    seen_sh: set[int] = set()
    tv_set = set(tv_pub_ids)
    for pid in (ad_pub_ids[:1100] + qa_pub_ids[:1100] + selected_editorial):
        if pid in tv_set:
            continue
        if pid not in seen_sh and (pubs[pid].get("lead") or pubs[pid].get("text")):
            seen_sh.add(pid)
            short_pool.append(pid)
            if len(short_pool) >= max_short_intake_docs:
                break

    spam_opts = list(SPAM_CRITERIA.keys())
    intent_opts = list(INTENT_CRITERIA.keys())

    for pid in short_pool:
        pub = pubs[pid]
        tset = entity_terms[pid]
        is_ad = bool(pub.get("erid") or (tset & ad_term_ids))
        is_qa = bool(qa_term_ids and (tset & qa_term_ids))

        first_para = (pub.get("text") or "").split("\n\n", 1)[0][:480]
        short_text = f"{pub['title']}. {pub.get('lead') or first_para}".strip()[:750]
        if len(short_text) < 35:
            continue

        spam_cls = "legitimate"
        intent_cls = "partnership_general" if is_ad else ("appeal_support" if is_qa else "news_tip")

        s_idx = spam_opts.index(spam_cls)
        i_idx = intent_opts.index(intent_cls)

        questions = {
            SPAM_QUESTION_KEY: {
                "type": "choice",
                "instructions": "Определи класс входящего сообщения из веб-формы (легитимное обращение или тип спама/злоупотребления)",
                "criteria": dict(SPAM_CRITERIA),
            },
            INTENT_QUESTION_KEY: {
                "type": "choice",
                "instructions": "Определи основное намерение (тип запроса) автора обращения",
                "criteria": dict(INTENT_CRITERIA),
            },
            "t_ad_promo": ad_noul_q,
        }
        q_targets = {
            SPAM_QUESTION_KEY: {
                "type": "choice",
                "options": spam_opts,
                "target": [0.94 if i == s_idx else 0.02 for i in range(len(spam_opts))],
                "label": s_idx,
                "weight": 1.0,
            },
            INTENT_QUESTION_KEY: {
                "type": "choice",
                "options": intent_opts,
                "target": [0.94 if i == i_idx else 0.02 for i in range(len(intent_opts))],
                "label": i_idx,
                "weight": 1.3,
            },
            "t_ad_promo": {
                "type": "noul",
                "target": [0.02, 0.98] if is_ad else [0.98, 0.02],
                "label": 1 if is_ad else 0,
                "weight": 1.35 if is_ad else 0.9,
            },
        }
        positives = [
            {"question": SPAM_QUESTION_KEY, "kind": "choice", "option": spam_cls, "slug": spam_cls},
            {"question": INTENT_QUESTION_KEY, "kind": "choice", "option": intent_cls, "slug": intent_cls},
        ]

        if reg_ch:
            hit_reg = [reg_ch["id_to_slug"][tid] for tid in tset if tid in reg_ch["id_to_slug"]]
            if len(hit_reg) == 1:
                opts = reg_ch["options"]
                w_idx = opts.index(hit_reg[0])
                rem = 0.06 / max(1, len(opts) - 1)
                questions[reg_ch["qkey"]] = reg_ch["question"]
                q_targets[reg_ch["qkey"]] = {
                    "type": "choice",
                    "options": opts,
                    "target": [0.94 if i == w_idx else rem for i in range(len(opts))],
                    "label": w_idx,
                    "weight": 1.3,
                }
        pos_tp = [tp for tp in noul_topics if tset & tp["match_ids"]][:2]
        neg_tp = [tp for tp in noul_topics if not (tset & tp["match_ids"])]
        rng.shuffle(neg_tp)
        for tp in pos_tp:
            questions[tp["qkey"]] = tp["question"]
            q_targets[tp["qkey"]] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.3}
        for tp in neg_tp[:2]:
            questions[tp["qkey"]] = tp["question"]
            q_targets[tp["qkey"]] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.0}

        records.append({
            "entity_id": 8_000_000 + entity_id_offset + pid,
            "track": "short_intake_routing",
            "target_layout": "form",
            "label_source": f"open_media_short:{intent_cls}",
            "anchor": {
                "title": "Форма «Предложить новость / Обращение в редакцию»",
                "subtitle": "news_intake",
                "lead": "",
                "text": short_text,
            },
            "questions": questions,
            "question_targets": q_targets,
            "positives": positives,
        })

    # --- Track C: Contrastive Form Anti-Spam, B2B Product & Layout Routing ---
    if include_synthetic_forms:
        form_records = _build_synthetic_form_triage_records(rng, start_id=9_000_000 + entity_id_offset)
        records.extend(form_records)
    if include_synthetic_b2b_layouts:
        b2b_layout_records = _build_synthetic_b2b_and_layout_records(rng, start_id=9_500_000 + entity_id_offset)
        records.extend(b2b_layout_records)

    track_counts = Counter(r["track"] for r in records)
    total_q_pairs = sum(len(r["question_targets"]) for r in records)
    active_pub_count = sum(1 for p in pubs.values() if p.get("is_active", True))
    summary = {
        "source_published_articles_in_dump": len(pubs),
        "source_active_published_articles": active_pub_count,
        "source_archived_published_articles": len(pubs) - active_pub_count,
        "source_taxonomy_terms_in_dump": len(graph["terms"]),
        "source_entity_term_links_in_dump": sum(len(v) for v in entity_terms.values()),
        "compiled_noul_topic_questions": len(noul_topics),
        "compiled_genre_mark_questions": len(gen_marks),
        "compiled_project_char_questions": len(proj_chars),
        "has_region_choice": reg_ch is not None,
        "has_genre_choice": gen_ch is not None,
        "has_tv_guide_abstention": tv_spec is not None,
        "ad_promo_articles_in_dump": len(ad_pub_ids),
        "qa_appeal_articles_in_dump": len(qa_pub_ids),
        "tv_guide_articles_in_dump": len(tv_pub_ids),
        "dataset_records_total": len(records),
        "dataset_tracks": dict(track_counts),
        "dataset_question_pairs_total": total_q_pairs,
        "pii_tables_skipped": [
            "auth_user",
            "django_session",
            "django_admin_log",
            "alder_customer",
            "alder_additionalentitycharacteristicormark",
            "alder_entityrelation",
            "form_designer_formlog",
            "easy_thumbnails_source",
            "easy_thumbnails_thumbnail",
        ],
    }
    return records, summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract Zero-PII S1 training dataset from legacy Alder MySQL archive")
    ap.add_argument("--archive", required=True, help="Path to alder_*.tar.gz / .tar / .sql.gz / .sql")
    ap.add_argument("--out", required=True, help="Output JSONL path")
    ap.add_argument("--summary", default="", help="Optional summary JSON path")
    ap.add_argument("--max-editorial", type=int, default=8000)
    ap.add_argument("--max-short", type=int, default=2600)
    ap.add_argument("--negatives-per-doc", type=int, default=4)
    ap.add_argument("--entity-id-offset", type=int, default=0)
    ap.add_argument("--no-synthetic-forms", action="store_true")
    ap.add_argument("--no-synthetic-b2b-layouts", action="store_true")
    ap.add_argument("--active-only", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    print(f"[1/2] Streaming Zero-PII graph from {args.archive} ...", flush=True)
    graph = extract_alder_graph(
        args.archive,
        include_archived_published=not args.active_only,
    )
    print(
        f"      Parsed {len(graph['pubs'])} published articles, {len(graph['terms'])} terms, "
        f"{sum(len(v) for v in graph['entity_terms'].values())} term links.",
        flush=True,
    )

    print("[2/2] Compiling stratified multi-task System-One JSONL dataset ...", flush=True)
    records, summary = build_multitask_s1_dataset(
        graph,
        max_editorial_docs=args.max_editorial,
        max_short_intake_docs=args.max_short,
        negatives_per_doc=args.negatives_per_doc,
        include_synthetic_forms=not args.no_synthetic_forms,
        include_synthetic_b2b_layouts=not args.no_synthetic_b2b_layouts,
        entity_id_offset=args.entity_id_offset,
        seed=args.seed,
    )

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    if args.summary:
        Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
