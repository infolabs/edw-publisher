"""Staff-authenticated AJAX endpoints powering the Visual ContentBlock Editor in Django Admin.

Provides:
1. ``GET /api/publisher/editorial/block-editor-context/`` — block schemas, DataMarts, Forms,
   Polls, Persons, and batch hydration of initial ``file_ids`` / ``entity_ids`` in one request.
2. ``GET /api/publisher/editorial/media-library/`` — searchable ``django-filer`` media browser
   (images, videos, documents) with thumbnail previews, dimensions, and byte sizes.
3. ``POST /api/publisher/editorial/media-upload/`` — CSRF-protected direct upload to ``django-filer``
   with automatic WebP optimization for heavy raster images.
"""
from __future__ import annotations

import io
import os
from functools import wraps
from pathlib import Path
from typing import Any

from django.apps import apps
from django.core.files.base import ContentFile
from django.db.models import Q
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET, require_POST

from .. import conf, roles
from ..blocks import registry as block_registry

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"}
_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v", ".ogv"}


def _staff_json_required(view_fn):
    @wraps(view_fn)
    def _wrapped(request: HttpRequest, *args, **kwargs):
        user = getattr(request, "user", None)
        if not (user and user.is_authenticated and (user.is_staff or roles.has_role(user, roles.JOURNALIST))):
            return JsonResponse(
                {"ok": False, "error": "Требуется вход сотрудника редакции (is_staff)."},
                status=403,
                json_dumps_params={"ensure_ascii": False},
            )
        return view_fn(request, *args, **kwargs)

    return _wrapped


def _model(key: str):
    name = conf.get(key)
    if not name:
        return None
    try:
        return apps.get_model(name)
    except Exception:
        return None


def _parse_int_csv(raw: str, cap: int = 120) -> list[int]:
    out: list[int] = []
    for part in (raw or "").split(","):
        s = part.strip()
        if s.isdigit():
            val = int(s)
            if val > 0 and val not in out:
                out.append(val)
                if len(out) >= cap:
                    break
    return out


def _serialize_filer_file(f_obj: Any) -> dict[str, Any]:
    real = f_obj.get_real_instance() if hasattr(f_obj, "get_real_instance") else f_obj
    orig_name = (
        getattr(real, "original_filename", "")
        or getattr(real, "label", "")
        or os.path.basename(getattr(getattr(real, "file", None), "name", "") or "")
        or f"file-{real.pk}"
    )
    ext = Path(orig_name).suffix.lower()
    url = ""
    try:
        url = real.url or ""
    except Exception:
        url = ""

    is_img = bool(hasattr(real, "_width") or ext in _IMAGE_EXTS)
    is_vid = ext in _VIDEO_EXTS
    width = int(getattr(real, "_width", 0) or 0) or None
    height = int(getattr(real, "_height", 0) or 0) or None
    size_bytes = int(getattr(real, "_file_size", 0) or getattr(real, "size", 0) or 0)

    thumb_url = url if is_img else ""
    if is_img and ext not in {".svg", ".gif"} and getattr(real, "file", None):
        try:
            from easy_thumbnails.files import get_thumbnailer

            th = get_thumbnailer(real).get_thumbnail({"size": (240, 240), "crop": False, "upscale": False})
            if th and getattr(th, "url", ""):
                thumb_url = th.url
        except Exception:
            thumb_url = url

    folder_name = ""
    if getattr(real, "folder_id", None):
        try:
            folder_name = real.folder.name or ""
        except Exception:
            folder_name = ""

    return {
        "id": int(real.pk),
        "name": str(orig_name),
        "folder": folder_name,
        "ext": ext.lstrip("."),
        "url": url,
        "thumb_url": thumb_url,
        "is_image": is_img,
        "is_video": is_vid,
        "width": width,
        "height": height,
        "size_bytes": size_bytes,
        "size_kb": round(size_bytes / 1024.0, 1) if size_bytes else 0.0,
    }


