"""Editorial workflow service: one entry point for admin, REST and MCP.

Checks the role matrix, requires comments where Alder did, writes the
editorial journal, maintains Publication → Person relations and records the
human-gold AI trace on publication.
"""
from __future__ import annotations

import logging
import os

from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django_fsm import can_proceed, has_transition_perm

from . import conf, roles
from .models.publication import COMMENT_REQUIRED, PUBLISHED
from .seo.og import ensure_og_cover

log = logging.getLogger(__name__)

# Relation term slugs are the legacy Alder ones, so migrated relations keep working.
REL_OWNER = "publication-owner"
REL_JOURNALIST = "journalist"
REL_EDITOR = "editor"
REL_CHIEF = "editor_in_chief"
REL_NAMES = {REL_OWNER: "Владелец", REL_JOURNALIST: "Журналист", REL_EDITOR: "Редактор",
             REL_CHIEF: "Главный редактор"}
REL_ROOT_SLUG = "publication-rel"

TRANSITION_ROLE_REL = {
    "send_to_editing": REL_JOURNALIST,
    "to_draft": REL_EDITOR,
    "send_to_approval": REL_EDITOR,
    "return_to_editing": REL_CHIEF,
    "publish": REL_CHIEF,
    "unpublish": REL_CHIEF,
}


def ensure_relation_terms() -> dict[str, int]:
    from edw.models.term import TermModel

    ids = {}
    existing = {t.slug: t for t in TermModel.objects.filter(slug__in=list(REL_NAMES))}
    root = None
    for slug, name in REL_NAMES.items():
        term = existing.get(slug)
        if term is None:
            if root is None:
                root = TermModel.objects.filter(slug=REL_ROOT_SLUG, parent=None).first() or \
                    TermModel.objects.create(slug=REL_ROOT_SLUG, name="Роли в публикации", parent=None,
                                             semantic_rule=TermModel.OR_RULE)
            term = TermModel(slug=slug, name=name, parent=root, semantic_rule=TermModel.OR_RULE)
            term.attributes.is_relation = True
            term.save()
        ids[slug] = term.pk
    return ids


def available_transitions(entity, user, *, via: str = "admin") -> list[dict]:
    out = []
    mcp_allow = via == "mcp" and effective_mcp_publish_policy(user) == "allow_publish" and roles.has_role(user, roles.EDITOR)
    for t in entity.get_available_status_transitions():
        method = getattr(entity, t.name)
        if has_transition_perm(method, user) or (mcp_allow and t.name in ("publish", "unpublish")):
            out.append({"name": t.name, "target": t.target, "label": (t.custom or {}).get("label", t.name),
                        "comment_required": t.name in COMMENT_REQUIRED})
    return out


def effective_mcp_publish_policy(user=None) -> str:
    # 1. Explicit env override for CI/tests if set
    env_val = (os.environ.get("EDW_MCP_PUBLISH_POLICY") or "").strip()
    if env_val in ("draft_only", "allow_publish"):
        return env_val

    # 2. Per-agent override on Person card in Admin
    if user is not None and getattr(user, "is_authenticated", False):
        person = roles.get_person(user)
        override = getattr(person, "mcp_publish_policy_override", "inherit") if person is not None else "inherit"
        if override in ("draft_only", "allow_publish"):
            return override

    # 3. Portal-wide Admin setting in SitePortalSettings
    try:
        from .seo.site import site_settings

        s = site_settings()
        db_policy = getattr(s, "mcp_publish_policy", "") if s is not None else ""
        if db_policy in ("draft_only", "allow_publish"):
            return db_policy
    except Exception:
        pass

    return conf.get("MCP_PUBLISH_POLICY") or "draft_only"


def _notify_transition(entity, actor, transition_name: str, from_state: str, to_state: str, comment: str) -> None:
    if not conf.get("EDITORIAL_NOTIFICATIONS") or not apps.is_installed("post_office"):
        return
    try:
        from post_office import mail

        owners = entity.get_forward_related_entities(REL_OWNER)
        recipients = [
            p.user.email
            for p in owners
            if getattr(p, "user", None) and getattr(p.user, "email", "") and p.user_id != getattr(actor, "pk", None)
        ]
        if not recipients:
            return
        subject = f"[Редакция] Материал #{entity.pk} «{getattr(entity, 'title', '')[:60]}»: {from_state} → {to_state}"
        body = (
            f"Переход: {transition_name} ({from_state} → {to_state})\n"
            f"Инициатор: {actor}\n"
            f"Комментарий: {comment or '—'}\n"
        )
        mail.send(recipients, subject=subject, message=body, priority="medium")
    except Exception as exc:  # pragma: no cover
        log.info("editorial notification skipped: %s", exc)


