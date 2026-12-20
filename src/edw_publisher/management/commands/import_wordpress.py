"""Management command ``import_wordpress``: migrate a WordPress site into edw-publisher."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from edw_publisher import conf
from edw_publisher.knowledge.signals import suspend_knowledge_signals
from edw_publisher.models.publication import PUBLISHED
from edw_publisher.typograph import typograph_text
from edw_publisher.wordpress_importer import (
    FilerMediaImporter,
    WordPressClient,
    clean_wp_title,
    decompile_wordpress_html,
    parse_wp_datetime,
    register_legacy_redirect,
)


class Command(BaseCommand):
    help = (
        "Импортировать страницы, публикации, рубрики и медиатеку с сайта WordPress "
        "(через REST API с локальным кэшем, декомпиляцией Elementor в ContentBlock, "
        "конвертацией изображений в WebP и сохранением 100% старых URL в LegacyRedirect)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--wp-url", required=True, help="Базовый URL исходного сайта WordPress (например https://autism31.ru)")
        parser.add_argument("--credentials-file", default="", help="Путь к файлу с логином/паролем wp-admin (опционально, Zero-PII)")
        parser.add_argument("--cache-dir", default="", help="Локальная папка кэша JSON и медиа для быстрых повторных прогонов")
        parser.add_argument("--ia-map", default="", help="JSON-файл правил реструктуризации разделов и рубрик (опционально)")
        parser.add_argument("--skip-media-download", action="store_true", help="Не скачивать отсутствующие в кэше медиафайлы по сети")
        parser.add_argument("--force-refresh-api", action="store_true", help="Принудительно обновить JSON-кэш из WP REST API")
        parser.add_argument("--reindex-knowledge", action="store_true", help="Пересобрать индекс базы знаний Hybrid RAG после импорта")

    def handle(self, *args, **opts):
        with suspend_knowledge_signals():
            return self._run_import(*args, **opts)

    def _run_import(self, *args, **opts):
        wp_url = str(opts["wp_url"]).rstrip("/")
        cache_dir = opts["cache_dir"]
        api_cache = str(Path(cache_dir) / "wp_api") if cache_dir else ""
        media_cache = str(Path(cache_dir) / "wp_media") if cache_dir else ""

        ia_cfg: dict[str, Any] = {}
        if opts["ia_map"]:
            ia_cfg = json.loads(Path(opts["ia_map"]).read_text(encoding="utf-8"))

        client = WordPressClient(
            wp_url,
            credentials_file=opts["credentials_file"],
            cache_dir=api_cache,
        )
        media_imp = FilerMediaImporter(
            client,
            media_cache_dir=media_cache,
            skip_download=bool(opts["skip_media_download"]),
        )

        self.stdout.write(f"[import_wordpress] Загрузка структуры {wp_url} ...")
        wp_cats = client.fetch_collection("categories", fields="id,slug,name,description,count,link", force_refresh=opts["force_refresh_api"])
        wp_pages = client.fetch_collection(
            "pages",
            fields="id,slug,title,content,excerpt,parent,menu_order,link,date,modified,featured_media",
            force_refresh=opts["force_refresh_api"],
        )
        wp_posts = client.fetch_collection(
            "posts",
            fields="id,slug,title,content,excerpt,categories,link,date,modified,featured_media",
            force_refresh=opts["force_refresh_api"],
        )
        wp_media_list = client.fetch_collection(
            "media",
            fields="id,slug,title,source_url,mime_type,link",
            force_refresh=opts["force_refresh_api"],
        )
        media_by_wp_id = {int(m["id"]): m for m in wp_media_list if m.get("id")}

        Page = apps.get_model(conf.get("PAGE_MODEL"))
        Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
        Block = apps.get_model(conf.get("BLOCK_MODEL"))
        from edw.models.term import TermModel

        def _register_file_redir(old_upload_path: str, filer_id: int) -> None:
            register_legacy_redirect(
                old_upload_path,
                target_file_id=filer_id,
                note="WP media upload",
            )

        # Ensure entity root terms exist
        ent_root, _ = TermModel.objects.get_or_create(
            slug="entity", parent=None, defaults={"name": "Объект", "semantic_rule": TermModel.OR_RULE, "active": True}
        )
        for eslug, ename in (
            ("page", "Страница"),
            ("publication", "Публикация"),
            ("person", "Персона"),
            ("layouttemplate", "Шаблон"),
        ):
            TermModel.objects.get_or_create(
                slug=eslug, parent=ent_root, defaults={"name": ename, "semantic_rule": TermModel.OR_RULE, "active": True}
            )
        TermModel.objects.rebuild()
        from edw.models.entity import EntityModel

        EntityModel.materialized.get_entities_types(from_cache=False)

        # Pre-seed declarative taxonomy roots/terms from ia_cfg["taxonomy_terms"]
        for tax_root in ia_cfg.get("taxonomy_terms", []):
            r_rule = TermModel.XOR_RULE if tax_root.get("rule") == "XOR" else TermModel.OR_RULE
            r_obj, _ = TermModel.objects.get_or_create(
                slug=tax_root["root_slug"],
                parent=None,
                defaults={
                    "name": tax_root["root_name"],
                    "semantic_rule": r_rule,
                    "active": True,
                },
            )
            for ch in tax_root.get("children", []):
                ch_obj, _ = TermModel.objects.get_or_create(
                    slug=ch["slug"],
                    parent=r_obj,
                    defaults={
                        "name": ch["name"],
                        "semantic_rule": TermModel.OR_RULE,
                        "active": True,
                    },
                )
                if ch.get("description") and hasattr(ch_obj, "attributes"):
                    pass

        # Import WP categories under publication-category (or mapped Term slugs from ia_cfg)
        cat_root_slug = ia_cfg.get("category_term_root", "publication-genre")
        cat_root, _ = TermModel.objects.get_or_create(
            slug=cat_root_slug,
            parent=None,
            defaults={"name": "Рубрика", "semantic_rule": TermModel.OR_RULE, "active": True},
        )
        cat_map_cfg: dict[str, dict[str, Any]] = ia_cfg.get("category_map") or {}
        wp_cat_to_terms: dict[int, list[Any]] = {}
        wp_cat_to_section: dict[int, str] = {}

        for wc in wp_cats:
            cid = int(wc["id"])
            cslug = str(wc.get("slug") or f"cat-{cid}")
            cname = clean_wp_title(wc.get("name") or cslug)
            mapped = cat_map_cfg.get(cslug)
            terms_for_cat: list[Any] = []
            if mapped:
                for t_spec in mapped.get("terms", []):
                    r_slug, t_slug, t_name, r_rule = (
                        t_spec["root_slug"],
                        t_spec["slug"],
                        t_spec["name"],
                        t_spec.get("rule", "OR"),
                    )
                    rule_val = TermModel.XOR_RULE if r_rule == "XOR" else TermModel.OR_RULE
                    r_obj, _ = TermModel.objects.get_or_create(
                        slug=r_slug,
                        parent=None,
                        defaults={"name": t_spec.get("root_name", r_slug), "semantic_rule": rule_val, "active": True},
                    )
                    t_obj, _ = TermModel.objects.get_or_create(
                        slug=t_slug,
                        parent=r_obj,
                        defaults={"name": t_name, "semantic_rule": TermModel.OR_RULE, "active": True},
                    )
                    terms_for_cat.append(t_obj)
                if mapped.get("section_path"):
                    wp_cat_to_section[cid] = mapped["section_path"]
                if mapped.get("redirect_url") and wc.get("link"):
                    register_legacy_redirect(wc["link"], target_url=mapped["redirect_url"], note=f"WP category {cslug}")
            else:
                t_obj, _ = TermModel.objects.get_or_create(
                    slug=slugify(cslug)[:80] or f"cat-{cid}",
                    parent=cat_root,
                    defaults={"name": cname[:120], "semantic_rule": TermModel.OR_RULE, "active": True},
                )
                terms_for_cat.append(t_obj)
                if wc.get("link"):
                    register_legacy_redirect(wc["link"], target_url="/news/", note=f"WP category {cslug}")
            wp_cat_to_terms[cid] = terms_for_cat

        # Ensure home page exists
        home_page = Page.objects.filter(path="/").first()
        if home_page is None:
            home_page = Page.objects.create(title=ia_cfg.get("site_title", "Главная"), slug="", parent=None, is_published=True, active=True)

        # Optional pre-seeded target skeleton pages from ia_cfg["skeleton_pages"]
        pages_by_path: dict[str, Any] = {"/": home_page}
        for p_obj in Page.objects.all():
            pages_by_path[p_obj.path] = p_obj

        for sk in ia_cfg.get("skeleton_pages", []):
            p_path = sk["path"]
            parent_path = sk.get("parent_path", "/")
            parent_obj = None if parent_path == "/" and p_path.count("/") == 2 else pages_by_path.get(parent_path)
            existing_pg = Page.objects.filter(path=p_path).first()
            if existing_pg is None:
                existing_pg = Page(
                    slug=sk["slug"],
                    parent=parent_obj,
                    title=sk["title"],
                    menu_title=sk.get("menu_title", ""),
                    lead=sk.get("lead", ""),
                    geo_summary=sk.get("geo_summary", ""),
                    key_facts=sk.get("key_facts", []),
                    position=int(sk.get("position", 0)),
                    in_navigation=bool(sk.get("in_navigation", True)),
                    layout_key=sk.get("layout_key", ""),
                    is_published=True,
                    active=True,
                )
                existing_pg.full_clean()
                existing_pg.save()
            pages_by_path[existing_pg.path] = existing_pg

        page_rules: dict[str, dict[str, Any]] = ia_cfg.get("page_rules") or {}

        # Import WP Pages according to page_rules (or 1:1 hierarchy when unmapped)
        pages_imported = 0
        pages_as_pubs = 0
        wp_pages_sorted = sorted(wp_pages, key=lambda x: (int(x.get("parent") or 0) != 0, len(str(x.get("link") or ""))))
        wp_id_to_page: dict[int, Any] = {}

        for wp_pg in wp_pages_sorted:
            wp_id = int(wp_pg["id"])
            old_link = str(wp_pg.get("link") or "")
            old_path = RedirectPath(old_link)
            title = clean_wp_title((wp_pg.get("title") or {}).get("rendered") or wp_pg.get("slug") or f"Страница {wp_id}")
            raw_html = ((wp_pg.get("content") or {}).get("rendered")) or ""
            rule = page_rules.get(old_path) or page_rules.get(str(wp_id)) or {}

            action = rule.get("action", "page")
            if action == "redirect_only":
                dest_url = rule["target_url"]
                target_pg = pages_by_path.get(dest_url)
                register_legacy_redirect(
                    old_path,
                    target_entity=target_pg,
                    target_url="" if target_pg else dest_url,
                    legacy_source_id=f"wp:page:{wp_id}",
                    note=f"Consolidated WP page #{wp_id}",
                )
                continue

            feat_fid = None
            fm_id = int(wp_pg.get("featured_media") or 0)
            if fm_id and fm_id in media_by_wp_id:
                src_u = media_by_wp_id[fm_id].get("source_url") or ""
                imp = media_imp.import_url(src_u, title=title, register_redirect_cb=_register_file_redir)
                if imp and imp[1]:
                    feat_fid = imp[0]

            blocks, lead, facts = decompile_wordpress_html(
                raw_html,
                base_url=wp_url,
                media_importer=media_imp,
                register_file_redirect_cb=_register_file_redir,
                featured_file_id=feat_fid,
            )

            if action == "publication":
                sec_path = rule.get("section_path", "/proekty/")
                pub = _upsert_migrated_publication(
                    Pub=Pub,
                    Block=Block,
                    wp_source_key=f"wp:page:{wp_id}",
                    old_path=old_path,
                    title=rule.get("title") or title,
                    lead=rule.get("lead") or lead,
                    facts=facts,
                    blocks=blocks,
                    published_at=parse_wp_datetime(wp_pg.get("date")),
                    section_path=sec_path,
                    layout_key=rule.get("layout_key", ""),
                    term_slugs=rule.get("term_slugs", []),
                    TermModel=TermModel,
                )
                register_legacy_redirect(
                    old_path,
                    target_entity=pub,
                    legacy_source_id=f"wp:page:{wp_id}",
                    note=f"WP page #{wp_id} -> Publication",
                )
                pages_as_pubs += 1
                continue

            # Target Page path
            target_path = rule.get("target_path")
            if target_path:
                pg = pages_by_path.get(target_path) or Page.objects.filter(path=target_path).first()
                if pg is None:
                    parts = [seg for seg in target_path.strip("/").split("/") if seg]
                    parent_p = "/" + "/".join(parts[:-1]) + "/" if len(parts) > 1 else "/"
                    parent_obj = None if parent_p == "/" else pages_by_path.get(parent_p)
                    pg = Page(
                        slug=parts[-1] if parts else "",
                        parent=parent_obj,
                        title=rule.get("title") or title,
                        menu_title=rule.get("menu_title", ""),
                        position=int(rule.get("position", wp_pg.get("menu_order") or 0)),
                        in_navigation=bool(rule.get("in_navigation", True)),
                        is_published=True,
                        active=True,
                    )
            else:
                if old_path == "/":
                    pg = home_page
                else:
                    wp_parent_id = int(wp_pg.get("parent") or 0)
                    parent_obj = wp_id_to_page.get(wp_parent_id)
                    raw_slug = slugify(str(wp_pg.get("slug") or "").replace("__trashed", "history"))[:90] or f"page-{wp_id}"
                    cand_path = (parent_obj.path if parent_obj else "/") + f"{raw_slug}/"
                    pg = Page.objects.filter(path=cand_path).first() or Page(
                        slug=raw_slug,
                        parent=parent_obj,
                        title=title,
                        position=int(wp_pg.get("menu_order") or 0),
                        in_navigation=parent_obj is None,
                        is_published=True,
                        active=True,
                    )

            if not pg.lead and lead:
                pg.lead = lead
            if not pg.geo_summary and lead:
                pg.geo_summary = lead
            if not pg.key_facts and facts:
                pg.key_facts = facts
            if old_path and old_path != "/" and old_path != pg.build_path() and not pg.legacy_url:
                pg.legacy_url = old_path
            pg.full_clean()
            pg.save()
            pages_by_path[pg.path] = pg
            wp_id_to_page[wp_id] = pg

            if blocks and not rule.get("preserve_custom_blocks"):
                _replace_entity_blocks(Block, pg, blocks)

            register_legacy_redirect(
                old_path,
                target_entity=pg,
                legacy_source_id=f"wp:page:{wp_id}",
                note=f"WP page #{wp_id}",
            )
            pages_imported += 1

        # Import WP Posts -> Publication
        posts_imported = 0
        default_section = ia_cfg.get("default_post_section", "/news/")
        for wp_post in wp_posts:
            wp_id = int(wp_post["id"])
            old_link = str(wp_post.get("link") or "")
            old_path = RedirectPath(old_link)
            title = clean_wp_title((wp_post.get("title") or {}).get("rendered") or f"Публикация {wp_id}")
            raw_html = ((wp_post.get("content") or {}).get("rendered")) or ""
            excerpt_html = ((wp_post.get("excerpt") or {}).get("rendered")) or ""
            cat_ids = [int(c) for c in (wp_post.get("categories") or []) if str(c).isdigit()]

            sec_path = default_section
            post_terms: list[Any] = []
            for cid in cat_ids:
                if cid in wp_cat_to_section and sec_path == default_section:
                    sec_path = wp_cat_to_section[cid]
                for t_obj in wp_cat_to_terms.get(cid, ()):
                    if t_obj not in post_terms:
                        post_terms.append(t_obj)

            feat_fid = None
            fm_id = int(wp_post.get("featured_media") or 0)
            if fm_id and fm_id in media_by_wp_id:
                src_u = media_by_wp_id[fm_id].get("source_url") or ""
                imp = media_imp.import_url(src_u, title=title, register_redirect_cb=_register_file_redir)
                if imp and imp[1]:
                    feat_fid = imp[0]

            blocks, lead, facts = decompile_wordpress_html(
                raw_html,
                base_url=wp_url,
                media_importer=media_imp,
                register_file_redirect_cb=_register_file_redir,
                featured_file_id=feat_fid,
            )
            if not lead and excerpt_html:
                lead = clean_wp_title(excerpt_html)[:300]

            pub = _upsert_migrated_publication(
                Pub=Pub,
                Block=Block,
                wp_source_key=f"wp:post:{wp_id}",
                old_path=old_path,
                title=title,
                lead=lead,
                facts=facts,
                blocks=blocks,
                published_at=parse_wp_datetime(wp_post.get("date")),
                section_path=sec_path,
                layout_key="",
                term_objs=post_terms,
                TermModel=TermModel,
            )
            register_legacy_redirect(
                old_path,
                target_entity=pub,
                legacy_source_id=f"wp:post:{wp_id}",
                note=f"WP post #{wp_id}",
            )
            posts_imported += 1
            if posts_imported % 200 == 0:
                self.stdout.write(f"  ... импортировано записей: {posts_imported}/{len(wp_posts)}")

        # Register any static utility redirects from ia_cfg["extra_redirects"] (e.g. /feed/, /shop/, /checkout/)
        for old_p, dest_u in (ia_cfg.get("extra_redirects") or {}).items():
            target_pg = pages_by_path.get(dest_u)
            register_legacy_redirect(
                old_p,
                target_entity=target_pg,
                target_url="" if target_pg else dest_u,
                note="IA static redirect",
            )

        TermModel.objects.rebuild()

        if opts["reindex_knowledge"]:
            from edw_publisher.knowledge.indexer import rebuild_knowledge_index

            kb_stats = rebuild_knowledge_index(embed=True, force=False)
            self.stdout.write(f"[import_wordpress] Knowledge RAG index: {kb_stats}")

        self.stdout.write(
            self.style.SUCCESS(
                f"[import_wordpress] Готово: страниц={pages_imported}, страниц→публикаций={pages_as_pubs}, "
                f"записей={posts_imported}."
            )
        )


def RedirectPath(url: str) -> str:
    if not url:
        return "/"
    if "://" in url:
        from urllib.parse import urlparse

        p = urlparse(url).path or "/"
    else:
        p = url.split("?", 1)[0]
    return "/" + p.lstrip("/")


def _replace_entity_blocks(BlockModel, entity, blocks: list[tuple[str, dict[str, Any]]]) -> None:
    with transaction.atomic():
        BlockModel.objects.filter(entity=entity).delete()
        for pos, (btype, bdata) in enumerate(blocks):
            blk = BlockModel(entity=entity, position=pos, block_type=btype, data=bdata)
            blk.clean()
            blk.save()


def _split_long_headline(raw_title: str) -> tuple[str, str]:
    """Ensure ``title`` fits ``PublicationMixin``'s 120-char editorial cap after typography,
    preserving full text in ``subtitle`` when overflow occurs."""
    cleaned = typograph_text((raw_title or "").strip())
    if len(cleaned) <= 120:
        return cleaned, ""
    cut = cleaned[:116].rsplit(" ", 1)[0].rstrip(" ,;:-—")
    if len(cut) < 40:
        cut = cleaned[:116]
    short_title = typograph_text(cut + "…")[:120]
    return short_title, cleaned[:250]


def _upsert_migrated_publication(
    *,
    Pub,
    Block,
    wp_source_key: str,
    old_path: str,
    title: str,
    lead: str,
    facts: list[str],
    blocks: list[tuple[str, dict[str, Any]]],
    published_at,
    section_path: str,
    layout_key: str,
    term_slugs: list[str] | None = None,
    term_objs: list[Any] | None = None,
    TermModel=None,
):
    safe_title, overflow_sub = _split_long_headline(title)
    pub = None
    if old_path and old_path != "/":
        pub = Pub.objects.filter(legacy_url=old_path).first()
    if pub is None:
        pub = Pub(
            title=safe_title,
            subtitle=overflow_sub,
            lead=(lead or "")[:500],
            geo_summary=(lead or safe_title)[:400],
            key_facts=facts[:5],
            status=PUBLISHED,
            published_at=published_at,
            section_path=section_path,
            layout_key=layout_key,
            legacy_url=old_path if old_path != "/" else "",
            origin_source="legacy_wp",
            active=True,
        )
    else:
        pub.title = safe_title
        if overflow_sub and not pub.subtitle:
            pub.subtitle = overflow_sub
        pub.lead = (lead or pub.lead)[:500]
        pub.geo_summary = (lead or pub.geo_summary or safe_title)[:400]
        if facts:
            pub.key_facts = facts[:5]
        pub.published_at = published_at
        pub.section_path = section_path
        if layout_key:
            pub.layout_key = layout_key
        pub.status = PUBLISHED
        pub.active = True

    pub.full_clean()
    pub.save()

    if blocks:
        _replace_entity_blocks(Block, pub, blocks)
        cover_fid = None
        for btype, bdata in blocks:
            if btype == "figure" and bdata.get("file_id"):
                cover_fid = int(bdata["file_id"])
                break
            if btype == "gallery" and bdata.get("items"):
                first_it = bdata["items"][0]
                if isinstance(first_it, dict) and first_it.get("file_id"):
                    cover_fid = int(first_it["file_id"])
                    break
        if cover_fid and hasattr(pub, "entityimage_set"):
            if not pub.entityimage_set.filter(image_id=cover_fid).exists():
                pub.entityimage_set.create(image_id=cover_fid, order=0)

    resolved_terms = list(term_objs or [])
    if term_slugs and TermModel is not None:
        for ts in term_slugs:
            t_found = TermModel.objects.filter(slug=ts, active=True).first()
            if t_found and t_found not in resolved_terms:
                resolved_terms.append(t_found)
    if resolved_terms:
        pub.terms.add(*resolved_terms)

    return pub
