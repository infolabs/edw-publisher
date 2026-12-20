"""Idempotent setup of 3-tier editorial groups and optional demo/MCP accounts."""
from __future__ import annotations

import secrets
from urllib.parse import urlparse

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

from edw_publisher import conf, editorial, roles


class Command(BaseCommand):
    help = "Настраивает группы прав редакции (журналист, редактор, главред) и сервисные/демо-аккаунты Person."

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-demo-users",
            action="store_true",
            help="Создать тестовых пользователей (demo_journalist, demo_editor, demo_chief, mcp_agent) для локального стенда.",
        )
        parser.add_argument(
            "--demo-password",
            default="",
            help="Пароль для демо-пользователей локального стенда (по умолчанию генерируется случайный токен).",
        )
        parser.add_argument(
            "--email-domain",
            default="",
            help="Домен для служебных e-mail демо-пользователей (по умолчанию берётся из SITE_URL или example.local).",
        )

    def handle(self, *args, **options):
        editorial.ensure_relation_terms()
        Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
        app_label = Pub._meta.app_label

        group_Matrix = {
            "publisher_journalists": (
                "add_publication", "change_publication", "view_publication",
                "view_page", "view_layouttemplate", "view_person",
                "view_datamart", "view_term",
            ),
            "publisher_editors": (
                "add_publication", "change_publication", "view_publication",
                "add_page", "change_page", "view_page",
                "view_layouttemplate", "view_person", "view_editorialevent", "view_aimodelartifact",
                "add_datamart", "change_datamart", "delete_datamart", "view_datamart",
                "add_term", "change_term", "delete_term", "view_term",
            ),
            "publisher_chiefs": (
                "add_publication", "change_publication", "delete_publication", "view_publication",
                "add_page", "change_page", "delete_page", "view_page",
                "add_layouttemplate", "change_layouttemplate", "view_layouttemplate",
                "add_person", "change_person", "view_person",
                "add_datamart", "change_datamart", "delete_datamart", "view_datamart",
                "add_term", "change_term", "delete_term", "view_term",
                "view_editorialevent", "view_aidecisiontrace", "view_aijob",
                "add_aimodelartifact", "change_aimodelartifact", "view_aimodelartifact",
            ),
        }

        groups: dict[str, Group] = {}
        for gname, codenames in group_Matrix.items():
            grp, _ = Group.objects.get_or_create(name=gname)
            perms = Permission.objects.filter(content_type__app_label=app_label, codename__in=codenames)
            grp.permissions.set(perms)
            groups[gname] = grp

        self.stdout.write(self.style.SUCCESS(f"Группы редакции синхронизированы ({', '.join(groups)})."))

        if options["with_demo_users"]:
            User = get_user_model()
            Person = apps.get_model(conf.get("PERSON_MODEL"))
            pw = options["demo_password"] or secrets.token_urlsafe(16)
            generated_pw = not bool(options["demo_password"])
            site_host = (urlparse(str(conf.get("SITE_URL") or "")).hostname or "").strip()
            email_domain = (options.get("email_domain") or site_host or "example.local").strip()
            specs = [
                ("demo_journalist", "Анна Журналистова", roles.JOURNALIST, "publisher_journalists", False),
                ("demo_editor", "Борис Редакторов", roles.EDITOR, "publisher_editors", False),
                ("demo_chief", "Виктор Главредов", roles.EDITOR_IN_CHIEF, "publisher_chiefs", False),
                ("mcp_agent", "MCP Editorial Agent", roles.EDITOR, "publisher_editors", True),
            ]
            for uname, full_name, role_key, gname, is_agent in specs:
                user, created = User.objects.get_or_create(
                    username=uname,
                    defaults={"is_staff": True, "email": f"{uname}@{email_domain}"},
                )
                user.is_staff = True
                if created or pw:
                    user.set_password(pw)
                user.save()
                user.groups.set([groups[gname]])
                person = Person.objects.filter(user=user).first()
                if person is None:
                    Person.objects.create(
                        name=full_name,
                        user=user,
                        role=role_key,
                        position="Сервисный ИИ-агент" if is_agent else dict(roles.ROLE_CHOICES)[role_key],
                        is_anonymous=is_agent,
                        is_service_agent=is_agent,
                        active=True,
                    )
                else:
                    person.role = role_key
                    person.is_service_agent = is_agent
                    person.active = True
                    person.save()
            self.stdout.write(
                self.style.SUCCESS(
                    "Демо-учётки созданы: demo_journalist (journalist), demo_editor (editor), "
                    "demo_chief (editor_in_chief), mcp_agent (service editor)."
                    + (f" Сгенерированный демо-пароль: {pw}" if generated_pw else "")
                )
            )
