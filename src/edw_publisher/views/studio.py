"""Stage 1 AI-Native Page Studio API views:

- Granular block surgery (``block_patch``, ``block_insert``, ``block_move``, ``block_delete``)
  with automatic ``ContentRevision`` snapshots and Shadow Draft staging under ``draft_only``.
- Revision listing & 1-click rollback / staged approval (``list_revisions``, ``rollback_revision``).
- Self-describing design-system catalog (``design_system_catalog``).
- Deterministic preflight HTML/media/link/DataMart/mobile/GEO linter (``preflight_check``).
- ``django-filer`` media library search (``search_media``).
- Zero-PII Form Designer CRUD & aggregated stats (``list_forms``, ``upsert_form``).
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from django.apps import apps
from django.conf import settings as dj_settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import Resolver404, resolve
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .. import conf, editorial, revisions, roles
from ..blocks import registry as block_registry
from ..blocks.loader import load_blocks
from ..cache import invalidate_entity
from ..seo.site import absolute
from .api import (
    _json_error,
    _json_ok,
    _model,
    _parse_json,
    _serialize_page,
    _serialize_person,
    _serialize_pub,
    diagnose_public_reachability,
    editorial_api,
)
from .public import (
    PERSON_MD_RE,
    PUB_RE,
    _lookup_person_by_slug,
    page_markdown,
    person_markdown,
    publication_markdown,
    render_page,
    render_person,
    render_publication,
)

_IMG_TAG_RE = re.compile(r"<img\b([^>]*)>", re.I | re.S)
_SOURCE_TAG_RE = re.compile(r"<source\b([^>]*)>", re.I | re.S)
_VIDEO_POSTER_RE = re.compile(r"<video\b[^>]*\bposter=[\"']([^\"']+)[\"']", re.I | re.S)
_A_HREF_RE = re.compile(r"<a\b[^>]*\bhref=[\"']([^\"']+)[\"'][^>]*>", re.I | re.S)
_OPEN_FORM_RE = re.compile(r"\bdata-open-form=[\"']([^\"']+)[\"']", re.I)
_H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
_MAIN_TAG_RE = re.compile(r"<main\b[^>]*>(.*?)</main>", re.I | re.S)
_ATTR_SRC_RE = re.compile(r"\bsrc=[\"']([^\"']+)[\"']", re.I)
_ATTR_ALT_RE = re.compile(r"\balt=[\"']([^\"']*)[\"']", re.I)
_FIXED_WIDE_STYLE_RE = re.compile(r"\bstyle=[\"'][^\"']*(?:min-)?width\s*:\s*([4-9]\d{2,}|\d{4,})px", re.I)
_JSONLD_SCRIPT_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)


def _resolve_target_entity(params: dict[str, Any]) -> tuple[str, Any]:
    """Resolve target ``(kind, real_instance)`` from explicit IDs, path, or slug."""
    Page = _model("PAGE_MODEL")
    Pub = _model("PUBLICATION_MODEL")
    Person = _model("PERSON_MODEL")

    pub_id = params.get("publication_id")
    page_id = params.get("page_id")
    person_id = params.get("person_id")
    entity_id = params.get("entity_id")
    raw_path = (str(params.get("path") or params.get("page_path") or "")).strip()
    raw_slug = (str(params.get("slug") or params.get("person_slug") or "")).strip()

    if pub_id not in (None, "") and str(pub_id).isdigit():
        return "publication", get_object_or_404(Pub, pk=int(pub_id))
    if page_id not in (None, "") and str(page_id).isdigit():
        return "page", get_object_or_404(Page, pk=int(page_id))
    if person_id not in (None, "") and Person is not None and str(person_id).isdigit():
        return "person", get_object_or_404(Person, pk=int(person_id))
    if raw_path:
        norm = "/" if raw_path == "/" else "/" + raw_path.strip("/") + "/"
        return "page", get_object_or_404(Page, path=norm)
    if raw_slug and Person is not None:
        return "person", get_object_or_404(Person, slug=raw_slug)
    if entity_id not in (None, "") and str(entity_id).isdigit():
        from edw.models.entity import EntityModel

        ent = get_object_or_404(EntityModel, pk=int(entity_id))
        return revisions.resolve_real_entity(ent)
    raise ValueError("Укажите цель: 'entity_id', 'page_id'/'path', 'publication_id' или 'person_id'/'slug'.")


def _can_direct_edit(kind: str, obj: Any, user) -> bool:
    if roles.has_role(user, roles.EDITOR_IN_CHIEF):
        return True
    policy = editorial.effective_mcp_publish_policy(user)
    if kind == "publication":
        return editorial.can_edit(obj, user, via="mcp")
    is_pub = bool(getattr(obj, "is_published", False))
    if not is_pub:
        return True
    return policy == "allow_publish" and roles.has_role(user, roles.EDITOR)


def _serialize_target(kind: str, obj: Any, request: HttpRequest, *, include_blocks: bool = True) -> dict[str, Any]:
    if kind == "page":
        return _serialize_page(obj, request, include_blocks=include_blocks)
    if kind == "person":
        return _serialize_person(obj, request, include_blocks=include_blocks)
    return _serialize_pub(obj, request, include_blocks=include_blocks)


def _find_block_index(blocks: list[dict[str, Any]], *, block_id=None, position=None) -> int:
    if block_id not in (None, ""):
        bid = int(block_id)
        for idx, b in enumerate(blocks):
            if int(b.get("id") or -1) == bid:
                return idx
        raise ValueError(f"Блок с id={bid} не найден у объекта.")
    if position not in (None, ""):
        pos = int(position)
        if 0 <= pos < len(blocks):
            return pos
        for idx, b in enumerate(blocks):
            if int(b.get("position", -1)) == pos:
                return idx
        raise ValueError(f"Блок на позиции position={pos} не найден (всего блоков: {len(blocks)}).")
    raise ValueError("Укажите 'block_id' или 'position' целевого блока.")


def _persist_blocks_directly(
    kind: str,
    obj: Any,
    new_blocks: list[dict[str, Any]],
    *,
    user,
    operation: str,
    comment: str,
) -> Any | None:
    Block = _model("BLOCK_MODEL")
    with transaction.atomic():
        revisions.ensure_baseline_revision(obj, user=user)
        prev_snap = revisions.capture_snapshot(obj)
        rows = []
        for idx, item in enumerate(new_blocks):
            btype = str(item.get("block_type") or "rich_text")
            bdata = block_registry.validate(btype, item.get("data") or {})
            rows.append(
                Block(
                    entity_id=obj.pk,
                    position=idx,
                    block_type=btype,
                    data=bdata,
                    skip_routing=bool(item.get("skip_routing", False)),
                )
            )
        Block.objects.filter(entity_id=obj.pk).delete()
        if rows:
            Block.objects.bulk_create(rows)
        rev = revisions.record_applied_revision(
            obj,
            user=user,
            via="mcp",
            operation=operation,
            comment=comment,
            prev_snapshot=prev_snap,
            supersede_staged=True,
        )
        editorial.log_event(
            obj,
            user,
            operation,
            kind,
            "applied",
            comment=comment,
            via="mcp",
            changed_fields=(rev.diff_summary if rev is not None else {}),
        )
    invalidate_entity(obj)
    return rev


def _apply_or_stage_blocks(
    request: HttpRequest,
    kind: str,
    obj: Any,
    mutate_fn,
    *,
    operation: str,
    body: dict[str, Any],
) -> JsonResponse:
    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct = _can_direct_edit(kind, obj, request.user)
    allow_stage = bool(body.get("stage_revision", True))
    comment = str(body.get("comment") or f"MCP {operation}")

    if not can_direct:
        if not allow_stage or revisions.revision_model() is None:
            return _json_error(
                f"Политика MCP draft_only запрещает прямое изменение опубликованного объекта ({kind} #{obj.pk}).",
                status=403,
            )
        snap = revisions.working_snapshot_for_staging(obj)
        blocks = copy.deepcopy(snap.get("blocks") or [])
        updated_blocks, op_meta = mutate_fn(blocks)
        snap["blocks"] = updated_blocks
        srev = revisions.stage_revision(
            obj,
            snap,
            user=request.user,
            via="mcp",
            operation=operation,
            comment=comment,
        )
        return _json_ok(
            {
                "staged": True,
                "entity_kind": kind,
                "entity_id": obj.pk,
                "operation": operation,
                "operation_detail": op_meta,
                "mcp_publish_policy": policy,
                "publish_deferred_by_policy": "draft_only",
                "public_reachability": diagnose_public_reachability(kind, obj, request, check_db=True),
                "revision": revisions.serialize_revision(srev, request),
                "staged_blocks": srev.snapshot.get("blocks") or [],
            },
            status=202,
        )

    live_snap = revisions.capture_snapshot(obj)
    blocks = copy.deepcopy(live_snap.get("blocks") or [])
    updated_blocks, op_meta = mutate_fn(blocks)
    if operation == "patch_block" and len(updated_blocks) == len(blocks) and op_meta.get("db_block_id"):
        # Fast single-row SQL UPDATE when patching an existing DB block in place!
        Block = _model("BLOCK_MODEL")
        idx = int(op_meta["position"])
        item = updated_blocks[idx]
        btype = str(item["block_type"])
        bdata = block_registry.validate(btype, item["data"])
        with transaction.atomic():
            revisions.ensure_baseline_revision(obj, user=request.user)
            prev_snap = revisions.capture_snapshot(obj)
            Block.objects.filter(pk=int(op_meta["db_block_id"]), entity_id=obj.pk).update(
                block_type=btype,
                data=bdata,
                skip_routing=bool(item.get("skip_routing", False)),
            )
            rev = revisions.record_applied_revision(
                obj,
                user=request.user,
                via="mcp",
                operation=operation,
                comment=comment,
                prev_snapshot=prev_snap,
                supersede_staged=True,
            )
            editorial.log_event(
                obj,
                request.user,
                operation,
                kind,
                "applied",
                comment=comment,
                via="mcp",
                changed_fields=(rev.diff_summary if rev is not None else {}),
            )
        invalidate_entity(obj)
    else:
        rev = _persist_blocks_directly(
            kind, obj, updated_blocks, user=request.user, operation=operation, comment=comment
        )

    serialized = _serialize_target(kind, obj, request, include_blocks=True)
    return _json_ok(
        {
            "staged": False,
            "entity_kind": kind,
            "entity_id": obj.pk,
            "operation": operation,
            "operation_detail": op_meta,
            "mcp_publish_policy": policy,
            "revision_id": rev.pk if rev is not None else None,
            "public_reachability": serialized.get("public_reachability"),
            kind: serialized,
        }
    )


# --- 1. Granular Block Surgery ---------------------------------------------------


@editorial_api(roles.JOURNALIST)
@require_POST
def block_patch(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
        kind, obj = _resolve_target_entity(body)
        if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для редактирования страниц и профилей требуется роль editor.", status=403)

        def _mutate(blocks: list[dict[str, Any]]):
            idx = _find_block_index(blocks, block_id=body.get("block_id"), position=body.get("position"))
            target_blk = copy.deepcopy(blocks[idx])
            btype = str(body.get("block_type") or target_blk.get("block_type") or "rich_text")
            cur_data = copy.deepcopy(target_blk.get("data") or {})

            data_patch = body.get("data_patch")
            if data_patch is not None:
                if not isinstance(data_patch, dict):
                    raise ValueError("'data_patch' должен быть JSON-объектом.")
                cur_data.update(data_patch)

            replacements = body.get("replace_text")
            if replacements is not None:
                if not isinstance(replacements, list) or not replacements:
                    raise ValueError("'replace_text' должен быть непустым списком замен {'target', 'replacement'}.")
                default_field = "html" if "html" in cur_data else ("text" if "text" in cur_data else "")
                for r_idx, rep in enumerate(replacements):
                    if not isinstance(rep, dict):
                        raise ValueError(f"replace_text[{r_idx}]: ожидается объект.")
                    fld = str(rep.get("field") or default_field).strip()
                    if not fld or fld not in cur_data or not isinstance(cur_data[fld], str):
                        raise ValueError(f"replace_text[{r_idx}]: строковое поле '{fld or '?'}' отсутствует в блоке '{btype}'.")
                    needle = str(rep.get("target") or "")
                    if not needle:
                        raise ValueError(f"replace_text[{r_idx}]: пустой 'target'.")
                    if needle not in cur_data[fld]:
                        raise ValueError(f"replace_text[{r_idx}]: подстрока '{needle[:80]}' не найдена в поле '{fld}'.")
                    cur_data[fld] = cur_data[fld].replace(needle, str(rep.get("replacement") or ""))

            clean_data = block_registry.validate(btype, cur_data)
            target_blk["block_type"] = btype
            target_blk["data"] = clean_data
            if "skip_routing" in body:
                target_blk["skip_routing"] = bool(body["skip_routing"])
            blocks[idx] = target_blk
            return blocks, {
                "position": idx,
                "db_block_id": target_blk.get("id"),
                "block_type": btype,
            }

        return _apply_or_stage_blocks(request, kind, obj, _mutate, operation="patch_block", body=body)
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)


@editorial_api(roles.JOURNALIST)
@require_POST
def block_insert(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
        kind, obj = _resolve_target_entity(body)
        if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для редактирования страниц и профилей требуется роль editor.", status=403)
        nested_blk = body.get("block") if isinstance(body.get("block"), dict) else {}
        btype = str(body.get("block_type") or nested_blk.get("block_type") or "").strip()
        if not btype:
            return _json_error("Укажите 'block_type' вставляемого блока.", status=400)
        raw_data = body.get("data") if body.get("data") is not None else (nested_blk.get("data") or {})
        clean_data = block_registry.validate(btype, raw_data)

        def _mutate(blocks: list[dict[str, Any]]):
            raw_pos = body.get("position")
            ins_pos = len(blocks) if raw_pos in (None, "") else max(0, min(int(raw_pos), len(blocks)))
            blocks.insert(
                ins_pos,
                {
                    "id": None,
                    "position": ins_pos,
                    "block_type": btype,
                    "data": clean_data,
                    "skip_routing": bool(body.get("skip_routing", False)),
                },
            )
            for i, b in enumerate(blocks):
                b["position"] = i
            return blocks, {"inserted_position": ins_pos, "block_type": btype, "blocks_count": len(blocks)}

        return _apply_or_stage_blocks(request, kind, obj, _mutate, operation="insert_block", body=body)
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)


@editorial_api(roles.JOURNALIST)
@require_POST
def block_move(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
        kind, obj = _resolve_target_entity(body)
        if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для редактирования страниц и профилей требуется роль editor.", status=403)
        if body.get("to_position") in (None, ""):
            return _json_error("Укажите целевую позицию 'to_position'.", status=400)

        def _mutate(blocks: list[dict[str, Any]]):
            if not blocks:
                raise ValueError("У объекта нет блоков для перемещения.")
            from_idx = _find_block_index(
                blocks,
                block_id=body.get("block_id"),
                position=body.get("from_position") if body.get("from_position") not in (None, "") else body.get("position"),
            )
            to_idx = max(0, min(int(body["to_position"]), len(blocks) - 1))
            item = blocks.pop(from_idx)
            blocks.insert(to_idx, item)
            for i, b in enumerate(blocks):
                b["position"] = i
            return blocks, {"from_position": from_idx, "to_position": to_idx, "block_type": item.get("block_type")}

        return _apply_or_stage_blocks(request, kind, obj, _mutate, operation="move_block", body=body)
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)


@editorial_api(roles.JOURNALIST)
@require_POST
def block_delete(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
        kind, obj = _resolve_target_entity(body)
        if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для редактирования страниц и профилей требуется роль editor.", status=403)

        def _mutate(blocks: list[dict[str, Any]]):
            idx = _find_block_index(blocks, block_id=body.get("block_id"), position=body.get("position"))
            removed = blocks.pop(idx)
            for i, b in enumerate(blocks):
                b["position"] = i
            return blocks, {
                "deleted_position": idx,
                "deleted_block_type": removed.get("block_type"),
                "blocks_count": len(blocks),
            }

        return _apply_or_stage_blocks(request, kind, obj, _mutate, operation="delete_block", body=body)
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)


# --- 2. Revisions & 1-Click Rollback / Approval ----------------------------------


@editorial_api(roles.JOURNALIST)
@require_GET
def list_revisions(request: HttpRequest) -> JsonResponse:
    Rev = revisions.revision_model()
    if Rev is None:
        return _json_error("REVISION_MODEL не настроен.", status=400)
    qs = Rev.objects.all().order_by("-created_at", "-id")
    has_target = any(
        request.GET.get(k)
        for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
    )
    target_info = None
    if has_target:
        try:
            kind, obj = _resolve_target_entity(request.GET)
        except ValueError as exc:
            return _json_error(str(exc), status=400)
        qs = qs.filter(entity_id=obj.pk).order_by("-revision_number", "-id")
        target_info = {"entity_kind": kind, "entity_id": obj.pk}
    state_filter = (request.GET.get("state") or "").strip()
    if state_filter:
        qs = qs.filter(state=state_filter)
    limit = max(1, min(int(request.GET.get("limit") or 25), 200))
    rows = [revisions.serialize_revision(r, request) for r in qs[:limit]]
    return _json_ok({"count": len(rows), "target": target_info, "results": rows})


@editorial_api(roles.EDITOR)
@require_POST
def rollback_revision(request: HttpRequest, rev_id: int) -> JsonResponse:
    Rev = revisions.revision_model()
    if Rev is None:
        return _json_error("REVISION_MODEL не настроен.", status=400)
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    rev = get_object_or_404(Rev, pk=rev_id)
    kind, obj = revisions.resolve_real_entity(rev.entity)
    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct = _can_direct_edit(kind, obj, request.user)
    comment = str(body.get("comment") or f"Восстановление/применение ревизии #{rev.revision_number} (id={rev.pk})")

    if not can_direct:
        if not bool(body.get("stage_revision", True)):
            return _json_error(
                "Политика MCP draft_only запрещает прямой откат живого объекта без утверждения.",
                status=403,
            )
        staged = revisions.stage_revision(
            obj,
            rev.snapshot,
            user=request.user,
            via="mcp",
            operation="rollback",
            comment=comment,
        )
        return _json_ok(
            {
                "applied": False,
                "staged": True,
                "mcp_publish_policy": policy,
                "publish_deferred_by_policy": "draft_only",
                "revision": revisions.serialize_revision(staged, request),
            },
            status=202,
        )

    op = "apply_staged" if rev.state == "staged" else "rollback"
    try:
        updated_obj, applied_rev = revisions.apply_snapshot_to_entity(
            obj,
            rev.snapshot,
            user=request.user,
            via="mcp",
            operation=op,
            comment=comment,
            source_revision=rev if rev.state == "staged" else None,
        )
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)

    return _json_ok(
        {
            "applied": True,
            "staged": False,
            "mcp_publish_policy": policy,
            "revision": revisions.serialize_revision(applied_rev, request) if applied_rev else None,
            kind: _serialize_target(kind, updated_obj, request, include_blocks=True),
        }
    )


# --- 3. Self-Describing Design-System Catalog ------------------------------------


DESIGN_SYSTEM_EXAMPLES: dict[str, dict[str, Any]] = {
    "feature_cards": {
        "block_type": "feature_cards",
        "data": {
            "title": "Ключевые возможности платформы",
            "subtitle": "Декларативная адаптивная сетка карточек (2, 3 или 4 колонки) без ручного HTML.",
            "columns": "3",
            "items": [
                {
                    "badge": "Zero-ETL",
                    "icon": "fa-database",
                    "title": "Семантическое ядро",
                    "text": "Единая модель сущностей, булевых рубрик и фасетных витрин на PostgreSQL.",
                    "tags": ["PostgreSQL 16", "DataMart"],
                    "url": "/sozdaem/",
                    "link_label": "Архитектура",
                }
            ],
        },
    },
    "comparison_table": {
        "block_type": "comparison_table",
        "data": {
            "title": "Технические характеристики",
            "headers": ["Параметр", "Значение", "Примечание"],
            "rows": [
                {"cells": ["СУБД", "PostgreSQL 16", "Единый контур Zero-ETL"], "highlight": True},
                {"cells": ["Лицензия", "BSD-3-Clause", "Открытый исходный код"], "highlight": False},
            ],
            "caption": "Экспортируется в адаптивную таблицу на сайте и в GFM-таблицу в *.md зеркалах.",
        },
    },
    "step_timeline": {
        "block_type": "step_timeline",
        "data": {
            "title": "Этапы внедрения",
            "items": [
                {"step": "01", "badge": "1–2 недели", "title": "Проектирование онтологии", "text": "Настройка осей терминов и витрин."},
                {"step": "02", "badge": "2–4 недели", "title": "Запуск в ОПЭ", "text": "Миграция архива, настройка фидов и GEO-аудит."},
            ],
        },
    },
    "doc_links": {
        "block_type": "doc_links",
        "data": {
            "title": "Материалы и открытые репозитории",
            "items": [
                {"title": "infolabs/edw-publisher на GitHub", "url": "https://github.com/infolabs/edw-publisher", "icon": "fa-github", "badge": "BSD-3"},
            ],
        },
    },
    "datamart_embed": {
        "block_type": "datamart_embed",
        "data": {
            "data_mart_id": 1,
            "title": "Архив публикаций",
            "view": "list",
            "template_name": "data_mart",
            "show_tree": True,
            "date_filter": "auto",
            "date_label": "Период публикации",
            "limit": 12,
        },
    },
    "video": {
        "block_type": "video",
        "data": {
            "file_id": 100,
            "poster_file_id": 101,
            "aspect": "9:16",
            "layout": "split",
            "anchor": "live-ai-demo",
            "badge": "Живая демонстрация · MCP-редактура",
            "title": "Выпуск материала голосом через ИИ-агента",
            "subtitle": "Демонстрация полного цикла: голосовая постановка задачи, сборка черновика, согласование портрета и публикация.",
            "duration": "02:10",
            "chapters": [
                {"time": "00:00", "title": "Задача голосом", "note": "Постановка задачи с телефона"},
                {"time": "00:36", "title": "Вёрстка и согласование фото", "note": "Подготовка карточки в EDW"},
            ],
            "repo_url": "https://github.com/infolabs/edw-publisher",
        },
    },
}


def build_design_system_payload() -> dict[str, Any]:
    all_bt = block_registry.all_types()
    return {
        "theme": conf.get("DESIGN_SYSTEM") or {},
        "block_types_count": len(all_bt),
        "block_types": [block_registry.describe_block_type(bt) for bt in all_bt.values()],
        "composite_examples": DESIGN_SYSTEM_EXAMPLES,
        "authoring_guidelines": [
            "Предпочитайте типизированные секционные блоки (feature_cards, comparison_table, step_timeline, doc_links, metrics_kpi, faq, datamart_embed, form_embed) вместо вёрстки сеток Bootstrap внутри rich_text.",
            "Для точечной правки существующих страниц используйте publisher_patch_block / publisher_insert_block / publisher_move_block вместо полной перезаписи массива blocks.",
            "Для привязки изображений сначала ищите существующие файлы через publisher_search_media; новые портреты загружайте через publisher_attach_media (авто-WebP).",
            "Перед публикацией проверяйте страницу или теневую ревизию инструментом publisher_preflight_check (0 ошибок и GEO >= 90).",
        ],
    }


@editorial_api(roles.JOURNALIST)
@require_GET
def design_system_catalog(request: HttpRequest) -> JsonResponse:
    return _json_ok(build_design_system_payload())


# --- 4. Deterministic Preflight HTML / Media / Link / Mobile / GEO Linter --------


def _check_internal_href(href: str) -> tuple[bool, str]:
    parsed = urlparse(href)
    if parsed.scheme in ("http", "https", "mailto", "tel", "javascript"):
        return True, ""
    path = parsed.path or "/"
    if not path.startswith("/"):
        return True, ""

    media_url = getattr(dj_settings, "MEDIA_URL", "/media/") or "/media/"
    static_url = getattr(dj_settings, "STATIC_URL", "/static/") or "/static/"
    if path.startswith(media_url):
        rel = path[len(media_url):].lstrip("/")
        media_root = Path(getattr(dj_settings, "MEDIA_ROOT", ""))
        if media_root and (media_root / rel).is_file():
            return True, ""
        return False, f"Медиафайл по ссылке не найден на диске: {path}"
    if path.startswith(static_url):
        return True, ""

    Page = _model("PAGE_MODEL")
    Pub = _model("PUBLICATION_MODEL")
    Feed = _model("FEED_MODEL")

    if Page.objects.filter(path=path, active=True, is_published=True).exists():
        return True, ""
    if not path.endswith("/") and Page.objects.filter(path=path + "/", active=True, is_published=True).exists():
        return True, ""
    if path.endswith("/index.md") or path == "/index.md":
        pg_path = path[: -len("index.md")] or "/"
        if Page.objects.filter(path=pg_path, active=True, is_published=True).exists():
            return True, ""
    if Feed is not None and Feed.objects.filter(path=path, is_active=True).exists():
        return True, ""

    m_pub = PUB_RE.match(path)
    if m_pub:
        if Pub.objects.published().filter(pk=int(m_pub["pk"])).exists():
            return True, ""
        return False, f"Публикация #{m_pub['pk']} по ссылке {path} не опубликована или отсутствует."

    m_per_md = PERSON_MD_RE.match(path)
    if m_per_md:
        p_md, _ = _lookup_person_by_slug(m_per_md["slug"], allow_preview=False)
        if p_md is not None and p_md.get_markdown_url() == path:
            return True, ""
        return False, f"Markdown-профиль персоны по ссылке {path} не опубликован или отсутствует."

    person_candidate_slug = path.strip("/").split("/")[-1] if path.strip("/") else ""
    if person_candidate_slug and "/" in path.strip("/"):
        person_obj, _ = _lookup_person_by_slug(person_candidate_slug, allow_preview=False)
        if person_obj is not None and person_obj.get_detail_url() == (path if path.endswith("/") else path + "/"):
            return True, ""

    try:
        match = resolve(path)
        if match.view_name != "edw_publisher:router":
            return True, ""
    except Resolver404:
        pass

    return False, f"Внутренняя ссылка ведёт на несуществующий или неопубликованный маршрут: {path}"


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def preflight_check(request: HttpRequest) -> JsonResponse:
    try:
        params = _parse_json(request) if request.method == "POST" else dict(request.GET.items())
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    rev_id = params.get("revision_id") or params.get("rev_id")
    revision_obj = None
    if rev_id not in (None, "") and str(rev_id).isdigit():
        Rev = revisions.revision_model()
        if Rev is None:
            return _json_error("REVISION_MODEL не настроен.", status=400)
        revision_obj = get_object_or_404(Rev, pk=int(rev_id))
        kind, obj, blocks = revisions.build_virtual_preview(revision_obj)
    else:
        try:
            kind, obj = _resolve_target_entity(params)
        except ValueError as exc:
            return _json_error(str(exc), status=400)
        blocks = load_blocks([obj.pk], live_only=False).get(obj.pk, [])

    errors: list[str] = []
    warnings: list[str] = []

    # 1. Render HTML + Markdown through real templates
    try:
        if kind == "page":
            html = render_page(request, obj, preview=True, blocks_override=blocks).content.decode("utf-8")
            md = page_markdown(request, obj, blocks_override=blocks)
        elif kind == "person":
            html = render_person(request, obj, preview=True, blocks_override=blocks).content.decode("utf-8")
            md = person_markdown(request, obj, preview=True, blocks_override=blocks)
        else:
            html = render_publication(request, obj, preview=True, blocks_override=blocks).content.decode("utf-8")
            md = publication_markdown(request, obj, preview=True, blocks_override=blocks)
    except Exception as exc:
        return _json_ok({
            "passed": False,
            "preflight_score": 0,
            "geo_score": 0,
            "errors": [f"Ошибка рендеринга шаблона: {exc}"],
            "warnings": [],
            "metrics": {},
        })

    if "\n**1**\n" in md:
        warnings.append("В Markdown-зеркале обнаружен числовой артефакт '**1**'.")

    include_chrome = str(params.get("include_chrome") or "").lower() in ("1", "true", "yes")
    main_match = _MAIN_TAG_RE.search(html)
    scope_html = html if (include_chrome or not main_match) else main_match.group(1)

    # 1b. Detect unresolved template placeholder macros (e.g. #LEGAL_NAME#, #ADMIN_EMAIL#, #BANK_ACCOUNT#)
    macro_scan_pool = " ".join([
        scope_html,
        md,
        str(getattr(obj, "meta_description", "") or ""),
        str(getattr(obj, "lead", "") or ""),
        str(getattr(obj, "geo_summary", "") or ""),
    ])
    unresolved_macros = sorted(set(re.findall(r"#[A-Z][A-Z0-9_]{2,}#", macro_scan_pool)))
    if unresolved_macros:
        errors.append(
            f"Обнаружены незаполненные шаблонные макросы ({len(unresolved_macros)} шт.): "
            + ", ".join(unresolved_macros[:6])
        )

    # 2. Images existence, byte budget & alt attributes
    media_url = getattr(dj_settings, "MEDIA_URL", "/media/") or "/media/"
    media_root = Path(getattr(dj_settings, "MEDIA_ROOT", "")) if getattr(dj_settings, "MEDIA_ROOT", "") else None
    checked_imgs = 0
    missing_alt = 0
    oversized_imgs = 0
    for m_img in _IMG_TAG_RE.finditer(scope_html):
        attrs = m_img.group(1)
        sm = _ATTR_SRC_RE.search(attrs)
        if not sm:
            continue
        src = sm.group(1).strip()
        checked_imgs += 1
        am = _ATTR_ALT_RE.search(attrs)
        is_aria_hidden = bool(re.search(r'\baria-hidden\s*=\s*["\']true["\']', attrs, re.IGNORECASE))
        if not is_aria_hidden and (not am or not am.group(1).strip()):
            missing_alt += 1
        parsed_src = urlparse(src)
        src_path = parsed_src.path or ""
        if media_root and src_path.startswith(media_url):
            rel = src_path[len(media_url):].lstrip("/")
            fpath = media_root / rel
            if not fpath.is_file():
                errors.append(f"Отсутствует файл изображения на диске: {src_path}")
            else:
                sz = fpath.stat().st_size
                if sz > 1500 * 1024:
                    errors.append(f"Изображение {src_path} весит {sz // 1024} КБ (> 1500 КБ) — сожмите в WebP.")
                    oversized_imgs += 1
                elif sz > 250 * 1024:
                    warnings.append(f"Изображение {src_path} весит {sz // 1024} КБ (> 250 КБ).")
                    oversized_imgs += 1

    if missing_alt:
        warnings.append(f"Найдено изображений с пустым атрибутом alt: {missing_alt}.")

    # 2b. Video <source> & poster existence on disk
    for m_src in _SOURCE_TAG_RE.finditer(scope_html):
        sm = _ATTR_SRC_RE.search(m_src.group(1))
        if sm and media_root:
            v_path = urlparse(sm.group(1).strip()).path or ""
            if v_path.startswith(media_url):
                v_rel = v_path[len(media_url):].lstrip("/")
                if not (media_root / v_rel).is_file():
                    errors.append(f"Отсутствует видеофайл на диске: {v_path}")
    for p_src in _VIDEO_POSTER_RE.findall(scope_html):
        if media_root:
            p_path = urlparse(p_src.strip()).path or ""
            if p_path.startswith(media_url):
                p_rel = p_path[len(media_url):].lstrip("/")
                if not (media_root / p_rel).is_file():
                    errors.append(f"Отсутствует постер видео на диске: {p_path}")

    # 3. Internal links & modal form triggers
    checked_links = 0
    seen_hrefs: set[str] = set()
    for href in _A_HREF_RE.findall(scope_html):
        href_clean = href.strip()
        if not href_clean or href_clean.startswith("#") or href_clean in seen_hrefs:
            continue
        seen_hrefs.add(href_clean)
        checked_links += 1
        ok_link, err_msg = _check_internal_href(href_clean)
        if not ok_link:
            errors.append(err_msg)

    FormDef = _model("FORM_DEFINITION_MODEL")
    form_triggers = sorted(set(_OPEN_FORM_RE.findall(scope_html)))
    if FormDef is not None:
        for fslug in form_triggers:
            if not FormDef.objects.filter(slug=fslug, is_active=True).exists():
                errors.append(f"Кнопка data-open-form='{fslug}' ссылается на несуществующую или неактивную форму.")

    # 4. Embedded DataMarts health
    from edw.models.data_mart import DataMartModel

    dm_checked = 0
    for blk in blocks:
        if blk.block_type == "datamart_embed":
            dm_checked += 1
            dm_id = (blk.data or {}).get("data_mart_id")
            dm = DataMartModel.objects.filter(pk=dm_id, active=True).first()
            if dm is None:
                errors.append(f"Блок datamart_embed ссылается на неактивную или несуществующую витрину #{dm_id}.")
            else:
                ent_cnt = dm.entities.filter(active=True).count() if hasattr(dm, "entities") else 1
                if ent_cnt == 0:
                    warnings.append(f"Встроенная витрина «{dm.name}» (#{dm.pk}) сейчас содержит 0 активных объектов.")
        elif blk.block_type == "form_embed" and FormDef is not None:
            fslug = (blk.data or {}).get("form_slug")
            if not FormDef.objects.filter(slug=fslug, is_active=True).exists():
                errors.append(f"Блок form_embed ссылается на неактивную или отсутствующую форму '{fslug}'.")

    # 5. Heading hierarchy & mobile viewport fixed-width inline CSS hygiene
    h1_matches = _H1_RE.findall(scope_html)
    if len(h1_matches) == 0:
        warnings.append("На странице отсутствует заголовок первого уровня <h1>.")
    elif len(h1_matches) > 1:
        warnings.append(f"На странице обнаружено несколько заголовков <h1> ({len(h1_matches)} шт.).")

    wide_styles = _FIXED_WIDE_STYLE_RE.findall(scope_html)
    if wide_styles:
        warnings.append(
            f"Обнаружены фиксированные inline-ширины ({', '.join(wide_styles[:3])}px), "
            "способные вызвать горизонтальный скролл на мобильных экранах (430px)."
        )

    # 6. GEO Readiness & JSON-LD @graph check
    geo_score = 100
    geo_issues: list[str] = []
    if not (
        getattr(obj, "meta_description", "")
        or getattr(obj, "lead", "")
        or getattr(obj, "headline", "")
        or getattr(obj, "bio", "")
    ):
        geo_issues.append("Отсутствует meta_description / лид / биография.")
        geo_score -= 20
    if not getattr(obj, "geo_summary", ""):
        geo_issues.append("Не заполнена GEO-капсула (geo_summary).")
        geo_score -= 15
    if not getattr(obj, "key_facts", None):
        geo_issues.append("Нет проверяемых ключевых фактов (key_facts).")
        geo_score -= 10

    ld_scripts = _JSONLD_SCRIPT_RE.findall(html)
    graph_types: list[str] = []
    if not ld_scripts:
        errors.append("Отсутствует микроразметка Schema.org application/ld+json.")
        geo_score -= 25
    else:
        for raw_ld in ld_scripts:
            try:
                parsed_ld = json.loads(raw_ld)
                for node in parsed_ld.get("@graph", [parsed_ld]):
                    if isinstance(node, dict) and node.get("@type"):
                        graph_types.append(str(node["@type"]))
            except json.JSONDecodeError as exc:
                errors.append(f"Невалидный JSON-LD в <script type='application/ld+json'>: {exc}")
                geo_score -= 25

    warnings.extend(geo_issues)

    # 7. System-One (S1) Semantic Compliance Check (ОРД / erid ad-marking & factual density)
    raw_inc_s1 = params.get("include_s1", True)
    include_s1 = str(raw_inc_s1).lower() not in ("0", "false", "no") if isinstance(raw_inc_s1, str) else bool(raw_inc_s1)
    if include_s1:
        from ..ai import s1_coprocessor

        s1_semantic_check, s1_warnings = s1_coprocessor.preflight_s1_semantic_audit(kind, obj, blocks)
        warnings.extend(s1_warnings)
    else:
        s1_semantic_check = {"ran": False, "skipped_reason": "disabled_by_caller"}

    geo_score = max(0, geo_score)
    penalty = len(errors) * 25 + len(warnings) * 5
    preflight_score = max(0, min(100, 100 - penalty))
    passed = len(errors) == 0 and geo_score >= 85

    return _json_ok({
        "passed": passed,
        "preflight_score": preflight_score,
        "geo_score": geo_score,
        "entity_kind": kind,
        "entity_id": obj.pk,
        "revision_id": revision_obj.pk if revision_obj is not None else None,
        "public_reachability": diagnose_public_reachability(kind, obj, request, check_db=True),
        "s1_semantic_check": s1_semantic_check,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "blocks_count": len(blocks),
            "html_bytes": len(html.encode("utf-8")),
            "markdown_bytes": len(md.encode("utf-8")),
            "images_checked": checked_imgs,
            "oversized_images": oversized_imgs,
            "internal_links_checked": checked_links,
            "datamarts_checked": dm_checked,
            "form_triggers": form_triggers,
            "h1_count": len(h1_matches),
            "jsonld_types": graph_types,
        },
    })


# --- 5. Filer Media Library Search -----------------------------------------------


@editorial_api(roles.JOURNALIST)
@require_GET
def search_media(request: HttpRequest) -> JsonResponse:
    from filer.models import File as FilerFile, Image as FilerImage

    query = (request.GET.get("q") or request.GET.get("query") or "").strip()
    folder_q = (request.GET.get("folder") or "").strip()
    kind = (request.GET.get("kind") or "all").strip().lower()
    limit = max(1, min(int(request.GET.get("limit") or 30), 100))

    Model = FilerImage if kind == "image" else FilerFile
    qs = Model.objects.select_related("folder").order_by("-uploaded_at", "-id")
    if kind == "file":
        img_ids = FilerImage.objects.values_list("pk", flat=True)
        qs = qs.exclude(pk__in=img_ids)
    elif kind == "video":
        qs = qs.filter(original_filename__iregex=r"\.(mp4|webm|mov)$")
    if query:
        qs = qs.filter(
            Q(name__icontains=query)
            | Q(original_filename__icontains=query)
            | Q(description__icontains=query)
        )
    if folder_q:
        qs = qs.filter(folder__name__icontains=folder_q)

    results = []
    for f in qs[:limit]:
        real_img = f if isinstance(f, FilerImage) else getattr(f, "image", None)
        is_img = real_img is not None
        exists_disk = False
        try:
            exists_disk = bool(f.file and f.file.storage.exists(f.file.name))
        except Exception:
            exists_disk = False
        fname_low = (f.original_filename or f.name or "").lower()
        is_vid = (not is_img) and fname_low.endswith((".mp4", ".webm", ".mov"))
        results.append({
            "file_id": f.pk,
            "kind": "image" if is_img else ("video" if is_vid else "file"),
            "name": f.name or f.original_filename or f"#{f.pk}",
            "original_filename": f.original_filename or "",
            "folder": f.folder.name if f.folder_id else "",
            "size": f.size or 0,
            "width": getattr(real_img, "_width", None) if is_img else None,
            "height": getattr(real_img, "_height", None) if is_img else None,
            "sha1": f.sha1 or "",
            "url": absolute(f.url, request) if getattr(f, "url", "") else "",
            "exists_on_disk": exists_disk,
        })
    return _json_ok({"count": len(results), "results": results})


# --- 6. Zero-PII Form Designer Management & Aggregated Stats ---------------------


def _serialize_form_zero_pii(fdef, SubModel) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "total": 0,
        "new": 0,
        "processed": 0,
        "delivered": 0,
        "spam_quarantined": 0,
        "s1_quarantined": 0,
        "s1_suspect": 0,
        "delivery_errors": 0,
        "by_intent": {},
        "by_routed_term": {},
    }
    if SubModel is not None:
        for row in SubModel.objects.filter(form_definition_id=fdef.pk).values("status").annotate(c=Count("id")):
            st = row["status"]
            cnt = int(row["c"])
            stats["total"] += cnt
            if st in ("spam", "spam_quarantine"):
                stats["spam_quarantined"] += cnt
                if st == "spam_quarantine":
                    stats["s1_quarantined"] += cnt
            elif st in stats:
                stats[st] += cnt
        stats["delivery_errors"] = SubModel.objects.filter(
            form_definition_id=fdef.pk
        ).exclude(status__in=("spam", "spam_quarantine")).exclude(delivery_error="").count()

        # Aggregate strictly Zero-PII S1 triage buckets (never touching `data`)
        if hasattr(SubModel, "ai_triage"):
            intent_counts: dict[str, int] = {}
            term_counts: dict[str, int] = {}
            for tr in (
                SubModel.objects.filter(form_definition_id=fdef.pk)
                .order_by("-created_at")
                .values_list("ai_triage", flat=True)[:500]
            ):
                if not isinstance(tr, dict) or not tr.get("enabled"):
                    continue
                if tr.get("verdict") == "suspect":
                    stats["s1_suspect"] += 1
                if tr.get("verdict") != "quarantine":
                    ik = str(tr.get("intent") or "")
                    if ik:
                        intent_counts[ik] = intent_counts.get(ik, 0) + 1
                    for rt in (tr.get("routed_terms") or []):
                        ts = str((rt or {}).get("slug") or "")
                        if ts:
                            term_counts[ts] = term_counts.get(ts, 0) + 1
            stats["by_intent"] = intent_counts
            stats["by_routed_term"] = term_counts

    fields = [
        {
            "id": fld.pk,
            "position": fld.position,
            "name": fld.name,
            "label": fld.label,
            "field_type": fld.field_type,
            "required": fld.required,
            "placeholder": fld.placeholder,
            "help_text": fld.help_text,
            "choices_text": fld.choices_text,
            "default_value": fld.default_value,
            "min_length": fld.min_length,
            "max_length": fld.max_length,
            "validation_regex": fld.validation_regex,
        }
        for fld in fdef.fields.order_by("position", "id")
    ]
    return {
        "id": fdef.pk,
        "slug": fdef.slug,
        "title": fdef.title,
        "description": fdef.description,
        "submit_label": fdef.submit_label,
        "success_message": fdef.success_message,
        "error_message": fdef.error_message,
        "is_active": fdef.is_active,
        "log_submissions": fdef.log_submissions,
        "send_email": fdef.send_email,
        "mail_to": fdef.mail_to,
        "mail_subject": fdef.mail_subject,
        "webhook_url": fdef.webhook_url,
        "purge_after_delivery": fdef.purge_after_delivery,
        "require_consent": fdef.require_consent,
        "consent_label": fdef.consent_label,
        "require_pow": fdef.require_pow,
        "ai_triage_enabled": getattr(fdef, "ai_triage_enabled", True),
        "ai_spam_quarantine_threshold": getattr(fdef, "ai_spam_quarantine_threshold", 0.80),
        "ai_spam_suspect_threshold": getattr(fdef, "ai_spam_suspect_threshold", 0.50),
        "ai_routing_term_root": getattr(fdef, "ai_routing_term_root", ""),
        "routing_rules": getattr(fdef, "routing_rules", {}),
        "fields": fields,
        "submission_stats_zero_pii": stats,
    }


@editorial_api(roles.JOURNALIST)
@require_GET
def list_forms(request: HttpRequest) -> JsonResponse:
    FormDef = _model("FORM_DEFINITION_MODEL")
    SubModel = _model("FORM_SUBMISSION_MODEL")
    if FormDef is None:
        return _json_error("FORM_DEFINITION_MODEL не настроен.", status=400)
    slug = (request.GET.get("slug") or "").strip()
    qs = FormDef.objects.prefetch_related("fields").order_by("slug")
    if slug:
        fdef = get_object_or_404(qs, slug=slug)
        return _json_ok({"form": _serialize_form_zero_pii(fdef, SubModel)})
    items = [_serialize_form_zero_pii(f, SubModel) for f in qs[:100]]
    return _json_ok({"count": len(items), "results": items})


@editorial_api(roles.EDITOR)
@require_POST
def upsert_form(request: HttpRequest) -> JsonResponse:
    FormDef = _model("FORM_DEFINITION_MODEL")
    FormField = _model("FORM_FIELD_MODEL")
    SubModel = _model("FORM_SUBMISSION_MODEL")
    if FormDef is None or FormField is None:
        return _json_error("Модели конструктора форм не настроены.", status=400)
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    slug = str(body.get("slug") or "").strip()
    if not slug:
        return _json_error("Укажите 'slug' формы (латиница/цифры/дефис/подчёркивание).", status=400)

    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct = (policy == "allow_publish") or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
    valid_field_types = {k for k, _ in FormField.FIELD_TYPES}
    created = False
    publish_deferred = None

    try:
        with transaction.atomic():
            fdef = FormDef.objects.filter(slug=slug).first()
            if fdef is not None:
                if fdef.is_active and not can_direct:
                    return _json_error(
                        "Политика MCP draft_only запрещает прямое изменение активной формы на сайте.",
                        status=403,
                    )
            else:
                title = str(body.get("title") or "").strip()
                if not title:
                    return _json_error("Поле 'title' обязательно при создании формы.", status=400)
                fdef = FormDef(slug=slug, title=title, is_active=False)
                created = True

            for fname in (
                "title", "description", "submit_label", "success_message", "error_message",
                "log_submissions", "send_email", "mail_to", "mail_subject", "webhook_url",
                "purge_after_delivery", "require_consent", "consent_label", "require_pow",
                "ai_triage_enabled", "ai_spam_quarantine_threshold", "ai_spam_suspect_threshold",
                "ai_routing_term_root", "routing_rules",
            ):
                if fname in body and hasattr(fdef, fname):
                    setattr(fdef, fname, body[fname])

            if "is_active" in body:
                if bool(body["is_active"]):
                    if can_direct:
                        fdef.is_active = True
                    else:
                        fdef.is_active = False
                        publish_deferred = "draft_only"
                else:
                    fdef.is_active = False
            elif created and can_direct:
                fdef.is_active = True
            elif created:
                publish_deferred = "draft_only"

            fdef.full_clean()
            fdef.save()

            if "fields" in body:
                raw_fields = body["fields"]
                if not isinstance(raw_fields, list) or not raw_fields:
                    raise ValueError("Список 'fields' формы не может быть пустым.")
                seen_names: set[str] = set()
                new_fields = []
                for idx, item in enumerate(raw_fields):
                    if not isinstance(item, dict):
                        raise ValueError(f"fields[{idx}]: ожидается объект.")
                    name = str(item.get("name") or "").strip()
                    label = str(item.get("label") or "").strip()
                    ftype = str(item.get("field_type") or "text").strip()
                    if not name or not label:
                        raise ValueError(f"fields[{idx}]: обязательны 'name' и 'label'.")
                    if name in seen_names:
                        raise ValueError(f"Дублирующееся имя поля формы: '{name}'.")
                    if ftype not in valid_field_types:
                        raise ValueError(f"Неизвестный тип поля '{ftype}'. Допустимы: {sorted(valid_field_types)}.")
                    seen_names.add(name)
                    new_fields.append(
                        FormField(
                            form_definition=fdef,
                            position=int(item.get("position", idx)),
                            name=name,
                            label=label,
                            field_type=ftype,
                            required=bool(item.get("required", True)),
                            placeholder=str(item.get("placeholder") or ""),
                            help_text=str(item.get("help_text") or ""),
                            choices_text=str(item.get("choices_text") or ""),
                            default_value=str(item.get("default_value") or ""),
                            min_length=int(item["min_length"]) if item.get("min_length") not in (None, "") else None,
                            max_length=int(item["max_length"]) if item.get("max_length") not in (None, "") else None,
                            validation_regex=str(item.get("validation_regex") or ""),
                        )
                    )
                FormField.objects.filter(form_definition=fdef).delete()
                FormField.objects.bulk_create(new_fields)
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)

    fdef.refresh_from_db()
    return _json_ok(
        {
            "created": created,
            "mcp_publish_policy": policy,
            "publish_deferred_by_policy": publish_deferred,
            "form": _serialize_form_zero_pii(fdef, SubModel),
        },
        status=201 if created else 200,
    )


@editorial_api(roles.JOURNALIST)
@require_POST
def simulate_form(request: HttpRequest) -> JsonResponse:
    """Dry-run S1 form triage & routing simulator (zero DB writes, zero SMTP/Webhooks, Zero-PII)."""
    from ..ai import s1_coprocessor

    try:
        body = _parse_json(request)
        payload = s1_coprocessor.simulate_form_triage(body)
    except ValueError as exc:
        return _json_error(str(exc), status=400)
    return _json_ok(payload)


@editorial_api(roles.JOURNALIST)
@require_POST
def s1_classify(request: HttpRequest) -> JsonResponse:
    """Universal & batch System-One co-processor endpoint for MCP System-Two agents."""
    from ..ai import s1_coprocessor

    try:
        body = _parse_json(request)
        payload = s1_coprocessor.classify_batch(body, resolve_target_fn=_resolve_target_entity)
    except ValueError as exc:
        return _json_error(str(exc), status=400)
    return _json_ok(payload)


# --- 7. Stage 2: Portal-Wide Site Health Audit (Graft Aggregation) ---------------


def _quick_geo_score(kind: str, obj: Any) -> tuple[int, list[str]]:
    score = 100
    issues: list[str] = []
    meta_pool = " ".join([
        str(getattr(obj, "meta_description", "") or ""),
        str(getattr(obj, "lead", "") or ""),
        str(getattr(obj, "geo_summary", "") or ""),
    ])
    if re.search(r"#[A-Z][A-Z0-9_]{2,}#", meta_pool):
        score -= 40
        issues.append("unresolved_template_macros")
    has_desc = bool(
        getattr(obj, "meta_description", "")
        or getattr(obj, "lead", "")
        or getattr(obj, "headline", "")
        or getattr(obj, "bio", "")
    )
    if not has_desc:
        score -= 20
        issues.append("missing_desc")
    if not getattr(obj, "geo_summary", ""):
        score -= 15
        issues.append("missing_geo_summary")
    if not getattr(obj, "key_facts", None):
        score -= 10
        issues.append("missing_key_facts")
    return max(0, score), issues


def _compute_site_health(request: HttpRequest | None = None) -> dict[str, Any]:
    from edw.models.data_mart import DataMartModel
    from filer.models import File as FilerFile

    Page = _model("PAGE_MODEL")
    Pub = _model("PUBLICATION_MODEL")
    Person = _model("PERSON_MODEL")
    Block = _model("BLOCK_MODEL")
    FormDef = _model("FORM_DEFINITION_MODEL")
    SubModel = _model("FORM_SUBMISSION_MODEL")
    Rev = revisions.revision_model()

    live_pages = list(Page.objects.filter(active=True, is_published=True).order_by("path")) if Page else []
    live_pubs_total = Pub.objects.published().count() if Pub else 0
    live_pubs = list(Pub.objects.published().order_by("-published_at", "-id")[:200]) if Pub else []
    live_persons = (
        list(
            Person.objects.filter(
                active=True, is_published=True, is_anonymous=False, is_service_agent=False
            ).exclude(slug="")
        )
        if Person
        else []
    )

    geo_scores: list[int] = []
    low_geo_entities: list[dict[str, Any]] = []
    for kind, items in (("page", live_pages), ("person", live_persons), ("publication", live_pubs)):
        for ent in items:
            sc, iss = _quick_geo_score(kind, ent)
            geo_scores.append(sc)
            if sc < 90 and len(low_geo_entities) < 25:
                low_geo_entities.append({
                    "kind": kind,
                    "id": ent.pk,
                    "title": getattr(ent, "title", "") or getattr(ent, "name", "") or f"#{ent.pk}",
                    "url": getattr(ent, "path", None) or (ent.get_detail_url() if hasattr(ent, "get_detail_url") else ""),
                    "geo_score": sc,
                    "missing": iss,
                })

    avg_geo = round(sum(geo_scores) / len(geo_scores), 1) if geo_scores else 100.0

    # Embedded DataMarts check
    live_entity_ids = [e.pk for e in live_pages] + [e.pk for e in live_pubs]
    datamart_issues: list[dict[str, Any]] = []
    checked_dm_ids: set[int] = set()
    if Block and live_entity_ids:
        for blk in Block.objects.filter(entity_id__in=live_entity_ids, block_type="datamart_embed"):
            dm_id = (blk.data or {}).get("data_mart_id")
            if not dm_id or int(dm_id) in checked_dm_ids:
                continue
            checked_dm_ids.add(int(dm_id))
            dm = DataMartModel.objects.filter(pk=int(dm_id), active=True).first()
            if dm is None:
                datamart_issues.append({"data_mart_id": dm_id, "issue": "inactive_or_missing", "entity_id": blk.entity_id})
            else:
                cnt = dm.entities.filter(active=True).count() if hasattr(dm, "entities") else 1
                if cnt == 0:
                    datamart_issues.append({"data_mart_id": dm.pk, "name": dm.name, "issue": "empty_datamart", "entity_id": blk.entity_id})

    # Media checks (Person avatars + heavy Filer assets > 1 MB)
    media_issues: list[dict[str, Any]] = []
    for per in live_persons:
        if getattr(per, "photo_id", None) and getattr(per, "photo", None):
            ph = per.photo
            exists_ok = False
            try:
                exists_ok = bool(ph.file and ph.file.storage.exists(ph.file.name))
            except Exception:
                exists_ok = False
            if not exists_ok:
                media_issues.append({"kind": "missing_person_photo", "person_id": per.pk, "slug": per.slug, "file_id": ph.pk})
    for heavy in FilerFile.objects.filter(_file_size__gt=1500 * 1024).order_by("-_file_size")[:15]:
        fname = (heavy.original_filename or heavy.name or "").lower()
        if fname.endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp")):
            media_issues.append({
                "kind": "oversized_image",
                "file_id": heavy.pk,
                "filename": heavy.original_filename or heavy.name,
                "size_kb": (heavy.size or 0) // 1024,
            })

    # Zero-PII Form delivery health
    form_issues: list[dict[str, Any]] = []
    active_forms_cnt = 0
    if FormDef is not None:
        active_forms = list(FormDef.objects.filter(is_active=True))
        active_forms_cnt = len(active_forms)
        if SubModel is not None:
            for f in active_forms:
                err_cnt = SubModel.objects.filter(form_definition_id=f.pk).exclude(status="spam").exclude(delivery_error="").count()
                if err_cnt > 0:
                    form_issues.append({"form_slug": f.slug, "undelivered_errors_count": err_cnt})

    staged_cnt = Rev.objects.filter(state="staged").count() if Rev is not None else 0

    deductions = (
        min(25, len(low_geo_entities) * 2)
        + min(30, len(datamart_issues) * 10)
        + min(20, sum(10 if x["kind"] == "missing_person_photo" else 2 for x in media_issues))
        + min(20, len(form_issues) * 8)
    )
    health_score = max(0, min(100, 100 - deductions))
    status = "healthy" if health_score >= 90 else ("attention" if health_score >= 70 else "degraded")

    return {
        "health_score": health_score,
        "status": status,
        "average_geo_score": avg_geo,
        "counts": {
            "live_pages": len(live_pages),
            "live_publications": live_pubs_total,
            "sampled_publications_geo": len(live_pubs),
            "live_persons": len(live_persons),
            "checked_datamarts": len(checked_dm_ids),
            "active_forms": active_forms_cnt,
            "pending_staged_revisions": staged_cnt,
        },
        "low_geo_entities": low_geo_entities,
        "datamart_issues": datamart_issues,
        "media_issues": media_issues,
        "form_issues": form_issues,
    }


@editorial_api(roles.JOURNALIST)
@require_GET
def site_health_audit(request: HttpRequest) -> JsonResponse:
    return _json_ok(_compute_site_health(request))


# --- 8. Stage 2: Navigation Tree Management --------------------------------------


def _build_nav_tree(pages: list[Any]) -> list[dict[str, Any]]:
    by_id: dict[int, dict[str, Any]] = {}
    for p in pages:
        by_id[p.pk] = {
            "id": p.pk,
            "parent_id": p.parent_id,
            "title": p.title,
            "menu_title": p.menu_title,
            "slug": p.slug,
            "path": p.path,
            "position": p.position,
            "in_navigation": p.in_navigation,
            "in_sitemaps": p.in_sitemaps,
            "is_published": p.is_published,
            "active": p.active,
            "children": [],
        }
    roots: list[dict[str, Any]] = []
    for p in sorted(pages, key=lambda x: (x.position, x.title, x.pk)):
        node = by_id[p.pk]
        if p.parent_id and p.parent_id in by_id:
            by_id[p.parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def manage_navigation(request: HttpRequest) -> JsonResponse:
    Page = _model("PAGE_MODEL")
    Pub = _model("PUBLICATION_MODEL")
    if Page is None:
        return _json_error("PAGE_MODEL не настроен.", status=400)

    if request.method == "GET":
        all_pages = list(Page.objects.all().order_by("position", "path", "id"))
        return _json_ok({
            "count": len(all_pages),
            "tree": _build_nav_tree(all_pages),
        })

    if not roles.has_role(request.user, roles.EDITOR):
        return _json_error("Для изменения навигации требуется роль editor.", status=403)
    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct = (policy == "allow_publish") or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
    if not can_direct:
        return _json_error(
            "Политика MCP draft_only запрещает прямое изменение глобального дерева навигации сайта.",
            status=403,
        )

    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    action = str(body.get("action") or "update").strip().lower()
    changed_paths: list[str] = []

    try:
        with transaction.atomic():
            if action == "reorder":
                ordered = body.get("ordered_ids") or body.get("ordered_paths") or []
                if not isinstance(ordered, list) or not ordered:
                    raise ValueError("Передайте непустой список 'ordered_ids' или 'ordered_paths'.")
                for idx, ref in enumerate(ordered):
                    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
                        pg = get_object_or_404(Page, pk=int(ref))
                    else:
                        norm = "/" if str(ref) == "/" else "/" + str(ref).strip("/") + "/"
                        pg = get_object_or_404(Page, path=norm)
                    if pg.position != idx:
                        pg.position = idx
                        pg.save(update_fields=["position"])
                        changed_paths.append(pg.path)

            elif action in ("update", "reparent"):
                _, pg = _resolve_target_entity({"page_id": body.get("page_id"), "path": body.get("path")})
                old_path = pg.path
                descendant_old_paths = (
                    {d.pk: d.path for d in Page.objects.filter(path__startswith=old_path).exclude(pk=pg.pk)}
                    if old_path and old_path != "/"
                    else {}
                )
                for fld in ("menu_title", "in_navigation", "in_sitemaps", "position", "slug"):
                    if fld in body:
                        setattr(pg, fld, body[fld])
                if action == "reparent" or "parent_id" in body or "parent_path" in body:
                    if pg.is_home:
                        raise ValueError("Корневую страницу '/' нельзя переместить внутрь подраздела.")
                    if "parent_id" in body:
                        pg.parent = get_object_or_404(Page, pk=int(body["parent_id"])) if body["parent_id"] else None
                    elif body.get("parent_path"):
                        pnorm = "/" if str(body["parent_path"]) == "/" else "/" + str(body["parent_path"]).strip("/") + "/"
                        pg.parent = get_object_or_404(Page, path=pnorm)
                if old_path and not pg.legacy_url and pg.build_path() != old_path:
                    pg.legacy_url = old_path
                pg.full_clean()
                pg.save()
                if old_path and old_path != pg.path:
                    if Pub is not None:
                        Pub.objects.filter(section_path=old_path).update(section_path=pg.path)
                    RedirectModel = _model("LEGACY_REDIRECT_MODEL")
                    if RedirectModel is not None:
                        RedirectModel.objects.update_or_create(
                            old_path=old_path,
                            defaults={
                                "target_entity": pg,
                                "http_status": 301,
                                "is_active": True,
                                "note": f"Перенос страницы → {pg.path}",
                            },
                        )
                        for d_pk, d_old in descendant_old_paths.items():
                            d_obj = Page.objects.filter(pk=d_pk).first()
                            if d_obj is not None and d_old != d_obj.path:
                                RedirectModel.objects.update_or_create(
                                    old_path=d_old,
                                    defaults={
                                        "target_entity": d_obj,
                                        "http_status": 301,
                                        "is_active": True,
                                        "note": f"Каскадный перенос подраздела → {d_obj.path}",
                                    },
                                )
                changed_paths.append(pg.path)
                invalidate_entity(pg)
            else:
                raise ValueError(f"Неизвестное действие '{action}'. Допустимы: reorder, update, reparent.")
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)

    all_pages = list(Page.objects.all().order_by("position", "path", "id"))
    return _json_ok({
        "action": action,
        "changed_paths": changed_paths,
        "count": len(all_pages),
        "tree": _build_nav_tree(all_pages),
    })


# --- 9. Stage 2: Interactive MCP App Workspace (EDW Publisher Studio) ------------


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def studio_workspace(request: HttpRequest) -> JsonResponse:
    from ..seo.site import site_url
    from .public import (
        page_preview_markdown_url,
        page_preview_url,
        person_preview_markdown_url,
        person_preview_url,
        preview_markdown_url,
        preview_url,
    )

    try:
        params = _parse_json(request) if request.method == "POST" else dict(request.GET.items())
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    policy = editorial.effective_mcp_publish_policy(request.user)
    Rev = revisions.revision_model()
    has_target = any(
        params.get(k) not in (None, "")
        for k in ("revision_id", "rev_id", "entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
    )

    if not has_target:
        Page = _model("PAGE_MODEL")
        Person = _model("PERSON_MODEL")
        Pub = _model("PUBLICATION_MODEL")
        pages_list = [
            {"id": p.pk, "title": p.title, "path": p.path, "is_published": p.is_published}
            for p in (Page.objects.filter(active=True).order_by("path")[:60] if Page else [])
        ]
        persons_list = [
            {"id": pe.pk, "name": pe.name, "slug": pe.slug, "position": pe.position, "is_published": pe.is_published}
            for pe in (
                Person.objects.filter(active=True, is_anonymous=False, is_service_agent=False).exclude(slug="").order_by("sort_order", "name")[:40]
                if Person
                else []
            )
        ]
        pubs_list = [
            {"id": pu.pk, "title": pu.title, "status": pu.status, "section_path": pu.section_path}
            for pu in (Pub.objects.filter(active=True).order_by("-updated_at", "-id")[:25] if Pub else [])
        ]
        staged_list = [
            revisions.serialize_revision(r, request)
            for r in (Rev.objects.filter(state="staged").order_by("-created_at", "-id")[:20] if Rev is not None else [])
        ]
        return _json_ok({
            "mode": "dashboard",
            "mcp_publish_policy": policy,
            "site_origin": site_url(request),
            "health": _compute_site_health(request),
            "staged_revisions": staged_list,
            "pages": pages_list,
            "persons": persons_list,
            "publications": pubs_list,
        })

    rev_id = params.get("revision_id") or params.get("rev_id")
    active_rev = None
    if rev_id not in (None, "") and str(rev_id).isdigit():
        if Rev is None:
            return _json_error("REVISION_MODEL не настроен.", status=400)
        active_rev = get_object_or_404(Rev, pk=int(rev_id))
        kind, obj, rendered_blocks = revisions.build_virtual_preview(active_rev)
        raw_blocks = copy.deepcopy((active_rev.snapshot or {}).get("blocks") or [])
        prev_rel = revisions.revision_preview_url(active_rev)
        prev_md_rel = revisions.revision_preview_markdown_url(active_rev)
    else:
        try:
            kind, obj = _resolve_target_entity(params)
        except ValueError as exc:
            return _json_error(str(exc), status=400)
        rendered_blocks = load_blocks([obj.pk], live_only=False).get(obj.pk, [])
        Block = _model("BLOCK_MODEL")
        raw_blocks = [
            {
                "id": b.pk,
                "position": b.position,
                "block_type": b.block_type,
                "data": b.data,
                "skip_routing": b.skip_routing,
            }
            for b in Block.objects.filter(entity_id=obj.pk).order_by("position", "id")
        ]
        if kind == "page":
            prev_rel, prev_md_rel = page_preview_url(obj), page_preview_markdown_url(obj)
        elif kind == "person":
            prev_rel, prev_md_rel = person_preview_url(obj), person_preview_markdown_url(obj)
        else:
            prev_rel, prev_md_rel = preview_url(obj), preview_markdown_url(obj)

    if kind == "page":
        html = render_page(request, obj, preview=True, blocks_override=rendered_blocks).content.decode("utf-8")
        md = page_markdown(request, obj, blocks_override=rendered_blocks)
    elif kind == "person":
        html = render_person(request, obj, preview=True, blocks_override=rendered_blocks).content.decode("utf-8")
        md = person_markdown(request, obj, preview=True, blocks_override=rendered_blocks)
    else:
        html = render_publication(request, obj, preview=True, blocks_override=rendered_blocks).content.decode("utf-8")
        md = publication_markdown(request, obj, preview=True, blocks_override=rendered_blocks)

    # Run preflight metrics via internal call
    pf_req_params = {"revision_id": active_rev.pk} if active_rev is not None else {f"{kind}_id": obj.pk}
    orig_method = request.method
    orig_body = getattr(request, "_body", None)
    try:
        request.method = "POST"
        request._body = json.dumps(pf_req_params).encode("utf-8")
        pf_data = json.loads(preflight_check(request).content.decode("utf-8"))
    finally:
        request.method = orig_method
        if orig_body is not None:
            request._body = orig_body
        elif hasattr(request, "_body"):
            delattr(request, "_body")

    rev_history = [
        revisions.serialize_revision(r, request)
        for r in (Rev.objects.filter(entity_id=obj.pk).order_by("-revision_number", "-id")[:25] if Rev is not None else [])
    ]

    # Clamp HTML & Markdown safely below SEP-1865 1 MiB trajectory ceiling
    if len(html.encode("utf-8")) > 350_000:
        html = html.encode("utf-8")[:350_000].decode("utf-8", errors="ignore")
    if len(md.encode("utf-8")) > 80_000:
        md = md.encode("utf-8")[:80_000].decode("utf-8", errors="ignore")

    return _json_ok({
        "mode": "entity",
        "mcp_publish_policy": policy,
        "site_origin": site_url(request),
        "entity_kind": kind,
        "entity": _serialize_target(kind, obj, request, include_blocks=False),
        "active_revision": revisions.serialize_revision(active_rev, request) if active_rev is not None else None,
        "blocks": raw_blocks,
        "revisions": rev_history,
        "preflight": pf_data,
        "preview_rel": prev_rel,
        "preview_markdown_rel": prev_md_rel,
        "preview_url": absolute(prev_rel, request),
        "preview_markdown_url": absolute(prev_md_rel, request),
        "preview_html": html,
        "preview_markdown": md,
    })
