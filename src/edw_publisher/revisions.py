"""Content revision snapshots, Shadow Drafts (``staged``), diffing, and 1-click rollback.

Allows MCP agents operating under ``draft_only`` to stage surgical or full-page
changes against already-live ``Page``, ``Person``, and ``Publication`` entities
with a cryptographically signed ``/preview/<token>/`` URL, while giving human
editors 1-click approval or instant rollback to any prior applied state.
"""
from __future__ import annotations

import copy
from typing import Any

from django.apps import apps
from django.core import signing
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import conf, editorial
from .blocks import registry as block_registry
from .blocks.loader import RenderedBlock, hydrate_block_dicts
from .cache import invalidate_entity

KIND_FIELDS: dict[str, tuple[str, ...]] = {
    "page": (
        "title", "menu_title", "lead", "geo_summary", "key_facts", "slug",
        "layout_key", "in_navigation", "in_sitemaps", "position",
        "seo_title", "meta_description", "meta_keywords", "no_index",
        "is_published", "active", "parent_id",
    ),
    "person": (
        "name", "slug", "section_path", "position", "headline", "bio",
        "geo_summary", "key_facts", "experience_years", "sort_order", "photo_id",
        "layout_key", "seo_title", "meta_description", "no_index",
        "is_published", "active",
    ),
    "publication": (
        "title", "subtitle", "lead", "geo_summary", "key_facts", "tags",
        "section_path", "pinned_layout", "seo_title", "meta_description",
        "erid", "no_index", "pinned", "active", "publish_at", "unpublish_at",
    ),
}

DATETIME_FIELDS = {"publish_at", "unpublish_at"}


def revision_model():
    model_name = conf.get("REVISION_MODEL")
    if not model_name:
        return None
    try:
        return apps.get_model(model_name)
    except LookupError:
        return None


def block_model():
    return apps.get_model(conf.get("BLOCK_MODEL"))


def resolve_real_entity(entity) -> tuple[str, Any]:
    real = entity.get_real_instance() if hasattr(entity, "get_real_instance") else entity
    Page = apps.get_model(conf.get("PAGE_MODEL")) if conf.get("PAGE_MODEL") else None
    Pub = apps.get_model(conf.get("PUBLICATION_MODEL")) if conf.get("PUBLICATION_MODEL") else None
    Person = apps.get_model(conf.get("PERSON_MODEL")) if conf.get("PERSON_MODEL") else None
    if Page is not None and isinstance(real, Page):
        return "page", real
    if Person is not None and isinstance(real, Person):
        return "person", real
    if Pub is not None and isinstance(real, Pub):
        return "publication", real
    return real._meta.model_name, real


def is_entity_live(entity) -> bool:
    kind, real = resolve_real_entity(entity)
    if not getattr(real, "active", True):
        return False
    if kind in ("page", "person"):
        return bool(getattr(real, "is_published", False))
    if hasattr(real, "is_live"):
        return bool(real.is_live())
    return getattr(real, "status", "") == "published"


def capture_snapshot(entity) -> dict[str, Any]:
    kind, real = resolve_real_entity(entity)
    fields_out: dict[str, Any] = {}
    for fname in KIND_FIELDS.get(kind, ()):
        if not hasattr(real, fname):
            continue
        val = getattr(real, fname)
        if fname in DATETIME_FIELDS:
            fields_out[fname] = val.isoformat() if val is not None else None
        else:
            fields_out[fname] = copy.deepcopy(val)

    Block = block_model()
    blocks_out = [
        {
            "id": b.pk,
            "position": idx,
            "block_type": b.block_type,
            "data": copy.deepcopy(b.data or {}),
            "skip_routing": bool(b.skip_routing),
        }
        for idx, b in enumerate(Block.objects.filter(entity_id=real.pk).order_by("position", "id"))
    ]
    term_ids = sorted(
        real.terms.exclude(path__startswith="entity/").values_list("id", flat=True)
    ) if real.pk else []
    if kind == "publication" and hasattr(real, "get_redirect_url"):
        fields_out["redirect_url"] = real.get_redirect_url()
    return {
        "entity_id": real.pk,
        "entity_kind": kind,
        "fields": fields_out,
        "blocks": blocks_out,
        "term_ids": term_ids,
    }


