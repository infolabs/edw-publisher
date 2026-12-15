"""Editorial roles shared by the admin, REST and MCP contours.

Roles follow the legacy Alder matrix: journalist -> editor -> editor_in_chief.
A Django superuser acts as editor_in_chief.
"""
from __future__ import annotations

from django.apps import apps

from . import conf

JOURNALIST = "journalist"
EDITOR = "editor"
EDITOR_IN_CHIEF = "editor_in_chief"

ROLE_CHOICES = (
    (JOURNALIST, "Журналист"),
    (EDITOR, "Редактор"),
    (EDITOR_IN_CHIEF, "Главный редактор"),
)
ROLE_RANK = {None: 0, JOURNALIST: 1, EDITOR: 2, EDITOR_IN_CHIEF: 3}


def person_model():
    name = conf.get("PERSON_MODEL")
    return apps.get_model(name) if name else None


def get_person(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    model = person_model()
    if model is None:
        return None
    return model.objects.filter(user=user).first()


def get_role(user) -> str | None:
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if getattr(user, "is_superuser", False):
        return EDITOR_IN_CHIEF
    person = get_person(user)
    return getattr(person, "role", None) if person else None


def has_role(user, minimum: str) -> bool:
    return ROLE_RANK.get(get_role(user), 0) >= ROLE_RANK[minimum]
