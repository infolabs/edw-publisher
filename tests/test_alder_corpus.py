"""Unit tests for streaming Zero-PII S1 corpus builder (`edw_publisher.ai.alder_corpus`)."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

from edw_publisher.ai import alder_corpus


def test_alder_corpus_streaming_open_media_mysqldump_zero_pii(tmp_path: Path) -> None:
    """Verify alphabetical `INSERT  IGNORE INTO` MySQL dump parsing, Zero-PII scrubbing, and dual S1 prompts."""
    sql_dump = """
CREATE TABLE `alder_additionalentitycharacteristicormark` (
  `id` int(11) NOT NULL,
  `value` varchar(255) NOT NULL,
  `entity_id` int(11) NOT NULL,
  `term_id` int(11) NOT NULL
);
INSERT  IGNORE INTO `alder_additionalentitycharacteristicormark` VALUES (1,'Иван Секретов',101,999);
CREATE TABLE `alder_entity` (
  `id` int(11) NOT NULL,
  `created_at` datetime NOT NULL,
  `active` tinyint(1) NOT NULL
);
INSERT  IGNORE INTO `alder_entity` VALUES (101,'2026-05-10 10:00:00',1),(102,'2022-03-14 09:00:00',0),(103,'2025-11-01 08:00:00',1);
CREATE TABLE `alder_entity_terms` (
  `id` int(11) NOT NULL,
  `entity_id` int(11) NOT NULL,
  `term_id` int(11) NOT NULL
);
INSERT  IGNORE INTO `alder_entity_terms` VALUES (1,101,201),(2,101,301),(3,102,202),(4,103,401);
CREATE TABLE `alder_publication` (
  `entity_ptr_id` int(11) NOT NULL,
  `title` varchar(255) NOT NULL,
  `subtitle` varchar(255) DEFAULT NULL,
  `lead` text,
  `status` varchar(32) NOT NULL,
  `erid` varchar(64) DEFAULT NULL,
  `published_at` datetime DEFAULT NULL
);
INSERT  IGNORE INTO `alder_publication` VALUES (101,'В Белгороде обновили 15 автобусных маршрутов','','Пассажиропоток вырос на 18% за год.','published','','2026-05-10 10:00:00'),(102,'Итоги капитального ремонта школ региона','','Отремортировано 24 здания на 1,4 млрд руб.','published','','2022-03-14 09:00:00'),(103,'Телепрограмма на понедельник','','06:00 Новости, 07:30 Утренний эфир.','published','','2025-11-01 08:00:00');
CREATE TABLE `alder_term` (
  `id` int(11) NOT NULL,
  `name` varchar(255) NOT NULL,
  `slug` varchar(255) NOT NULL,
  `path` varchar(512) NOT NULL,
  `semantic_rule` int(11) NOT NULL,
  `attributes` int(11) NOT NULL,
  `system_flags` int(11) NOT NULL,
  `description` text,
  `active` tinyint(1) NOT NULL,
  `parent_id` int(11) DEFAULT NULL
);
INSERT  IGNORE INTO `alder_term` VALUES (100,'Тематика','publication-subject','publication-subject',10,1,0,'',1,NULL),(200,'Общество','obshestvo','publication-subject/obshestvo',10,1,0,'',1,100),(201,'Транспорт','transport','publication-subject/obshestvo/transport',10,1,0,'',1,200),(202,'Образование','obrazovanie','publication-subject/obshestvo/obrazovanie',10,1,0,'',1,200),(199,'Жанр','zhanr','zhanr',10,2,0,'',1,NULL),(300,'Новость','news','zhanr/news',10,2,0,'',1,199),(301,'Фоторепортаж','fotoreportazh','zhanr/fotoreportazh',10,2,0,'',1,199),(401,'Телепрограмма','teleprogramma','teleprogramma',10,2,0,'',1,NULL),(900,'OLD','old','old',10,0,0,'',1,NULL),(901,'Старая рубрика','old_1','old/old_1',10,0,0,'',1,900);
CREATE TABLE `auth_user` (
  `id` int(11) NOT NULL,
  `email` varchar(254) NOT NULL
);
INSERT  IGNORE INTO `auth_user` VALUES (1,'secret_admin@openmedia.test');
CREATE TABLE `contentitem_alder_blockitem` (
  `contentitem_ptr_id` int(11) NOT NULL,
  `text` longtext,
  `text_final` longtext
);
INSERT  IGNORE INTO `contentitem_alder_blockitem` VALUES (501,'raw','{% if 0 %}Скрытый черновик{% endif %}<p>На линии вышли 45 новых автобусов. Фото: Мария Петрова, свяжитесь +7 (999) 111-22-33 или red@openmedia.test</p>'),(502,'raw','<p>В школах оборудовали современные лаборатории физики и робототехники. Текст: Алексей Сидоров.</p>'),(503,'raw','<p>Расписание телеканалов на неделю.</p>');
CREATE TABLE `django_content_type` (
  `id` int(11) NOT NULL,
  `app_label` varchar(100) NOT NULL,
  `model` varchar(100) NOT NULL
);
INSERT  IGNORE INTO `django_content_type` VALUES (27,'alder','publication');
CREATE TABLE `fluent_contents_contentitem` (
  `id` int(11) NOT NULL,
  `parent_type_id` int(11) NOT NULL,
  `parent_id` int(11) NOT NULL,
  `sort_order` int(11) NOT NULL
);
INSERT  IGNORE INTO `fluent_contents_contentitem` VALUES (501,27,101,1),(502,27,102,1),(503,27,103,1);
""".strip()

    gz_path = tmp_path / "open_media_sample.sql.gz"
    with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
        fh.write(sql_dump)

    graph = alder_corpus.extract_alder_graph(gz_path, include_archived_published=True)
    assert set(graph["pubs"].keys()) == {101, 102, 103}
    assert graph["pubs"][102]["is_active"] is False
    assert "45 новых автобусов" in graph["pubs"][101]["text"]
    assert "Скрытый черновик" not in graph["pubs"][101]["text"]
    assert "Мария Петрова" not in graph["pubs"][101]["text"]
    assert "Алексей Сидоров" not in graph["pubs"][102]["text"]

    cat = alder_corpus._compile_alder_taxonomy_catalog(graph["terms"], None)
    topic_slugs = {t["slug"] for t in cat["noul_topics"]}
    assert {"obshestvo", "transport", "obrazovanie"} <= topic_slugs
    assert "old_1" not in topic_slugs
    assert {g["slug"] for g in cat["genre_mark_nouls"]} == {"fotoreportazh"}
    assert cat["tv_guide_spec"] is not None

    for extra_id in range(200, 225):
        graph["pubs"][extra_id] = dict(graph["pubs"][101], id=extra_id)
        graph["entity_terms"][extra_id] = {201, 300, 301}
    for extra_tv in range(300, 325):
        graph["pubs"][extra_tv] = dict(graph["pubs"][103], id=extra_tv)
        graph["entity_terms"][extra_tv] = {401}

    records, summary = alder_corpus.build_multitask_s1_dataset(
        graph,
        max_editorial_docs=60,
        max_short_intake_docs=20,
        include_synthetic_forms=False,
        include_synthetic_b2b_layouts=True,
        entity_id_offset=20_000_000,
    )
    dump_json = json.dumps(records, ensure_ascii=False)
    for forbidden in (
        "secret_admin@openmedia.test",
        "Иван Секретов",
        "Мария Петрова",
        "Алексей Сидоров",
        "111-22-33",
        "red@openmedia.test",
    ):
        assert forbidden not in dump_json
    assert "Материал относится к теме «Транспорт» (путь иерархии: «Тематика › Общество»)?" in dump_json
    assert (
        "Соответствует ли материалу значение характеристики «Транспорт» (путь иерархии: «Тематика › Общество»)?"
        in dump_json
    )
    assert "Применима ли к материалу метка (особенность) «Фоторепортаж»" in dump_json
    assert summary["dataset_tracks"]["portal_layout_gold"] == 50
