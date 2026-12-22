"""Idempotent ETL from legacy Alder (MySQL 5.7/8.0 + page_builder media + ORM URL export)
into ``django-edw 0.2.0`` + ``edw-publisher`` on PostgreSQL 16.

Excludes legacy form submissions (152-FZ personal data) by design.
"""
from __future__ import annotations

import base64
import json
import os
import pickle
import re
import secrets
import shutil
from collections import defaultdict
from datetime import timezone as dt_tz
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pymysql
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone

from edw_publisher import conf, editorial
from edw_publisher.ai import resolver, structural
from edw_publisher.blocks import registry as block_registry

_IFRAME_RE = re.compile(r'<iframe[^>]+src=["\']([^"\']+)["\'][^>]*>\s*</iframe>', re.I)
_STYLE_RE = re.compile(r"<style[^>]*>.*?</style>", re.I | re.S)
_SCRIPT_RE = re.compile(r"<script[^>]*>.*?</script>", re.I | re.S)
_IF0_RE = re.compile(r"(?:<!--\s*)?\{%\s*if\s+0\s*%\}(?:\s*-->)?.*?(?:<!--\s*)?\{%\s*endif\s*%\}(?:\s*-->)?", re.S)
_ADDTOBLOCK_RE = re.compile(r"\{%\s*addtoblock\b.*?%\}.*?\{%\s*endaddtoblock\s*%\}", re.S)
_DJTAG_RE = re.compile(r"\{%.*?%\}", re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def _aware(dt):
    if dt is None:
        return None
    if timezone.is_naive(dt):
        return dt.replace(tzinfo=dt_tz.utc)
    return dt


def _unpickle_constance(val: str) -> Any:
    if not val:
        return None
    try:
        return pickle.loads(base64.b64decode(val))
    except Exception:
        return None


def _detect_embed_provider(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for provider, hosts in block_registry.EMBED_PROVIDERS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return provider
    return None


def _clean_page_builder_html(
    raw_html: str,
    *,
    extract_embeds: bool = True,
    page_title: str = "",
) -> tuple[str, list[tuple[str, str]]]:
    """Evaluate page_builder {% if 0 %} guards, strip inline <style>/<script>/Django tags, and sanitize HTML."""
    s = _IF0_RE.sub("", raw_html or "")
    s = _ADDTOBLOCK_RE.sub("", s)
    if page_title:
        s = re.sub(r"\{\{\s*page\.title\s*\}\}", page_title, s)
    s = _DJTAG_RE.sub("", s)
    s = _COMMENT_RE.sub("", s)
    s = _STYLE_RE.sub("", s)
    s = _SCRIPT_RE.sub("", s)

    embeds: list[tuple[str, str]] = []
    if extract_embeds:
        for m in _IFRAME_RE.finditer(s):
            src = m.group(1).replace("&amp;", "&").strip()
            prov = _detect_embed_provider(src)
            if prov:
                embeds.append((prov, src))
        s = _IFRAME_RE.sub("", s)
    cleaned = block_registry.sanitize_html(s).strip()
    if (
        not block_registry.html_to_text(cleaned)
        and "<img " not in cleaned.lower()
        and "<iframe " not in cleaned.lower()
    ):
        cleaned = ""
    return cleaned, embeds


def _reset_pg_sequences():
    with connection.cursor() as cur:
        cur.execute("""
            SELECT c.relname, a.attname, pg_get_serial_sequence(c.relname, a.attname)
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
        """)
        for tbl, col, seq in cur.fetchall():
            if seq:
                cur.execute(
                    f'SELECT setval(%s, COALESCE((SELECT MAX("{col}") FROM "{tbl}"), 1), '
                    f'(SELECT COUNT(*) > 0 FROM "{tbl}"))',
                    [seq],
                )


class Command(BaseCommand):
    help = "Import legacy Alder MySQL dump + page_builder HTML + media into edw-publisher."

    def add_arguments(self, parser):
        parser.add_argument("--mysql-host", default=os.environ.get("LEGACY_DB_HOST", "legacy-mysql"))
        parser.add_argument("--mysql-port", type=int, default=int(os.environ.get("LEGACY_DB_PORT", "3306")))
        parser.add_argument("--mysql-user", default=os.environ.get("LEGACY_DB_USER", "root"))
        parser.add_argument("--mysql-password", default=os.environ.get("LEGACY_DB_PASSWORD", "legacy"))
        parser.add_argument("--mysql-db", default=os.environ.get("LEGACY_DB_NAME", "alder_infolabs"))
        parser.add_argument("--export-json", default="dev/legacy/alder_export.json")
        parser.add_argument("--legacy-media", default="dev/legacy/media")
        parser.add_argument("--site-domain", default="infolabs.ru")
        parser.add_argument("--site-name", default="Инфолабс")
        parser.add_argument("--site-url", default="https://infolabs.ru")

    def handle(self, *args, **opts):
        base_dir = Path(settings.BASE_DIR)
        export_path = base_dir / opts["export_json"]
        legacy_media = base_dir / opts["legacy_media"]
        export_data = json.loads(export_path.read_text(encoding="utf-8"))

        self._sync_media(legacy_media, Path(settings.MEDIA_ROOT))

        conn = pymysql.connect(
            host=opts["mysql_host"],
            port=opts["mysql_port"],
            user=opts["mysql_user"],
            password=opts["mysql_password"],
            database=opts["mysql_db"],
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
        )
        try:
            with conn.cursor() as cur, transaction.atomic():
                summary = self._run_import(
                    cur,
                    export_data,
                    legacy_media,
                    base_dir,
                    site_domain=opts["site_domain"],
                    site_name=opts["site_name"],
                    site_url=opts["site_url"],
                )
                _reset_pg_sequences()
        finally:
            conn.close()

        self.stdout.write(self.style.SUCCESS("ETL import_legacy_alder завершён успешно:"))
        for k, v in summary.items():
            self.stdout.write(f"  {k}: {v}")

    def _sync_media(self, src: Path, dst: Path):
        dst.mkdir(parents=True, exist_ok=True)
        for sub in ("filer_public", "uploads", "logo", "page_builder"):
            s = src / sub
            d = dst / sub
            if not s.exists():
                continue
            if d.is_symlink() or d.exists():
                continue
            rel = os.path.relpath(s, dst)
            os.symlink(rel, d)
        fav_src = src / "favicon.ico"
        fav_dst = dst / "favicon.ico"
        if fav_src.is_file() and not fav_dst.exists():
            shutil.copy2(fav_src, fav_dst)

    def _run_import(
        self,
        cur,
        export_data: dict[str, Any],
        legacy_media: Path,
        base_dir: Path,
        *,
        site_domain: str = "infolabs.ru",
        site_name: str = "Инфолабс",
        site_url: str = "https://infolabs.ru",
    ) -> dict[str, Any]:
        from edw.models.data_mart import DataMartModel
        from edw.models.related import (
            AdditionalEntityCharacteristicOrMarkModel,
            DataMartRelationModel,
            EntityRelationModel,
        )
        from edw.models.related.data_mart_image import DataMartImageModel
        from edw.models.related.entity_file import EntityFileModel
        from edw.models.related.entity_image import EntityImageModel
        from edw.models.term import TermModel
        from filer.models import File as FilerFile, Folder, Image as FilerImage

        Page = apps.get_model(conf.get("PAGE_MODEL"))
        Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
        Person = apps.get_model(conf.get("PERSON_MODEL"))
        Layout = apps.get_model(conf.get("LAYOUT_MODEL"))
        Block = apps.get_model(conf.get("BLOCK_MODEL"))
        SiteSettings = apps.get_model(conf.get("SITE_SETTINGS_MODEL"))
        Feed = apps.get_model(conf.get("FEED_MODEL"))

        # Clean previous ETL run idempotently
        Block.objects.all().delete()
        EntityImageModel.objects.all().delete()
        EntityFileModel.objects.all().delete()
        EntityRelationModel.objects.all().delete()
        AdditionalEntityCharacteristicOrMarkModel.objects.all().delete()
        DataMartImageModel.objects.all().delete()
        DataMartRelationModel.objects.all().delete()
        Feed.objects.all().delete()
        SiteSettings.objects.all().delete()
        Pub.objects.all().delete()
        Page.objects.update(parent=None)
        Page.objects.all().delete()
        Layout.objects.all().delete()
        Person.objects.all().delete()
        DataMartModel.objects.all().delete()
        TermModel.objects.all().delete()
        FilerImage.objects.all().delete()
        FilerFile.objects.all().delete()
        Folder.objects.all().delete()

        # 1. Site & Filer
        Site.objects.update_or_create(pk=1, defaults={"domain": site_domain, "name": site_name})

        cur.execute("SELECT * FROM filer_folder ORDER BY level ASC, id ASC")
        folders = cur.fetchall()
        for f in folders:
            Folder.objects.create(
                id=f["id"],
                name=f["name"],
                parent_id=f["parent_id"],
            )

        cur.execute("SELECT * FROM filer_image")
        images_by_id = {row["file_ptr_id"]: row for row in cur.fetchall()}

        cur.execute("SELECT * FROM filer_file ORDER BY id ASC")
        filer_files = cur.fetchall()
        ct_filer_img = ContentType.objects.get_for_model(FilerImage).pk
        ct_filer_file = ContentType.objects.get_for_model(FilerFile).pk
        valid_folder_ids = set(Folder.objects.values_list("id", flat=True))

        img_count = 0
        file_count = 0
        for row in filer_files:
            fid = row["id"]
            folder_id = row["folder_id"] if row["folder_id"] in valid_folder_ids else None
            img = images_by_id.get(fid)
            if img is not None:
                with connection.cursor() as pg:
                    pg.execute(
                        """
                        INSERT INTO filer_file
                          (id, file, _file_size, sha1, has_all_mandatory_data, original_filename,
                           name, description, uploaded_at, modified_at, is_public, folder_id,
                           owner_id, polymorphic_ctype_id, mime_type)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s)
                        """,
                        [
                            fid, row["file"] or "", row["_file_size"] or 0, row["sha1"] or "",
                            bool(row["has_all_mandatory_data"]), row["original_filename"],
                            row["name"] or "", row["description"],
                            _aware(row["uploaded_at"]) or timezone.now(),
                            _aware(row["modified_at"]) or timezone.now(),
                            bool(row["is_public"]), folder_id, ct_filer_img,
                            row.get("mime_type") or "image/jpeg",
                        ],
                    )
                    pg.execute(
                        """
                        INSERT INTO filer_image
                          (file_ptr_id, _height, _width, date_taken, default_alt_text,
                           default_caption, author, must_always_publish_author_credit,
                           must_always_publish_copyright, subject_location, _transparent)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,FALSE)
                        """,
                        [
                            fid, img["_height"], img["_width"], _aware(img["date_taken"]),
                            img["default_alt_text"], img["default_caption"], img["author"],
                            bool(img["must_always_publish_author_credit"]),
                            bool(img["must_always_publish_copyright"]),
                            img["subject_location"] or "",
                        ],
                    )
                img_count += 1
            else:
                with connection.cursor() as pg:
                    pg.execute(
                        """
                        INSERT INTO filer_file
                          (id, file, _file_size, sha1, has_all_mandatory_data, original_filename,
                           name, description, uploaded_at, modified_at, is_public, folder_id,
                           owner_id, polymorphic_ctype_id, mime_type)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s)
                        """,
                        [
                            fid, row["file"] or "", row["_file_size"] or 0, row["sha1"] or "",
                            bool(row["has_all_mandatory_data"]), row["original_filename"],
                            row["name"] or "", row["description"],
                            _aware(row["uploaded_at"]) or timezone.now(),
                            _aware(row["modified_at"]) or timezone.now(),
                            bool(row["is_public"]), folder_id, ct_filer_file,
                            row.get("mime_type") or "application/octet-stream",
                        ],
                    )
                file_count += 1
        valid_filer_ids = {r["id"] for r in filer_files}

        # 2. Terms (148 legacy terms + structural shape + relation terms)
        cur.execute("SELECT * FROM alder_term ORDER BY level ASC, id ASC")
        legacy_terms = cur.fetchall()
        term_tbl = TermModel._meta.db_table
        dm_tbl = DataMartModel._meta.db_table
        with connection.cursor() as pg:
            pg.execute(f'DELETE FROM "{dm_tbl}"')
            pg.execute(f'UPDATE "{term_tbl}" SET parent_id = NULL')
            pg.execute(f'DELETE FROM "{term_tbl}"')
            for t in legacy_terms:
                pg.execute(
                    f"""
                    INSERT INTO "{term_tbl}"
                      (id, name, slug, path, semantic_rule, attributes, specification_mode,
                       created_at, updated_at, view_class, description, active, system_flags,
                       lft, rght, tree_id, level, parent_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    [
                        t["id"], t["name"], t["slug"], t["path"], t["semantic_rule"],
                        t["attributes"], t["specification_mode"],
                        _aware(t["created_at"]) or timezone.now(),
                        _aware(t["updated_at"]) or timezone.now(),
                        t["view_class"], t["description"], bool(t["active"]),
                        t["system_flags"], t["lft"], t["rght"], t["tree_id"],
                        t["level"], t["parent_id"],
                    ],
                )
        TermModel.objects.rebuild()
        _reset_pg_sequences()
        from edw.models.entity import EntityModel

        ent_root, _ = TermModel.objects.get_or_create(
            slug=EntityModel.materialized.__name__.lower(),
            parent=None,
            defaults={"name": "Объект", "semantic_rule": TermModel.OR_RULE},
        )
        for subcls in EntityModel.materialized.get_all_subclasses():
            sub_slug = subcls.__name__.lower()
            if not ent_root.get_descendants(include_self=False).filter(slug=sub_slug).exists():
                TermModel.objects.create(
                    slug=sub_slug,
                    parent=ent_root,
                    name=str(subcls._meta.verbose_name),
                    semantic_rule=TermModel.XOR_RULE,
                    system_flags=63,
                )
        EntityModel.materialized.get_entities_types(from_cache=False)
        shape_ids = structural.ensure_shape_terms()
        editorial.ensure_relation_terms()
        valid_term_ids = set(TermModel.objects.values_list("id", flat=True))

        # 3. DataMarts (12 legacy DataMarts)
        cur.execute("SELECT * FROM alder_datamart ORDER BY level ASC, id ASC")
        legacy_dms = cur.fetchall()
        dm_tbl = DataMartModel._meta.db_table
        ct_dm = ContentType.objects.get_for_model(DataMartModel.materialized).pk
        with connection.cursor() as pg:
            for dm in legacy_dms:
                vc = dm["view_component"] or "tile"
                if "tile" in vc:
                    vc = "tile"
                elif "list" in vc:
                    vc = "list"
                else:
                    vc = "tile"
                ord_val = dm["ordering"] or "-created_at"
                ord_val = "created_at" if ord_val in ("created_at", "publication__created_at") else "-created_at"
                pg.execute(
                    f"""
                    INSERT INTO "{dm_tbl}"
                      (id, name, slug, path, created_at, updated_at, ordering, view_component,
                       "limit", view_class, description, active, system_flags,
                       lft, rght, tree_id, level, parent_id, polymorphic_ctype_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    [
                        dm["id"], dm["name"], dm["slug"], dm["path"],
                        _aware(dm["created_at"]) or timezone.now(),
                        _aware(dm["updated_at"]) or timezone.now(),
                        ord_val, vc, dm["limit"], dm["view_class"], dm["description"],
                        bool(dm["active"]), dm["system_flags"],
                        dm["lft"], dm["rght"], dm["tree_id"], dm["level"],
                        dm["parent_id"], ct_dm,
                    ],
                )
        DataMartModel.objects.rebuild()
        valid_dm_ids = set(DataMartModel.objects.values_list("id", flat=True))

        cur.execute("SELECT datamart_id, term_id FROM alder_datamart_terms")
        dm_terms_map: dict[int, list[int]] = defaultdict(list)
        for r in cur.fetchall():
            if r["datamart_id"] in valid_dm_ids and r["term_id"] in valid_term_ids:
                dm_terms_map[r["datamart_id"]].append(r["term_id"])
        for dmid, tids in dm_terms_map.items():
            DataMartModel.objects.get(pk=dmid).terms.add(*tids)

        cur.execute("SELECT * FROM alder_datamartimage")
        for r in cur.fetchall():
            if r["data_mart_id"] in valid_dm_ids and r["image_id"] in valid_filer_ids:
                DataMartImageModel.objects.create(
                    id=r["id"], order=r["order"], data_mart_id=r["data_mart_id"], image_id=r["image_id"]
                )

        # 4. Persons (2 legacy Persons: #7 Редакция, #9 Степан Сидоров) + editorial service user
        cur.execute("SELECT p.*, e.created_at, e.updated_at, e.active FROM alder_person p JOIN alder_entity e ON e.id = p.entity_ptr_id")
        persons_export = export_data.get("persons") or {}
        valid_entity_ids: set[int] = set()
        for p in cur.fetchall():
            pid = p["entity_ptr_id"]
            pmeta = persons_export.get(str(pid)) or {}
            role_val = pmeta.get("role") or ("editor_in_chief" if pid == 7 else "journalist")
            person = Person(
                id=pid,
                active=bool(p["active"]),
                name=p["name"],
                role=role_val,
                bio=p["description"] or "",
                is_anonymous=bool(p["is_anonymous"]),
            )
            person.save()
            Person.objects.filter(pk=pid).update(
                created_at=_aware(p["created_at"]) or timezone.now(),
                updated_at=_aware(p["updated_at"]) or timezone.now(),
            )
            valid_entity_ids.add(pid)

        # Provision local staff accounts (linked to Person#7 and an MCP journalist agent)
        User = get_user_model()
        secrets_dir = base_dir / "dev" / "secrets"
        secrets_dir.mkdir(parents=True, exist_ok=True)
        admin_pw_file = secrets_dir / "admin_password"
        if not admin_pw_file.exists():
            admin_pw_file.write_text(secrets.token_urlsafe(18), encoding="utf-8")
        admin_pw = admin_pw_file.read_text(encoding="utf-8").strip()
        chief_user, _ = User.objects.update_or_create(
            username="chief",
            defaults={"is_staff": True, "is_superuser": True, "is_active": True, "email": "chief@infolabs.local"},
        )
        chief_user.set_password(admin_pw)
        chief_user.save()
        Person.objects.filter(pk=7).update(user=chief_user)

        mcp_user, _ = User.objects.update_or_create(
            username="mcp_editor",
            defaults={"is_staff": True, "is_superuser": False, "is_active": True, "email": "mcp@infolabs.local"},
        )
        mcp_user.set_password(admin_pw)
        mcp_user.save()
        Person.objects.filter(pk=9).update(user=mcp_user)

        # 5. Publications (76 legacy Publications, exact PKs 829..922)
        cur.execute("SELECT entity_id, image_id, `order`, `key`, id FROM alder_entityimage ORDER BY entity_id, `order`, id")
        ent_images: dict[int, list[dict]] = defaultdict(list)
        for r in cur.fetchall():
            if r["image_id"] in valid_filer_ids:
                ent_images[r["entity_id"]].append(r)

        cur.execute("SELECT entity_id, file_id, `order`, `key`, id FROM alder_entityfile ORDER BY entity_id, `order`, id")
        ent_files: dict[int, list[dict]] = defaultdict(list)
        for r in cur.fetchall():
            if r["file_id"] in valid_filer_ids:
                ent_files[r["entity_id"]].append(r)

        cur.execute("""
            SELECT ci.id, ci.parent_id, ci.sort_order, bi.text, bi.text_final
            FROM fluent_contents_contentitem ci
            JOIN contentitem_alder_blockitem bi ON bi.contentitem_ptr_id = ci.id
            JOIN django_content_type ct ON ct.id = ci.parent_type_id
            WHERE ct.model = 'publication'
            ORDER BY ci.parent_id, ci.sort_order, ci.id
        """)
        pub_blockitems: dict[int, list[dict]] = defaultdict(list)
        for r in cur.fetchall():
            pub_blockitems[r["parent_id"]].append(r)

        def _try_fetch(sql: str) -> list[dict]:
            try:
                cur.execute(sql)
                return list(cur.fetchall())
            except Exception:
                return []

        from edw_publisher import etl_helpers

        hottags_rows = _try_fetch("SELECT * FROM alder_hottag")
        block_subjects_map: dict[int, list[int]] = defaultdict(list)
        for r in _try_fetch("SELECT blockitem_id, entity_id FROM alder_blockitem_subjects ORDER BY id"):
            block_subjects_map[int(r["blockitem_id"])].append(int(r["entity_id"]))
        pub_comments_by_entity: dict[int, list[dict]] = defaultdict(list)
        for r in _try_fetch("SELECT * FROM alder_publicationcomment ORDER BY id"):
            pub_comments_by_entity[int(r.get("entity_id") or r.get("publication_id") or 0)].append(r)
        polls_rows = _try_fetch("SELECT * FROM alder_poll") or _try_fetch("SELECT * FROM polls_poll")
        poll_choices_rows = _try_fetch("SELECT * FROM alder_pollchoice") or _try_fetch("SELECT * FROM polls_choice")
        related_polls_rows = _try_fetch("SELECT * FROM alder_entityrelatedpoll")

        pubs_export = export_data.get("publications") or {}
        cur.execute("""
            SELECT p.*, e.created_at, e.updated_at, e.active
            FROM alder_publication p
            JOIN alder_entity e ON e.id = p.entity_ptr_id
            ORDER BY p.entity_ptr_id ASC
        """)
        legacy_pubs = cur.fetchall()
        pub_blocks_created = 0
        for row in legacy_pubs:
            pk = row["entity_ptr_id"]
            exp_info = pubs_export.get(str(pk)) or {}
            raw_url = exp_info.get("url") or f"/{pk}.html"
            parsed_url = urlparse(raw_url)
            path_part = parsed_url.path
            suffix = f"{pk}.html"
            section_path = path_part[: -len(suffix)] if path_part.endswith(suffix) else "/"
            if not section_path.startswith("/"):
                section_path = "/" + section_path
            if not section_path.endswith("/"):
                section_path += "/"

            erid_val = (row["erid"] or "").strip()
            if not erid_val and parsed_url.query:
                qs_erid = parse_qs(parsed_url.query).get("erid")
                if qs_erid:
                    erid_val = qs_erid[0][:64]

            raw_tags = (row["tags"] or "").strip()
            tags_list = [t.strip() for t in raw_tags.split(",") if t.strip()] if raw_tags else []

            created_dt = _aware(row["created_at"]) or timezone.now()
            updated_dt = _aware(row["updated_at"]) or created_dt
            status_val = row["status"] or "draft"
            pub_obj = Pub(
                id=pk,
                active=bool(row["active"]),
                title=(row["title"] or f"Публикация #{pk}")[:255],
                subtitle=(row["subtitle"] or "")[:255],
                lead=row["lead"] or "",
                tags=tags_list,
                status=status_val,
                published_at=created_dt if status_val == "published" else None,
                publish_at=created_dt if status_val == "published" else None,
                unpublish_at=_aware(row["unpublish_at"]),
                pinned=bool(row["pinned"]),
                erid=erid_val,
                origin_source="legacy_alder",
                statistic=int(row["statistic"] or 0),
                section_path=section_path,
                legacy_url=path_part,
                geo_summary=(row["lead"] or row["subtitle"] or "")[:500],
            )
            pub_obj.created_at = created_dt
            pub_obj.save()
            Pub.objects.filter(pk=pk).update(created_at=created_dt, updated_at=updated_dt)
            valid_entity_ids.add(pk)

            # Persist EntityImage / EntityFile rows 1-to-1 AND build typed ContentBlocks
            imgs = ent_images.get(pk, [])
            by_key: dict[str, list[dict]] = defaultdict(list)
            for im in imgs:
                EntityImageModel.objects.create(
                    id=im["id"], entity_id=pk, image_id=im["image_id"], order=im["order"], key=str(im["key"] or "")
                )
                k = str(im["key"] or "").strip()
                by_key["" if k in ("", "0", "None") else k].append(im)

            fls = ent_files.get(pk, [])
            for fl in fls:
                EntityFileModel.objects.create(
                    id=fl["id"], entity_id=pk, file_id=fl["file_id"], order=fl["order"], key=str(fl["key"] or "")
                )

            pos = 0
            cover_imgs = by_key.pop("", [])
            if len(cover_imgs) == 1:
                Block.objects.create(
                    entity_id=pk, position=pos, block_type="figure",
                    data=block_registry.validate("figure", {"file_id": cover_imgs[0]["image_id"], "align": "wide"}),
                    legacy_ref=f"entityimage:{cover_imgs[0]['id']}",
                )
                pos += 1
                pub_blocks_created += 1
            elif len(cover_imgs) > 1:
                Block.objects.create(
                    entity_id=pk, position=pos, block_type="gallery",
                    data=block_registry.validate(
                        "gallery",
                        {"items": [{"file_id": ci["image_id"]} for ci in cover_imgs]},
                    ),
                    legacy_ref=f"entitygallery:{pk}",
                )
                pos += 1
                pub_blocks_created += 1

            for bi in pub_blockitems.get(pk, []):
                raw_txt = bi["text"] or bi["text_final"] or ""
                cleaned_html, embeds = _clean_page_builder_html(raw_txt, extract_embeds=True)
                if cleaned_html and hottags_rows:
                    cleaned_html, _ = etl_helpers.apply_hottags_to_html(
                        cleaned_html, hottags_rows, exclude_entity_id=pk
                    )
                if cleaned_html:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="rich_text",
                        data=block_registry.validate("rich_text", {"html": cleaned_html}),
                        legacy_ref=f"blockitem:{bi['id']}",
                    )
                    pos += 1
                    pub_blocks_created += 1
                b_subjs = block_subjects_map.get(int(bi["id"]), [])
                if b_subjs:
                    inc = etl_helpers.import_blockitem_subjects(
                        pk, int(bi["id"]), b_subjs, position=pos, block_model=Block
                    )
                    if inc is not None:
                        pos += 1
                        pub_blocks_created += 1
                for prov, src in embeds:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="embed",
                        data=block_registry.validate("embed", {"provider": prov, "url": src}),
                        legacy_ref=f"blockitem_embed:{bi['id']}",
                    )
                    pos += 1
                    pub_blocks_created += 1

                b_imgs = by_key.pop(str(bi["id"]), [])
                if len(b_imgs) == 1:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="figure",
                        data=block_registry.validate("figure", {"file_id": b_imgs[0]["image_id"], "align": "center"}),
                        legacy_ref=f"blockimage:{b_imgs[0]['id']}",
                    )
                    pos += 1
                    pub_blocks_created += 1
                elif len(b_imgs) > 1:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="gallery",
                        data=block_registry.validate(
                            "gallery",
                            {"items": [{"file_id": ci["image_id"]} for ci in b_imgs]},
                        ),
                        legacy_ref=f"blockgallery:{bi['id']}",
                    )
                    pos += 1
                    pub_blocks_created += 1

            # Any leftover keyed images whose blockitem was deleted in legacy DB
            for rem_key, rem_imgs in by_key.items():
                if len(rem_imgs) == 1:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="figure",
                        data=block_registry.validate("figure", {"file_id": rem_imgs[0]["image_id"]}),
                        legacy_ref=f"orphanimage:{rem_key}",
                    )
                else:
                    Block.objects.create(
                        entity_id=pk, position=pos, block_type="gallery",
                        data=block_registry.validate("gallery", {"items": [{"file_id": ci["image_id"]} for ci in rem_imgs]}),
                        legacy_ref=f"orphangallery:{rem_key}",
                    )
                pos += 1
                pub_blocks_created += 1

            if fls:
                Block.objects.create(
                    entity_id=pk, position=pos, block_type="file_attachments",
                    data=block_registry.validate(
                        "file_attachments",
                        {"title": "Материалы для скачивания", "items": [{"file_id": f["file_id"]} for f in fls]},
                    ),
                    legacy_ref=f"entityfiles:{pk}",
                )
                pos += 1
                pub_blocks_created += 1

            p_comments = pub_comments_by_entity.get(pk, [])
            if p_comments:
                c_blks = etl_helpers.import_publication_comments(
                    pk, p_comments, start_position=pos, block_model=Block, valid_file_ids=valid_filer_ids
                )
                pos += len(c_blks)
                pub_blocks_created += len(c_blks)

        if polls_rows or related_polls_rows:
            poll_stats = etl_helpers.import_legacy_polls_and_embeds(
                polls_rows, poll_choices_rows, related_polls_rows,
                block_model=Block, valid_entity_ids=valid_entity_ids,
            )
            pub_blocks_created += poll_stats["poll_embeds"]

        # Bump entity PK sequence above 1000 before creating Pages and LayoutTemplates
        _reset_pg_sequences()
        with connection.cursor() as pg:
            ent_tbl = Pub._meta.parents[list(Pub._meta.parents.keys())[0]].remote_field.model._meta.db_table
            seq = connection.ops.quote_name(f"{ent_tbl}_id_seq")
            pg.execute("SELECT setval(pg_get_serial_sequence(%s, 'id'), GREATEST((SELECT MAX(id) FROM " + f'"{ent_tbl}"' + "), 1000), true)", [ent_tbl])

        # 6. Entity terms, relations, characteristics, datamart relation subjects
        cur.execute("SELECT entity_id, term_id FROM alder_entity_terms")
        ent_terms: dict[int, list[int]] = defaultdict(list)
        for r in cur.fetchall():
            if r["entity_id"] in valid_entity_ids and r["term_id"] in valid_term_ids:
                ent_terms[r["entity_id"]].append(r["term_id"])
        from edw.models.entity import EntityModel

        for eid, tids in ent_terms.items():
            EntityModel.objects.get(pk=eid).terms.add(*tids)

        cur.execute("SELECT * FROM alder_entityrelation")
        rel_count = 0
        for r in cur.fetchall():
            if (
                r["from_entity_id"] in valid_entity_ids
                and r["to_entity_id"] in valid_entity_ids
                and r["term_id"] in valid_term_ids
            ):
                EntityRelationModel.objects.get_or_create(
                    from_entity_id=r["from_entity_id"],
                    to_entity_id=r["to_entity_id"],
                    term_id=r["term_id"],
                )
                rel_count += 1

        cur.execute("SELECT * FROM alder_additionalentitycharacteristicormark")
        char_count = 0
        for r in cur.fetchall():
            if r["entity_id"] in valid_entity_ids and r["term_id"] in valid_term_ids:
                AdditionalEntityCharacteristicOrMarkModel.objects.create(
                    id=r["id"],
                    entity_id=r["entity_id"],
                    term_id=r["term_id"],
                    value=r["value"] or "",
                    view_class=r["view_class"],
                )
                char_count += 1

        cur.execute("SELECT * FROM alder_datamartrelation")
        for r in cur.fetchall():
            if r["data_mart_id"] in valid_dm_ids and r["term_id"] in valid_term_ids:
                dmr = DataMartRelationModel.objects.create(
                    id=r["id"], data_mart_id=r["data_mart_id"], term_id=r["term_id"], direction=r["direction"]
                )
                cur.execute("SELECT entity_id FROM alder_datamartrelation_subjects WHERE datamartrelation_id = %s", [r["id"]])
                subjs = [s["entity_id"] for s in cur.fetchall() if s["entity_id"] in valid_entity_ids]
                if subjs:
                    dmr.subjects.add(*subjs)

        # 7. Pages (18 legacy SimplePages + content items from page_builder/datamartitem/textitem/rawhtmlitem/formdesigner)
        pages_export = export_data.get("pages") or []
        cur.execute("""
            SELECT ci.id, ci.parent_id, ci.sort_order, ct.model,
                   ti.template AS tpl_uuid,
                   dm.template AS dm_tpl_uuid,
                   tx.text AS tx_text, tx.text_final AS tx_final,
                   rh.html AS rh_html,
                   fd.form_definition_id AS form_id
            FROM fluent_contents_contentitem ci
            JOIN django_content_type ct ON ct.id = ci.polymorphic_ctype_id
            JOIN django_content_type pct ON pct.id = ci.parent_type_id
            LEFT JOIN contentitem_alder_templateitem ti ON ti.contentitem_ptr_id = ci.id
            LEFT JOIN contentitem_alder_datamartitem dm ON dm.contentitem_ptr_id = ci.id
            LEFT JOIN contentitem_text_textitem tx ON tx.contentitem_ptr_id = ci.id
            LEFT JOIN contentitem_rawhtml_rawhtmlitem rh ON rh.contentitem_ptr_id = ci.id
            LEFT JOIN contentitem_alder_formdesigneritem fd ON fd.contentitem_ptr_id = ci.id
            WHERE pct.model = 'simplepage'
            ORDER BY ci.parent_id, ci.sort_order, ci.id
        """)
        page_citems: dict[int, list[dict]] = defaultdict(list)
        for r in cur.fetchall():
            page_citems[r["parent_id"]].append(r)

        cur.execute("SELECT datamartitem_id, datamart_id FROM alder_datamartitem_datamarts")
        dmi_map: dict[int, list[int]] = defaultdict(list)
        for r in cur.fetchall():
            if r["datamart_id"] in valid_dm_ids:
                dmi_map[r["datamartitem_id"]].append(r["datamart_id"])

        cur.execute("SELECT simplepage_id, term_id FROM alder_page_terms")
        page_terms_map: dict[int, list[int]] = defaultdict(list)
        for r in cur.fetchall():
            if r["term_id"] in valid_term_ids:
                page_terms_map[r["simplepage_id"]].append(r["term_id"])

        legacy_page_map: dict[int, Any] = {}
        home_entry = next((p for p in pages_export if p["url"] == "/"), None)
        home_page = None
        if home_entry:
            home_page = Page.objects.create(
                title=home_entry["title"],
                menu_title="Главная",
                slug="",
                parent=None,
                position=0,
                in_navigation=False,
                in_sitemaps=True,
                is_published=(home_entry["status"] == "p"),
                lead=home_entry.get("meta_description") or "",
                geo_summary=(
                    "ООО «Лаборатории Информационных Технологий» (Infolabs) — российский разработчик "
                    "высоконагруженных цифровых платформ: омниканальной диалоговой системы «ДЖИНН», "
                    "государственных порталов, платформы сетевых СМИ и систем коммуникаций граждан (ОСК)."
                ),
                key_facts=[
                    "Реестр отечественного ПО Минцифры РФ (ОСК — № 4657, ДЖИНН)",
                    "Разработка на Python / Django / React и внедрение ИИ-агентов",
                    "Региональные порталы, сети СМИ и омниканальные системы обращений граждан",
                ],
                layout_key="home",
                seo_title=home_entry.get("seo_title") or home_entry.get("meta_title") or "",
                meta_description=home_entry.get("meta_description") or "",
                meta_keywords=home_entry.get("meta_keywords") or "",
                legacy_url="/",
            )
            legacy_page_map[home_entry["id"]] = home_page

        remaining = [p for p in pages_export if p["url"] != "/"]
        remaining.sort(key=lambda p: (p["url"].count("/"), p.get("sort") or [0, 0]))
        for idx, p in enumerate(remaining, start=1):
            parent_obj = legacy_page_map.get(p["parent"]) if p["parent"] else home_page
            url_trimmed = p["url"].strip("/")
            slug_val = url_trimmed.split("/")[-1]
            orig_layout = (p.get("layout") or "").strip()
            layout_val = "" if orig_layout in ("", "base") else orig_layout
            page_obj = Page.objects.create(
                title=p["title"],
                menu_title=p["title"][:100],
                slug=slug_val,
                parent=parent_obj,
                position=idx,
                in_navigation=bool(p["in_navigation"]),
                in_sitemaps=(p["status"] == "p"),
                is_published=(p["status"] == "p"),
                no_index=(p["status"] != "p"),
                lead=p.get("meta_description") or "",
                geo_summary=p.get("meta_description") or "",
                layout_key=layout_val,
                seo_title=p.get("seo_title") or p.get("meta_title") or "",
                meta_description=p.get("meta_description") or "",
                meta_keywords=p.get("meta_keywords") or "",
                legacy_url=p["url"],
            )
            legacy_page_map[p["id"]] = page_obj

        page_blocks_created = 0
        pb_root = legacy_media / "page_builder"
        for leg_id, page_obj in legacy_page_map.items():
            tids = page_terms_map.get(leg_id, [])
            if tids:
                page_obj.terms.add(*tids)
            pos = 0
            html_buf: list[str] = []
            buf_refs: list[str] = []

            def _flush_html_buf(_hbuf=html_buf, _brefs=buf_refs, _pobj=page_obj):
                nonlocal pos, page_blocks_created
                if not _hbuf:
                    return
                joined = "\n".join(_hbuf)
                _hbuf.clear()
                ref_str = ",".join(_brefs)[:64]
                _brefs.clear()
                cleaned, _ = _clean_page_builder_html(joined, extract_embeds=False, page_title=_pobj.title)
                if cleaned:
                    Block.objects.create(
                        entity_id=_pobj.pk,
                        position=pos,
                        block_type="rich_text",
                        data=block_registry.validate("rich_text", {"html": cleaned}),
                        legacy_ref=ref_str,
                    )
                    pos += 1
                    page_blocks_created += 1

            for ci in page_citems.get(leg_id, []):
                mname = ci["model"]
                if mname in ("textitem", "rawhtmlitem"):
                    chunk = (ci["tx_text"] or ci["tx_final"] or "") if mname == "textitem" else (ci["rh_html"] or "")
                    html_buf.append(chunk)
                    buf_refs.append(f"{mname}:{ci['id']}")
                    continue

                _flush_html_buf()

                if mname == "datamartitem":
                    dm_u = (ci.get("dm_tpl_uuid") or "").strip()
                    dm_html_file = (pb_root / dm_u[:2] / dm_u[2:4] / dm_u / "index.html") if len(dm_u) >= 4 else None
                    dm_tpl_raw = dm_html_file.read_text(encoding="utf-8", errors="replace") if (dm_html_file and dm_html_file.is_file()) else ""
                    if dm_tpl_raw and "ex-data-mart" not in dm_tpl_raw and "{{" not in dm_tpl_raw:
                        # Static hero/layout template stored inside a DataMartItem (e.g. Home hero #11)
                        cleaned, _ = _clean_page_builder_html(dm_tpl_raw, extract_embeds=False, page_title=page_obj.title)
                        if cleaned:
                            Block.objects.create(
                                entity_id=page_obj.pk,
                                position=pos,
                                block_type="rich_text",
                                data=block_registry.validate("rich_text", {"html": cleaned}),
                                legacy_ref=f"datamart_tpl:{ci['id']}",
                            )
                            pos += 1
                            page_blocks_created += 1
                        continue

                    is_ssr_list = "datamart-list" in dm_tpl_raw
                    is_related_tpl = '"template_name": "related"' in dm_tpl_raw or "'template_name': 'related'" in dm_tpl_raw
                    tpl_mode = "ssr_list" if is_ssr_list else ("related" if is_related_tpl else "data_mart")
                    grid_cls = "ex-catalog-grid-4-col" if "ex-catalog-grid-4-col" in dm_tpl_raw else ""
                    for dmid in dmi_map.get(ci["id"], []):
                        dm_obj = DataMartModel.objects.get(pk=dmid)
                        Block.objects.create(
                            entity_id=page_obj.pk,
                            position=pos,
                            block_type="datamart_embed",
                            data=block_registry.validate(
                                "datamart_embed",
                                {
                                    "data_mart_id": dmid,
                                    "title": dm_obj.name,
                                    "limit": int(dm_obj.limit or 25),
                                    "view": "list" if dm_obj.view_component == "list" else "tile",
                                    "template_name": tpl_mode,
                                    "grid_class": grid_cls,
                                },
                            ),
                            legacy_ref=f"datamartitem:{ci['id']}",
                        )
                        pos += 1
                        page_blocks_created += 1
                elif mname == "templateitem":
                    u = (ci["tpl_uuid"] or "").strip()
                    html_file = pb_root / u[:2] / u[2:4] / u / "index.html"
                    if html_file.is_file():
                        raw_html = html_file.read_text(encoding="utf-8", errors="replace")
                        cleaned, _ = _clean_page_builder_html(raw_html, extract_embeds=False, page_title=page_obj.title)
                        if cleaned:
                            Block.objects.create(
                                entity_id=page_obj.pk,
                                position=pos,
                                block_type="rich_text",
                                data=block_registry.validate("rich_text", {"html": cleaned}),
                                legacy_ref=f"templateitem:{ci['id']}",
                            )
                            pos += 1
                            page_blocks_created += 1
                elif mname == "formdesigneritem":
                    Block.objects.create(
                        entity_id=page_obj.pk,
                        position=pos,
                        block_type="lead_form",
                        data=block_registry.validate(
                            "lead_form",
                            {
                                "title": "Обратная связь",
                                "text": "",
                                "button": "Отправить",
                            },
                        ),
                        legacy_ref=f"formdesigneritem:{ci['id']}",
                    )
                    pos += 1
                    page_blocks_created += 1

            _flush_html_buf()

        # 8. LayoutTemplates tagged with EDW terms + structural routing pass over all 76 Publications
        layout_specs = [
            ("article", "Базовая статья / документация", "publication", True,
             ["dokumentaciya", "dokumentaciya-osk", "dokumentaciya-smi", "shape-medium", "shape-longread"]),
            ("case_study", "Кейс внедрения / проект портфолио", "publication", False,
             ["osk", "gosportaly", "smi", "proekty", "portaly-dlya-zastrojshikov", "info-portal",
              "has-gallery", "has-figure", "has-metrics-kpi"]),
            ("news", "Новость / заметка о компании", "publication", False,
             ["news", "shape-short"]),
            ("home", "Главная страница портала", "page", False, ["has-datamart"]),
            ("product", "Продуктовый лендинг", "page", False, ["osk", "smi", "gosportaly"]),
        ]
        for lkey, ltitle, ltarget, is_def, tslugs in layout_specs:
            lt = Layout.objects.create(key=lkey, title=ltitle, target=ltarget, is_default=is_def)
            lt_tids = list(TermModel.objects.filter(slug__in=tslugs).values_list("id", flat=True))
            if lt_tids:
                lt.terms.add(*lt_tids)

        # Compute structural shape terms and initial layout_key via semantic_similar(mode="routing")
        from edw_publisher.blocks.loader import load_blocks

        all_pubs = list(Pub.objects.all())
        bmap = load_blocks([p.pk for p in all_pubs], live_only=False)
        routed_counts: dict[str, int] = defaultdict(int)
        for pub in all_pubs:
            pub.save(force_validate_terms=True)
            Pub.objects.filter(pk=pub.pk).update(updated_at=pub.updated_at)
            pblocks = bmap.get(pub.pk, [])
            sslugs = structural.shape_slugs(pblocks, pub.lead)
            sids = [shape_ids[s] for s in sslugs if s in shape_ids]
            if sids:
                pub.terms.add(*sids)
            term_ids = list(pub.terms.values_list("id", flat=True))
            ranked = resolver.rank_layouts(term_ids, target="publication", limit=1)
            chosen = ranked[0]["key"] if ranked else "article"
            Pub.objects.filter(pk=pub.pk).update(layout_key=chosen)
            routed_counts[chosen] += 1

        # 9. SiteSettings (from constance_config) & SyndicationFeeds
        cur.execute("SELECT `key`, `value` FROM constance_config")
        constance = {r["key"]: _unpickle_constance(r["value"]) for r in cur.fetchall()}

        SiteSettings.objects.create(
            site_name=site_name,
            site_url=site_url,
            canonical_hosts=[site_domain, f"www.{site_domain}"],
            organization_json={
                "@type": "Organization",
                "name": "ООО «Лаборатории Информационных Технологий» (Infolabs)",
                "legalName": "Общество с ограниченной ответственностью «Лаборатории Информационных Технологий»",
                "url": "https://infolabs.ru",
                "logo": "https://infolabs.ru/media/logo/logo.svg",
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "Белгород",
                    "addressCountry": "RU",
                },
                "sameAs": ["https://github.com/infolabs"],
            },
            yandex_metrika_id=str(constance.get("YANDEX_METRIKA_ID") or ""),
            rambler_top100_id=str(constance.get("RAMBLER_TOP_100_ID") or ""),
            allow_search_bots=True,
            allow_training_bots=True,
            llms_intro=(
                "Инфолабс (ООО «Лаборатории Информационных Технологий») разрабатывает и внедряет "
                "высоконагруженные веб-платформы на Python/Django/React и ИИ-решения: омниканальную "
                "диалоговую систему «ДЖИНН», государственные порталы, платформу сетевых СМИ и ОСК "
                "(реестр отечественного ПО Минцифры РФ № 4657)."
            ),
        )

        dm_yandex = DataMartModel.objects.filter(slug="yandex-rss-publications").first()
        dm_google = DataMartModel.objects.filter(slug="google-rss-publications").first()
        dm_news = DataMartModel.objects.filter(slug="news").first()

        feeds_spec = [
            ("rss", "Инфолабс — все публикации (RSS 2.0)", "/feed/rss.xml", "rss2_media", dm_news),
            ("yandex-rss", "Инфолабс — Яндекс Лента", "/feed/yandex.rss", "rss2_media", dm_yandex or dm_news),
            ("yandex-news", "Инфолабс — Яндекс / Дзен Новости", "/feed/yandex_news.rss", "yandex_news", dm_yandex or dm_news),
            ("yandex-dzen", "Инфолабс — Дзен", "/feed/yandex_dzen.rss", "dzen_channel", dm_yandex or dm_news),
            ("google-rss", "Инфолабс — Google News RSS", "/feed/google.rss", "rss2_media", dm_google or dm_news),
            ("news-sitemap", "Инфолабс — Google News Sitemap", "/sitemap-news.xml", "google_news_sitemap", dm_news),
        ]
        for fslug, ftitle, fpath, fadapter, fdm in feeds_spec:
            Feed.objects.create(slug=fslug, title=ftitle, path=fpath, adapter_key=fadapter, data_mart=fdm, limit=50)

        return {
            "filer_folders": len(folders),
            "filer_images": img_count,
            "filer_files": file_count,
            "terms_migrated": len(legacy_terms),
            "terms_total": TermModel.objects.count(),
            "datamarts": DataMartModel.objects.count(),
            "persons": Person.objects.count(),
            "publications_total": Pub.objects.count(),
            "publications_live": Pub.objects.published().count(),
            "publication_blocks": pub_blocks_created,
            "pages_total": Page.objects.count(),
            "pages_published": Page.objects.filter(is_published=True).count(),
            "page_blocks": page_blocks_created,
            "entity_relations": rel_count,
            "characteristics": char_count,
            "layouts_routed": dict(routed_counts),
            "feeds": Feed.objects.count(),
        }
