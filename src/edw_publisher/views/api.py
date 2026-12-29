"""Authenticated HTTP API for ``publisher_mcp`` and programmatic editorial tools.

Supports both Django session auth and HTTP Basic auth (used by ``edw_mcp.EdwClient``),
enforcing editorial roles (journalist / editor / editor_in_chief) and
``MCP_PUBLISH_POLICY`` (``draft_only`` by default).
"""
from __future__ import annotations

import base64
import binascii
import json
from functools import wraps
from typing import Any

from django.apps import apps
from django.contrib.auth import authenticate
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .. import conf, editorial, related, revisions, roles
from ..ai import dataset as ai_dataset, resolver, service as ai_service, structural
from ..blocks import registry as block_registry
from ..blocks.loader import blocks_text, load_blocks
from ..cache import invalidate_entity
from ..seo import geo, jsonld
from ..seo.og import ensure_og_cover, ensure_page_og_cover, person_avatar_url
from ..seo.site import absolute, site_settings
from .public import _first_image_url, _person_competency_terms, _term_names, page_preview_url, person_preview_url, preview_url


def _model(key: str):
    name = conf.get(key)
    return apps.get_model(name) if name else None


def _json_error(message: str, status: int = 400, **extra) -> JsonResponse:
    return JsonResponse({"ok": False, "error": message, **extra}, status=status,
                        json_dumps_params={"ensure_ascii": False})


def _json_ok(payload: dict[str, Any], status: int = 200) -> JsonResponse:
    return JsonResponse({"ok": True, **payload}, status=status,
                        json_dumps_params={"ensure_ascii": False})


def _resolve_user(request: HttpRequest):
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    auth = request.META.get("HTTP_AUTHORIZATION", "")
    if auth.startswith("Basic "):
        try:
            raw = base64.b64decode(auth[6:].strip()).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return None
        if ":" in raw:
            username, password = raw.split(":", 1)
            authed = authenticate(request, username=username, password=password)
            if authed is not None and authed.is_active:
                request.user = authed
                return authed
    return None


def editorial_api(min_role: str = roles.JOURNALIST):
    def decorator(view_fn):
        @csrf_exempt
        @wraps(view_fn)
        def _wrapped(request: HttpRequest, *args, **kwargs):
            user = _resolve_user(request)
            if user is None:
                resp = _json_error("Требуется авторизация (Session или Basic).", status=401)
                resp["WWW-Authenticate"] = 'Basic realm="edw-publisher"'
                return resp
            if not (user.is_staff or roles.has_role(user, min_role)):
                return _json_error(f"Недостаточно прав (требуется роль {min_role}).", status=403)
            if not roles.has_role(user, min_role):
                return _json_error(f"Недостаточно прав (требуется роль {min_role}).", status=403)
            with editorial.mcp_request_context(request):
                return view_fn(request, *args, **kwargs)

        return _wrapped

    return decorator


def _parse_json(request: HttpRequest) -> dict[str, Any]:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Некорректный JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Ожидался JSON-объект.")
    return data


def diagnose_public_reachability(
    kind: str,
    obj: Any,
    request: HttpRequest | None = None,
    *,
    check_db: bool = True,
) -> dict[str, Any]:
    """Deterministic anonymous HTTP reachability & 'Why 404' diagnosis for Page, Person, and Publication."""
    now = timezone.now()
    reasons: list[dict[str, str]] = []
    notes: list[str] = []
    public_url = ""
    prev_url = ""
    directory_visible: bool | None = None

    if kind == "page":
        public_url = absolute(obj.path, request)
        prev_url = absolute(page_preview_url(obj), request)
        if not getattr(obj, "active", True):
            reasons.append({
                "code": "inactive_entity",
                "message": "Страница деактивирована в EDW (active=False) — публичный URL возвращает HTTP 404.",
            })
        if not getattr(obj, "is_published", False):
            reasons.append({
                "code": "unpublished_draft",
                "message": "Страница сохранена как черновик (is_published=False, например из-за политики draft_only) — публичный URL возвращает HTTP 404.",
            })
        if not getattr(obj, "in_navigation", True) and not getattr(obj, "is_home", False):
            notes.append("Страница скрыта из главного меню (in_navigation=False), но доступна по прямой ссылке при публикации.")

    elif kind == "person":
        public_url = absolute(obj.get_detail_url(), request)
        prev_url = absolute(person_preview_url(obj), request)
        if getattr(obj, "is_anonymous", False) or getattr(obj, "is_service_agent", False):
            reasons.append({
                "code": "service_or_anonymous_person",
                "message": "Сервисная или анонимная учётная запись персоны скрыта из публичного роутера CV (HTTP 404).",
            })
        if not getattr(obj, "active", True):
            reasons.append({
                "code": "inactive_entity",
                "message": "Профиль деактивирован в EDW (active=False) — публичный URL возвращает HTTP 404.",
            })
        if not getattr(obj, "slug", ""):
            reasons.append({
                "code": "missing_slug",
                "message": "У персоны не задан slug — публичная страница CV недоступна (HTTP 404).",
            })
        if not getattr(obj, "is_published", False):
            reasons.append({
                "code": "unpublished_draft",
                "message": "Профиль CV находится в черновиках (is_published=False, например отложен политикой draft_only) — публичный URL возвращает HTTP 404.",
            })
        if check_db and getattr(obj, "pk", None):
            has_group = obj.terms.filter(active=True, path__startswith="person-group/").exists()
            directory_visible = (len(reasons) == 0) and has_group
            if len(reasons) == 0 and not has_group:
                notes.append(
                    "Страница CV открывается по прямой ссылке (HTTP 200), но у персоны нет термина из ветки person-group/* "
                    "(например 'team'), поэтому карточка не отображается в общей витрине команды."
                )

    else:  # publication
        public_url = absolute(obj.get_detail_url(), request)
        prev_url = absolute(preview_url(obj), request)
        if not getattr(obj, "active", True):
            reasons.append({
                "code": "inactive_entity",
                "message": "Публикация деактивирована в EDW (active=False) — публичный URL возвращает HTTP 404.",
            })
        st = str(getattr(obj, "status", "") or "")
        if st != "published":
            reasons.append({
                "code": f"fsm_status_{st or 'unknown'}",
                "message": f"Статус публикации в конвейере FSM — '{st}' (не 'published'), поэтому публичный URL возвращает HTTP 404.",
            })
        pub_at = getattr(obj, "publish_at", None)
        if pub_at is not None and pub_at > now:
            reasons.append({
                "code": "scheduled_in_future",
                "message": f"Отложенный выход: время publish_at ({pub_at.isoformat()}) ещё не наступило — до него публичный URL возвращает HTTP 404.",
            })
        unpub_at = getattr(obj, "unpublish_at", None)
        if unpub_at is not None and unpub_at <= now:
            reasons.append({
                "code": "expired_unpublish_at",
                "message": f"Срок публикации истёк (unpublish_at={unpub_at.isoformat()}) — публичный URL возвращает HTTP 404.",
            })

    has_staged = False
    staged_rev_id = None
    staged_prev_url = None
    if check_db and getattr(obj, "pk", None):
        Rev = revisions.revision_model()
        if Rev is not None:
            srev = (
                Rev.objects.filter(entity_id=obj.pk, state="staged")
                .order_by("-revision_number", "-id")
                .first()
            )
            if srev is not None:
                has_staged = True
                staged_rev_id = srev.pk
                staged_prev_url = revisions.serialize_revision(srev, request).get("preview_url")

    is_reachable = len(reasons) == 0
    http_status = 200 if is_reachable else 404
    if not is_reachable:
        rec_url = staged_prev_url or prev_url
        reason_txt = " ".join(r["message"] for r in reasons)
        summary = f"HTTP 404 для анонимных посетителей: {reason_txt} Для проверки передайте пользователю подписанный preview_url."
    elif has_staged:
        rec_url = staged_prev_url or prev_url
        summary = (
            f"HTTP 200 OK (опубликована предыдущая версия), но последние правки ожидают утверждения в теневой ревизии "
            f"#{staged_rev_id} (draft_only) — для приёмки новых правок используйте preview_url ревизии."
        )
    else:
        rec_url = public_url
        summary = "HTTP 200 OK — материал опубликован и открывается для анонимных посетителей."
        if notes:
            summary += " " + " ".join(notes)

    out: dict[str, Any] = {
        "is_publicly_reachable": is_reachable,
        "anonymous_http_status": http_status,
        "public_url": public_url,
        "preview_url": prev_url,
        "recommended_share_url": rec_url,
        "has_pending_staged_revision": has_staged,
        "pending_staged_revision_id": staged_rev_id,
        "staged_preview_url": staged_prev_url,
        "reasons": reasons,
        "notes": notes,
        "summary": summary,
    }
    if directory_visible is not None:
        out["directory_visible"] = directory_visible
    return out