def compute_diff_summary(old_snap: dict[str, Any] | None, new_snap: dict[str, Any]) -> dict[str, Any]:
    if not old_snap:
        return {
            "initial": True,
            "changed_fields": sorted((new_snap.get("fields") or {}).keys()),
            "old_blocks_count": 0,
            "new_blocks_count": len(new_snap.get("blocks") or []),
            "changed_block_positions": list(range(len(new_snap.get("blocks") or []))),
            "terms_changed": bool(new_snap.get("term_ids")),
        }
    old_f = old_snap.get("fields") or {}
    new_f = new_snap.get("fields") or {}
    changed_fields = sorted(
        k for k in (set(old_f) | set(new_f)) if old_f.get(k) != new_f.get(k)
    )
    old_b = old_snap.get("blocks") or []
    new_b = new_snap.get("blocks") or []
    max_len = max(len(old_b), len(new_b))
    changed_positions: list[int] = []
    for i in range(max_len):
        ob = old_b[i] if i < len(old_b) else None
        nb = new_b[i] if i < len(new_b) else None
        if ob is None or nb is None:
            changed_positions.append(i)
        elif ob.get("block_type") != nb.get("block_type") or ob.get("data") != nb.get("data") or bool(ob.get("skip_routing")) != bool(nb.get("skip_routing")):
            changed_positions.append(i)
    return {
        "initial": False,
        "changed_fields": changed_fields,
        "old_blocks_count": len(old_b),
        "new_blocks_count": len(new_b),
        "changed_block_positions": changed_positions,
        "old_block_types": [b.get("block_type") for b in old_b],
        "new_block_types": [b.get("block_type") for b in new_b],
        "terms_changed": sorted(old_snap.get("term_ids") or []) != sorted(new_snap.get("term_ids") or []),
    }


def _next_revision_number(Rev, entity_id: int) -> int:
    cur = Rev.objects.filter(entity_id=entity_id).aggregate(m=Max("revision_number")).get("m") or 0
    return int(cur) + 1


def _actor_label(user) -> str:
    if user is not None and getattr(user, "is_authenticated", False):
        return str(getattr(user, "username", "") or user.pk)
    return "system"


def ensure_baseline_revision(entity, *, user=None) -> Any | None:
    """Capture Rev #1 before the first mutation so even the first edit is 1-click revertible."""
    Rev = revision_model()
    if Rev is None or not getattr(entity, "pk", None):
        return None
    kind, real = resolve_real_entity(entity)
    if Rev.objects.filter(entity_id=real.pk, state="applied").exists():
        return None
    snap = capture_snapshot(real)
    return Rev.objects.create(
        entity_id=real.pk,
        entity_kind=kind,
        revision_number=_next_revision_number(Rev, real.pk),
        state="applied",
        via="baseline",
        actor=user if (user is not None and getattr(user, "is_authenticated", False)) else None,
        actor_name=_actor_label(user),
        operation="baseline",
        comment="Исходный снимок перед изменением",
        snapshot=snap,
        diff_summary={"initial": True, "blocks_count": len(snap.get("blocks") or [])},
        applied_at=timezone.now(),
    )


def record_applied_revision(
    entity,
    *,
    user=None,
    via: str = "mcp",
    operation: str = "upsert",
    comment: str = "",
    prev_snapshot: dict[str, Any] | None = None,
    supersede_staged: bool = False,
) -> Any | None:
    Rev = revision_model()
    if Rev is None or not getattr(entity, "pk", None):
        return None
    kind, real = resolve_real_entity(entity)
    new_snap = capture_snapshot(real)
    diff = compute_diff_summary(prev_snapshot, new_snap)
    if supersede_staged:
        Rev.objects.filter(entity_id=real.pk, state="staged").update(state="superseded")
    return Rev.objects.create(
        entity_id=real.pk,
        entity_kind=kind,
        revision_number=_next_revision_number(Rev, real.pk),
        state="applied",
        via=via,
        actor=user if (user is not None and getattr(user, "is_authenticated", False)) else None,
        actor_name=_actor_label(user),
        operation=operation,
        comment=(comment or "")[:500],
        snapshot=new_snap,
        diff_summary=diff,
        applied_at=timezone.now(),
    )


def latest_staged_revision(entity_id: int) -> Any | None:
    Rev = revision_model()
    if Rev is None:
        return None
    return Rev.objects.filter(entity_id=entity_id, state="staged").order_by("-revision_number", "-id").first()