def run_transition(entity, name: str, user, comment: str = "", via: str = "admin"):
    method = getattr(entity, name, None)
    if method is None or not hasattr(method, "_django_fsm"):
        raise ValidationError(f"Неизвестный переход: {name}")
    if not can_proceed(method):
        raise ValidationError(f"Переход «{name}» недоступен из статуса «{entity.status}»")
    policy = effective_mcp_publish_policy(user) if via == "mcp" else None
    mcp_allow_publish = via == "mcp" and policy == "allow_publish" and roles.has_role(user, roles.EDITOR)
    if via == "mcp" and name == "publish" and policy != "allow_publish":
        raise PermissionDenied("Политика MCP запрещает публикацию (draft_only)")
    if not (has_transition_perm(method, user) or (mcp_allow_publish and name in ("publish", "unpublish"))):
        raise PermissionDenied(f"Недостаточно прав для перехода «{name}»")
    if name in COMMENT_REQUIRED and not (comment or "").strip():
        raise ValidationError("Для этого перехода нужен комментарий")

    from_state = entity.status
    with transaction.atomic():
        method()
        entity.save()
        log_event(entity, user, name, from_state, entity.status, comment, via)
        _assign_people(entity, user, name, from_state)
    _notify_transition(entity, user, name, from_state, entity.status, comment)
    if entity.status == PUBLISHED:
        ensure_og_cover(entity)
        from .ai.service import record_gold

        record_gold(entity)
    from .cache import invalidate_entity
    from .crosspost.outbox import schedule_outbound_sync

    invalidate_entity(entity)
    schedule_outbound_sync(entity)
    return entity


def log_event(entity, user, transition, from_state, to_state, comment="", via="admin", changed_fields=None):
    name = conf.get("EDITORIAL_EVENT_MODEL")
    if not name:
        return None
    Event = apps.get_model(name)
    return Event.objects.create(
        entity_id=entity.pk, actor=user if getattr(user, "pk", None) else None,
        actor_role=roles.get_role(user) or "", via=via, transition=transition or "",
        from_state=from_state or "", to_state=to_state or "", comment=comment or "",
        changed_fields=changed_fields or {},
    )


def _assign_people(entity, user, transition, from_state):
    person = roles.get_person(user)
    if person is None:
        return
    rel = TRANSITION_ROLE_REL.get(transition)
    ensure_relation_terms()
    if from_state == "draft" and not entity.get_forward_related_entities(REL_OWNER).exists():
        entity.set_forward_relations(REL_OWNER, [person.pk])
    if transition == "send_to_editing" and not entity.get_forward_related_entities(REL_JOURNALIST).exists():
        entity.set_forward_relations(REL_JOURNALIST, [person.pk])
    elif rel and rel != REL_JOURNALIST:
        entity.set_forward_relations(rel, [person.pk])
    if transition == "publish" and from_state == "draft":
        entity.set_forward_relations(REL_EDITOR, [person.pk])


def assign_author_on_create(entity, user):
    person = roles.get_person(user)
    if person is None:
        return
    ensure_relation_terms()
    if not entity.get_forward_related_entities(REL_OWNER).exists():
        entity.set_forward_relations(REL_OWNER, [person.pk])
    if not entity.get_forward_related_entities(REL_JOURNALIST).exists():
        entity.set_forward_relations(REL_JOURNALIST, [person.pk])


def can_edit(entity, user, *, via: str = "admin") -> bool:
    """Published materials are editable by the editor-in-chief only (or MCP editor when allow_publish is active)."""
    if getattr(entity, "status", None) == PUBLISHED:
        if via == "mcp" and effective_mcp_publish_policy(user) == "allow_publish" and roles.has_role(user, roles.EDITOR):
            return True
        return roles.has_role(user, roles.EDITOR_IN_CHIEF)
    return roles.has_role(user, roles.JOURNALIST)
