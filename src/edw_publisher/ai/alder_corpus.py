"""Streaming Zero-PII System-One (S1) corpus builder for open-source online media archives.

Reads `.tar.gz`, `.sql.gz`, or `.sql` exports of Alder / EDW online media publications
(such as `open_media_corpus.tar.gz`)
on the fly **without** importing into MySQL/PostgreSQL and **without** touching PII/bloat
tables (`auth_user`, `django_session`, `django_admin_log`, `easy_thumbnails_*`).

Outputs a stratified multi-task JSONL dataset compatible with `Laya` S1 fine-tuning:
1. `editorial_full` — full newsroom articles supervised on EDW `OR` / `XOR` rubrics,
   municipal geo-routing, genres, print editions, commercial ad/PR (`erid`), and quality score;
2. `short_intake_routing` — short 1–4 sentence leads, Q&A appeals, incident reports, and
   commercial promos mapped onto the unified `form_triage` S1 questionnaire (`spam_class`,
   `intent`, departmental/geo `routing_terms`, `priority_quality`);
3. `form_triage_contrastive` — contrastive Zero-PII form submissions (B2B/B2G IT portal leads
   for ОСК / ДЖИНН / Сетевые СМИ / Госпорталы, citizen appeals, news tips, vs SEO link-spam,
   casino/crypto promos, database spam, bot gibberish/flood, and toxic abuse).

CLI usage:
    python3 -m edw_publisher.ai.alder_corpus \
        --archive "/path/to/open_media_corpus.tar.gz" \
        --out "/tmp/s1_stage_c_dataset.jsonl" \
        --summary "/tmp/s1_stage_c_summary.json"
"""
from __future__ import annotations

import argparse
import gzip
import html
import io
import json
import random
import re
import subprocess
import tarfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, BinaryIO, Iterator

QUALITY_KEY = "quality"
QUALITY_LEVELS = [
    "Нет проверяемых фактов, общие слова",
    "Есть отдельные факты без цифр",
    "Есть конкретные цифры, сроки и результат",
]
from .form_triage import (
    INTENT_CRITERIA,
    INTENT_QUESTION_KEY,
    PRIORITY_LEVELS,
    PRIORITY_QUESTION_KEY,
    SPAM_CRITERIA,
    SPAM_QUESTION_KEY,
    redact_pii_text,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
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
})

# Legacy Alder semantic_rule integer codes: 10 = OR, 20 = XOR, 30 = AND
OR_RULE = "10"
XOR_RULE = "20"


def strip_html_zero_pii(raw: str | None, max_chars: int = 2600) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    clean = " ".join(no_tags.split())
    if len(clean) > max_chars:
        clean = clean[:max_chars]
    return redact_pii_text(clean)


def parse_mysql_values(stmt_bytes: bytes) -> Iterator[list[str | None]]:
    """Fast streaming MySQL `INSERT INTO ... VALUES (...),(...);` tuple parser."""
    idx = stmt_bytes.find(b"VALUES (")
    if idx < 0:
        return
    s = stmt_bytes[idx + 7 :].decode("utf-8", "replace").rstrip().rstrip(";")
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


def open_sql_stream(archive_path: str | Path) -> tuple[BinaryIO, Any]:
    """Open `.tar.gz`, `.sql.gz`, or `.sql` as a binary line stream (prefers external `tar`/`gzip` if available)."""
    p = Path(archive_path)
    low = p.name.lower()
    if low.endswith(".tar.gz") or low.endswith(".tgz"):
        proc = subprocess.Popen(["tar", "-xOzf", str(p)], stdout=subprocess.PIPE)
        assert proc.stdout is not None
        return proc.stdout, proc
    if low.endswith(".gz"):
        fh = gzip.open(p, "rb")
        return fh, fh
    fh_raw = open(p, "rb")
    return fh_raw, fh_raw


