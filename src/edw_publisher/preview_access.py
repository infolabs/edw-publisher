"""Short-lived cryptographic preview media access cookie & asset verifier.

When an unauthenticated reviewer on a mobile messenger (MAX / Telegram) opens
``/preview/<token>/`` or ``/editorial/review/<token>/`` — or when headless
Chromium captures ``publisher_visual_snapshot`` — the response sets a signed,
``HttpOnly`` cookie ``edw_preview_access`` (TTL 30 minutes) carrying up to 8
authorized ``entity_id`` / ``rev_id`` grants.

External Nginx ``ope_media_gate`` views call :func:`is_preview_authorized_media`
only when an asset is NOT yet public, allowing draft / Shadow Draft images,
documents, videos, avatars, and OG covers to render with ``HTTP 200`` and
``Cache-Control: private, no-store`` while keeping unrelated drafts strictly ``404``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core import signing
from django.http import HttpRequest, HttpResponse

from . import conf, revisions

PREVIEW_MEDIA_COOKIE = "edw_preview_access"
PREVIEW_MEDIA_SALT = "edw-publisher-preview-media-v1"
PREVIEW_MEDIA_MAX_AGE = 1800  # 30 minutes
MAX_GRANTED_IDS = 8

_AVATAR_RE = re.compile(r"^avatars/person-(\d+)-[0-9a-f]+-\d+\.webp$", re.IGNORECASE)
_OG_COVER_ID_RE = re.compile(r"^og_covers/(?:pub|page)_(\d+)_", re.IGNORECASE)
_FILE_ID_KEYS = frozenset({"file_id", "image_id", "poster_file_id", "photo_id", "og_image_id", "avatar_file_id"})


def extract_original_filer_relpath(relpath: str) -> str:
    """Resolve an ``easy_thumbnails`` derivative path back to its source Filer path."""
    if relpath.startswith("filer_public_thumbnails/"):
        stripped = relpath.removeprefix("filer_public_thumbnails/")
        if "__" not in stripped:
            return stripped
        media_root_raw = getattr(settings, "MEDIA_ROOT", "")
        if media_root_raw:
            media_root = Path(media_root_raw)
            parts = stripped.split("__")
            for idx in range(len(parts) - 1, 0, -1):
                candidate = "__".join(parts[:idx])
                try:
                    if (media_root / candidate).is_file():
                        return candidate
                except OSError:
                    continue
        return stripped.rsplit("__", 1)[0]
    return relpath


def _merge_recent_ids(existing: list[Any], new_id: int | None) -> list[int]:
    out: list[int] = []
    for raw in existing:
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in out:
            out.append(val)
    if new_id is not None and int(new_id) > 0:
        nid = int(new_id)
        if nid in out:
            out.remove(nid)
        out.append(nid)
    return out[-MAX_GRANTED_IDS:]


def read_preview_access_grants(request: HttpRequest) -> tuple[list[int], list[int]]:
    """Return ``(entity_ids, rev_ids)`` from a valid ``edw_preview_access`` cookie."""
    raw_cookie = request.COOKIES.get(PREVIEW_MEDIA_COOKIE)
    if not raw_cookie:
        return [], []
    try:
        payload = signing.loads(raw_cookie, salt=PREVIEW_MEDIA_SALT, max_age=PREVIEW_MEDIA_MAX_AGE)
    except signing.BadSignature:
        return [], []
    if not isinstance(payload, dict):
        return [], []
    e_ids = _merge_recent_ids(payload.get("e") or [], None)
    r_ids = _merge_recent_ids(payload.get("r") or [], None)
    return e_ids, r_ids


def attach_preview_access_cookie(
    request: HttpRequest,
    response: HttpResponse,
    *,
    entity_id: int | None = None,
    rev_id: int | None = None,
) -> HttpResponse:
    """Attach or refresh ``edw_preview_access`` cookie granting preview media access."""
    prev_e, prev_r = read_preview_access_grants(request)
    e_ids = _merge_recent_ids(prev_e, entity_id)
    r_ids = _merge_recent_ids(prev_r, rev_id)
    if not e_ids and not r_ids:
        return response

    host_only = (request.get_host() or "").split(":", 1)[0].strip("[]").lower()
    is_ip_or_local = host_only in ("localhost", "testserver") or bool(re.fullmatch(r"\d+(?:\.\d+){3}", host_only))
    cookie_secure = bool(request.is_secure() and not is_ip_or_local)

    token = signing.dumps({"e": e_ids, "r": r_ids}, salt=PREVIEW_MEDIA_SALT, compress=True)
    response.set_cookie(
        PREVIEW_MEDIA_COOKIE,
        token,
        max_age=PREVIEW_MEDIA_MAX_AGE,
        httponly=True,
        secure=cookie_secure,
        samesite="Lax",
        path="/",
    )
    return response


def _json_references_file(node: Any, file_ids: set[int], orig_rel: str) -> bool:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in _FILE_ID_KEYS and v is not None:
                try:
                    if int(v) in file_ids:
                        return True
                except (TypeError, ValueError):
                    pass
            if _json_references_file(v, file_ids, orig_rel):
                return True
        return False
    if isinstance(node, list):
        return any(_json_references_file(item, file_ids, orig_rel) for item in node)
    if isinstance(node, str) and orig_rel and orig_rel in node:
        return True
    return False


def _safe_model(conf_key: str):
    name = conf.get(conf_key)
    if not name:
        return None
    try:
        return apps.get_model(name)
    except LookupError:
        return None


def is_preview_authorized_media(request: HttpRequest, relpath: str) -> bool:
    """Return True if ``request`` holds a valid preview grant referencing ``relpath``."""
    e_ids, r_ids = read_preview_access_grants(request)
    if not e_ids and not r_ids:
        return False

    clean_rel = (relpath or "").lstrip("/")
    if not clean_rel:
        return False

    Rev = revisions.revision_model()
    loaded_revs = []
    if r_ids and Rev is not None:
        loaded_revs = list(Rev.objects.filter(pk__in=r_ids).only("id", "entity_id", "snapshot"))
        for rev in loaded_revs:
            if rev.entity_id and rev.entity_id not in e_ids:
                e_ids.append(int(rev.entity_id))

    e_set = set(e_ids)
    if clean_rel.startswith("avatars/"):
        m_av = _AVATAR_RE.match(clean_rel)
        return bool(m_av and int(m_av.group(1)) in e_set)

    full_media_url = f"/media/{clean_rel}"
    Pub = _safe_model("PUBLICATION_MODEL")
    Page = _safe_model("PAGE_MODEL")
    Person = _safe_model("PERSON_MODEL")

    if clean_rel.startswith("og_covers/"):
        m_og = _OG_COVER_ID_RE.match(clean_rel)
        if m_og and int(m_og.group(1)) in e_set:
            return True
        if e_set and Pub is not None and Pub.objects.filter(pk__in=e_set, og_image_path=full_media_url).exists():
            return True
        if e_set and Page is not None and Page.objects.filter(pk__in=e_set, og_image_path=full_media_url).exists():
            return True
        return False

    from filer.models import File as FilerFile

    orig_rel = extract_original_filer_relpath(clean_rel)
    file_id_set = set(FilerFile.objects.filter(file=orig_rel).values_list("pk", flat=True))

    if e_set and file_id_set:
        from edw.models.related.entity_file import EntityFileModel
        from edw.models.related.entity_image import EntityImageModel

        if (
            EntityImageModel.objects.filter(entity_id__in=e_set, image_id__in=file_id_set).exists()
            or EntityFileModel.objects.filter(entity_id__in=e_set, file_id__in=file_id_set).exists()
        ):
            return True
        if Page is not None and Page.objects.filter(pk__in=e_set, og_image_id__in=file_id_set).exists():
            return True
        if Person is not None and Person.objects.filter(pk__in=e_set, photo_id__in=file_id_set).exists():
            return True

    if e_set:
        Block = _safe_model("BLOCK_MODEL")
        if Block is not None:
            for block_data in Block.objects.filter(entity_id__in=e_set).values_list("data", flat=True):
                if _json_references_file(block_data, file_id_set, orig_rel):
                    return True

    for rev in loaded_revs:
        if _json_references_file(getattr(rev, "snapshot", None) or {}, file_id_set, orig_rel):
            return True

    return False