def _batch_serialize_files(file_ids: list[int]) -> dict[str, dict[str, Any]]:
    if not file_ids:
        return {}
    try:
        from filer.models import File as FilerFile
    except Exception:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for f_obj in FilerFile.objects.filter(pk__in=file_ids).select_related("folder"):
        out[str(f_obj.pk)] = _serialize_filer_file(f_obj)
    return out


def _batch_serialize_entities(entity_ids: list[int]) -> dict[str, dict[str, Any]]:
    if not entity_ids:
        return {}
    try:
        from edw.models.entity import EntityModel

        Entity = EntityModel.materialized
    except Exception:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for ent in Entity.objects.filter(pk__in=entity_ids):
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        title = (
            getattr(real, "title", "")
            or getattr(real, "name", "")
            or getattr(real, "entity_name", "")
            or f"#{ent.pk}"
        )
        url_fn = getattr(real, "get_detail_url", None) or getattr(real, "get_absolute_url", None)
        url = ""
        if callable(url_fn):
            try:
                url = str(url_fn() or "")
            except Exception:
                url = ""
        elif getattr(real, "path", ""):
            url = str(real.path)
        out[str(ent.pk)] = {
            "id": int(ent.pk),
            "title": str(title),
            "kind": real._meta.model_name,
            "url": url,
            "active": bool(getattr(real, "active", True)),
        }
    return out


@_staff_json_required
@require_GET
def block_editor_context(request: HttpRequest) -> JsonResponse:
    schemas = [
        block_registry.describe_block_type(bt)
        for bt in block_registry.all_types().values()
    ]

    datamarts: list[dict[str, Any]] = []
    try:
        from edw.models.data_mart import DataMartModel

        DM = DataMartModel.materialized
        for dm in DM.objects.filter(active=True).order_by("id")[:200]:
            datamarts.append({
                "id": int(dm.pk),
                "name": str(getattr(dm, "name", "") or f"DataMart #{dm.pk}"),
                "slug": str(getattr(dm, "slug", "") or ""),
            })
    except Exception:
        pass

    forms_list: list[dict[str, Any]] = []
    FormDef = _model("FORM_DEFINITION_MODEL")
    if FormDef is not None:
        for fd in FormDef.objects.order_by("-is_active", "title", "id")[:100]:
            forms_list.append({
                "id": int(fd.pk),
                "slug": str(fd.slug),
                "title": str(fd.title),
                "is_active": bool(fd.is_active),
            })

    polls_list: list[dict[str, Any]] = []
    Poll = _model("POLL_MODEL")
    if Poll is not None:
        for pl in Poll.objects.order_by("-is_active", "-id")[:100]:
            polls_list.append({
                "id": int(pl.pk),
                "title": str(pl.title),
                "is_active": bool(pl.is_active),
            })

    persons_list: list[dict[str, Any]] = []
    Person = _model("PERSON_MODEL")
    if Person is not None:
        for pr in Person.objects.filter(active=True).order_by("sort_order", "name", "id")[:200]:
            persons_list.append({
                "id": int(pr.pk),
                "name": str(pr.name),
                "position": str(getattr(pr, "position", "") or ""),
            })

    file_ids = _parse_int_csv(request.GET.get("file_ids", ""))
    entity_ids = _parse_int_csv(request.GET.get("entity_ids", ""))

    return JsonResponse(
        {
            "ok": True,
            "schemas": schemas,
            "datamarts": datamarts,
            "forms": forms_list,
            "polls": polls_list,
            "persons": persons_list,
            "files": _batch_serialize_files(file_ids),
            "entities": _batch_serialize_entities(entity_ids),
        },
        json_dumps_params={"ensure_ascii": False},
    )