def extract_alder_graph(archive_path: str | Path) -> dict[str, Any]:
    """Single-pass streaming extraction of taxonomy, published articles, blocks, and term links."""
    stream, handle = open_sql_stream(archive_path)
    cols: dict[str, list[str]] = {}
    cur_schema: str | None = None

    pub_ctype_id: str | None = None
    entity_year: dict[int, int] = {}
    terms: dict[int, dict[str, Any]] = {}
    pubs: dict[int, dict[str, Any]] = {}
    entity_terms: dict[int, set[int]] = defaultdict(set)
    item_to_pub: dict[int, tuple[int, int]] = {}
    pub_blocks: dict[int, list[tuple[int, str]]] = defaultdict(list)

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

            if not line.startswith(b"INSERT INTO `"):
                continue

            tname = line.split(b"`", 2)[1].decode("ascii", "replace")
            if tname not in WANTED_TABLES:
                continue

            cnames = cols.get(tname) or []
            if tname == "django_content_type":
                idx_id = cnames.index("id")
                idx_app = cnames.index("app_label")
                idx_mod = cnames.index("model")
                for r in parse_mysql_values(line):
                    if r[idx_app] == "alder" and r[idx_mod] == "publication":
                        pub_ctype_id = r[idx_id]

            elif tname == "alder_entity":
                idx_id = cnames.index("id")
                idx_dt = cnames.index("created_at")
                idx_act = cnames.index("active")
                for r in parse_mysql_values(line):
                    if r[idx_act] == "1" and r[idx_id]:
                        yr = 2020
                        if r[idx_dt] and len(r[idx_dt]) >= 4 and r[idx_dt][:4].isdigit():
                            yr = int(r[idx_dt][:4])
                        entity_year[int(r[idx_id])] = yr

            elif tname == "alder_term":
                for r in parse_mysql_values(line):
                    d = dict(zip(cnames, r))
                    tid = int(d["id"])
                    terms[tid] = {
                        "id": tid,
                        "name": (d.get("name") or "").strip(),
                        "slug": (d.get("slug") or f"t{tid}").strip(),
                        "path": (d.get("path") or "").strip(),
                        "semantic_rule": str(d.get("semantic_rule") or OR_RULE),
                        "description": (d.get("description") or "").strip(),
                        "active": d.get("active") == "1",
                        "parent_id": int(d["parent_id"]) if d.get("parent_id") else None,
                    }

            elif tname == "alder_publication":
                idx_id = cnames.index("entity_ptr_id")
                idx_title = cnames.index("title")
                idx_sub = cnames.index("subtitle") if "subtitle" in cnames else -1
                idx_lead = cnames.index("lead")
                idx_st = cnames.index("status")
                idx_erid = cnames.index("erid") if "erid" in cnames else -1
                for r in parse_mysql_values(line):
                    if r[idx_st] != "published" or not r[idx_id]:
                        continue
                    eid = int(r[idx_id])
                    if eid not in entity_year:
                        continue
                    pubs[eid] = {
                        "id": eid,
                        "year": entity_year[eid],
                        "title": strip_html_zero_pii(r[idx_title], 300),
                        "subtitle": strip_html_zero_pii(r[idx_sub], 300) if idx_sub >= 0 else "",
                        "lead": strip_html_zero_pii(r[idx_lead], 800),
                        "erid": bool((r[idx_erid] or "").strip()) if idx_erid >= 0 else False,
                    }

            elif tname == "alder_entity_terms":
                idx_eid = cnames.index("entity_id")
                idx_tid = cnames.index("term_id")
                for r in parse_mysql_values(line):
                    if r[idx_eid] and r[idx_tid]:
                        eid = int(r[idx_eid])
                        if eid in entity_year:
                            entity_terms[eid].add(int(r[idx_tid]))

            elif tname == "fluent_contents_contentitem":
                idx_id = cnames.index("id")
                idx_pid = cnames.index("parent_id")
                idx_so = cnames.index("sort_order")
                idx_pt = cnames.index("parent_type_id")
                for r in parse_mysql_values(line):
                    if pub_ctype_id is not None and r[idx_pt] != pub_ctype_id:
                        continue
                    if r[idx_id] and r[idx_pid]:
                        pid = int(r[idx_pid])
                        if pid in pubs:
                            item_to_pub[int(r[idx_id])] = (pid, int(r[idx_so] or 0))

            elif tname == "contentitem_alder_blockitem":
                idx_cid = cnames.index("contentitem_ptr_id")
                idx_txt = cnames.index("text_final") if "text_final" in cnames else cnames.index("text")
                idx_raw = cnames.index("text")
                for r in parse_mysql_values(line):
                    if not r[idx_cid]:
                        continue
                    cid = int(r[idx_cid])
                    target = item_to_pub.get(cid)
                    if not target:
                        continue
                    pid, so = target
                    # Cap blocks once we already have >=3 blocks for memory efficiency
                    if len(pub_blocks[pid]) >= 6:
                        continue
                    txt = strip_html_zero_pii(r[idx_txt] or r[idx_raw], 1200)
                    if txt:
                        pub_blocks[pid].append((so, txt))

            elif tname == "contentitem_rawhtml_rawhtmlitem":
                idx_cid = cnames.index("contentitem_ptr_id")
                idx_h = cnames.index("html")
                for r in parse_mysql_values(line):
                    if not r[idx_cid]:
                        continue
                    cid = int(r[idx_cid])
                    target = item_to_pub.get(cid)
                    if not target:
                        continue
                    pid, so = target
                    if len(pub_blocks[pid]) >= 6:
                        continue
                    txt = strip_html_zero_pii(r[idx_h], 1000)
                    if txt:
                        pub_blocks[pid].append((so, txt))
    finally:
        if hasattr(handle, "wait"):
            handle.wait()
        elif hasattr(handle, "close"):
            handle.close()

    for pid, blks in pub_blocks.items():
        if pid in pubs:
            blks.sort(key=lambda x: x[0])
            pubs[pid]["text"] = "\n\n".join(b[1] for b in blks)[:2600]

    return {
        "terms": terms,
        "pubs": pubs,
        "entity_terms": entity_terms,
    }