def _serialize_pub(pub, request: HttpRequest, include_blocks: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": pub.pk,
        "title": pub.title,
        "subtitle": pub.subtitle,
        "lead": pub.lead,
        "status": pub.status,
        "is_live": pub.is_live(),
        "section_path": pub.section_path or "/",
        "url": absolute(pub.get_detail_url(), request),
        "markdown_url": absolute(pub.get_markdown_url(), request),
        "preview_url": absolute(preview_url(pub), request),
        "effective_layout": pub.effective_layout or conf.get("DEFAULT_LAYOUT"),
        "layout_key": pub.layout_key,
        "pinned_layout": pub.pinned_layout,
        "seo_title": pub.seo_title,
        "meta_description": pub.meta_description,
        "no_index": pub.no_index,
        "pinned": pub.pinned,
        "tags": list(pub.tags or []),
        "geo_summary": pub.geo_summary,
        "key_facts": pub.key_facts,
        "erid": pub.erid,
        "redirect_url": pub.get_redirect_url() if hasattr(pub, "get_redirect_url") else "",
        "origin_source": pub.origin_source,
        "published_at": pub.published_at.isoformat() if pub.published_at else None,
        "publish_at": pub.publish_at.isoformat() if pub.publish_at else None,
        "unpublish_at": pub.unpublish_at.isoformat() if pub.unpublish_at else None,
        "archived_at": pub.archived_at.isoformat() if pub.archived_at else None,
        "og_image_url": absolute(pub.og_image_path, request) if pub.og_image_path else None,
        "updated_at": pub.updated_at.isoformat() if pub.updated_at else None,
        "terms": list(pub.terms.values("id", "slug", "name", "path")),
        "available_transitions": editorial.available_transitions(pub, request.user, via="mcp"),
        "mcp_publish_policy": editorial.effective_mcp_publish_policy(request.user),
        "public_reachability": diagnose_public_reachability("publication", pub, request, check_db=include_blocks),
    }
    if include_blocks:
        Block = _model("BLOCK_MODEL")
        data["blocks"] = [
            {
                "id": b.pk,
                "position": b.position,
                "block_type": b.block_type,
                "data": b.data,
                "skip_routing": b.skip_routing,
            }
            for b in Block.objects.filter(entity_id=pub.pk).order_by("position", "id")
        ]
    return data


@editorial_api(roles.JOURNALIST)
@require_GET
def list_publications(request: HttpRequest) -> JsonResponse:
    Pub = _model("PUBLICATION_MODEL")
    qs = Pub.objects.all().order_by("-created_at", "-id")
    status = request.GET.get("status", "").strip()
    if status:
        qs = qs.filter(status=status)
    section = request.GET.get("section_path", "").strip()
    if section:
        qs = qs.filter(section_path=section)
    term_slug = request.GET.get("term", "").strip()
    if term_slug:
        qs = qs.filter(terms__slug=term_slug).distinct()
    search = request.GET.get("search", "").strip()
    if search:
        qs = qs.filter(Q(title__icontains=search) | Q(subtitle__icontains=search) | Q(lead__icontains=search))
    total = qs.count()
    limit = max(1, min(int(request.GET.get("limit") or 25), 100))
    offset = max(0, int(request.GET.get("offset") or 0))
    items = [_serialize_pub(p, request, include_blocks=False) for p in qs[offset: offset + limit]]
    return _json_ok({"count": total, "limit": limit, "offset": offset, "results": items})


@editorial_api(roles.JOURNALIST)
@require_GET
def get_publication(request: HttpRequest, pk: int) -> JsonResponse:
    Pub = _model("PUBLICATION_MODEL")
    pub = get_object_or_404(Pub, pk=pk)
    return _json_ok({"publication": _serialize_pub(pub, request, include_blocks=True)})