def working_snapshot_for_staging(entity, *, base_on_staged: bool = True) -> dict[str, Any]:
    """Return active staged snapshot if present (for sequential block edits), else live snapshot."""
    if base_on_staged and getattr(entity, "pk", None):
        staged = latest_staged_revision(entity.pk)
        if staged is not None and isinstance(staged.snapshot, dict) and staged.snapshot.get("fields"):
            return copy.deepcopy(staged.snapshot)
    return capture_snapshot(entity)


def stage_revision(
    entity,
    new_snapshot: dict[str, Any],
    *,
    user=None,
    via: str = "mcp",
    operation: str = "upsert",
    comment: str = "",
) -> Any:
    """Save a Shadow Draft (``state='staged'``) without modifying the live public entity."""
    Rev = revision_model()
    if Rev is None:
        raise ValueError("REVISION_MODEL не настроен: невозможно сохранить теневую ревизию.")
    kind, real = resolve_real_entity(entity)
    with transaction.atomic():
        ensure_baseline_revision(real, user=user)
        live_snap = capture_snapshot(real)
        # Validate every block in new_snapshot before staging
        clean_blocks: list[dict[str, Any]] = []
        for idx, blk in enumerate(new_snapshot.get("blocks") or []):
            btype = str(blk.get("block_type") or "rich_text")
            bdata = block_registry.validate(btype, blk.get("data") or {})
            clean_blocks.append({
                "id": int(blk.get("id") or (idx + 1)),
                "position": idx,
                "block_type": btype,
                "data": bdata,
                "skip_routing": bool(blk.get("skip_routing", False)),
            })
        normalized_snap = {
            "entity_id": real.pk,
            "entity_kind": kind,
            "fields": copy.deepcopy(new_snapshot.get("fields") or live_snap["fields"]),
            "blocks": clean_blocks,
            "term_ids": sorted(
                int(x)
                for x in (
                    (new_snapshot.get("term_ids") or [])
                    if "term_ids" in new_snapshot
                    else live_snap["term_ids"]
                )
            ),
        }
        diff = compute_diff_summary(live_snap, normalized_snap)
        Rev.objects.filter(entity_id=real.pk, state="staged").update(state="superseded")
        rev = Rev.objects.create(
            entity_id=real.pk,
            entity_kind=kind,
            revision_number=_next_revision_number(Rev, real.pk),
            state="staged",
            via=via,
            actor=user if (user is not None and getattr(user, "is_authenticated", False)) else None,
            actor_name=_actor_label(user),
            operation=operation,
            comment=(comment or "Теневая ревизия (ожидает утверждения редактором)")[:500],
            snapshot=normalized_snap,
            diff_summary=diff,
        )
    # Stage 3: Fire fail-safe outbound event notification if configured
    try:
        from . import approvals as approvals_mod

        if approvals_mod.approvals_config().get("auto_notify_on_stage", True):
            approvals_mod.dispatch_approval_notification(rev)
    except Exception:
        pass
    return rev