def _compile_alder_taxonomy_catalog(terms: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Compile clean S1 `choice` and `noul` questions from the Alder EDW taxonomy tree."""
    by_parent: dict[int | None, list[dict[str, Any]]] = defaultdict(list)
    by_slug: dict[str, dict[str, Any]] = {}
    for t in terms.values():
        if t["active"]:
            by_parent[t["parent_id"]].append(t)
            by_slug.setdefault(t["slug"], t)
    for lst in by_parent.values():
        lst.sort(key=lambda x: x["id"])

    def _desc(t: dict[str, Any]) -> str:
        d = t.get("description") or ""
        return f"{t['name']}. {d}" if d else t["name"]

    # 1. Subject top-level & L2 sub-rubrics (`publication-subject`)
    subj_root = by_slug.get("publication-subject")
    noul_topics: list[dict[str, Any]] = []
    ad_term_ids: set[int] = set()
    if subj_root:
        for l1 in by_parent.get(subj_root["id"], []):
            if "advertising" in l1["slug"] or "реклам" in l1["name"].lower():
                ad_term_ids.add(l1["id"])
                for ch in by_parent.get(l1["id"], []):
                    ad_term_ids.add(ch["id"])
                continue
            l2_kids = by_parent.get(l1["id"], [])
            # Top-level branch itself (with ancestor rollup of L2 children)
            descendant_ids = {l1["id"]}
            for l2 in l2_kids:
                if l2["slug"] == "reklama" or "реклам" in l2["name"].lower():
                    ad_term_ids.add(l2["id"])
                    continue
                if l2["slug"] == "drugoe" or any(y in l2["slug"] for y in ("2014", "2020", "2021", "2022")):
                    descendant_ids.add(l2["id"])
                    continue
                descendant_ids.add(l2["id"])
                noul_topics.append({
                    "qkey": f"t{l2['id']}",
                    "term_id": l2["id"],
                    "match_ids": {l2["id"]},
                    "parent_slug": l1["slug"],
                    "slug": l2["slug"],
                    "name": l2["name"],
                    "question": {
                        "type": "noul",
                        "instructions": f"Материал относится к теме «{_desc(l2)}» (раздел «{l1['name']}»)?",
                    },
                })
            noul_topics.append({
                "qkey": f"t{l1['id']}",
                "term_id": l1["id"],
                "match_ids": descendant_ids,
                "parent_slug": "root",
                "slug": l1["slug"],
                "name": l1["name"],
                "question": {
                    "type": "noul",
                    "instructions": f"Материал относится к направлению «{_desc(l1)}»?",
                },
            })

    # 2. Municipal / Regional XOR choice (`region` -> 22 municipalities + terra-incognita)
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
        if len(reg_leaves) >= 2:
            crit = {lf["slug"]: _desc(lf) for lf in reg_leaves}
            region_choice = {
                "qkey": f"t{reg_root['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {lf["id"]: lf["slug"] for lf in reg_leaves},
                "question": {
                    "type": "choice",
                    "instructions": "Выбери муниципалитет или регион для раздела «Регион»",
                    "criteria": crit,
                },
            }

    # 3. Genre choice (`news-type`: Новость, Статья, Фоторепортаж, Видео, Инфографика, Мнение, Вопрос-ответ)
    genre_choice = None
    genre_folder = by_slug.get("news-type")
    if genre_folder:
        gkids = by_parent.get(genre_folder["id"], [])
        if len(gkids) >= 2:
            crit = {g["slug"]: _desc(g) for g in gkids}
            genre_choice = {
                "qkey": f"t{genre_folder['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {g["id"]: g["slug"] for g in gkids},
                "question": {
                    "type": "choice",
                    "instructions": "Выбери жанр журналистского материала («Жанр»)",
                    "criteria": crit,
                },
            }

    # 4. Print/online edition XOR choice (`magazine`)
    mag_choice = None
    mag_folder = by_slug.get("magazine")
    if mag_folder:
        mkids = by_parent.get(mag_folder["id"], [])
        if len(mkids) >= 2:
            crit = {m["slug"]: _desc(m) for m in mkids}
            mag_choice = {
                "qkey": f"t{mag_folder['id']}",
                "options": list(crit.keys()),
                "id_to_slug": {m["id"]: m["slug"] for m in mkids},
                "question": {
                    "type": "choice",
                    "instructions": "Выбери целевое издание медиахолдинга («Журнал»)",
                    "criteria": crit,
                },
            }

    return {
        "noul_topics": noul_topics,
        "ad_term_ids": ad_term_ids,
        "region_choice": region_choice,
        "genre_choice": genre_choice,
        "mag_choice": mag_choice,
        "qa_term_id": by_slug.get("voprosotvet", {}).get("id"),
        "longread_term_id": by_slug.get("longread", {}).get("id"),
    }


def _build_synthetic_form_triage_records(rng: random.Random, start_id: int = 9_000_000) -> list[dict[str, Any]]:
    """Generate diverse Zero-PII contrastive form submissions (IT B2B/B2G leads, media tips, appeals, spam).

    Product directions are supervised as independent open-world `noul` questions so the model
    learns crisp abstention (`routed_terms = []`) on general HR/partner inquiries, test pings, and spam.
    """
    # Alternate between concise DB term descriptions and extended descriptions so S1 generalizes to any portal taxonomy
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
        # (spam_class, intent, product_slug, priority_idx, variants)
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
        # --- HARD-NEGATIVE WEB-FORM SPAM & COHERENT TEST FLOOD CLASSES ---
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

    # Multiply with controlled stylistic perturbations for ~2,400 balanced contrastive form records
    for round_idx in range(48):
        for spam_cls, intent_cls, prod_slug, prio_idx, variants in templates:
            base_txt = variants[round_idx % len(variants)]
            if spam_cls == "legitimate":
                txt = f"{rng.choice(prefixes)}{base_txt}{rng.choice(suffixes)}".strip()
            elif spam_cls == "commercial_promo":
                txt = f"{base_txt} {rng.choice(['Спешите!', 'Акция до конца недели!', 'Контакт: [EMAIL]', '']) }".strip()
            else:
                txt = base_txt

            form_slug = rng.choice(["contact_main", "osk_demo", "jinn_demo", "news_tip"])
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

            # Supervise open-world product `noul` questions on BOTH positive leads and abstention/spam cases!
            neg_candidates = [s for s in prod_opts if s != prod_slug]
            rng.shuffle(neg_candidates)
            supervised_prods: list[str] = []
            if spam_cls == "legitimate" and prod_slug in prod_opts:
                supervised_prods.append(prod_slug)
                supervised_prods.extend(neg_candidates[:3])
            else:
                # General HR/partnership inquiries (`prod_slug is None`) & spam/flood: ALL product `noul` must be 0!
                supervised_prods.extend(neg_candidates[:4])

            for p_slug in supervised_prods:
                qk = f"t_prod_{p_slug}"
                is_hit = bool(spam_cls == "legitimate" and p_slug == prod_slug)
                desc_pair = product_noul_variants[p_slug]
                chosen_desc = desc_pair[round_idx % len(desc_pair)]
                questions[qk] = {
                    "type": "noul",
                    "instructions": f"В обращении явно запрашивается продукт, решение или тематическое направление «{chosen_desc}»?",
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


def build_multitask_s1_dataset(
    graph: dict[str, Any],
    *,
    max_editorial_docs: int = 10000,
    max_short_intake_docs: int = 3200,
    negatives_per_doc: int = 5,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compile stratified multi-task System-One training records from an extracted Alder graph."""
    rng = random.Random(seed)
    cat = _compile_alder_taxonomy_catalog(graph["terms"])
    pubs = graph["pubs"]
    entity_terms = graph["entity_terms"]
    noul_topics = cat["noul_topics"]
    ad_term_ids = cat["ad_term_ids"]
    reg_ch = cat["region_choice"]
    gen_ch = cat["genre_choice"]
    mag_ch = cat["mag_choice"]

    # Index candidate publications by sub-rubric / ad status for balanced stratified sampling
    by_bucket: dict[str, list[int]] = defaultdict(list)
    ad_pub_ids: list[int] = []
    qa_pub_ids: list[int] = []

    for eid, pub in pubs.items():
        tset = entity_terms.get(eid)
        if not tset or not (pub.get("title") and (pub.get("text") or pub.get("lead"))):
            continue
        is_ad = pub.get("erid") or bool(tset & ad_term_ids)
        if is_ad:
            ad_pub_ids.append(eid)
            by_bucket["ad_promo"].append(eid)
        if cat["qa_term_id"] and cat["qa_term_id"] in tset:
            qa_pub_ids.append(eid)
        matched_any = False
        for tp in noul_topics:
            if tset & tp["match_ids"]:
                by_bucket[tp["slug"]].append(eid)
                matched_any = True
        if not matched_any and reg_ch:
            if any(tid in reg_ch["id_to_slug"] for tid in tset):
                by_bucket["regional_only"].append(eid)

    # Prefer fresher articles (2019–2026) while keeping diversity across all buckets
    for b_key, id_list in by_bucket.items():
        id_list.sort(key=lambda i: (pubs[i]["year"] >= 2019, pubs[i]["year"], i), reverse=True)

    selected_editorial: list[int] = []
    seen_ed: set[int] = set()
    bucket_keys = sorted(by_bucket.keys())
    per_bucket_cap = max(80, (max_editorial_docs // max(1, len(bucket_keys))) + 60)

    for b_key in bucket_keys:
        cands = by_bucket[b_key]
        # Take top recent + uniform historical slice
        head_n = min(len(cands), int(per_bucket_cap * 0.7))
        pool = cands[:head_n]
        if len(cands) > head_n:
            tail = cands[head_n:]
            rng.shuffle(tail)
            pool.extend(tail[: per_bucket_cap - head_n])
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

    # Group noul topics by parent_slug for sibling hard-negative mining
    topics_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tp in noul_topics:
        topics_by_parent[tp["parent_slug"]].append(tp)

    ad_noul_q = {
        "type": "noul",
        "instructions": "Материал является рекламным, коммерческим PR-размещением или партнёрской промо-публикацией?",
    }

    records: list[dict[str, Any]] = []

    # --- Track A: Full Editorial Rubric, Municipal Geo, Genre, Ad & Quality Supervision ---
    for eid in selected_editorial:
        pub = pubs[eid]
        tset = entity_terms[eid]
        is_ad = pub.get("erid") or bool(tset & ad_term_ids)

        questions: dict[str, Any] = {}
        q_targets: dict[str, Any] = {}
        positives: list[dict[str, Any]] = []

        # Positive noul topics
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

        for tp in pos_topics[:6]:
            qk = tp["qkey"]
            questions[qk] = tp["question"]
            q_targets[qk] = {"type": "noul", "target": [0.02, 0.98], "label": 1, "weight": 1.35}
            positives.append({"question": qk, "kind": "noul", "term_id": tp["term_id"], "slug": tp["slug"]})

        for tp in chosen_negs:
            qk = tp["qkey"]
            questions[qk] = tp["question"]
            is_sib = tp in neg_topics_siblings
            q_targets[qk] = {"type": "noul", "target": [0.98, 0.02], "label": 0, "weight": 1.25 if is_sib else 0.9}

        # Commercial / Ad noul flag (always supervise on ad items + 25% of organic items)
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

        # XOR choices: Region / Municipality, Genre, Magazine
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

        if not q_targets:
            continue

        layout_hint = "longread" if (cat["longread_term_id"] and cat["longread_term_id"] in tset) else (
            "news" if len(pub.get("text") or "") < 1200 else "article"
        )
        records.append({
            "entity_id": eid,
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
    for pid in (ad_pub_ids[:1100] + qa_pub_ids[:1100] + selected_editorial):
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
        is_ad = pub.get("erid") or bool(tset & ad_term_ids)
        is_qa = bool(cat["qa_term_id"] and cat["qa_term_id"] in tset)

        first_para = (pub.get("text") or "").split("\n\n", 1)[0][:480]
        short_text = f"{pub['title']}. {pub.get('lead') or first_para}".strip()[:750]
        if len(short_text) < 35:
            continue

        # Note: Editorial ad articles (`erid`) are paid press-releases/partnership PR, NOT unsolicited casino/SEO form spam;
        # supervise them as `partnership_general` intent while keeping `t_ad_promo=1` so `spam_class` stays sharp for real form spam!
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

        # Include municipal geo routing & 2 positive + 2 hard-negative departmental topics on short text!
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
            "entity_id": 8_000_000 + pid,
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

    # --- Track C: Contrastive Form Anti-Spam & Product Routing ---
    form_records = _build_synthetic_form_triage_records(rng)
    records.extend(form_records)

    track_counts = Counter(r["track"] for r in records)
    total_q_pairs = sum(len(r["question_targets"]) for r in records)
    summary = {
        "source_published_articles_in_dump": len(pubs),
        "source_taxonomy_terms_in_dump": len(graph["terms"]),
        "source_entity_term_links_in_dump": sum(len(v) for v in entity_terms.values()),
        "compiled_noul_topic_questions": len(noul_topics),
        "ad_promo_articles_in_dump": len(ad_pub_ids),
        "qa_appeal_articles_in_dump": len(qa_pub_ids),
        "dataset_records_total": len(records),
        "dataset_tracks": dict(track_counts),
        "dataset_question_pairs_total": total_q_pairs,
        "pii_tables_skipped": [
            "auth_user",
            "django_session",
            "django_admin_log",
            "alder_customer",
            "easy_thumbnails_source",
            "easy_thumbnails_thumbnail",
        ],
    }
    return records, summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract Zero-PII S1 training dataset from legacy Alder MySQL archive")
    ap.add_argument("--archive", required=True, help="Path to alder_*.tar.gz / .sql.gz / .sql")
    ap.add_argument("--out", required=True, help="Output JSONL path")
    ap.add_argument("--summary", default="", help="Optional summary JSON path")
    ap.add_argument("--max-editorial", type=int, default=8000)
    ap.add_argument("--max-short", type=int, default=2600)
    ap.add_argument("--negatives-per-doc", type=int, default=4)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    print(f"[1/2] Streaming Zero-PII graph from {args.archive} ...", flush=True)
    graph = extract_alder_graph(args.archive)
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