@editorial_api(roles.JOURNALIST)
@require_POST
def analyze_draft(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    target_id = (
        body.get("publication_id")
        or body.get("person_id")
        or body.get("page_id")
        or body.get("layout_id")
        or body.get("entity_id")
    )
    if target_id:
        from edw.models.entity import EntityModel

        base_ent = get_object_or_404(EntityModel, pk=int(target_id))
        ent = base_ent.get_real_instance() if hasattr(base_ent, "get_real_instance") else base_ent
        report = ai_service.analyze_entity(ent, record_trace=bool(body.get("record_trace", True)))
        if body.get("apply"):
            applied = ai_service.apply_analysis(ent, report)
            report["applied_term_ids"] = applied
        return _json_ok({"report": report})

    raw_blocks = body.get("blocks") or []
    validated_blocks: list[dict[str, Any]] = []
    for b in raw_blocks:
        if not isinstance(b, dict):
            continue
        btype = str(b.get("block_type") or "rich_text")
        bdata = block_registry.validate(btype, b.get("data") or {})
        validated_blocks.append({
            "block_type": btype,
            "data": bdata,
            "skip_routing": bool(b.get("skip_routing", False)),
        })
    draft_payload = {**body, "blocks": validated_blocks}
    report = ai_service.analyze_draft_payload(draft_payload, entity=None, record_trace=False)
    return _json_ok({"report": report})


def _resolve_term_ids(refs: list[Any]) -> list[int]:
    if not refs:
        return []
    from edw.models.term import TermModel

    ids: set[int] = set()
    slugs: list[str] = []
    paths: list[str] = []
    for r in refs:
        if isinstance(r, int) or (isinstance(r, str) and r.isdigit()):
            ids.add(int(r))
        elif isinstance(r, str):
            if "/" in r:
                paths.append(r.strip("/"))
            else:
                slugs.append(r.strip())
    if slugs:
        ids.update(TermModel.objects.filter(slug__in=slugs).values_list("id", flat=True))
    if paths:
        ids.update(TermModel.objects.filter(path__in=paths).values_list("id", flat=True))
    return sorted(ids)


def _replace_blocks(entity_id: int, blocks_payload: list[dict[str, Any]]) -> int:
    Block = _model("BLOCK_MODEL")
    validated = []
    for idx, item in enumerate(blocks_payload):
        btype = str(item.get("block_type") or "rich_text")
        bdata = block_registry.validate(btype, item.get("data") or {})
        validated.append(
            Block(
                entity_id=entity_id,
                position=int(item.get("position", idx)),
                block_type=btype,
                data=bdata,
                skip_routing=bool(item.get("skip_routing", False)),
            )
        )
    Block.objects.filter(entity_id=entity_id).delete()
    if validated:
        Block.objects.bulk_create(validated)
    return len(validated)


@editorial_api(roles.JOURNALIST)
@require_POST
def upsert_publication(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    Pub = _model("PUBLICATION_MODEL")
    pk = body.get("id") or body.get("publication_id")
    created = False
    applied_rev = None
    try:
        with transaction.atomic():
            if pk:
                pub = get_object_or_404(Pub, pk=int(pk))
                if not editorial.can_edit(pub, request.user, via="mcp"):
                    if body.get("stage_revision") and revisions.revision_model() is not None:
                        snap = revisions.working_snapshot_for_staging(pub)
                        for f in (
                            "title", "subtitle", "lead", "geo_summary", "section_path",
                            "pinned_layout", "seo_title", "meta_description", "erid", "no_index", "pinned",
                        ):
                            if f in body:
                                val = body[f]
                                if f == "section_path" and val:
                                    val = "/" + str(val).strip("/") + "/"
                                    if val == "//":
                                        val = "/"
                                snap["fields"][f] = val
                        if "redirect_url" in body:
                            snap["fields"]["redirect_url"] = Pub.normalize_redirect_url(
                                str(body.get("redirect_url") or ""), strict=True
                            )
                        if "tags" in body and isinstance(body["tags"], list):
                            snap["fields"]["tags"] = [str(t).strip() for t in body["tags"] if str(t).strip()]
                        if "key_facts" in body and isinstance(body["key_facts"], list):
                            snap["fields"]["key_facts"] = body["key_facts"]
                        if "blocks" in body and isinstance(body["blocks"], list):
                            snap["blocks"] = body["blocks"]
                        if "terms" in body and isinstance(body["terms"], list):
                            tids = _resolve_term_ids(body["terms"])
                            snap["term_ids"] = tids if body.get("replace_terms") else sorted(set(snap["term_ids"]) | set(tids))
                        srev = revisions.stage_revision(
                            pub, snap, user=request.user, via="mcp", operation="upsert",
                            comment=str(body.get("comment") or "Теневая ревизия публикации (draft_only)"),
                        )
                        return _json_ok({
                            "created": False,
                            "staged": True,
                            "mcp_publish_policy": editorial.effective_mcp_publish_policy(request.user),
                            "publish_deferred_by_policy": "draft_only",
                            "revision": revisions.serialize_revision(srev, request),
                            "publication": _serialize_pub(pub, request, include_blocks=True),
                        }, status=202)
                    return _json_error(
                        "Редактирование опубликованных материалов запрещено текущей политикой MCP (draft_only). "
                        "Передайте stage_revision=true для создания теневой ревизии с предпросмотром.",
                        status=403,
                    )
                revisions.ensure_baseline_revision(pub, user=request.user)
                prev_snap = revisions.capture_snapshot(pub)
            else:
                title = str(body.get("title") or "").strip()
                if not title:
                    return _json_error("Поле 'title' обязательно при создании публикации.")
                pub = Pub(title=title, origin_source=str(body.get("origin_source") or "mcp"))
                created = True
                prev_snap = None

            editable = (
                "title", "subtitle", "lead", "geo_summary", "section_path",
                "pinned_layout", "seo_title", "meta_description", "erid", "no_index", "pinned",
            )
            changed = {}
            for field in editable:
                if field in body:
                    val = body[field]
                    if field == "section_path" and val:
                        val = "/" + str(val).strip("/") + "/"
                        if val == "//":
                            val = "/"
                    setattr(pub, field, val)
                    changed[field] = val
            if "tags" in body and isinstance(body["tags"], list):
                pub.tags = [str(t).strip() for t in body["tags"] if str(t).strip()]
                changed["tags"] = pub.tags
            if "key_facts" in body and isinstance(body["key_facts"], list):
                pub.key_facts = body["key_facts"]
                changed["key_facts"] = len(pub.key_facts)
            for dt_field in ("publish_at", "unpublish_at"):
                if dt_field in body:
                    raw_dt = body[dt_field]
                    if raw_dt in (None, ""):
                        setattr(pub, dt_field, None)
                    else:
                        parsed_dt = parse_datetime(str(raw_dt))
                        if parsed_dt is None:
                            raise ValueError(f"Некорректный ISO-8601 формат даты в '{dt_field}'.")
                        if timezone.is_naive(parsed_dt):
                            parsed_dt = timezone.make_aware(parsed_dt)
                        setattr(pub, dt_field, parsed_dt)
                    changed[dt_field] = str(raw_dt or "")

            pub.full_clean()
            pub.save()

            if "redirect_url" in body and hasattr(pub, "set_redirect_url"):
                changed["redirect_url"] = pub.set_redirect_url(str(body.get("redirect_url") or ""))

            if "blocks" in body and isinstance(body["blocks"], list):
                changed["blocks_count"] = _replace_blocks(pub.pk, body["blocks"])

            if "terms" in body and isinstance(body["terms"], list):
                tids = _resolve_term_ids(body["terms"])
                if body.get("replace_terms"):
                    pub.terms.set(tids)
                elif tids:
                    pub.terms.add(*tids)
                changed["term_ids"] = tids

            if created:
                editorial.assign_author_on_create(pub, request.user)
            editorial.log_event(
                pub, request.user, "create" if created else "update",
                "" if created else pub.status, pub.status,
                comment=str(body.get("comment") or ""), via=str(body.get("via") or "mcp"),
                changed_fields=changed,
            )
            applied_rev = revisions.record_applied_revision(
                pub, user=request.user, via=str(body.get("via") or "mcp"),
                operation="create" if created else "upsert",
                comment=str(body.get("comment") or ""), prev_snapshot=prev_snap, supersede_staged=True,
            )
    except ValidationError as exc:
        return _json_error(f"Ошибка валидации: {exc}", status=400)
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    analysis = None
    if body.get("auto_analyze", True):
        analysis = ai_service.analyze_entity(pub)
        ai_service.apply_analysis(pub, analysis)
        pub.refresh_from_db()

    policy = editorial.effective_mcp_publish_policy(request.user)
    publish_deferred = None
    if body.get("publish"):
        if policy == "allow_publish":
            if pub.status != "published":
                editorial.run_transition(
                    pub, "publish", request.user,
                    comment=str(body.get("comment") or "Опубликовано напрямую через MCP (allow_publish)"),
                    via="mcp",
                )
                pub.refresh_from_db()
        else:
            publish_deferred = "draft_only"
            if pub.status == "draft" and roles.has_role(request.user, roles.JOURNALIST):
                editorial.run_transition(pub, "send_to_editing", request.user, via="mcp")
                if roles.has_role(request.user, roles.EDITOR):
                    editorial.run_transition(pub, "send_to_approval", request.user, via="mcp")
                pub.refresh_from_db()

    ensure_og_cover(pub)
    invalidate_entity(pub)
    from ..crosspost.outbox import schedule_outbound_sync

    schedule_outbound_sync(pub)
    return _json_ok({
        "created": created,
        "staged": False,
        "revision_id": applied_rev.pk if applied_rev is not None else None,
        "mcp_publish_policy": policy,
        "publish_deferred_by_policy": publish_deferred,
        "publication": _serialize_pub(pub, request, include_blocks=True),
        "analysis": analysis,
    }, status=201 if created else 200)


def _serialize_page(page, request: HttpRequest, include_blocks: bool = False) -> dict[str, Any]:
    manual_og = ""
    if getattr(page, "og_image_id", None) and getattr(page, "og_image", None):
        try:
            manual_og = page.og_image.url
        except Exception:
            manual_og = ""
    effective_page_og = manual_og or getattr(page, "og_image_path", "") or ""
    data: dict[str, Any] = {
        "id": page.pk,
        "title": page.title,
        "menu_title": page.menu_title,
        "slug": page.slug,
        "parent_id": page.parent_id,
        "path": page.path,
        "url": absolute(page.path, request),
        "preview_url": absolute(page_preview_url(page), request),
        "markdown_url": absolute(f"{page.path}index.md", request),
        "og_image_file_id": getattr(page, "og_image_id", None),
        "og_image_url": absolute(effective_page_og, request) if effective_page_og else None,
        "position": page.position,
        "in_navigation": page.in_navigation,
        "in_sitemaps": page.in_sitemaps,
        "is_published": page.is_published,
        "no_index": page.no_index,
        "active": page.active,
        "lead": page.lead,
        "geo_summary": page.geo_summary,
        "key_facts": page.key_facts,
        "seo_title": page.seo_title,
        "meta_description": page.meta_description,
        "meta_keywords": page.meta_keywords,
        "layout_key": page.layout_key,
        "terms": list(page.terms.values("id", "slug", "name", "path")),
        "mcp_publish_policy": editorial.effective_mcp_publish_policy(request.user),
        "public_reachability": diagnose_public_reachability("page", page, request, check_db=include_blocks),
    }
    if include_blocks:
        Block = _model("BLOCK_MODEL")
        data["blocks"] = [
            {
                "id": b.pk,
                "position": b.position,
                "block_type": b.block_type,
                "data": b.data,
                "skip_routing": b.skip_routing,
            }
            for b in Block.objects.filter(entity_id=page.pk).order_by("position", "id")
        ]
    return data


@editorial_api(roles.JOURNALIST)
@require_GET
def list_pages(request: HttpRequest) -> JsonResponse:
    Page = _model("PAGE_MODEL")
    qs = Page.objects.all().order_by("path", "id")
    search = (request.GET.get("search") or "").strip()
    if search:
        qs = qs.filter(Q(title__icontains=search) | Q(path__icontains=search) | Q(menu_title__icontains=search))
    items = [_serialize_page(p, request, include_blocks=False) for p in qs[:200]]
    return _json_ok({"count": len(items), "results": items})


@editorial_api(roles.JOURNALIST)
@require_GET
def get_page(request: HttpRequest) -> JsonResponse:
    Page = _model("PAGE_MODEL")
    raw_id = (request.GET.get("page_id") or request.GET.get("id") or "").strip()
    raw_path = (request.GET.get("path") or "").strip()
    if raw_id and raw_id.isdigit():
        page = get_object_or_404(Page, pk=int(raw_id))
    elif raw_path:
        norm_path = "/" if raw_path == "/" else "/" + raw_path.strip("/") + "/"
        page = get_object_or_404(Page, path=norm_path)
    else:
        return _json_error("Укажите 'page_id' или 'path' страницы (например '/').", status=400)
    return _json_ok({"page": _serialize_page(page, request, include_blocks=True)})


@editorial_api(roles.EDITOR)
@require_POST
def upsert_page(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    Page = _model("PAGE_MODEL")
    pk = body.get("id") or body.get("page_id")
    path = body.get("path")
    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct_publish = (policy == "allow_publish") or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
    created = False
    publish_deferred = None
    try:
        with transaction.atomic():
            if pk:
                page = get_object_or_404(Page, pk=int(pk))
            elif path:
                norm_path = "/" if path == "/" else "/" + str(path).strip("/") + "/"
                page = Page.objects.filter(path=norm_path).first()
                if page is None:
                    page = Page(
                        path=norm_path,
                        slug=norm_path.strip("/").split("/")[-1] if norm_path != "/" else "",
                        is_published=False,
                    )
                    created = True
            else:
                return _json_error("Укажите 'id' или 'path' страницы.")

            if not created and page.is_published and not can_direct_publish:
                if body.get("stage_revision") and revisions.revision_model() is not None:
                    snap = revisions.working_snapshot_for_staging(page)
                    for field in (
                        "title", "menu_title", "lead", "geo_summary", "slug", "layout_key",
                        "in_navigation", "in_sitemaps", "position",
                        "seo_title", "meta_description", "meta_keywords", "no_index",
                    ):
                        if field in body:
                            snap["fields"][field] = body[field]
                    if "parent_id" in body:
                        snap["fields"]["parent_id"] = body["parent_id"]
                    if "key_facts" in body and isinstance(body["key_facts"], list):
                        snap["fields"]["key_facts"] = body["key_facts"]
                    if "blocks" in body and isinstance(body["blocks"], list):
                        snap["blocks"] = body["blocks"]
                    if "terms" in body and isinstance(body["terms"], list):
                        tids = _resolve_term_ids(body["terms"])
                        snap["term_ids"] = tids if body.get("replace_terms") else sorted(set(snap["term_ids"]) | set(tids))
                    srev = revisions.stage_revision(
                        page, snap, user=request.user, via="mcp", operation="upsert",
                        comment=str(body.get("comment") or "Теневая ревизия страницы (draft_only)"),
                    )
                    return _json_ok({
                        "created": False,
                        "staged": True,
                        "mcp_publish_policy": policy,
                        "publish_deferred_by_policy": "draft_only",
                        "revision": revisions.serialize_revision(srev, request),
                        "page": _serialize_page(page, request, include_blocks=True),
                    }, status=202)
                return _json_error(
                    "Политика MCP draft_only запрещает прямое изменение опубликованной страницы. "
                    "Передайте stage_revision=true для создания теневой ревизии с предпросмотром.",
                    status=403,
                )

            prev_page_snap = None
            if not created:
                revisions.ensure_baseline_revision(page, user=request.user)
                prev_page_snap = revisions.capture_snapshot(page)

            for field in (
                "title", "menu_title", "lead", "geo_summary", "slug", "layout_key",
                "in_navigation", "in_sitemaps", "position",
                "seo_title", "meta_description", "meta_keywords", "no_index",
            ):
                if field in body:
                    setattr(page, field, body[field])
            if "is_published" in body or "publish" in body:
                wants_pub = body.get("is_published") if "is_published" in body else body.get("publish")
                if bool(wants_pub):
                    if can_direct_publish:
                        page.is_published = True
                    else:
                        page.is_published = False
                        publish_deferred = "draft_only"
                else:
                    page.is_published = False
            if "parent_id" in body:
                page.parent_id = body["parent_id"]
            if "og_image_file_id" in body:
                page.og_image_id = int(body["og_image_file_id"]) if body["og_image_file_id"] else None
            if "key_facts" in body and isinstance(body["key_facts"], list):
                page.key_facts = body["key_facts"]

            page.save()
            if "blocks" in body and isinstance(body["blocks"], list):
                _replace_blocks(page.pk, body["blocks"])
            if "terms" in body and isinstance(body["terms"], list):
                tids = _resolve_term_ids(body["terms"])
                if body.get("replace_terms"):
                    page.terms.set(tids)
                elif tids:
                    page.terms.add(*tids)
            editorial.log_event(
                page, request.user, "create" if created else "update",
                "page", "published" if page.is_published else "draft",
                comment=str(body.get("comment") or ""), via=str(body.get("via") or "mcp"),
                changed_fields={"path": page.path, "is_published": page.is_published, "blocks_updated": "blocks" in body},
            )
            page_rev = revisions.record_applied_revision(
                page, user=request.user, via=str(body.get("via") or "mcp"),
                operation="create" if created else "upsert",
                comment=str(body.get("comment") or ""), prev_snapshot=prev_page_snap, supersede_staged=True,
            )
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)

    ensure_page_og_cover(page)
    invalidate_entity(page)
    return _json_ok({
        "created": created,
        "staged": False,
        "revision_id": page_rev.pk if page_rev is not None else None,
        "mcp_publish_policy": policy,
        "publish_deferred_by_policy": publish_deferred,
        "page": _serialize_page(page, request, include_blocks=True),
    }, status=201 if created else 200)


@editorial_api(roles.JOURNALIST)
@require_POST
def attach_media(request: HttpRequest) -> JsonResponse:
    import hashlib
    import io

    from django.core.cache import cache
    from filer.models import File as FilerFile, Folder, Image as FilerImage

    from ..media_intake import (
        STREAM_CHUNK_BYTES,
        MediaIntakeError,
        sanitize_filename_for_format,
        sniff_and_validate_media,
        storage_safe_ascii_filename,
    )

    ctype = (request.content_type or "").lower()
    is_multipart = ctype.startswith("multipart/form-data")

    if is_multipart:
        post = request.POST
        uploaded_file = request.FILES.get("file")
        b64 = None
        existing_fid = post.get("file_id") or None
        filename = str(post.get("filename") or "").strip()
        requested_kind = str(post.get("kind") or "").strip().lower()
        folder_name = str(post.get("folder") or "Редакция").strip() or "Редакция"
        title = str(post.get("title") or "").strip()
        description = str(post.get("description") or "").strip()
        alt = str(post.get("alt") or "").strip()
        caption = str(post.get("caption") or "").strip()
        entity_id = post.get("entity_id") or None
        focal_x = post.get("focal_x") if post.get("focal_x") not in (None, "") else None
        focal_y = post.get("focal_y") if post.get("focal_y") not in (None, "") else None
        claimed_sha256 = str(post.get("client_sha256") or "").strip().lower()
    else:
        try:
            body = _parse_json(request)
        except ValueError as exc:
            return _json_error(str(exc))
        uploaded_file = None
        b64 = body.get("content_base64")
        existing_fid = body.get("file_id")
        filename = str(body.get("filename") or "").strip()
        requested_kind = str(body.get("kind") or "").strip().lower()
        folder_name = str(body.get("folder") or "Редакция").strip() or "Редакция"
        title = str(body.get("title") or "").strip()
        description = str(body.get("description") or "").strip()
        alt = str(body.get("alt") or "").strip()
        caption = str(body.get("caption") or "").strip()
        entity_id = body.get("entity_id")
        focal_x = body.get("focal_x")
        focal_y = body.get("focal_y")
        claimed_sha256 = str(body.get("client_sha256") or "").strip().lower()

    def _apply_focal_to_filer_image(img_obj, fx_raw, fy_raw) -> str:
        if fx_raw is None and fy_raw is None:
            return getattr(img_obj, "subject_location", "") or ""
        fx = max(0.0, min(1.0, float(fx_raw if fx_raw is not None else 0.5)))
        fy = max(0.0, min(1.0, float(fy_raw if fy_raw is not None else 0.35)))
        w = int(getattr(img_obj, "_width", 0) or 0)
        h = int(getattr(img_obj, "_height", 0) or 0)
        if (w <= 0 or h <= 0) and getattr(img_obj, "file", None):
            try:
                from PIL import Image as PilImage

                with PilImage.open(img_obj.file.path) as pim:
                    w, h = pim.size
            except Exception:
                w, h = 1000, 1000
        if w > 0 and h > 0:
            loc = f"{round(fx * w)},{round(fy * h)}"
        else:
            loc = f"{fx:.3f},{fy:.3f}"
        img_obj.subject_location = loc
        img_obj.save(update_fields=["subject_location"])
        return loc

    def _link_entity_if_requested(filer_obj, *, is_img: bool, log_comment: str) -> None:
        if not entity_id:
            return
        from edw.models.entity import EntityModel
        from edw.models.related.entity_file import EntityFileModel
        from edw.models.related.entity_image import EntityImageModel

        if is_img:
            EntityImageModel.objects.get_or_create(entity_id=int(entity_id), image=filer_obj)
        else:
            EntityFileModel.objects.get_or_create(entity_id=int(entity_id), file=filer_obj)
        target_ent = EntityModel.objects.filter(pk=int(entity_id)).first()
        if target_ent is not None:
            editorial.log_event(
                target_ent,
                request.user,
                "attach_media",
                "",
                "attached",
                comment=log_comment[:240],
                via="mcp",
                changed_fields={"file_id": filer_obj.pk, "filename": filer_obj.original_filename},
            )

    def _filer_file_exists_on_disk(filer_obj) -> bool:
        f_field = getattr(filer_obj, "file", None)
        if not f_field or not getattr(f_field, "name", ""):
            return False
        try:
            return bool(f_field.storage.exists(f_field.name))
        except Exception:
            return False

    # 1. Updating focal_x / focal_y on an already-uploaded FilerImage without re-uploading bytes
    if existing_fid and uploaded_file is None and not b64:
        img_existing = get_object_or_404(FilerImage, pk=int(existing_fid))
        loc = _apply_focal_to_filer_image(img_existing, focal_x, focal_y)
        return _json_ok({
            "status": "updated",
            "reused": True,
            "file_id": img_existing.pk,
            "kind": "image",
            "filename": img_existing.original_filename,
            "size": int(img_existing.size or 0),
            "width": int(getattr(img_existing, "_width", 0) or 0),
            "height": int(getattr(img_existing, "_height", 0) or 0),
            "sha1": img_existing.sha1,
            "subject_location": loc,
            "url": absolute(img_existing.url, request) if getattr(img_existing, "url", "") else "",
        }, status=200)

    # 2. Validate incoming stream (multipart) or base64 buffer (JSON)
    raw_bytes: bytes | None = None
    if uploaded_file is not None:
        if not filename:
            filename = str(getattr(uploaded_file, "name", "") or "").strip()
        raw_size = int(getattr(uploaded_file, "size", 0) or 0)
        uploaded_file.seek(0)
        head = uploaded_file.read(64)
        uploaded_file.seek(0)
        try:
            detected = sniff_and_validate_media(
                head,
                raw_size,
                filename=filename,
                requested_kind=requested_kind,
                zip_source=uploaded_file,
            )
        except MediaIntakeError as exc:
            return _json_error(str(exc), status=400)

        sha256_h = hashlib.sha256()
        sha1_h = hashlib.sha1()
        uploaded_file.seek(0)
        for chunk in uploaded_file.chunks(STREAM_CHUNK_BYTES):
            sha256_h.update(chunk)
            sha1_h.update(chunk)
        uploaded_file.seek(0)
        actual_sha256 = sha256_h.hexdigest()
        actual_sha1 = sha1_h.hexdigest()
    else:
        if not filename or not b64:
            return _json_error(
                "Обязательны 'file' (multipart/form-data) либо 'filename' и 'content_base64' "
                "(либо 'file_id' + 'focal_x'/'focal_y')."
            )
        try:
            raw_bytes = base64.b64decode(b64)
        except binascii.Error:
            return _json_error("Некорректный base64 в 'content_base64'.")
        raw_size = len(raw_bytes)
        try:
            detected = sniff_and_validate_media(
                raw_bytes[:64],
                raw_size,
                filename=filename,
                requested_kind=requested_kind,
                zip_source=io.BytesIO(raw_bytes),
            )
        except MediaIntakeError as exc:
            return _json_error(str(exc), status=400)
        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        actual_sha1 = hashlib.sha1(raw_bytes).hexdigest()

    if claimed_sha256 and claimed_sha256 != actual_sha256:
        return _json_error(
            "Контрольная сумма 'client_sha256' не совпадает с фактически полученными байтами файла.",
            status=400,
        )

    filename = sanitize_filename_for_format(
        filename,
        detected["format"],
        detected["ext"],
        strip_batch_prefix=False,
    )
    media_kind = detected["kind"]  # "image" | "file" | "video"
    is_image = media_kind == "image"

    folder, _ = Folder.objects.get_or_create(name=folder_name, parent=None)
    Model = FilerImage if is_image else FilerFile
    idem_cache_key = f"edwpub:media_idem:v1:{folder.pk}:{actual_sha256}"

    # 3. Server-side idempotency when client_sha256 is supplied (prevents duplicate Filer objects on retry)
    if claimed_sha256:
        existing_obj = None
        cached_pk = cache.get(idem_cache_key)
        if cached_pk:
            existing_obj = Model.objects.filter(pk=int(cached_pk), folder=folder).first()
        if existing_obj is None:
            existing_obj = Model.objects.filter(folder=folder, sha1=actual_sha1).order_by("-id").first()
            if existing_obj is not None and not is_image and FilerImage.objects.filter(pk=existing_obj.pk).exists():
                existing_obj = None
        if existing_obj is not None and _filer_file_exists_on_disk(existing_obj):
            cache.set(idem_cache_key, existing_obj.pk, 7 * 24 * 3600)
            subj_loc_existing = getattr(existing_obj, "subject_location", "") or ""
            if is_image and (focal_x is not None or focal_y is not None):
                subj_loc_existing = _apply_focal_to_filer_image(existing_obj, focal_x, focal_y)
            _link_entity_if_requested(
                existing_obj,
                is_img=is_image,
                log_comment=description or title or existing_obj.original_filename or filename,
            )
            reused_payload: dict[str, Any] = {
                "status": "reused",
                "reused": True,
                "file_id": existing_obj.pk,
                "kind": media_kind,
                "filename": existing_obj.original_filename,
                "size": int(existing_obj.size or raw_size),
                "sha1": existing_obj.sha1,
                "client_sha256": actual_sha256,
                "subject_location": subj_loc_existing,
                "url": absolute(existing_obj.url, request) if getattr(existing_obj, "url", "") else "",
            }
            if is_image:
                reused_payload["width"] = int(getattr(existing_obj, "_width", 0) or 0)
                reused_payload["height"] = int(getattr(existing_obj, "_height", 0) or 0)
            return _json_ok(reused_payload, status=200)

    # 4. Materialize image (with WebP auto-optimization for heavy rasters) or stream file/video untouched
    img_w = 0
    img_h = 0
    if is_image:
        if raw_bytes is None and uploaded_file is not None:
            uploaded_file.seek(0)
            raw_bytes = uploaded_file.read()
        assert raw_bytes is not None
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext in {"png", "jpg", "jpeg", "bmp", "tiff", "tif"} and len(raw_bytes) > 200 * 1024:
            try:
                from PIL import Image as PilImage, ImageOps as PilImageOps

                with PilImage.open(io.BytesIO(raw_bytes)) as pil_in:
                    im = PilImageOps.exif_transpose(pil_in)
                    has_alpha = (
                        (im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 255)
                        or (im.mode == "P" and "transparency" in im.info)
                    )
                    w, h = im.size
                    if max(w, h) > 1600:
                        im.thumbnail((1600, 1600), PilImage.Resampling.LANCZOS)
                    im = im.convert("RGBA" if has_alpha else "RGB")
                    out_buf = io.BytesIO()
                    im.save(out_buf, format="WEBP", quality=86, method=6)
                    webp_bytes = out_buf.getvalue()
                    if len(webp_bytes) < len(raw_bytes):
                        raw_bytes = webp_bytes
                        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
                        filename = f"{stem}.webp"
            except Exception:
                pass
        try:
            from PIL import Image as PilImage

            with PilImage.open(io.BytesIO(raw_bytes)) as pim_dim:
                img_w, img_h = pim_dim.size
        except Exception:
            img_w, img_h = 0, 0
        final_size = len(raw_bytes)
    else:
        final_size = raw_size

    obj = Model(
        folder=folder,
        original_filename=filename,
        name=title or filename,
        description=description,
        owner=request.user,
        is_public=True,
    )
    if is_image and hasattr(obj, "default_alt_text"):
        obj.default_alt_text = alt or title
        obj.default_caption = caption

    storage_filename = storage_safe_ascii_filename(filename)
    if is_image:
        assert raw_bytes is not None
        obj.file.save(storage_filename, ContentFile(raw_bytes), save=True)
    elif uploaded_file is not None:
        uploaded_file.seek(0)
        uploaded_file.name = storage_filename
        obj.file.save(storage_filename, uploaded_file, save=True)
    else:
        assert raw_bytes is not None
        obj.file.save(storage_filename, ContentFile(raw_bytes), save=True)
    fix_fields: list[str] = []
    if obj.original_filename != filename:
        obj.original_filename = filename
        fix_fields.append("original_filename")
    if not getattr(obj, "_file_size", None) and final_size > 0:
        obj._file_size = final_size
        fix_fields.append("_file_size")
    if not getattr(obj, "sha1", "") and not is_image:
        obj.sha1 = actual_sha1
        fix_fields.append("sha1")
    if fix_fields:
        obj.save(update_fields=fix_fields)

    cache.set(idem_cache_key, obj.pk, 7 * 24 * 3600)

    subj_loc = ""
    if is_image and (focal_x is not None or focal_y is not None):
        subj_loc = _apply_focal_to_filer_image(obj, focal_x, focal_y)

    if entity_id:
        _link_entity_if_requested(obj, is_img=is_image, log_comment=description or title or filename)
    else:
        from django.contrib.admin.models import ADDITION

        client_node = editorial.extract_mcp_client(request)
        prefix = f"[MCP · {client_node}]" if client_node else "[MCP]"
        desc = (description or title or filename)[:240]
        editorial.record_admin_log_entry(
            obj,
            request.user,
            action_flag=ADDITION,
            message=f"{prefix} Загрузка медиафайла: {desc}",
        )

    out_payload: dict[str, Any] = {
        "status": "uploaded",
        "reused": False,
        "file_id": obj.pk,
        "kind": media_kind,
        "filename": obj.original_filename,
        "size": int(obj.size or final_size),
        "sha1": obj.sha1,
        "client_sha256": actual_sha256,
        "subject_location": subj_loc,
        "url": absolute(obj.url, request) if getattr(obj, "url", "") else "",
    }
    if is_image:
        out_payload["width"] = int(getattr(obj, "_width", 0) or img_w or 0)
        out_payload["height"] = int(getattr(obj, "_height", 0) or img_h or 0)
    return _json_ok(out_payload, status=201)


@editorial_api(roles.JOURNALIST)
@require_POST
def transition_publication(request: HttpRequest, pk: int) -> JsonResponse:
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    transition_name = str(body.get("transition") or "").strip()
    if not transition_name:
        return _json_error("Укажите 'transition' (например send_to_editing, send_to_approval, publish, archive).")
    Pub = _model("PUBLICATION_MODEL")
    pub = get_object_or_404(Pub, pk=pk)

    # Optional scheduled publish_at / unpublish_at update before transition
    schedule_updates: list[str] = []
    for dt_field in ("publish_at", "unpublish_at"):
        if dt_field in body:
            raw_dt = body[dt_field]
            if raw_dt in (None, ""):
                setattr(pub, dt_field, None)
            else:
                parsed_dt = parse_datetime(str(raw_dt))
                if parsed_dt is None:
                    return _json_error(f"Некорректный ISO-8601 формат в '{dt_field}'.", status=400)
                if timezone.is_naive(parsed_dt):
                    parsed_dt = timezone.make_aware(parsed_dt)
                setattr(pub, dt_field, parsed_dt)
            schedule_updates.append(dt_field)
    if schedule_updates:
        pub.save(update_fields=schedule_updates)

    if transition_name in ("archive", "unarchive"):
        mcp_allow = (
            editorial.effective_mcp_publish_policy(request.user) == "allow_publish"
            and roles.has_role(request.user, roles.EDITOR)
        )
        if not (roles.has_role(request.user, roles.EDITOR_IN_CHIEF) or mcp_allow):
            return _json_error("Архивация доступна только главному редактору или при политике allow_publish.", status=403)
        pub.archived_at = timezone.now() if transition_name == "archive" else None
        pub.save(update_fields=["archived_at"])
        editorial.log_event(
            pub, request.user, transition_name, pub.status, pub.status,
            comment=str(body.get("comment") or ""), via=str(body.get("via") or "mcp"),
        )
        invalidate_entity(pub)
        from ..crosspost.outbox import schedule_outbound_sync

        schedule_outbound_sync(pub)
        return _json_ok({"publication": _serialize_pub(pub, request, include_blocks=False)})

    try:
        editorial.run_transition(
            pub, transition_name, request.user,
            comment=str(body.get("comment") or ""), via=str(body.get("via") or "mcp"),
        )
    except PermissionDenied as exc:
        return _json_error(str(exc), status=403)
    except ValidationError as exc:
        return _json_error(str(exc), status=400)
    return _json_ok({"publication": _serialize_pub(pub, request, include_blocks=False)})


@editorial_api(roles.JOURNALIST)
@require_GET
def render_preview(request: HttpRequest, pk: int) -> JsonResponse:
    Pub = _model("PUBLICATION_MODEL")
    pub = get_object_or_404(Pub, pk=pk)
    blocks = load_blocks([pub.pk], live_only=False).get(pub.pk, [])
    shape = structural.shape_slugs(blocks, pub.lead)
    shape_ids = structural.shape_term_ids(shape)
    term_ids = sorted(set(pub.terms.values_list("id", flat=True)) | set(shape_ids))
    layouts = resolver.rank_layouts(term_ids, limit=3)
    return _json_ok({
        "publication_id": pub.pk,
        "title": pub.title,
        "status": pub.status,
        "preview_url": absolute(preview_url(pub), request),
        "live_url": absolute(pub.get_detail_url(), request),
        "markdown_url": absolute(pub.get_markdown_url(), request),
        "effective_layout": pub.effective_layout or conf.get("DEFAULT_LAYOUT"),
        "ranked_layouts": layouts,
        "blocks_count": len(blocks),
        "word_count": len(blocks_text(blocks).split()),
    })


@editorial_api(roles.JOURNALIST)
@require_GET
def geo_audit(request: HttpRequest) -> JsonResponse:
    Pub = _model("PUBLICATION_MODEL")
    Page = _model("PAGE_MODEL")
    Person = _model("PERSON_MODEL")
    pub_id = request.GET.get("publication_id")
    page_id = request.GET.get("page_id")
    person_id = request.GET.get("person_id")

    targets: list[tuple[str, Any]] = []
    if pub_id:
        targets.append(("publication", get_object_or_404(Pub, pk=int(pub_id))))
    elif page_id:
        targets.append(("page", get_object_or_404(Page, pk=int(page_id))))
    elif person_id and Person is not None:
        targets.append(("person", get_object_or_404(Person, pk=int(person_id))))
    else:
        for p in Page.objects.filter(active=True, is_published=True).order_by("path")[:4]:
            targets.append(("page", p))
        if Person is not None:
            for per in Person.objects.filter(active=True, is_published=True, is_anonymous=False, is_service_agent=False).exclude(slug="")[:4]:
                targets.append(("person", per))
        for p in Pub.objects.published().order_by("-published_at", "-id")[:4]:
            targets.append(("publication", p))

    bmap = load_blocks([obj.pk for _, obj in targets], live_only=False)
    items: list[dict[str, Any]] = []
    for kind, obj in targets:
        blocks = bmap.get(obj.pk, [])
        url = absolute(obj.get_detail_url() if kind in ("publication", "person") else obj.path, request)
        issues: list[str] = []
        score = 100
        if not (obj.meta_description or getattr(obj, "lead", "") or getattr(obj, "headline", "") or getattr(obj, "bio", "")):
            issues.append("Отсутствует meta_description / лид / биография.")
            score -= 20
        if not obj.geo_summary:
            issues.append("Не заполнена GEO-капсула («Кратко» — geo_summary).")
            score -= 15
        if not obj.key_facts:
            issues.append("Нет проверяемых ключевых фактов (key_facts).")
            score -= 10
        text = blocks_text(blocks)
        if kind == "publication" and len(text) < 250:
            issues.append("Короткий основной текст (< 250 символов).")
            score -= 15
        if kind == "publication":
            authors = related.authors(obj)
            graph_doc = jsonld.graph(
                jsonld.article(obj, url, authors=authors, image_url=_first_image_url(blocks),
                               about=_term_names(obj), request=request),
                jsonld.faq_page(blocks), jsonld.videos(blocks, request=request, page_url=url), request=request,
            )
        elif kind == "person":
            comp_names = [t.name for t in _person_competency_terms(obj)]
            graph_doc = jsonld.graph(
                jsonld.profile_page(obj, url, blocks=blocks, competencies=comp_names, request=request),
                jsonld.faq_page(blocks), jsonld.videos(blocks, request=request, page_url=url), request=request,
            )
        else:
            graph_doc = jsonld.graph(
                {"@type": "WebPage", "@id": url + "#webpage", "url": url, "name": obj.title},
                jsonld.faq_page(blocks), jsonld.videos(blocks, request=request, page_url=url), request=request,
            )
        md = geo.entity_markdown(obj, blocks, url)
        items.append({
            "kind": kind,
            "id": obj.pk,
            "title": obj.title,
            "url": url,
            "score": max(0, score),
            "jsonld_types": [n.get("@type") for n in graph_doc.get("@graph", [])],
            "markdown_chars": len(md),
            "issues": issues,
        })
    avg_score = round(sum(float(i["score"]) for i in items) / len(items), 1) if items else 100.0
    return _json_ok({
        "average_score": avg_score,
        "checked_count": len(items),
        "llms_txt_url": absolute("/llms.txt", request),
        "llms_full_txt_url": absolute("/llms-full.txt", request),
        "items": items,
    })


@editorial_api(roles.JOURNALIST)
@require_GET
def entity_ref_search(request: HttpRequest) -> JsonResponse:
    q = (request.GET.get("q") or "").strip()
    raw_excl = (request.GET.get("exclude_id") or "").strip()
    excl = int(raw_excl) if raw_excl.isdigit() else None
    limit = max(1, min(int(request.GET.get("limit") or 10), 25))
    results = related.search_entity_refs(q, exclude_pk=excl, limit=limit)
    return _json_ok({"count": len(results), "results": results})


@editorial_api(roles.JOURNALIST)
@require_GET
def telemetry(request: HttpRequest) -> JsonResponse:
    from ..telemetry import live_snapshot

    Rollup = _model("TELEMETRY_MODEL")
    rollups_count = Rollup.objects.count() if Rollup else 0
    return _json_ok({
        "rollups_in_db": rollups_count,
        "mcp_publish_policy": editorial.effective_mcp_publish_policy(request.user),
        "shadow_ai": ai_dataset.shadow_summary(),
        **live_snapshot(),
    })


def _serialize_person(person, request: HttpRequest, include_blocks: bool = False) -> dict[str, Any]:
    photo_url = ""
    avatar_url = ""
    if getattr(person, "photo_id", None) and getattr(person, "photo", None):
        try:
            avatar_rel = person_avatar_url(person, size=240)
            avatar_url = absolute(avatar_rel, request) if avatar_rel else ""
            photo_url = avatar_url or absolute(person.photo.url, request)
        except Exception:
            photo_url = ""
    md_rel = person.get_markdown_url()
    data: dict[str, Any] = {
        "id": person.pk,
        "name": person.name,
        "slug": person.slug,
        "section_path": person.effective_section_path,
        "position": person.position,
        "headline": person.headline,
        "experience_years": person.experience_years,
        "bio": person.bio,
        "geo_summary": person.geo_summary,
        "key_facts": person.key_facts,
        "photo_id": person.photo_id,
        "photo_url": photo_url,
        "is_published": person.is_published,
        "is_live": person.has_public_cv(),
        "active": person.active,
        "sort_order": person.sort_order,
        "layout_key": person.layout_key,
        "seo_title": person.seo_title,
        "meta_description": person.meta_description,
        "no_index": person.no_index,
        "url": absolute(person.get_detail_url(), request),
        "markdown_url": absolute(md_rel, request) if md_rel else "",
        "preview_url": absolute(person_preview_url(person), request),
        "terms": list(person.terms.values("id", "slug", "name", "path")),
        "mcp_publish_policy": editorial.effective_mcp_publish_policy(request.user),
        "public_reachability": diagnose_public_reachability("person", person, request, check_db=include_blocks),
    }
    if include_blocks:
        Block = _model("BLOCK_MODEL")
        data["blocks"] = [
            {
                "id": b.pk,
                "position": b.position,
                "block_type": b.block_type,
                "data": b.data,
                "skip_routing": b.skip_routing,
            }
            for b in Block.objects.filter(entity_id=person.pk).order_by("position", "id")
        ]
    return data


@editorial_api(roles.JOURNALIST)
@require_GET
def list_persons(request: HttpRequest) -> JsonResponse:
    Person = _model("PERSON_MODEL")
    if Person is None:
        return _json_error("PERSON_MODEL не настроен.", status=400)
    qs = Person.objects.filter(is_service_agent=False, is_anonymous=False).order_by("sort_order", "name", "id")
    if (request.GET.get("include_service") or "").lower() in ("1", "true", "yes"):
        qs = Person.objects.all().order_by("sort_order", "name", "id")
    term_slug = (request.GET.get("term") or "").strip()
    if term_slug:
        qs = qs.filter(terms__slug=term_slug).distinct()
    published_filter = (request.GET.get("is_published") or "").strip().lower()
    if published_filter in ("1", "true", "yes"):
        qs = qs.filter(is_published=True)
    elif published_filter in ("0", "false", "no"):
        qs = qs.filter(is_published=False)
    search = (request.GET.get("search") or "").strip()
    if search:
        qs = qs.filter(
            Q(name__icontains=search) | Q(position__icontains=search)
            | Q(headline__icontains=search) | Q(bio__icontains=search)
        )
    items = [_serialize_person(p, request, include_blocks=False) for p in qs[:200]]
    return _json_ok({"count": len(items), "results": items})


@editorial_api(roles.JOURNALIST)
@require_GET
def get_person(request: HttpRequest) -> JsonResponse:
    Person = _model("PERSON_MODEL")
    if Person is None:
        return _json_error("PERSON_MODEL не настроен.", status=400)
    raw_id = (request.GET.get("person_id") or request.GET.get("id") or "").strip()
    raw_slug = (request.GET.get("slug") or "").strip()
    if raw_id and raw_id.isdigit():
        person = get_object_or_404(Person, pk=int(raw_id))
    elif raw_slug:
        person = get_object_or_404(Person, slug=raw_slug)
    else:
        return _json_error("Укажите 'person_id' или 'slug' персоны.", status=400)
    return _json_ok({"person": _serialize_person(person, request, include_blocks=True)})


@editorial_api(roles.EDITOR)
@require_POST
def upsert_person(request: HttpRequest) -> JsonResponse:
    Person = _model("PERSON_MODEL")
    if Person is None:
        return _json_error("PERSON_MODEL не настроен.", status=400)
    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    pk = body.get("id") or body.get("person_id")
    slug_arg = (body.get("slug") or "").strip()
    policy = editorial.effective_mcp_publish_policy(request.user)
    can_direct_publish = (policy == "allow_publish") or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
    created = False
    publish_deferred = None

    try:
        with transaction.atomic():
            person = None
            if pk:
                person = get_object_or_404(Person, pk=int(pk))
            elif slug_arg:
                person = Person.objects.filter(slug=slug_arg).first()

            if person is not None:
                if person.is_published and not can_direct_publish:
                    if body.get("stage_revision") and revisions.revision_model() is not None:
                        snap = revisions.working_snapshot_for_staging(person)
                        for field in (
                            "name", "slug", "section_path", "position", "headline", "bio", "geo_summary",
                            "layout_key", "seo_title", "meta_description", "no_index", "active",
                        ):
                            if field in body:
                                val = body[field]
                                if field == "section_path" and val:
                                    val = "/" + str(val).strip("/") + "/"
                                snap["fields"][field] = val
                        if "experience_years" in body:
                            raw_exp = body["experience_years"]
                            snap["fields"]["experience_years"] = int(raw_exp) if raw_exp not in (None, "") else None
                        if "sort_order" in body and body["sort_order"] not in (None, ""):
                            snap["fields"]["sort_order"] = int(body["sort_order"])
                        if "key_facts" in body and isinstance(body["key_facts"], list):
                            snap["fields"]["key_facts"] = body["key_facts"]
                        if "photo_file_id" in body:
                            snap["fields"]["photo_id"] = int(body["photo_file_id"]) if body["photo_file_id"] else None
                        if "blocks" in body and isinstance(body["blocks"], list):
                            snap["blocks"] = body["blocks"]
                        if "terms" in body and isinstance(body["terms"], list):
                            tids = _resolve_term_ids(body["terms"])
                            snap["term_ids"] = tids if body.get("replace_terms") else sorted(set(snap["term_ids"]) | set(tids))
                        srev = revisions.stage_revision(
                            person, snap, user=request.user, via="mcp", operation="upsert",
                            comment=str(body.get("comment") or "Теневая ревизия профиля CV (draft_only)"),
                        )
                        return _json_ok({
                            "created": False,
                            "staged": True,
                            "mcp_publish_policy": policy,
                            "publish_deferred_by_policy": "draft_only",
                            "revision": revisions.serialize_revision(srev, request),
                            "person": _serialize_person(person, request, include_blocks=True),
                        }, status=202)
                    return _json_error(
                        "Политика MCP draft_only запрещает прямое изменение опубликованного профиля CV. "
                        "Передайте stage_revision=true для создания теневой ревизии с предпросмотром.",
                        status=403,
                    )
                revisions.ensure_baseline_revision(person, user=request.user)
                prev_person_snap = revisions.capture_snapshot(person)
            else:
                name = str(body.get("name") or "").strip()
                if not name:
                    return _json_error("Поле 'name' обязательно при создании персоны.")
                person = Person(name=name)
                created = True
                prev_person_snap = None

            for field in (
                "name", "slug", "section_path", "position", "headline", "bio", "geo_summary",
                "layout_key", "seo_title", "meta_description", "no_index", "active",
            ):
                if field in body:
                    val = body[field]
                    if field == "section_path" and val:
                        val = "/" + str(val).strip("/") + "/"
                    setattr(person, field, val)
            if "experience_years" in body:
                raw_exp = body["experience_years"]
                person.experience_years = int(raw_exp) if raw_exp not in (None, "") else None
            if "sort_order" in body and body["sort_order"] not in (None, ""):
                person.sort_order = int(body["sort_order"])
            if "key_facts" in body and isinstance(body["key_facts"], list):
                person.key_facts = body["key_facts"]
            if "photo_file_id" in body:
                person.photo_id = int(body["photo_file_id"]) if body["photo_file_id"] else None

            wants_publish = body.get("is_published") if "is_published" in body else body.get("publish")
            if wants_publish is not None:
                if bool(wants_publish):
                    if can_direct_publish:
                        person.is_published = True
                    else:
                        person.is_published = False
                        publish_deferred = "draft_only"
                else:
                    person.is_published = False

            if not person.slug:
                person.ensure_unique_slug()

            person.full_clean()
            person.save()

            if "blocks" in body and isinstance(body["blocks"], list):
                _replace_blocks(person.pk, body["blocks"])
            if "terms" in body and isinstance(body["terms"], list):
                tids = _resolve_term_ids(body["terms"])
                if body.get("replace_terms"):
                    person.terms.set(tids)
                elif tids:
                    person.terms.add(*tids)

            if "related_publication_ids" in body and isinstance(body["related_publication_ids"], list):
                from edw.models.related import EntityRelationModel

                rel_ids_map = editorial.ensure_relation_terms()
                rel_tid = rel_ids_map.get(editorial.REL_JOURNALIST)
                pub_ids = [int(x) for x in body["related_publication_ids"] if str(x).isdigit()]
                if rel_tid and pub_ids:
                    for pub_id in pub_ids:
                        EntityRelationModel.objects.get_or_create(
                            from_entity_id=pub_id,
                            to_entity_id=person.pk,
                            term_id=rel_tid,
                        )

            editorial.log_event(
                person, request.user, "create" if created else "update",
                "person", "published" if person.is_published else "draft",
                comment=str(body.get("comment") or ""), via=str(body.get("via") or "mcp"),
                changed_fields={"slug": person.slug, "is_published": person.is_published},
            )
            person_rev = revisions.record_applied_revision(
                person, user=request.user, via=str(body.get("via") or "mcp"),
                operation="create" if created else "upsert",
                comment=str(body.get("comment") or ""), prev_snapshot=prev_person_snap, supersede_staged=True,
            )
    except (ValidationError, ValueError) as exc:
        return _json_error(str(exc), status=400)

    invalidate_entity(person)
    return _json_ok({
        "created": created,
        "staged": False,
        "revision_id": person_rev.pk if person_rev is not None else None,
        "mcp_publish_policy": policy,
        "publish_deferred_by_policy": publish_deferred,
        "person": _serialize_person(person, request, include_blocks=True),
    }, status=201 if created else 200)


@editorial_api(roles.JOURNALIST)
@require_GET
def get_mcp_policy(request: HttpRequest) -> JsonResponse:
    import time as _time
    from django.core.cache import cache

    policy = editorial.effective_mcp_publish_policy(request.user)
    person = roles.get_person(request.user)
    override = getattr(person, "mcp_publish_policy_override", "inherit") if person is not None else "inherit"
    s = site_settings()
    source = (
        "person_override"
        if override in ("draft_only", "allow_publish")
        else ("site_settings" if getattr(s, "mcp_publish_policy", "") in ("draft_only", "allow_publish") else "default")
    )
    hb = cache.get("edwpub:ai:worker_heartbeat")
    ttl = float(conf.ai("pull_worker_heartbeat_ttl") or 20.0)
    worker_online = bool(isinstance(hb, dict) and (_time.time() - float(hb.get("ts") or 0.0)) <= ttl)
    return _json_ok({
        "mcp_publish_policy": policy,
        "can_publish_directly": policy == "allow_publish",
        "source": source,
        "s1_pull_worker": {
            "online": worker_online,
            "worker": hb.get("worker") if isinstance(hb, dict) else None,
            "active_model": hb.get("active_model") if isinstance(hb, dict) else None,
            "decision_chain": conf.ai("decision_chain"),
        },
    })


@editorial_api(roles.EDITOR)
@require_GET
def training_dataset(request: HttpRequest) -> JsonResponse:
    limit = max(1, min(int(request.GET.get("limit") or 200), 1000))
    only_paired = (request.GET.get("only_paired") or "").lower() in ("1", "true", "yes")
    bundle = ai_dataset.export_training_dataset(limit=limit, only_paired_or_gold=only_paired)
    return _json_ok(bundle)


@editorial_api(roles.EDITOR)
@require_POST
def crosspost_sync(request: HttpRequest) -> JsonResponse:
    from ..crosspost.outbox import CHANNELS, process_publication_outbox

    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    pub_id = body.get("publication_id")
    raw_chs = body.get("channels")
    chs = [c for c in (raw_chs or []) if c in CHANNELS] or None
    Sync = _model("EXTERNAL_SYNC_MODEL") if conf.get("EXTERNAL_SYNC_MODEL") else None
    if Sync is None:
        return _json_error("Модуль EXTERNAL_SYNC_MODEL не подключён.", status=400)

    results = {}
    if pub_id:
        Pub = _model("PUBLICATION_MODEL")
        pub = get_object_or_404(Pub, pk=int(pub_id))
        results[str(pub.pk)] = process_publication_outbox(pub.pk, channels=chs or list(CHANNELS))
        rows = list(
            Sync.objects.filter(entity_id=pub.pk).values(
                "channel", "direction", "sync_state", "external_id", "external_url", "last_error"
            )
        )
    else:
        pending_ids = sorted(
            set(Sync.objects.filter(direction="out", sync_state__in=("pending", "failed")).values_list("entity_id", flat=True))
        )
        for pid in pending_ids[:50]:
            results[str(pid)] = process_publication_outbox(int(pid), channels=chs)
        rows = list(
            Sync.objects.order_by("-updated_at")[:30].values(
                "entity_id", "channel", "direction", "sync_state", "external_id", "external_url", "last_error"
            )
        )
    return _json_ok({"results": results, "sync_records": rows})


@editorial_api(roles.EDITOR)
def manage_s1_models(request: HttpRequest) -> JsonResponse:
    """MCP management endpoint for the v0.4 S1 ONNX Model Registry, Distillation & Hot-Swap."""
    from ..ai import registry as ai_registry

    if request.method == "GET":
        limit = max(1, min(int(request.GET.get("limit") or 15), 50))
        return _json_ok(ai_registry.registry_status_snapshot(limit=limit))

    if request.method != "POST":
        return _json_error("Поддерживаются только GET и POST.", status=405)

    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc))

    action = str(body.get("action") or "status").strip().lower()
    if action in ("status", "list"):
        limit = max(1, min(int(body.get("limit") or 15), 50))
        return _json_ok(ai_registry.registry_status_snapshot(limit=limit))

    policy = editorial.effective_mcp_publish_policy(request.user)
    is_chief = bool(request.user.is_superuser or roles.has_role(request.user, roles.EDITOR_IN_CHIEF))
    if policy != "allow_publish" and not is_chief:
        return _json_error(
            "Мутирующие операции с боевым реестром S1-моделей (trigger_train / activate / rollback) "
            "заблокированы политикой MCP «draft_only» (требуется allow_publish или роль главреда).",
            status=403,
        )

    if action == "trigger_train":
        auto_prom = body.get("auto_promote")
        res = ai_registry.schedule_distillation_run(
            triggered_by=request.user,
            auto_promote=bool(auto_prom) if auto_prom is not None else None,
            reason=f"mcp:{getattr(request.user, 'username', 'agent')}",
            epochs=int(body.get("epochs") or 2),
            replay_limit=int(body.get("replay_limit") or 720),
        )
        if not res.get("ok"):
            return _json_error(str(res.get("error") or "Не удалось поставить задачу дообучения."), status=400)
        return _json_ok({**res, "snapshot": ai_registry.registry_status_snapshot(limit=10)})

    if action == "activate":
        target = body.get("version_tag") or body.get("artifact_id")
        if not target:
            return _json_error("Для action='activate' укажите version_tag или artifact_id.", status=400)
        res = ai_registry.activate_artifact(target, actor=request.user)
        if not res.get("ok"):
            return _json_error(str(res.get("error") or "Не удалось активировать версию модели."), status=400)
        return _json_ok({**res, "snapshot": ai_registry.registry_status_snapshot(limit=10)})

    if action == "rollback":
        reason = str(body.get("reason") or f"MCP rollback ({getattr(request.user, 'username', 'agent')})")
        res = ai_registry.rollback_to_previous(actor=request.user, reason=reason)
        if not res.get("ok"):
            return _json_error(str(res.get("error") or "Не удалось выполнить откат модели."), status=400)
        return _json_ok({**res, "snapshot": ai_registry.registry_status_snapshot(limit=10)})

    return _json_error(f"Неизвестное действие action={action!r} (ожидалось status | list | trigger_train | activate | rollback).", status=400)