def apply_snapshot_to_entity(
    entity,
    snapshot: dict[str, Any],
    *,
    user=None,
    via: str = "rollback",
    operation: str = "rollback",
    comment: str = "",
    source_revision=None,
) -> tuple[Any, Any | None]:
    """Atomically apply ``snapshot`` onto ``entity`` and record the resulting applied revision."""
    kind, real = resolve_real_entity(entity)
    Block = block_model()
    with transaction.atomic():
        ensure_baseline_revision(real, user=user)
        prev_snap = capture_snapshot(real)

        fields_data = snapshot.get("fields") or {}
        for fname in KIND_FIELDS.get(kind, ()):
            if fname not in fields_data or not hasattr(real, fname):
                continue
            val = fields_data[fname]
            if fname in DATETIME_FIELDS:
                if val in (None, ""):
                    val = None
                elif isinstance(val, str):
                    parsed = parse_datetime(val)
                    if parsed is not None and timezone.is_naive(parsed):
                        parsed = timezone.make_aware(parsed)
                    val = parsed
            setattr(real, fname, copy.deepcopy(val))

        real.full_clean()
        real.save()
        if kind == "publication" and "redirect_url" in fields_data and hasattr(real, "set_redirect_url"):
            real.set_redirect_url(str(fields_data.get("redirect_url") or ""))

        blocks_payload = snapshot.get("blocks") or []
        new_rows = []
        for idx, item in enumerate(blocks_payload):
            btype = str(item.get("block_type") or "rich_text")
            bdata = block_registry.validate(btype, item.get("data") or {})
            new_rows.append(
                Block(
                    entity_id=real.pk,
                    position=idx,
                    block_type=btype,
                    data=bdata,
                    skip_routing=bool(item.get("skip_routing", False)),
                )
            )
        Block.objects.filter(entity_id=real.pk).delete()
        if new_rows:
            Block.objects.bulk_create(new_rows)

        if "term_ids" in snapshot and snapshot["term_ids"] is not None:
            sys_term_ids = list(real.terms.filter(path__startswith="entity/").values_list("id", flat=True))
            target_tids = sorted(set(sys_term_ids) | {int(t) for t in snapshot["term_ids"]})
            real.terms.set(target_tids)

        Rev = revision_model()
        applied_rev = None
        if source_revision is not None and getattr(source_revision, "state", "") == "staged":
            if Rev is not None:
                Rev.objects.filter(entity_id=real.pk, state="staged").exclude(pk=source_revision.pk).update(state="superseded")
            source_revision.state = "applied"
            source_revision.applied_at = timezone.now()
            if comment:
                source_revision.comment = comment[:500]
            source_revision.save(update_fields=["state", "applied_at", "comment"])
            applied_rev = source_revision
        else:
            applied_rev = record_applied_revision(
                real,
                user=user,
                via=via,
                operation=operation,
                comment=comment,
                prev_snapshot=prev_snap,
            )

        editorial.log_event(
            real,
            user,
            operation,
            kind,
            "applied",
            comment=comment,
            via=via[:10],
            changed_fields=(applied_rev.diff_summary if applied_rev is not None else {}),
        )

    invalidate_entity(real)
    return real, applied_rev


def build_virtual_preview(revision) -> tuple[str, Any, list[RenderedBlock]]:
    """Construct an unsaved in-memory entity clone + hydrated ``RenderedBlock`` list for ``/preview/``."""
    kind, real = resolve_real_entity(revision.entity)
    virtual = copy.copy(real)
    snap = revision.snapshot or {}
    fields_data = snap.get("fields") or {}
    for fname in KIND_FIELDS.get(kind, ()):
        if fname not in fields_data or not hasattr(virtual, fname):
            continue
        val = fields_data[fname]
        if fname in DATETIME_FIELDS and isinstance(val, str):
            val = parse_datetime(val)
        setattr(virtual, fname, copy.deepcopy(val))
    blocks = hydrate_block_dicts(snap.get("blocks") or [], entity_id=real.pk, live_only=False)
    return kind, virtual, blocks


def revision_preview_token(revision) -> str:
    return signing.dumps(
        {"pk": revision.entity_id, "kind": revision.entity_kind, "rev_id": revision.pk},
        salt=conf.get("PREVIEW_SALT"),
    )


def revision_preview_url(revision) -> str:
    return f"/preview/{revision_preview_token(revision)}/"


def revision_preview_markdown_url(revision) -> str:
    return f"/preview/{revision_preview_token(revision)}.md"


def serialize_revision(rev, request=None) -> dict[str, Any]:
    from . import approvals as approvals_mod
    from .seo.site import absolute

    prev_rel = revision_preview_url(rev)
    prev_md_rel = revision_preview_markdown_url(rev)
    rev_rel = approvals_mod.approval_review_path(rev)
    return {
        "id": rev.pk,
        "entity_id": rev.entity_id,
        "entity_kind": rev.entity_kind,
        "revision_number": rev.revision_number,
        "state": rev.state,
        "via": rev.via,
        "actor_name": rev.actor_name,
        "operation": rev.operation,
        "comment": rev.comment,
        "diff_summary": rev.diff_summary or {},
        "blocks_count": len((rev.snapshot or {}).get("blocks") or []),
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
        "applied_at": rev.applied_at.isoformat() if rev.applied_at else None,
        "preview_url": absolute(prev_rel, request) if request is not None else prev_rel,
        "preview_markdown_url": absolute(prev_md_rel, request) if request is not None else prev_md_rel,
        "approval_review_url": absolute(rev_rel, request) if request is not None else rev_rel,
    }