@_staff_json_required
@require_GET
def media_library(request: HttpRequest) -> JsonResponse:
    try:
        from filer.models import File as FilerFile, Image as FilerImage
    except Exception as exc:
        return JsonResponse({"ok": False, "error": f"django-filer недоступен: {exc}"}, status=500)

    explicit_ids = _parse_int_csv(request.GET.get("ids", ""))
    if explicit_ids:
        return JsonResponse(
            {"ok": True, "files": _batch_serialize_files(explicit_ids)},
            json_dumps_params={"ensure_ascii": False},
        )

    q = (request.GET.get("q") or "").strip()
    kind = (request.GET.get("kind") or "all").strip().lower()
    limit = max(1, min(int(request.GET.get("limit") or 30), 60))

    if kind == "image":
        qs = FilerImage.objects.select_related("folder").all()
    else:
        qs = FilerFile.objects.select_related("folder").all()

    if q:
        if q.isdigit():
            qs = qs.filter(Q(pk=int(q)) | Q(original_filename__icontains=q) | Q(name__icontains=q))
        else:
            qs = qs.filter(
                Q(original_filename__icontains=q)
                | Q(name__icontains=q)
                | Q(description__icontains=q)
                | Q(folder__name__icontains=q)
            )

    if kind == "video":
        vid_q = Q()
        for ext in _VIDEO_EXTS:
            vid_q |= Q(original_filename__iendswith=ext) | Q(file__iendswith=ext)
        qs = qs.filter(vid_q)
    elif kind == "document":
        excl_q = Q()
        for ext in (_IMAGE_EXTS | _VIDEO_EXTS):
            excl_q |= Q(original_filename__iendswith=ext)
        qs = qs.exclude(excl_q)

    items = [_serialize_filer_file(f_obj) for f_obj in qs.order_by("-uploaded_at", "-id")[:limit]]
    return JsonResponse(
        {"ok": True, "count": len(items), "items": items},
        json_dumps_params={"ensure_ascii": False},
    )


@_staff_json_required
@require_POST
def media_upload(request: HttpRequest) -> JsonResponse:
    uploaded = request.FILES.get("file")
    if uploaded is None:
        return JsonResponse(
            {"ok": False, "error": "Файл не передан (ожидалось поле 'file')."},
            status=400,
            json_dumps_params={"ensure_ascii": False},
        )

    try:
        from filer.models import File as FilerFile, Folder, Image as FilerImage
    except Exception as exc:
        return JsonResponse({"ok": False, "error": f"django-filer недоступен: {exc}"}, status=500)

    raw_bytes = uploaded.read()
    orig_name = os.path.basename(uploaded.name or "upload.bin")
    ext = Path(orig_name).suffix.lower()
    auto_webp = (request.POST.get("auto_webp") or "1").strip() not in ("0", "false", "no")

    is_raster = ext in {".jpg", ".jpeg", ".png"}
    final_name = orig_name
    final_bytes = raw_bytes
    is_image = ext in _IMAGE_EXTS

    if is_raster:
        try:
            from PIL import Image as PilImage, ImageOps

            with PilImage.open(io.BytesIO(raw_bytes)) as pim:
                pim = ImageOps.exif_transpose(pim)
                is_image = True
                if auto_webp and (len(raw_bytes) > 220 * 1024 or max(pim.size) > 2560):
                    if max(pim.size) > 2560:
                        pim.thumbnail((2560, 2560), PilImage.Resampling.LANCZOS)
                    if pim.mode not in ("RGB", "RGBA"):
                        pim = pim.convert("RGBA" if "A" in pim.getbands() else "RGB")
                    buf = io.BytesIO()
                    pim.save(buf, format="WEBP", quality=85, method=4)
                    webp_bytes = buf.getvalue()
                    if len(webp_bytes) < len(raw_bytes):
                        final_bytes = webp_bytes
                        final_name = Path(orig_name).stem + ".webp"
        except Exception:
            pass

    folder_title = (request.POST.get("folder") or "Редакция").strip()[:80] or "Редакция"
    folder_obj, _ = Folder.objects.get_or_create(name=folder_title, parent=None)

    target_cls = FilerImage if (is_image and ext != ".svg") else FilerFile
    content_file = ContentFile(final_bytes, name=final_name)
    f_obj = target_cls(
        owner=request.user,
        original_filename=final_name,
        name=Path(final_name).stem,
        folder=folder_obj,
        file=content_file,
    )
    f_obj.save()

    return JsonResponse(
        {"ok": True, "file": _serialize_filer_file(f_obj)},
        status=201,
        json_dumps_params={"ensure_ascii": False},
    )
