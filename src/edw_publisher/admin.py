"""Reusable Django 6.1 admin classes for ``edw-publisher`` built on ``edw.admin.modern``."""
from __future__ import annotations

import hashlib
from urllib.parse import urlencode

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models as django_models, transaction
from django.db.models import Case, IntegerField, Max, Q, Value, When
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import escape, format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_POST

from edw.admin.modern import (
    EntityActiveListFilter,
    EntityRelationListFilter,
    EntityTermsTreeFilter,
    ModernDataMartAdmin,
    ModernEntityChildAdmin,
    ModernEntityParentAdmin,
    ModernTermAdmin,
    edw_entity_inlines,
    invalidate_edw_caches,
    parse_positive_int,
)
from edw.admin.bulk_actions import EntityBulkActionsMixin

from . import cache as pub_cache, conf, editorial, roles
from .dashboard import configure_publisher_admin_dashboard
from .blocks import registry as block_registry
from .models.publication import COMMENT_REQUIRED
from .seo.og import ensure_og_cover, ensure_page_og_cover
from .template_sandbox import (
    TemplateSandboxError,
    audit_and_compile,
    get_sandbox_engine,
    inspect_filesystem_chain,
    select_filesystem_template,
)
from .views.public import preview_markdown_url, preview_url, render_page, render_person, render_publication


class BulkPublicationTransitionForm(forms.Form):
    TRANSITION_CHOICES = (
        ("send_to_editing", "На редактирование (Черновик → На редактировании)"),
        ("send_to_approval", "На утверждение (На редактировании → На утверждении)"),
        ("publish", "Опубликовать (→ Опубликовано)"),
        ("return_to_editing", "Вернуть на доработку редактору (требуется комментарий)"),
        ("to_draft", "Вернуть в черновик журналисту (требуется комментарий)"),
        ("unpublish", "Снять с публикации / в черновик (требуется комментарий)"),
    )
    transition = forms.ChoiceField(
        label="Переход редакционного цикла (FSM)",
        choices=TRANSITION_CHOICES,
        widget=forms.RadioSelect,
        initial="publish",
    )
    comment = forms.CharField(
        label="Комментарий редакции",
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Обязателен при возврате на доработку или снятии с публикации..."}),
    )

    def clean(self):
        cleaned = super().clean()
        tr = cleaned.get("transition")
        comment = (cleaned.get("comment") or "").strip()
        if tr in COMMENT_REQUIRED and not comment:
            self.add_error("comment", "Для выбранного возврата или снятия с публикации необходим комментарий.")
        cleaned["comment"] = comment
        return cleaned


def _apply_bulk_publication_transition(pks: list[int], transition_name: str, comment: str, user) -> dict:
    from edw.models.entity import EntityModel

    Entity = EntityModel.materialized
    applied = 0
    skipped = 0
    denied = 0
    for ent in Entity.objects.filter(pk__in=pks):
        real = ent.get_real_instance() if hasattr(ent, "get_real_instance") else ent
        if not hasattr(real, "get_available_status_transitions"):
            skipped += 1
            continue
        try:
            editorial.run_transition(real, transition_name, user, comment=comment, via="admin")
            applied += 1
        except PermissionDenied:
            denied += 1
        except ValidationError:
            skipped += 1
    return {"applied": applied, "skipped": skipped, "denied": denied}


class BulkS1AutoTagForm(forms.Form):
    MODE_CHOICES = (
        ("add", "Дополнить существующие термины новыми рекомендациями Laya / S1 (не удаляя текущие рубрики и XOR-группы)"),
        ("replace", "Перезаписать ветки ИИ-классификации рекомендациями Laya / S1"),
    )
    mode = forms.ChoiceField(
        label="Режим применения терминов EDW",
        choices=MODE_CHOICES,
        widget=forms.RadioSelect,
        initial="add",
    )
    min_confidence = forms.FloatField(
        label="Минимальный порог уверенности S1 (0.30 – 0.99)",
        required=False,
        min_value=0.30,
        max_value=0.99,
        help_text="Оставьте пустым для калиброванного порога модели по умолчанию (0.54 для персон, 0.50 для публикаций).",
    )
    apply_layout = forms.BooleanField(
        label="Обновлять автоматический шаблон вёрстки (layout_key)",
        required=False,
        initial=False,
        help_text="По умолчанию выключено, чтобы сохранить индивидуальные макеты карточек (например, person_story или промо-лендинги).",
    )
    record_gold_for_live = forms.BooleanField(
        label="Зафиксировать как эталон обучения S1 (Gold Trace)",
        required=False,
        initial=False,
        help_text="Включайте только для проверенной вручную выборки, чтобы не дообучать модель на её собственных автопредсказаниях.",
    )


class S1BulkAutoTagMixin:
    @admin.action(description="ИИ-авторазметка терминов EDW (Laya / S1)")
    def bulk_ai_autotag_entities(self, request, queryset):
        if not roles.has_role(request.user, roles.JOURNALIST):
            raise PermissionDenied("Недостаточно прав для запуска пакетной ИИ-авторазметки.")
        from .ai import service as ai_service

        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_ai_autotag_entities",
            title="Массовая ИИ-авторазметка терминов EDW (Laya / System-One)",
            subtitle=(
                "Пакетный анализ выбранных персоналий, публикаций или страниц моделью Laya (System-One ONNX) "
                "с автоматическим проставлением тематических терминов и направлений компетенций EDW. "
                "Служебные учётные записи агентов пропускаются автоматически."
            ),
            form_class=BulkS1AutoTagForm,
            apply_fn=lambda pks, cd: ai_service.bulk_autotag_entities(
                pks,
                replace_branches=(cd.get("mode") == "replace"),
                min_confidence=cd.get("min_confidence"),
                apply_layout=bool(cd.get("apply_layout")),
                record_gold_for_live=bool(cd.get("record_gold_for_live", False)),
                actor=request.user,
                via="admin_bulk",
            ),
            format_success_message=lambda rep, _cd: (
                f"ИИ-авторазметка Laya ({', '.join(rep['backends']) or 'S1'}) завершена: "
                f"обработано {rep['processed']} объектов, обновлено {rep['updated_entities']} "
                f"(добавлено терминов: +{rep['added_terms_total']}"
                f"{', пропущено служебных: ' + str(rep['skipped_service']) if rep['skipped_service'] else ''}"
                f"{', ошибок: ' + str(rep['errors']) if rep['errors'] else ''})."
            ),
        )


class PublicationBulkTransitionMixin:
    @admin.action(description="Изменить статус выпуска (FSM) для выбранных публикаций")
    def bulk_transition_publications(self, request, queryset):
        return self._render_or_apply_bulk_action(
            request,
            queryset,
            action_name="bulk_transition_publications",
            title="Массовый переход статуса выпуска (FSM)",
            subtitle=(
                "Пакетный перевод публикаций по редакционному циклу с проверкой ролей "
                "и записью в журнал редакции. Неподходящие по текущему статусу или типу объекты пропускаются."
            ),
            form_class=BulkPublicationTransitionForm,
            apply_fn=lambda pks, cd: _apply_bulk_publication_transition(
                pks, cd["transition"], cd["comment"], request.user
            ),
            format_success_message=lambda rep, _cd: (
                f"Переход FSM выполнен для {rep['applied']} публикаций "
                f"(пропущено по статусу/типу: {rep['skipped']}, недостаточно прав: {rep['denied']})."
            ),
        )


_PUB_ASSET_VERSION = "v=9"


def _pub_static_v(rel_path: str) -> str:
    base = (getattr(settings, "STATIC_URL", None) or "/static/").rstrip("/")
    return f"{base}/{rel_path.lstrip('/')}?{_PUB_ASSET_VERSION}"


def _block_type_choices():
    return [(key, f"{label} ({key})") for key, label in block_registry.choices()]


class ContentBlockAdminForm(forms.ModelForm):
    block_type = forms.ChoiceField(label="Тип блока", choices=_block_type_choices)

    class Meta:
        fields = ("position", "block_type", "data", "skip_routing")

    @property
    def media(self):
        return super().media + forms.Media(
            css={"all": (_pub_static_v("edw_publisher/admin/block_editor.css"),)},
            js=(_pub_static_v("edw_publisher/admin/block_editor.js"),),
        )


def make_block_inline(block_model):
    class ContentBlockInline(admin.StackedInline):
        is_publisher_content_blocks = True
        model = block_model
        form = ContentBlockAdminForm
        fk_name = "entity"
        extra = 0
        ordering = ("position", "id")
        fields = (("block_type", "position", "skip_routing"), "data")

        @property
        def media(self):
            return super().media + forms.Media(
                css={"all": (_pub_static_v("edw_publisher/admin/block_editor.css"),)},
                js=(_pub_static_v("edw_publisher/admin/block_editor.js"),),
            )

    return ContentBlockInline


class _PublisherAdminLayoutMixin:
    formfield_overrides = {
        django_models.TextField: {
            "widget": admin.widgets.AdminTextareaWidget(attrs={"rows": 3}),
        },
    }

    @property
    def media(self):
        return super().media + forms.Media(
            css={"all": (_pub_static_v("edw_publisher/admin/block_editor.css"),)},
            js=(_pub_static_v("edw_publisher/admin/block_editor.js"),),
        )


class BaseTermAdmin(ModernTermAdmin):
    pass


class BaseDataMartAdmin(ModernDataMartAdmin):
    pass


class BaseEntityParentAdmin(S1BulkAutoTagMixin, PublicationBulkTransitionMixin, ModernEntityParentAdmin):
    list_display = ("id", "get_entity_name", "get_entity_type", "get_fsm_status", "active", "created_at", "updated_at")
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities", "bulk_transition_publications")

    @admin.display(description="Статус FSM")
    def get_fsm_status(self, obj):
        real = obj.get_real_instance()
        if hasattr(real, "get_status_display"):
            return real.get_status_display()
        if hasattr(real, "is_published"):
            return "Опубликована" if real.is_published else "Скрыта"
        return "—"


class PublicationAdminForm(forms.ModelForm):
    redirect_url = forms.CharField(
        label="URL перенаправления (редирект-публикация / СМИ)",
        required=False,
        max_length=500,
        help_text="Если указан (https://... или /media/...), карточка в витрине открывается в новой вкладке и перенаправляет на источник.",
        widget=admin.widgets.AdminTextInputWidget(attrs={"class": "vTextField", "placeholder": "https://..."}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        inst = getattr(self, "instance", None)
        if inst is not None and getattr(inst, "pk", None) and hasattr(inst, "get_redirect_url") and "redirect_url" in self.fields:
            self.fields["redirect_url"].initial = inst.get_redirect_url()

    def clean_redirect_url(self):
        val = self.cleaned_data.get("redirect_url") or ""
        inst_cls = type(self.instance) if getattr(self, "instance", None) is not None else None
        if inst_cls is not None and hasattr(inst_cls, "normalize_redirect_url"):
            return inst_cls.normalize_redirect_url(val, strict=True)
        return str(val).strip()


class BasePublicationAdmin(_PublisherAdminLayoutMixin, S1BulkAutoTagMixin, PublicationBulkTransitionMixin, ModernEntityChildAdmin):
    show_in_index = True
    form = PublicationAdminForm
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities", "bulk_transition_publications")
    change_form_template = "admin/edw_publisher/publication/change_form.html"
    list_display = (
        "id", "title", "status", "section_path", "effective_layout",
        "published_at", "origin_source", "statistic", "active",
    )
    list_display_links = ("id", "title")
    list_filter = (
        EntityTermsTreeFilter,
        "status",
        "origin_source",
        "pinned",
        EntityActiveListFilter,
        EntityRelationListFilter,
    )
    search_fields = ("=id", "title", "subtitle", "lead")
    readonly_fields = ("layout_key", "og_image_path", "statistic", "created_at", "updated_at")
    fieldsets = (
        ("Материал", {
            "fields": (
                "title",
                "subtitle",
                "lead",
                ("section_path", "tags", "active", "pinned"),
                "redirect_url",
            ),
        }),
        ("Классификация EDW и ИИ-авторазметка", {
            "fields": ("working_terms",),
        }),
        ("Выпуск и шаблон", {
            "fields": (
                ("status", "origin_source", "erid"),
                ("layout_key", "pinned_layout"),
                ("published_at", "publish_at"),
                ("unpublish_at", "archived_at"),
            ),
        }),
        ("GEO-капсула (для ИИ-поисковиков)", {
            "fields": ("geo_summary", "key_facts"),
            "classes": ("collapse",),
        }),
        ("SEO и служебные поля", {
            "fields": (
                ("seo_title", "legacy_url"),
                "meta_description",
                ("no_index", "og_image_path", "statistic"),
                ("created_at", "updated_at"),
            ),
            "classes": ("collapse",),
        }),
    )

    def get_inlines(self, request, obj=None):
        inlines = []
        block_name = conf.get("BLOCK_MODEL")
        if block_name:
            inlines.append(make_block_inline(apps.get_model(block_name)))
        inlines.extend(edw_entity_inlines())
        return inlines

    def has_change_permission(self, request, obj=None):
        base = super().has_change_permission(request, obj=obj)
        if not base or obj is None:
            return base
        return editorial.can_edit(obj, request.user) or request.method in ("GET", "HEAD", "OPTIONS")

    def save_model(self, request, obj, form, change):
        if change and not editorial.can_edit(obj, request.user):
            raise PermissionDenied("Опубликованные материалы редактирует только главный редактор.")
        super().save_model(request, obj, form, change)
        if not change:
            editorial.assign_author_on_create(obj, request.user)
        ensure_og_cover(obj)
        editorial.log_event(
            obj, request.user, "update" if change else "create",
            obj.status, obj.status, via="admin",
            changed_fields={k: str(form.cleaned_data.get(k))[:120] for k in form.changed_data if k != "working_terms"},
        )
        from .crosspost.outbox import schedule_outbound_sync

        schedule_outbound_sync(obj)

    def save_related(self, request, form, formsets, change):
        if (
            change
            and form.instance.pk
            and "edw_attributes" in form.cleaned_data
            and not roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
        ):
            from edw.models.related import EntityRelationModel

            existing_pairs = set(
                EntityRelationModel.objects.filter(from_entity_id=form.instance.pk)
                .values_list("term_id", "to_entity_id")
            )
            attrs = dict(form.cleaned_data["edw_attributes"] or {})
            submitted = list(attrs.get("relations") or [])
            submitted_pairs = {(int(r["term_id"]), int(r["to_entity_id"])) for r in submitted}
            removed = existing_pairs - submitted_pairs
            if removed:
                for tid, to_id in sorted(removed):
                    submitted.append({"term_id": tid, "to_entity_id": to_id})
                attrs["relations"] = submitted
                form.cleaned_data["edw_attributes"] = attrs
                self.message_user(
                    request,
                    "Удаление связей EntityRelation доступно только главному редактору (существующие связи сохранены).",
                    messages.WARNING,
                )
        super().save_related(request, form, formsets, change)
        if (
            form.instance
            and form.instance.pk
            and hasattr(form.instance, "set_redirect_url")
            and "redirect_url" in form.cleaned_data
            and "redirect_url" in form.changed_data
        ):
            form.instance.set_redirect_url(form.cleaned_data.get("redirect_url") or "")
        if form.instance and form.instance.pk:
            from .ai import service as ai_service

            ai_service.sync_entity_shape_and_layout(form.instance)
            ensure_og_cover(form.instance)
            pub_cache.invalidate_entity(form.instance)

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        context["publisher_entity_kind"] = "publication"
        if obj is not None:
            is_live = obj.is_live()
            context["publisher_status_code"] = obj.status
            context["publisher_status_label"] = obj.get_status_display()
            context["publisher_transitions"] = editorial.available_transitions(obj, request.user)
            context["publisher_is_live"] = is_live
            context["publisher_preview_url"] = preview_url(obj)
            context["publisher_preview_md_url"] = preview_markdown_url(obj)
            context["publisher_live_url"] = obj.get_detail_url()
            context["publisher_md_url"] = obj.get_markdown_url() if is_live else preview_markdown_url(obj)
            ev_model_name = conf.get("EDITORIAL_EVENT_MODEL")
            if ev_model_name:
                Event = apps.get_model(ev_model_name)
                context["publisher_editorial_events"] = list(
                    Event.objects.filter(entity_id=obj.pk).select_related("actor").order_by("-created_at")[:10]
                )
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)

    def response_change(self, request, obj):
        transition_name = request.POST.get("_fsm_transition")
        if transition_name:
            comment = request.POST.get("_fsm_comment", "")
            try:
                editorial.run_transition(obj, transition_name, request.user, comment=comment, via="admin")
                self.message_user(request, f"Статус изменён: «{obj.get_status_display()}».", messages.SUCCESS)
            except (ValidationError, PermissionDenied) as exc:
                self.message_user(request, str(exc), messages.ERROR)
            return HttpResponseRedirect(request.path)
        return super().response_change(request, obj)


class BasePageAdmin(_PublisherAdminLayoutMixin, S1BulkAutoTagMixin, ModernEntityChildAdmin):
    show_in_index = True
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities")
    change_list_template = "admin/edw_publisher/page/change_list.html"
    change_form_template = "admin/edw_publisher/page/change_form.html"
    PAGE_VIEW_SESSION_KEY = "edw_publisher_page_admin_view"
    _TABLE_ONLY_PARAMS = frozenset({
        "terms", "rel_subj", "rel_term", "active__exact",
        "is_published__exact", "in_navigation__exact", "o", "p", "all",
    })

    list_display = ("id", "title", "path", "is_published", "in_navigation", "layout_key", "position", "active")
    list_display_links = ("id", "title")
    list_filter = (EntityTermsTreeFilter, "is_published", "in_navigation", EntityActiveListFilter, EntityRelationListFilter)
    search_fields = ("=id", "title", "menu_title", "path", "slug")
    readonly_fields = ("path", "og_image_path", "created_at", "updated_at")
    fieldsets = (
        ("Страница и навигация", {
            "fields": (
                ("parent", "layout_key"),
                ("title", "menu_title"),
                ("slug", "path", "position"),
                ("is_published", "in_navigation", "in_sitemaps", "active"),
                "lead",
            ),
        }),
        ("Классификация EDW и ИИ-авторазметка", {
            "fields": ("working_terms",),
        }),
        ("GEO-капсула (для ИИ-поисковиков)", {
            "fields": ("geo_summary", "key_facts"),
            "classes": ("collapse",),
        }),
        ("SEO и Open Graph", {
            "fields": (
                ("seo_title", "legacy_url"),
                "meta_description",
                ("meta_keywords", "no_index"),
                ("og_image", "og_image_path"),
                ("created_at", "updated_at"),
            ),
            "classes": ("collapse",),
        }),
    )

    def get_urls(self):
        wrap = self.admin_site.admin_view
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        custom = [
            path("<int:object_id>/move/", wrap(require_POST(self.page_move_view)), name=f"{info}_move"),
        ]
        return custom + super().get_urls()

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        raw_parent = (request.GET.get("parent") or "").strip()
        parent_pk = None
        if raw_parent:
            try:
                parent_pk = parse_positive_int(raw_parent)
            except ValueError:
                parent_pk = None
        if "position" not in request.GET:
            max_pos = (
                self.model.objects.filter(parent_id=parent_pk)
                .aggregate(m=Max("position"))
                .get("m")
            )
            initial["position"] = 0 if max_pos is None else int(max_pos) + 1
        return initial

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied

        if request.method == "GET":
            explicit_view = request.GET.get("view")
            if explicit_view in ("tree", "list"):
                request.session[self.PAGE_VIEW_SESSION_KEY] = explicit_view
                if explicit_view == "list":
                    clean_params = {k: v for k, v in request.GET.items() if k != "view" and v != ""}
                    target = request.path + (f"?{urlencode(clean_params)}" if clean_params else "")
                    return HttpResponseRedirect(target)

            mode = request.session.get(self.PAGE_VIEW_SESSION_KEY, "tree")
            has_table_params = bool(set(request.GET.keys()) & self._TABLE_ONLY_PARAMS)
            if mode == "tree" and not has_table_params:
                return self.page_tree_view(request)

        return super().changelist_view(request, extra_context=extra_context)

    def page_tree_view(self, request):
        query = (request.GET.get("q") or "").strip()[:100]
        focus = (request.GET.get("focus") or "").strip()
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        add_url = reverse(f"admin:{info}_add")
        move_pattern = reverse(f"admin:{info}_move", args=[987654321])
        can_change = self.has_change_permission(request)
        can_add = self.has_add_permission(request)

        pages = list(self.model.objects.order_by("position", "id"))
        nodes: dict[int, dict] = {}
        for p in pages:
            is_home = p.path == "/"
            view_url = p.path if (p.is_published and p.active) else preview_url(p)
            nodes[p.pk] = {
                "id": p.pk,
                "parent_id": p.parent_id,
                "title": p.title,
                "menu_title": p.menu_title or "",
                "slug": p.slug or "",
                "path": p.path,
                "position": int(p.position or 0),
                "in_navigation": bool(p.in_navigation),
                "is_published": bool(p.is_published),
                "active": bool(p.active),
                "layout_key": p.layout_key or "",
                "is_home": is_home,
                "writable": can_change,
                "movable": can_change,
                "lock_parent": is_home,
                "appendable": can_add and not is_home,
                "change_url": reverse(f"admin:{info}_change", args=[p.pk]),
                "add_child_url": f"{add_url}?parent={p.pk}",
                "view_url": view_url,
                "tree_flags": [
                    ("active", "Опубликована и активна", bool(p.is_published and p.active)),
                ],
                "children": [],
                "focused": False,
            }

        raw_roots: list[dict] = []
        for row in nodes.values():
            parent_row = nodes.get(row["parent_id"])
            if parent_row is None:
                raw_roots.append(row)
            else:
                parent_row["children"].append(row)

        # Keep homepage "/" first among root nodes if positions tie, then order by (position, id)
        raw_roots.sort(key=lambda r: (0 if r["is_home"] else 1, r["position"], r["id"]))
        for r in nodes.values():
            r["children"].sort(key=lambda c: (c["position"], c["id"]))

        q_cf = query.casefold()

        def prune(node_list: list[dict], depth: int) -> list[dict]:
            kept: list[dict] = []
            for item in node_list:
                item["depth"] = depth
                item["children"] = prune(item["children"], depth + 1)
                item["focused"] = (str(item["id"]) == focus) or any(c["focused"] for c in item["children"])
                hay = " ".join(
                    (item["title"], item["menu_title"], item["slug"], item["path"], item["layout_key"])
                ).casefold()
                if not q_cf or item["children"] or q_cf in hay:
                    kept.append(item)
            return kept

        roots = prune(raw_roots, 0)
        ctx = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "app_label": self.opts.app_label,
            "title": "Страницы",
            "query": query,
            "roots": roots,
            "add_url": add_url,
            "move_pattern": move_pattern,
            "can_add": can_add,
        }
        return TemplateResponse(request, "admin/edw_publisher/page/page_tree.html", ctx)

    def page_move_view(self, request, object_id: int):
        if not self.has_change_permission(request):
            return JsonResponse({"status": "error", "message": "Недостаточно прав для изменения структуры страниц."}, status=403)
        raw_target = (request.POST.get("target_id") or "").strip()
        pos = (request.POST.get("position") or "").strip()
        try:
            target_id = parse_positive_int(raw_target)
        except ValueError:
            target_id = None
        if target_id is None or pos not in ("inside", "before", "after") or target_id == object_id:
            return JsonResponse({"status": "error", "message": "Некорректные параметры переноса страницы."}, status=400)

        with transaction.atomic():
            node = self.model.objects.select_for_update().filter(pk=object_id).first()
            target = self.model.objects.select_for_update().filter(pk=target_id).first()
            if node is None or target is None:
                return JsonResponse({"status": "error", "message": "Страница не найдена."}, status=404)

            if node.path == "/" and (pos == "inside" or target.parent_id is not None):
                return JsonResponse(
                    {"status": "error", "message": "Главная страница «/» всегда остаётся на верхнем уровне."},
                    status=400,
                )
            if pos == "inside" and target.path == "/":
                return JsonResponse(
                    {"status": "error", "message": "Разделы верхнего уровня размещаются рядом с главной страницей, а не внутри «/»."},
                    status=400,
                )

            new_parent = target if pos == "inside" else target.parent
            anc = new_parent
            depth_to_parent = 0
            while anc is not None:
                if anc.pk == node.pk:
                    return JsonResponse(
                        {"status": "error", "message": "Нельзя перенести страницу внутрь собственной подстраницы."},
                        status=400,
                    )
                depth_to_parent += 1
                if depth_to_parent > 8:
                    return JsonResponse({"status": "error", "message": "Превышена допустимая глубина вложенности страниц."}, status=400)
                anc = anc.parent

            old_parent_id = node.parent_id
            new_parent_id = new_parent.pk if new_parent is not None else None

            if node.path != "/" and not node.slug:
                node.slug = slugify(node.title)[:100] or f"page-{node.pk}"

            siblings = list(
                self.model.objects.filter(parent_id=new_parent_id)
                .exclude(pk=node.pk)
                .order_by("position", "id")
            )
            if pos == "inside":
                siblings.append(node)
            else:
                try:
                    t_idx = next(i for i, s in enumerate(siblings) if s.pk == target.pk)
                except StopIteration:
                    t_idx = len(siblings)
                insert_idx = t_idx if pos == "before" else t_idx + 1
                siblings.insert(insert_idx, node)

            try:
                if old_parent_id != new_parent_id:
                    node.parent = new_parent
                    node.full_clean()
                    node.save()
                    old_siblings = list(
                        self.model.objects.filter(parent_id=old_parent_id).order_by("position", "id")
                    )
                    for idx, old_sib in enumerate(old_siblings):
                        if old_sib.position != idx:
                            self.model.objects.filter(pk=old_sib.pk).update(position=idx)

                for idx, sib in enumerate(siblings):
                    if sib.position != idx:
                        self.model.objects.filter(pk=sib.pk).update(position=idx)
            except (ValidationError, IntegrityError) as exc:
                msg = exc.messages[0] if isinstance(exc, ValidationError) and exc.messages else str(exc)
                return JsonResponse({"status": "error", "message": msg or "Не удалось переместить страницу."}, status=400)

        pub_cache.invalidate_entity(node)
        invalidate_edw_caches(entity_ids=(node.pk,))
        paths = {str(pk): p for pk, p in self.model.objects.values_list("id", "path")}
        return JsonResponse({"status": "ok", "version": 1, "paths": paths})

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        ensure_page_og_cover(obj)
        pub_cache.invalidate_entity(obj)

    def save_related(self, request, form, formsets, change):
        from .ai import resolver as ai_resolver, service as ai_service

        super().save_related(request, form, formsets, change)
        ai_resolver.invalidate()
        try:
            ai_service.record_gold(form.instance)
        except Exception:
            pass

    def delete_model(self, request, obj):
        pk = obj.pk
        super().delete_model(request, obj)
        pub_cache.invalidate_entity(pk)

    def get_inlines(self, request, obj=None):
        inlines = []
        block_name = conf.get("BLOCK_MODEL")
        if block_name:
            inlines.append(make_block_inline(apps.get_model(block_name)))
        inlines.extend(edw_entity_inlines())
        return inlines

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        context["publisher_entity_kind"] = "page"
        if obj is not None:
            is_live = bool(obj.is_published and obj.active)
            context["publisher_is_live"] = is_live
            context["publisher_preview_url"] = preview_url(obj)
            context["publisher_preview_md_url"] = preview_markdown_url(obj)
            context["publisher_live_url"] = obj.path or "/"
            live_md = "/index.md" if (obj.path or "/") == "/" else (obj.path or "").rstrip("/") + ".md"
            context["publisher_md_url"] = live_md if is_live else preview_markdown_url(obj)
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)


class BasePersonAdmin(_PublisherAdminLayoutMixin, S1BulkAutoTagMixin, ModernEntityChildAdmin):
    show_in_index = True
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_ai_autotag_entities")
    change_form_template = "admin/edw_publisher/person/change_form.html"
    list_display = (
        "id", "name", "slug", "position", "experience_years", "is_published", "sort_order",
        "role", "is_service_agent", "active",
    )
    list_display_links = ("id", "name")
    list_editable = ("sort_order", "is_published")
    list_filter = (
        EntityTermsTreeFilter, "is_published", "role", "is_anonymous",
        "is_service_agent", EntityActiveListFilter, EntityRelationListFilter,
    )
    search_fields = ("=id", "name", "slug", "position", "headline", "bio", "geo_summary")
    readonly_fields = ("person_urls_preview", "created_at", "updated_at")
    fieldsets = (
        ("Персона и профиль CV", {
            "fields": (
                ("name", "slug", "section_path"),
                ("position", "experience_years", "sort_order"),
                ("is_published", "active", "layout_key"),
                "headline",
                "photo",
                "bio",
                "person_urls_preview",
            ),
        }),
        ("Классификация EDW и ИИ-авторазметка", {
            "fields": ("working_terms",),
        }),
        ("GEO-капсула и SEO профиля CV", {
            "fields": ("geo_summary", "key_facts", ("seo_title", "no_index"), "meta_description"),
            "classes": ("collapse",),
        }),
        ("Учётная запись, редакционная роль и политика MCP", {
            "fields": (
                ("user", "role", "mcp_publish_policy_override"),
                ("is_anonymous", "is_service_agent"),
                ("created_at", "updated_at"),
            ),
            "classes": ("collapse",),
        }),
    )

    @admin.display(description="Ссылки CV и предпросмотра")
    def person_urls_preview(self, obj):
        if not obj or not obj.pk:
            return "Будут доступны после сохранения"
        from .views.public import person_preview_url

        prev = person_preview_url(obj)
        live = obj.get_detail_url()
        md = obj.get_markdown_url()
        parts = [format_html('<a href="{}" target="_blank" rel="noopener">Предпросмотр CV ↗</a>', prev)]
        if obj.has_public_cv():
            parts.append(format_html('<a href="{}" target="_blank" rel="noopener">Публичная страница ({}) ↗</a>', live, live))
            if md:
                parts.append(format_html('<a href="{}" target="_blank" rel="noopener">Markdown ({}) ↗</a>', md, md))
        return format_html_join(mark_safe(" &nbsp;·&nbsp; "), "{}", ((p,) for p in parts))

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if not roles.has_role(request.user, roles.EDITOR_IN_CHIEF):
            for field in ("user", "role", "is_service_agent", "mcp_publish_policy_override"):
                if field not in ro:
                    ro.append(field)
        return tuple(ro)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        ensure_page_og_cover(obj)
        pub_cache.invalidate_entity(obj)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        if obj and getattr(obj, "pk", None) and obj.is_published and obj.active:
            from .ai import service as ai_service

            ai_service.record_gold(obj)
        pub_cache.invalidate_entity(obj)

    def get_inlines(self, request, obj=None):
        inlines = []
        block_name = conf.get("BLOCK_MODEL")
        if block_name:
            inlines.append(make_block_inline(apps.get_model(block_name)))
        inlines.extend(edw_entity_inlines())
        return inlines

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        context["publisher_entity_kind"] = "person"
        if obj is not None and getattr(obj, "pk", None):
            from .views.public import person_preview_url

            is_live = bool(obj.has_public_cv())
            prev_url = person_preview_url(obj)
            context["publisher_is_live"] = is_live
            context["publisher_preview_url"] = prev_url
            context["publisher_live_url"] = obj.get_detail_url() if is_live else prev_url
            context["publisher_md_url"] = obj.get_markdown_url() if is_live else ""
            ev_name = conf.get("EDITORIAL_EVENT_MODEL")
            if ev_name:
                Event = apps.get_model(ev_name)
                context["publisher_editorial_events"] = list(
                    Event.objects.filter(entity_id=obj.pk)
                    .select_related("actor")
                    .order_by("-created_at")[:10]
                )
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)


class BaseLayoutTemplateAdmin(_PublisherAdminLayoutMixin, ModernEntityChildAdmin):
    show_in_index = True
    allow_xor_working_terms = True
    change_form_template = "admin/edw_publisher/layouttemplate/change_form.html"
    list_display = (
        "id", "preview_thumbnail", "key", "title", "target",
        "usage_summary", "template_source_badge", "is_default", "active",
    )
    list_display_links = ("id", "key", "title")
    list_select_related = ("preview",)
    list_filter = (EntityTermsTreeFilter, "target", "is_default", EntityActiveListFilter, EntityRelationListFilter)
    search_fields = ("=id", "key", "title", "description")
    readonly_fields = ("preview_showcase", "created_at", "updated_at", "template_updated_at", "template_updated_by")
    fieldsets = (
        ("Шаблон вёрстки и правила семантической маршрутизации", {
            "fields": (
                "key", "title", "target", "is_default", "preview", "preview_showcase", "description",
                "active", "working_terms",
            ),
        }),
        ("Код шаблона и аудит переопределения", {
            "fields": (
                "template_code", "template_updated_at", "template_updated_by",
            ),
        }),
        ("Служебные даты", {
            "fields": ("created_at", "updated_at"),
            "classes": ("collapse",),
        }),
    )

    @admin.display(description="Превью")
    def preview_thumbnail(self, obj):
        if getattr(obj, "preview_id", None) and obj.preview:
            try:
                url = obj.preview.url
            except Exception:
                url = ""
            if url:
                return format_html(
                    '<a href="{}" target="_blank" rel="noopener" class="edwpub-lt-thumb-link" '
                    'title="Открыть полноразмерное превью «{}»">'
                    '<img src="{}" alt="{}" loading="lazy" '
                    'style="width:112px;height:72px;object-fit:cover;border-radius:6px;'
                    'border:1px solid rgba(148,163,184,0.35);display:block;background:#0f172a;">'
                    '</a>',
                    url,
                    obj.title,
                    url,
                    obj.title,
                )
        return format_html('<span style="color:#64748b;font-size:12px;">{}</span>', "—")

    @admin.display(description="Когда применять")
    def usage_summary(self, obj):
        desc = (obj.description or "").strip()
        if not desc:
            return format_html('<span style="color:#64748b;font-size:12px;">{}</span>', "—")
        short = desc if len(desc) <= 135 else (desc[:132].rstrip() + "…")
        return format_html(
            '<div title="{}" style="max-width:340px;font-size:12.5px;line-height:1.38;color:var(--body-quiet-color,#94a3b8);">{}</div>',
            desc,
            short,
        )

    @admin.display(description="Визуальный макет")
    def preview_showcase(self, obj):
        if obj is None or not getattr(obj, "pk", None):
            return format_html(
                '<span style="color:#94a3b8;font-size:12.5px;">{}</span>',
                "Сохраните карточку, чтобы прикрепить или сгенерировать превью шаблона.",
            )
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        live_url = reverse(f"admin:{info}_preview", args=[obj.pk])
        if getattr(obj, "preview_id", None) and obj.preview:
            try:
                img_url = obj.preview.url
            except Exception:
                img_url = ""
            if img_url:
                return format_html(
                    '<div class="edwpub-lt-showcase">'
                    '<a href="{}" target="_blank" rel="noopener" class="edwpub-lt-showcase__frame" '
                    'title="Открыть полноразмерное изображение превью в новой вкладке">'
                    '<img src="{}" alt="Превью шаблона {}" loading="lazy">'
                    '</a>'
                    '<div class="edwpub-lt-showcase__actions">'
                    '<a href="{}" target="_blank" rel="noopener" class="edwpub-btn">🔍 Полный размер превью ↗</a>'
                    '<a href="{}" target="_blank" rel="noopener" class="edwpub-btn edwpub-btn--primary">▶ Живой предпросмотр шаблона ↗</a>'
                    '</div></div>',
                    img_url,
                    img_url,
                    obj.title,
                    img_url,
                    live_url,
                )
        return format_html(
            '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
            '<span style="color:#94a3b8;font-size:12.5px;">Изображение превью не выбрано.</span>'
            '<a href="{}" target="_blank" rel="noopener" class="edwpub-btn">▶ Живой предпросмотр шаблона ↗</a>'
            '</div>',
            live_url,
        )

    @admin.display(description="Источник кода")
    def template_source_badge(self, obj):
        base_style = "display:inline-block;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:600;"
        if obj.is_db_override_active:
            return format_html(
                '<span style="{}background:rgba(222,43,65,0.18);color:#fda4af;border:1px solid rgba(222,43,65,0.45);">{}</span>',
                base_style,
                "БД (песочница)",
            )
        if obj.has_db_override:
            return format_html(
                '<span style="{}background:rgba(245,158,11,0.16);color:#fcd34d;border:1px solid rgba(245,158,11,0.4);">{}</span>',
                base_style,
                "БД (неактивен)",
            )
        return format_html(
            '<span style="{}background:rgba(34,197,94,0.14);color:#4ade80;border:1px solid rgba(34,197,94,0.35);">{}</span>',
            base_style,
            "Файл (Git)",
        )

    def can_edit_template_code(self, request) -> bool:
        return bool(
            request.user.is_active
            and request.user.is_superuser
            and conf.get("ALLOW_DB_TEMPLATES")
        )

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if not self.can_edit_template_code(request) and "template_code" not in ro:
            ro.append("template_code")
        return tuple(ro)

    def view_on_site(self, obj):
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        return reverse(f"admin:{info}_preview", args=[obj.pk])

    def get_inlines(self, request, obj=None):
        return edw_entity_inlines()

    def get_urls(self):
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        custom = [
            path(
                "validate/",
                self.admin_site.admin_view(require_POST(self.validate_template_view)),
                name=f"{info}_validate",
            ),
            path(
                "inspect-chain/",
                self.admin_site.admin_view(require_GET(self.inspect_chain_view)),
                name=f"{info}_inspect_chain",
            ),
            path(
                "preview-draft/",
                self.admin_site.admin_view(require_POST(self.preview_draft_new_view)),
                name=f"{info}_preview_draft",
            ),
            path(
                "<int:object_id>/preview/",
                self.admin_site.admin_view(self.preview_layout_view),
                name=f"{info}_preview",
            ),
            path(
                "<int:object_id>/reset-code/",
                self.admin_site.admin_view(require_POST(self.reset_template_code_view)),
                name=f"{info}_reset_code",
            ),
        ]
        return custom + super().get_urls()

    def _collect_preview_samples(self, key: str = "") -> list[dict]:
        samples: list[dict] = []
        pub_model_name = conf.get("PUBLICATION_MODEL")
        if pub_model_name:
            Pub = apps.get_model(pub_model_name)
            qs = Pub.objects.all()
            if key:
                qs = qs.annotate(
                    _match_rank=Case(
                        When(Q(pinned_layout=key) | Q(layout_key=key), then=Value(0)),
                        default=Value(1),
                        output_field=IntegerField(),
                    )
                ).order_by("_match_rank", "-published_at", "-id")
            else:
                qs = qs.order_by("-published_at", "-id")
            for p in qs[:20]:
                eff = p.effective_layout or "—"
                samples.append({
                    "id": p.pk,
                    "kind": "publication",
                    "layout_key": eff,
                    "label": f"#{p.pk} · {p.title[:70]} [{p.get_status_display()} · {eff}]",
                })

        page_model_name = conf.get("PAGE_MODEL")
        if page_model_name:
            Page = apps.get_model(page_model_name)
            qs = Page.objects.all()
            if key:
                home_q = Q(path="/") if key == "home" else Q()
                qs = qs.annotate(
                    _match_rank=Case(
                        When(Q(layout_key=key) | home_q, then=Value(0)),
                        default=Value(1),
                        output_field=IntegerField(),
                    )
                ).order_by("_match_rank", "path", "id")
            else:
                qs = qs.order_by("path", "id")
            for pg in qs[:20]:
                eff = pg.layout_key or ("home" if pg.path == "/" else "page")
                samples.append({
                    "id": pg.pk,
                    "kind": "page",
                    "layout_key": eff,
                    "label": f"#{pg.pk} · {pg.path} — {pg.title[:55]} [{eff}]",
                })

        person_model_name = conf.get("PERSON_MODEL")
        if person_model_name:
            Person = apps.get_model(person_model_name)
            p_qs = Person.objects.filter(active=True, is_anonymous=False).order_by("-is_published", "sort_order", "id")
            for per in p_qs[:20]:
                eff = per.effective_layout or "person"
                samples.append({
                    "id": per.pk,
                    "kind": "person",
                    "layout_key": eff,
                    "label": f"#{per.pk} · {per.name[:55]} [{eff}]",
                })
        return samples

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        target = obj.target if obj is not None else (request.POST.get("target") or "publication")
        key = obj.key if obj is not None else (request.POST.get("key") or "")
        chain_info = inspect_filesystem_chain(target, key)
        can_edit = self.can_edit_template_code(request)
        allow_db = bool(conf.get("ALLOW_DB_TEMPLATES"))

        updated_at_display = ""
        updated_by_display = ""
        if obj is not None and obj.template_updated_at:
            updated_at_display = date_format(
                timezone.localtime(obj.template_updated_at),
                format="DATETIME_FORMAT",
                use_l10n=True,
            )
        if obj is not None and obj.template_updated_by_id:
            updated_by_display = str(obj.template_updated_by)

        preview_endpoint = reverse(f"admin:{info}_preview", args=[obj.pk]) if obj is not None else ""
        context["layout_preview_url"] = preview_endpoint
        context["layout_studio"] = {
            "can_edit": can_edit,
            "allow_db_templates": allow_db,
            "is_superuser": bool(request.user.is_superuser),
            "target": target,
            "key": key,
            "has_db_override": bool(obj and obj.has_db_override),
            "is_db_override_active": bool(obj and obj.is_db_override_active),
            "initial_code": (obj.template_code if obj is not None else "") or "",
            "updated_at_display": updated_at_display,
            "updated_by_display": updated_by_display,
            "chain_info": chain_info,
            "samples": self._collect_preview_samples(key),
            "allowed_libraries": sorted(get_sandbox_engine().libraries.keys()),
            "urls": {
                "validate": reverse(f"admin:{info}_validate"),
                "inspect_chain": reverse(f"admin:{info}_inspect_chain"),
                "preview": preview_endpoint,
                "preview_draft": reverse(f"admin:{info}_preview_draft"),
                "reset_code": reverse(f"admin:{info}_reset_code", args=[obj.pk]) if obj is not None else "",
            },
        }
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)

    def save_model(self, request, obj, form, change):
        prev = None
        if change and obj.pk:
            prev = type(obj).objects.filter(pk=obj.pk).values("key", "template_code").first()
        prev_code = ((prev or {}).get("template_code") or "").strip()

        if not self.can_edit_template_code(request):
            obj.template_code = prev_code

        new_code = (obj.template_code or "").strip()
        obj.template_code = new_code
        code_changed = prev_code != new_code
        if code_changed:
            obj.template_updated_at = timezone.now()
            obj.template_updated_by = request.user

        super().save_model(request, obj, form, change)
        if prev and prev["key"] != obj.key:
            pub_cache.invalidate_layout(prev["key"])
        pub_cache.invalidate_layout(obj.key)

        if code_changed:
            editorial.log_event(
                obj,
                request.user,
                "template_code_update" if new_code else "template_code_reset",
                "db" if prev_code else "file",
                "db" if new_code else "file",
                via="admin",
                changed_fields={
                    "key": obj.key,
                    "sha256_before": hashlib.sha256(prev_code.encode("utf-8")).hexdigest()[:16] if prev_code else "",
                    "sha256_after": hashlib.sha256(new_code.encode("utf-8")).hexdigest()[:16] if new_code else "",
                    "lines": len(new_code.splitlines()) if new_code else 0,
                },
            )

    def save_related(self, request, form, formsets, change):
        from .ai import resolver as ai_resolver, service as ai_service

        super().save_related(request, form, formsets, change)
        ai_resolver.invalidate()
        try:
            ai_service.record_gold(form.instance)
        except Exception:
            pass

    def delete_model(self, request, obj):
        old_key = obj.key
        super().delete_model(request, obj)
        pub_cache.invalidate_layout(old_key)

    # --- Custom Admin Endpoints ------------------------------------------------

    def validate_template_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        code = (request.POST.get("code") or "").strip()
        if not code:
            return JsonResponse({"ok": True, "empty": True, "lines": 0, "blocks": [], "libraries": []})
        try:
            _, report = audit_and_compile(code)
        except TemplateSandboxError as exc:
            return JsonResponse({"ok": False, "error": exc.message, "lineno": exc.lineno}, status=400)
        return JsonResponse({
            "ok": True,
            "empty": False,
            "parent": report.parent_template,
            "blocks": [name for name, _ in report.blocks],
            "libraries": report.loaded_libraries,
            "includes": report.included_templates,
            "lines": report.line_count,
        })

    def inspect_chain_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        target = (request.GET.get("target") or "publication").strip()
        if target not in ("publication", "page", "person"):
            target = "publication"
        key = slugify(request.GET.get("key") or "")[:64]
        return JsonResponse(inspect_filesystem_chain(target, key))

    def reset_template_code_view(self, request, object_id: int):
        if not self.can_edit_template_code(request):
            raise PermissionDenied("Сброс кода шаблона в БД доступен только суперпользователю.")
        obj = get_object_or_404(self.model, pk=object_id)
        prev_code = (obj.template_code or "").strip()
        if prev_code:
            obj.template_code = ""
            obj.template_updated_at = timezone.now()
            obj.template_updated_by = request.user
            obj.save(update_fields=["template_code", "template_updated_at", "template_updated_by"])
            pub_cache.invalidate_layout(obj.key)
            editorial.log_event(
                obj,
                request.user,
                "template_code_reset",
                "db",
                "file",
                via="admin",
                changed_fields={
                    "key": obj.key,
                    "sha256_before": hashlib.sha256(prev_code.encode("utf-8")).hexdigest()[:16],
                },
            )
            self.message_user(
                request,
                f"Переопределение в БД для «{obj.key}» сброшено. Активен штатный файловый шаблон из Git.",
                messages.SUCCESS,
            )
        info = f"{self.opts.app_label}_{self.opts.model_name}"
        return HttpResponseRedirect(reverse(f"admin:{info}_change", args=[obj.pk]))

    def _pick_sample_entity(self, target: str, key: str, raw_sample_id: str):
        model_map = {
            "page": "PAGE_MODEL",
            "person": "PERSON_MODEL",
            "publication": "PUBLICATION_MODEL",
        }
        model_key = model_map.get(target, "PUBLICATION_MODEL")
        model_name = conf.get(model_key)
        if not model_name:
            return None
        Model = apps.get_model(model_name)
        if raw_sample_id:
            try:
                sid = parse_positive_int(raw_sample_id)
                found = Model.objects.filter(pk=sid).first()
                if found is not None:
                    return found
            except ValueError:
                pass
        if target == "person":
            if key and hasattr(Model, "layout_key"):
                matched = Model.objects.filter(active=True, is_anonymous=False, layout_key=key).order_by("-is_published", "sort_order", "id").first()
                if matched is not None:
                    return matched
            return (
                Model.objects.filter(active=True, is_anonymous=False).order_by("-is_published", "sort_order", "id").first()
                or Model.objects.order_by("id").first()
            )
        if target == "page":
            if key == "home":
                home = Model.objects.filter(path="/").first()
                if home is not None:
                    return home
            if key:
                matched = Model.objects.filter(layout_key=key).order_by("path").first()
                if matched is not None:
                    return matched
            return Model.objects.order_by("path").first()

        if key:
            matched = Model.objects.filter(Q(pinned_layout=key) | Q(layout_key=key)).order_by("-published_at", "-id").first()
            if matched is not None:
                return matched
        return Model.objects.order_by("-published_at", "-id").first()

    def _render_preview_error(self, title: str, detail: str, *, lineno: int | None = None) -> HttpResponse:
        line_badge = f"<p style='margin:6px 0 0;color:#fca5a5;'>Строка ошибки: <strong>{lineno}</strong></p>" if lineno else ""
        body = (
            "<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
            f"<title>{escape(title)}</title></head>"
            "<body style='margin:0;padding:32px;background:#0f172a;color:#e2e8f0;font-family:system-ui,-apple-system,sans-serif;'>"
            "<div style='max-width:780px;margin:0 auto;padding:22px 26px;background:#1e293b;border:1px solid #ef4444;border-radius:10px;'>"
            f"<h2 style='margin:0 0 10px;color:#fecaca;font-size:18px;'>✕ {escape(title)}</h2>"
            f"<pre style='margin:0;white-space:pre-wrap;color:#fde68a;font-size:13.5px;line-height:1.5;'>{escape(detail)}</pre>"
            f"{line_badge}"
            "<p style='margin:14px 0 0;font-size:12.5px;color:#94a3b8;'>"
            "Примечание: на публичном сайте при любой runtime-ошибке шаблона из БД автоматически срабатывает "
            "безопасный откат (fail-safe) на штатный файловый шаблон из Git без ошибки 500."
            "</p></div></body></html>"
        )
        return HttpResponse(body, status=422, content_type="text/html; charset=utf-8")

    def _inject_preview_banner(self, resp: HttpResponse, *, layout_label: str, source_label: str, sample_label: str) -> HttpResponse:
        ctype = resp.get("Content-Type", "")
        if "text/html" not in ctype:
            return resp
        banner = (
            '<div id="edwpub-preview-pill" style="position:fixed;bottom:14px;right:14px;z-index:99999;'
            'display:flex;align-items:center;gap:10px;padding:8px 14px;border-radius:8px;'
            'background:rgba(15,23,42,0.94);color:#f8fafc;border:1px solid #334155;'
            'box-shadow:0 8px 24px rgba(0,0,0,0.35);font:12.5px/1.4 system-ui,-apple-system,sans-serif;">'
            f'<span>Предпросмотр шаблона <strong>{escape(layout_label)}</strong> · '
            f'Источник: <strong style="color:#38bdf8;">{escape(source_label)}</strong> · '
            f'Материал: {escape(sample_label)}</span>'
            '<button type="button" onclick="this.parentNode.remove()" '
            'style="background:transparent;border:none;color:#94a3b8;font-size:16px;cursor:pointer;padding:0 4px;" '
            'aria-label="Скрыть">×</button></div>'
        )
        html = resp.content.decode(resp.charset or "utf-8", errors="replace")
        lower = html.lower()
        idx = lower.rfind("</body>")
        if idx != -1:
            html = html[:idx] + banner + html[idx:]
        else:
            html += banner
        resp.content = html.encode(resp.charset or "utf-8")
        return resp

    def _execute_layout_preview(self, request, *, target: str, key: str, title: str, raw_sample_id: str,
                                mode: str, code_to_compile: str = "") -> HttpResponse:
        sample = self._pick_sample_entity(target, key, raw_sample_id)
        if sample is None:
            return self._render_preview_error(
                "Нет материала для предпросмотра",
                "В базе данных пока нет ни одной записи выбранного типа (Публикация / Страница).",
            )

        if mode == "file":
            tpl = select_filesystem_template(target, key)
            source_label = "Файл (Git)"
        else:
            try:
                tpl, _ = audit_and_compile(code_to_compile)
            except TemplateSandboxError as exc:
                return self._render_preview_error(
                    "Ошибка компиляции шаблона в песочнице",
                    exc.message,
                    lineno=exc.lineno,
                )
            source_label = "Черновик из редактора" if mode == "draft" else "БД (песочница)"

        try:
            if target == "page":
                resp = render_page(request, sample, preview=True, template_override=tpl, layout_key_override=key)
                sample_label = f"#{sample.pk} ({sample.path})"
            elif target == "person":
                resp = render_person(request, sample, preview=True, template_override=tpl, layout_key_override=key)
                sample_label = f"#{sample.pk} «{sample.name[:45]}»"
            else:
                resp = render_publication(request, sample, preview=True, template_override=tpl, layout_key_override=key)
                sample_label = f"#{sample.pk} «{sample.title[:45]}»"
        except Exception as exc:
            lineno = getattr(getattr(exc, "token", None), "lineno", None)
            return self._render_preview_error(
                "Ошибка выполнения (runtime) при рендере шаблона",
                f"{type(exc).__name__}: {exc}",
                lineno=lineno,
            )

        return self._inject_preview_banner(
            resp,
            layout_label=f"{title} ({key})" if key else title,
            source_label=source_label,
            sample_label=sample_label,
        )

    def preview_layout_view(self, request, object_id: int):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = get_object_or_404(self.model, pk=object_id)
        raw_sample_id = (request.POST.get("sample_id") or request.GET.get("sample_id") or "").strip()

        if request.method == "POST":
            if not self.can_edit_template_code(request):
                raise PermissionDenied("Предпросмотр черновика кода доступен только суперпользователю.")
            draft_code = (request.POST.get("draft_code") or "").strip()
            target = (request.POST.get("target") or obj.target).strip()
            if target not in ("publication", "page", "person"):
                target = obj.target
            key = slugify(request.POST.get("key") or obj.key)[:64] or obj.key
            if not draft_code:
                return self._execute_layout_preview(
                    request, target=target, key=key, title=obj.title,
                    raw_sample_id=raw_sample_id, mode="file",
                )
            return self._execute_layout_preview(
                request, target=target, key=key, title=obj.title,
                raw_sample_id=raw_sample_id, mode="draft", code_to_compile=draft_code,
            )

        force_file = (request.GET.get("source") or "").strip() == "file"
        if not force_file and obj.is_db_override_active:
            return self._execute_layout_preview(
                request, target=obj.target, key=obj.key, title=obj.title,
                raw_sample_id=raw_sample_id, mode="db", code_to_compile=obj.template_code,
            )
        return self._execute_layout_preview(
            request, target=obj.target, key=obj.key, title=obj.title,
            raw_sample_id=raw_sample_id, mode="file",
        )

    def preview_draft_new_view(self, request):
        if not self.can_edit_template_code(request):
            raise PermissionDenied("Предпросмотр черновика кода доступен только суперпользователю.")
        target = (request.POST.get("target") or "publication").strip()
        if target not in ("publication", "page", "person"):
            target = "publication"
        key = slugify(request.POST.get("key") or "")[:64]
        raw_sample_id = (request.POST.get("sample_id") or "").strip()
        draft_code = (request.POST.get("draft_code") or "").strip()
        if not draft_code:
            return self._execute_layout_preview(
                request, target=target, key=key, title=key or "Новый шаблон",
                raw_sample_id=raw_sample_id, mode="file",
            )
        return self._execute_layout_preview(
            request, target=target, key=key, title=key or "Новый шаблон",
            raw_sample_id=raw_sample_id, mode="draft", code_to_compile=draft_code,
        )


class BaseSiteSettingsAdmin(admin.ModelAdmin):
    list_display = (
        "id", "site_name", "site_url", "og_style", "mcp_publish_policy",
        "knowledge_search_enabled", "knowledge_mode",
        "allow_search_bots", "allow_training_bots",
    )
    list_editable = ("mcp_publish_policy", "knowledge_search_enabled")
    actions = ("rebuild_all_og_covers",)
    fieldsets = (
        ("Основные параметры сайта", {
            "fields": ("site_name", "site_url", "canonical_hosts", "organization_json"),
        }),
        ("Брендинг, логотип, Favicon и Open Graph", {
            "fields": (
                "favicon",
                ("logo", "logo_inverse"),
                ("og_style", "og_page_cards_enabled"),
                ("og_watermark", "og_overlay"),
                "default_og_image",
            ),
            "description": (
                "Централизованное управление визуальной айдентикой портала (замена старого SiteConf из Alder): "
                "иконка вкладки браузера, логотипы шапки/футера, прозрачный PNG-водяной знак и стиль генерации "
                "брендированных карточек og:image (1200×630) для публикаций и опорных страниц. "
                "При изменении водяного знака, стиля или адреса сайта старые OG-карточки автоматически обновляются."
            ),
        }),
        ("Политика ИИ, База знаний (Hybrid RAG) и MCP-агенты", {
            "fields": (
                "mcp_publish_policy",
                "s1_auto_distill_enabled", "s1_auto_distill_threshold", "s1_auto_promote_on_gate",
                "knowledge_search_enabled", "knowledge_mode",
                "llms_intro", "allow_search_bots", "allow_training_bots", "robots_extra",
            ),
            "description": (
                "Управление правами MCP-сервиса, непрерывной дистилляцией System-One (v0.4) "
                "и гибридным RAG-поиском (⌘K / /search/ и publisher_knowledge_search)."
            ),
        }),
        ("Счётчики, аналитика и верификация доменов", {
            "fields": (
                "yandex_metrika_id", "yandex_metrika_webvisor", "top_mail_ru_id", "ga4_id", "gtm_id",
                "liveinternet", "rambler_top100_id", "mediascope_id",
                "yandex_verification", "google_verification", "zen_verification",
                "cookie_banner_enabled", "cookie_banner_text", "extra_head_html",
            ),
            "classes": ("collapse",),
        }),
    )

    @admin.action(description="Пересобрать все брендированные OG-обложки (1200×630) публикаций и страниц")
    def rebuild_all_og_covers(self, request, queryset):
        pub_cnt = 0
        page_cnt = 0
        if conf.get("PUBLICATION_MODEL"):
            Pub = apps.get_model(conf.get("PUBLICATION_MODEL"))
            for pub in Pub.objects.filter(active=True).order_by("id"):
                if ensure_og_cover(pub, force=True):
                    pub_cnt += 1
        if conf.get("PAGE_MODEL"):
            Page = apps.get_model(conf.get("PAGE_MODEL"))
            for page in Page.objects.filter(active=True, is_published=True).order_by("id"):
                if ensure_page_og_cover(page, force=True):
                    page_cnt += 1
        self.message_user(
            request,
            f"Пересобрано брендированных OG-обложек (1200×630): публикации={pub_cnt}, страницы={page_cnt}.",
            level=messages.SUCCESS,
        )

    def has_add_permission(self, request):
        if not super().has_add_permission(request):
            return False
        return not self.model.objects.exists()

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            ro.append("extra_head_html")
            if not roles.has_role(request.user, roles.EDITOR_IN_CHIEF):
                ro.extend([
                    "mcp_publish_policy",
                    "s1_auto_distill_enabled",
                    "s1_auto_distill_threshold",
                    "s1_auto_promote_on_gate",
                ])
        return ro


class BaseSyndicationFeedAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "path", "adapter_key", "data_mart", "limit", "is_active")
    list_filter = ("adapter_key", "is_active")


class BaseEditorialEventAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at_col",
        "entity_col",
        "actor",
        "via_col",
        "transition_col",
        "state_arrow_col",
        "comment_col",
    )
    list_display_links = ("id", "created_at_col")
    list_filter = ("via", "actor_role", "transition", "to_state")
    search_fields = ("=entity__id", "comment", "actor__username")
    date_hierarchy = "created_at"
    ordering = ("-created_at", "-id")
    readonly_fields = (
        "entity", "actor", "actor_role", "via", "transition", "from_state", "to_state",
        "comment", "changed_fields", "created_at",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("actor", "entity")

    @admin.display(description="Время", ordering="created_at")
    def created_at_col(self, obj):
        local_dt = timezone.localtime(obj.created_at) if timezone.is_aware(obj.created_at) else obj.created_at
        return local_dt.strftime("%d.%m.%Y %H:%M:%S")

    @admin.display(description="Материал / Персона", ordering="entity_id")
    def entity_col(self, obj):
        real = obj.entity.get_real_instance() if obj.entity and hasattr(obj.entity, "get_real_instance") else obj.entity
        if real is None:
            return f"#{obj.entity_id}"
        kind = str(type(real)._meta.verbose_name).capitalize()
        title = str(real)
        if title == "/":
            title = "Главная страница (/)"
        try:
            url = reverse(f"admin:{real._meta.app_label}_{real._meta.model_name}_change", args=[real.pk])
            return format_html('<span style="opacity:.75;">{}:</span> <a href="{}">{}</a>', kind, url, title)
        except Exception:
            return f"{kind}: {title}"

    @admin.display(description="Канал / Узел", ordering="via")
    def via_col(self, obj):
        cf = obj.changed_fields if isinstance(obj.changed_fields, dict) else {}
        node = str(cf.get("mcp_client") or "").strip()
        bus_node = str(cf.get("bus_node") or "").strip()
        via_val = str(obj.via or "").strip().lower()
        if via_val.startswith("matrix") or bus_node:
            label = f"Matrix · {bus_node}" if bus_node else "Matrix"
            return format_html(
                '<span style="padding:2px 7px;border-radius:4px;font-size:11px;font-weight:700;'
                'background:rgba(13,148,136,0.14);color:#0f766e;border:1px solid rgba(13,148,136,0.38);">{}</span>',
                label,
            )
        if via_val in ("rni", "mcp-intel"):
            label = f"RNI · {node}" if node else "RNI"
            return format_html(
                '<span style="padding:2px 7px;border-radius:4px;font-size:11px;font-weight:700;'
                'background:rgba(37,99,235,0.13);color:#1d4ed8;border:1px solid rgba(37,99,235,0.35);">{}</span>',
                label,
            )
        if via_val.startswith("mcp"):
            label = f"MCP · {node}" if node else "MCP"
            return format_html(
                '<span style="padding:2px 7px;border-radius:4px;font-size:11px;font-weight:700;'
                'background:rgba(124,58,237,0.13);color:#6d28d9;border:1px solid rgba(124,58,237,0.35);">{}</span>',
                label,
            )
        return obj.via

    @admin.display(description="Операция", ordering="transition")
    def transition_col(self, obj):
        return editorial.TRANSITION_LABELS.get(obj.transition, obj.transition)

    @admin.display(description="Состояние")
    def state_arrow_col(self, obj):
        if obj.from_state or obj.to_state:
            return f"{obj.from_state or '—'} → {obj.to_state or '—'}"
        return "—"

    @admin.display(description="Комментарий")
    def comment_col(self, obj):
        txt = (obj.comment or "").strip()
        return (txt[:95] + "…") if len(txt) > 95 else (txt or "—")

    def has_add_permission(self, request):
        return False


class BaseAIJobAdmin(admin.ModelAdmin):
    list_display = ("id", "entity", "kind", "state", "backend", "taken_by", "created_at")
    list_filter = ("state", "kind", "backend")
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request):
        return False


class BaseAIDecisionTraceAdmin(admin.ModelAdmin):
    list_display = (
        "id", "trace_kind", "entity", "teacher_backend", "student_backend",
        "agreement", "gold_badge_col", "gold_layout", "created_at",
    )
    list_filter = ("trace_kind", "teacher_backend", "student_backend")
    readonly_fields = (
        "entity", "trace_kind", "term_tree_version", "anonymized_state", "questions",
        "teacher_backend", "teacher_answers", "student_backend", "student_answers",
        "gold_terms", "gold_answers", "gold_routing_target", "gold_meta", "gold_layout",
        "agreement", "created_at", "gold_at",
    )

    @admin.display(description="Эталон Gold")
    def gold_badge_col(self, obj):
        if obj.gold_at or obj.gold_terms or getattr(obj, "gold_answers", None):
            cnt = len(obj.gold_terms or ()) or len(getattr(obj, "gold_answers", None) or ())
            return format_html(
                '<span style="color:#22c55e;font-weight:700;">✓ Gold ({})</span>',
                cnt,
            )
        return format_html('<span style="opacity:0.45;">{}</span>', "—")

    def has_add_permission(self, request):
        return False


class BaseAIModelArtifactAdmin(admin.ModelAdmin):
    """Django Admin Registry for S1 (`Laya`) ONNX versions, RegressionGate reports & 1-click Hot-Swap."""

    change_list_template = "admin/edw_publisher/aimodelartifact/change_list.html"
    list_display = (
        "version_col",
        "status_badge_col",
        "metrics_col",
        "gold_col",
        "gate_action_col",
    )
    list_display_links = ("version_col",)
    list_filter = ("status", "gate_passed", "auto_promote")
    search_fields = ("version_tag", "parent_version", "worker_id", "onnx_sha256", "last_error")
    ordering = ("-created_at", "-id")
    readonly_fields = (
        "version_tag",
        "parent_version",
        "status",
        "is_desired_active",
        "auto_promote",
        "ckpt_path",
        "onnx_path",
        "quant_onnx_path",
        "onnx_sha256",
        "onnx_size_mb",
        "max_gold_trace_id",
        "gold_traces_count",
        "training_summary",
        "metrics",
        "baseline_deltas",
        "gate_passed",
        "gate_report",
        "job_id_ref",
        "worker_id",
        "worker_active_confirmed_at",
        "last_error",
        "triggered_by",
        "trigger_reason",
        "created_at",
        "activated_at",
        "updated_at",
    )
    actions = ("activate_selected_version",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_desired_active:
            return False
        return request.user.is_superuser

    def _can_manage(self, request) -> bool:
        return bool(request.user.is_superuser or roles.has_role(request.user, roles.EDITOR_IN_CHIEF))

    def get_urls(self):
        opts = self.model._meta
        custom = [
            path(
                "trigger-distill/",
                self.admin_site.admin_view(self.trigger_distill_view),
                name=f"{opts.app_label}_{opts.model_name}_trigger_distill",
            ),
            path(
                "rollback/",
                self.admin_site.admin_view(self.rollback_view),
                name=f"{opts.app_label}_{opts.model_name}_rollback",
            ),
            path(
                "<int:pk>/activate/",
                self.admin_site.admin_view(self.activate_single_view),
                name=f"{opts.app_label}_{opts.model_name}_activate",
            ),
        ]
        return custom + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        from .ai import registry

        registry.ensure_baseline_artifact()
        snap = registry.registry_status_snapshot(limit=5)
        self._live_worker_model = str((snap.get("worker") or {}).get("active_model") or "")
        self._request_can_manage = self._can_manage(request)

        settings_url = ""
        SiteSettings = apps.get_model(conf.get("SITE_SETTINGS_MODEL")) if conf.get("SITE_SETTINGS_MODEL") else None
        if SiteSettings is not None:
            ss = SiteSettings.objects.order_by("id").first()
            if ss is not None:
                try:
                    settings_url = reverse(
                        f"admin:{SiteSettings._meta.app_label}_{SiteSettings._meta.model_name}_change",
                        args=[ss.pk],
                    )
                except Exception:
                    settings_url = ""

        opts = self.model._meta
        extra = dict(extra_context or {})
        extra["s1_registry_bar"] = {
            **snap,
            "can_manage": self._request_can_manage,
            "settings_url": settings_url,
            "trigger_url": reverse(f"admin:{opts.app_label}_{opts.model_name}_trigger_distill"),
            "rollback_url": reverse(f"admin:{opts.app_label}_{opts.model_name}_rollback"),
        }
        return super().changelist_view(request, extra_context=extra)

    def trigger_distill_view(self, request):
        from django.http import HttpResponseRedirect
        from .ai import registry

        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Запуск дообучения S1 доступен только главному редактору.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.schedule_distillation_run(triggered_by=request.user, reason="admin_manual")
        if res.get("ok"):
            self.message_user(
                request,
                f"Поставлена задача дообучения {res['version_tag']} (AIJob #{res['job_id']}). "
                f"Воркер выполнит обучение в фоне и проверит шлюз RegressionGate.",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Не удалось поставить задачу."), level=messages.WARNING)
        return HttpResponseRedirect(back_url)

    def rollback_view(self, request):
        from django.http import HttpResponseRedirect
        from .ai import registry

        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Откат активной модели S1 доступен только главному редактору.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.rollback_to_previous(actor=request.user, reason=f"Ручной откат в админке ({request.user.username})")
        if res.get("ok"):
            self.message_user(
                request,
                f"Активная модель откачена: {res.get('rolled_back_from') or '—'} → {res['active_version']}. "
                f"Воркер переключит сессию ONNX в течение < 1 с.",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Нет версии для отката."), level=messages.WARNING)
        return HttpResponseRedirect(back_url)

    def activate_single_view(self, request, pk: int):
        from django.http import HttpResponseRedirect
        from .ai import registry

        opts = self.model._meta
        back_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist")
        if request.method != "POST":
            return HttpResponseRedirect(back_url)
        if not self._can_manage(request):
            self.message_user(request, "Hot-Swap версии S1 доступен только главному редактору.", level=messages.ERROR)
            return HttpResponseRedirect(back_url)

        res = registry.activate_artifact(pk, actor=request.user)
        if res.get("ok"):
            self.message_user(
                request,
                f"Целевая модель переключена на {res['version_tag']} (Hot-Swap < 1 с на живом пулл-воркере).",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, str(res.get("error") or "Ошибка активации."), level=messages.ERROR)
        return HttpResponseRedirect(back_url)

    @admin.action(description="⚡ Переключить воркер на выбранную версию (Hot-Swap)")
    def activate_selected_version(self, request, queryset):
        from .ai import registry

        if not self._can_manage(request):
            self.message_user(request, "Hot-Swap доступен только главному редактору.", level=messages.ERROR)
            return
        if queryset.count() != 1:
            self.message_user(request, "Выберите ровно одну версию модели для активации.", level=messages.WARNING)
            return
        target = queryset.first()
        res = registry.activate_artifact(target.pk, actor=request.user)
        if res.get("ok"):
            self.message_user(request, f"Активирована модель {res['version_tag']} (Hot-Swap).", level=messages.SUCCESS)
        else:
            self.message_user(request, str(res.get("error") or "Ошибка активации."), level=messages.ERROR)

    @admin.display(description="Версия", ordering="created_at")
    def version_col(self, obj):
        local_dt = timezone.localtime(obj.created_at) if timezone.is_aware(obj.created_at) else obj.created_at
        return format_html(
            '<div style="line-height:1.35;white-space:nowrap;">'
            '<strong>{}</strong><br>'
            '<span style="font-size:11px;color:var(--body-quiet-color, #64748b);">{}</span></div>',
            obj.version_tag,
            local_dt.strftime("%d.%m.%Y %H:%M"),
        )

    @admin.display(description="Статус", ordering="status")
    def status_badge_col(self, obj):
        palette = {
            "active": ("#dcfce7", "#166534"),
            "candidate": ("#dbeafe", "#1e40af"),
            "training": ("#fef9c3", "#854d0e"),
            "queued": ("#e2e8f0", "#334155"),
            "archived": ("#e2e8f0", "#475569"),
            "rejected": ("#fee2e2", "#991b1b"),
            "rolled_back": ("#ffedd5", "#9a3412"),
            "failed": ("#fee2e2", "#991b1b"),
        }
        bg, fg = palette.get(obj.status, ("#e2e8f0", "#334155"))
        live_tag = getattr(self, "_live_worker_model", "")
        label = obj.get_status_display()
        if obj.is_desired_active:
            if live_tag == obj.version_tag or obj.worker_active_confirmed_at:
                label = "● Активна"
            else:
                label = "● Hot-Swap…"
        return format_html(
            '<span style="display:inline-block;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:700;background:{};color:{};white-space:nowrap;">{}</span>',
            bg,
            fg,
            label,
        )

    @admin.display(description="Качество и антиспам")
    def metrics_col(self, obj):
        ov = (obj.metrics or {}).get("overall") or {}
        sp = (obj.metrics or {}).get("form_antispam_binary") or {}
        ca = ov.get("choice_accuracy")
        ece = ov.get("ece")
        nf1 = ov.get("noul_f1")
        sf1 = sp.get("spam_f1")
        fpr = sp.get("false_positive_rate_on_legit")
        if ca is None and ece is None:
            return format_html('<span style="opacity:0.45;">{}</span>', "—")
        d_ca = (obj.baseline_deltas or {}).get("choice_accuracy")
        delta_txt = ""
        if d_ca is not None and abs(float(d_ca)) >= 0.0001:
            sign = "+" if float(d_ca) >= 0 else ""
            delta_txt = f" ({sign}{float(d_ca) * 100:.2f} п.п.)"
        ca_str = f"{float(ca) * 100:.2f}%{delta_txt}" if ca is not None else "—"
        ece_str = f"{float(ece):.4f}" if ece is not None else "—"
        nf1_str = f"{float(nf1):.3f}" if nf1 is not None else "—"
        spam_part = (
            f" · Spam F1: {float(sf1):.2f} (FPR {float(fpr or 0.0) * 100:.1f}%)"
            if sf1 is not None
            else ""
        )
        return format_html(
            '<div style="font-size:12px;line-height:1.35;">'
            '<strong>Acc: {}</strong><br>'
            '<span style="color:var(--body-quiet-color, #64748b);">ECE: {} · F1: {}{}</span></div>',
            ca_str,
            ece_str,
            nf1_str,
            spam_part,
        )

    @admin.display(description="Эталоны", ordering="gold_traces_count")
    def gold_col(self, obj):
        pg = (obj.metrics or {}).get("portal_gold") or {}
        pg_agr = pg.get("agreement")
        if pg_agr is not None:
            sub = f"согл. {float(pg_agr) * 100:.1f}%"
        else:
            parent_short = (obj.parent_version or "—").split("/")[-1][:16]
            sub = f"база: {parent_short}"
        return format_html(
            '<div style="font-size:12px;line-height:1.35;white-space:nowrap;"><strong>{} Gold</strong><br>'
            '<span style="color:var(--body-quiet-color, #64748b);">{}</span></div>',
            obj.gold_traces_count,
            sub,
        )

    @admin.display(description="Шлюз / Hot-Swap", ordering="gate_passed")
    def gate_action_col(self, obj):
        sz = f"{obj.onnx_size_mb:.0f} МБ" if obj.onnx_size_mb else ""
        can_swap = (
            not obj.is_desired_active
            and getattr(self, "_request_can_manage", False)
            and obj.status in ("candidate", "archived", "rolled_back")
            and bool(obj.onnx_path)
            and obj.gate_passed is not False
        )
        if obj.gate_passed is True:
            gate_badge = format_html(
                '<span style="color:#16a34a;font-weight:700;white-space:nowrap;">✓ Пройден</span>{}',
                format_html(
                    ' <span style="font-size:11px;color:var(--body-quiet-color, #64748b);">({})</span>',
                    sz,
                )
                if sz
                else "",
            )
        elif obj.gate_passed is False:
            reasons = (obj.gate_report or {}).get("reasons") or []
            hint = (reasons[0] if reasons else obj.last_error or "Отклонена")[:38]
            return format_html(
                '<div style="color:#dc2626;font-size:11.5px;line-height:1.3;"><strong>✗ Блок</strong><br>{}</div>',
                hint,
            )
        else:
            gate_badge = format_html('<span style="opacity:0.5;">{}</span>', "Ожидание")

        if can_swap:
            opts = self.model._meta
            act_url = reverse(f"admin:{opts.app_label}_{opts.model_name}_activate", args=[obj.pk])
            return format_html(
                '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;">'
                '<div>{}</div>'
                '<button type="submit" formaction="{}" formmethod="post" '
                'class="button" style="padding:3px 9px;font-size:11.5px;cursor:pointer;white-space:nowrap;">'
                '⚡ Hot-Swap</button></div>',
                gate_badge,
                act_url,
            )
        return format_html('<div style="font-size:12px;line-height:1.35;">{}</div>', gate_badge)


_TELEMETRY_AUDIENCE_LABELS = {
    "human": "Люди (браузеры)",
    "search": "Поисковые боты",
    "llm": "ИИ-агенты и LLM (GEO)",
    "rss": "RSS и синдикация",
    "other": "Прочие клиенты / API",
}

_TELEMETRY_FORMAT_LABELS = {
    "html": "HTML",
    "md": "Markdown (.md)",
    "llms": "llms.txt",
    "feed": "RSS / XML",
    "api": "JSON API",
}


class TelemetryAudienceListFilter(admin.SimpleListFilter):
    title = "Аудитория"
    parameter_name = "audience"

    def lookups(self, request, model_admin):
        return tuple(_TELEMETRY_AUDIENCE_LABELS.items())

    def queryset(self, request, queryset):
        val = self.value()
        return queryset.filter(audience=val) if val else queryset


class TelemetryFormatListFilter(admin.SimpleListFilter):
    title = "Формат ответа"
    parameter_name = "fmt"

    def lookups(self, request, model_admin):
        return tuple(_TELEMETRY_FORMAT_LABELS.items())

    def queryset(self, request, queryset):
        val = self.value()
        return queryset.filter(fmt=val) if val else queryset


class BaseTelemetryRollupAdmin(admin.ModelAdmin):
    list_display = (
        "bucket_col",
        "route_col",
        "audience_col",
        "fmt_col",
        "hits_col",
        "avg_ms_col",
        "avg_db_ms_col",
        "db_queries_col",
        "errors_4xx_col",
        "errors_5xx_col",
    )
    list_display_links = ("bucket_col", "route_col")
    list_filter = (TelemetryAudienceListFilter, TelemetryFormatListFilter)
    search_fields = ("route",)
    date_hierarchy = "bucket"
    ordering = ("-bucket", "-hits")
    list_per_page = 50
    readonly_fields = (
        "bucket", "route", "audience", "fmt", "hits", "errors_4xx", "errors_5xx",
        "total_ms", "db_ms", "db_queries", "hist",
    )

    def changelist_view(self, request, extra_context=None):
        from .telemetry import maybe_rollup

        maybe_rollup(interval_seconds=5)
        return super().changelist_view(request, extra_context=extra_context)

    @admin.display(description="Часовой срез", ordering="bucket")
    def bucket_col(self, obj):
        local_dt = timezone.localtime(obj.bucket) if timezone.is_aware(obj.bucket) else obj.bucket
        return local_dt.strftime("%d.%m.%Y %H:00")

    @admin.display(description="Маршрут", ordering="route")
    def route_col(self, obj):
        return format_html("<code>{}</code>", obj.route)

    @admin.display(description="Аудитория", ordering="audience")
    def audience_col(self, obj):
        return _TELEMETRY_AUDIENCE_LABELS.get(obj.audience, obj.audience)

    @admin.display(description="Формат", ordering="fmt")
    def fmt_col(self, obj):
        return _TELEMETRY_FORMAT_LABELS.get(obj.fmt, obj.fmt)

    @admin.display(description="Запросов", ordering="hits")
    def hits_col(self, obj):
        return obj.hits

    @admin.display(description="Сред. ответ, мс", ordering="total_ms")
    def avg_ms_col(self, obj):
        return f"{(float(obj.total_ms or 0.0) / obj.hits):.1f}" if obj.hits else "0.0"

    @admin.display(description="Сред. БД, мс", ordering="db_ms")
    def avg_db_ms_col(self, obj):
        return f"{(float(obj.db_ms or 0.0) / obj.hits):.1f}" if obj.hits else "0.0"

    @admin.display(description="Запросов к БД", ordering="db_queries")
    def db_queries_col(self, obj):
        return obj.db_queries

    @admin.display(description="4xx", ordering="errors_4xx")
    def errors_4xx_col(self, obj):
        return obj.errors_4xx

    @admin.display(description="5xx", ordering="errors_5xx")
    def errors_5xx_col(self, obj):
        return obj.errors_5xx

    def has_add_permission(self, request):
        return False


def make_poll_option_inline(option_model):
    class PollOptionInline(admin.TabularInline):
        model = option_model
        extra = 2
        ordering = ("position", "id")
        fields = ("position", "text", "votes_count")

    return PollOptionInline


class BasePollAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "is_active", "allow_multiple", "closes_at", "total_votes_col", "created_at")
    list_display_links = ("id", "title")
    list_filter = ("is_active", "allow_multiple")
    search_fields = ("title", "description")
    readonly_fields = ("created_at",)

    @admin.display(description="Голосов")
    def total_votes_col(self, obj):
        return obj.total_votes()

    def get_inlines(self, request, obj=None):
        opt_name = conf.get("POLL_OPTION_MODEL")
        if opt_name:
            return [make_poll_option_inline(apps.get_model(opt_name))]
        return []


class BaseExternalPublicationSyncAdmin(admin.ModelAdmin):
    list_display = ("id", "entity", "channel", "direction", "sync_state", "external_id", "external_url", "updated_at")
    list_filter = ("channel", "direction", "sync_state")
    search_fields = ("external_id", "external_url", "last_error")
    readonly_fields = ("updated_at",)

    def has_add_permission(self, request):
        return False


def make_form_field_inline(field_model):
    class FormFieldInline(admin.TabularInline):
        model = field_model
        extra = 1
        ordering = ("position", "id")
        fields = (
            "position", "name", "label", "field_type", "required",
            "placeholder", "choices_text", "validation_regex",
        )

    return FormFieldInline


class BaseFormDefinitionAdmin(_PublisherAdminLayoutMixin, admin.ModelAdmin):
    list_display = (
        "id", "slug", "title", "is_active", "log_submissions",
        "send_email", "purge_after_delivery", "submissions_summary_col", "updated_at",
    )
    list_display_links = ("id", "slug", "title")
    list_filter = ("is_active", "log_submissions", "send_email", "purge_after_delivery", "require_consent")
    search_fields = ("slug", "title", "description", "mail_to")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Основные параметры формы", {
            "fields": (
                ("slug", "title", "is_active"),
                "description",
                ("submit_label", "success_message", "error_message"),
            ),
        }),
        ("Журналирование, доставка и защита (152-ФЗ / Антиспам)", {
            "fields": (
                ("log_submissions", "send_email", "purge_after_delivery", "require_pow", "require_consent"),
                ("mail_to", "mail_subject"),
                ("webhook_url", "consent_label"),
                ("created_at", "updated_at"),
            ),
        }),
        ("Локальный S1 ИИ-антиспам и семантическая маршрутизация", {
            "fields": (
                ("ai_triage_enabled", "ai_spam_quarantine_threshold", "ai_spam_suspect_threshold", "ai_routing_term_root"),
                "routing_rules",
            ),
        }),
    )

    @admin.display(description="Заявок (чистых / спам)")
    def submissions_summary_col(self, obj):
        if not hasattr(obj, "submissions"):
            return "—"
        total = obj.submissions.count()
        spam = obj.submissions.filter(status__in=("spam", "spam_quarantine")).count()
        return f"{total - spam} / {spam}"

    def get_inlines(self, request, obj=None):
        field_model_name = conf.get("FORM_FIELD_MODEL")
        if field_model_name:
            return [make_form_field_inline(apps.get_model(field_model_name))]
        return []


class BaseFormSubmissionAdmin(admin.ModelAdmin):
    change_list_template = "admin/edw_publisher/formsubmission/change_list.html"
    date_hierarchy = "created_at"
    list_display = (
        "form_definition", "created_at", "id", "status_badge_col",
        "ai_triage_col", "formatted_data_col", "delivery_col", "spam_score",
    )
    list_display_links = ("form_definition", "created_at", "id")
    list_filter = ("form_definition", "status", "delivered_email", "created_at")
    search_fields = ("=id", "page_url", "data")
    readonly_fields = (
        "form_definition", "created_at", "page_url", "formatted_data_col",
        "ai_triage", "data", "field_labels", "spam_score", "spam_reasons",
        "sender_hash", "delivered_email", "delivered_webhook", "delivery_error",
    )
    actions = (
        "rehabilitate_deliver_and_train_s1",
        "quarantine_spam_and_train_s1",
        "resend_delivery",
        "export_selected_csv",
        "mark_processed",
        "mark_as_spam",
        "restore_from_spam",
    )

    def has_add_permission(self, request):
        return False

    @admin.display(description="Статус")
    def status_badge_col(self, obj):
        palette = {
            "new": ("#dbeafe", "#1e40af"),
            "delivered": ("#dcfce7", "#166534"),
            "processed": ("#f1f5f9", "#334155"),
            "spam": ("#fee2e2", "#991b1b"),
            "spam_quarantine": ("#fef3c7", "#b45309"),
        }
        bg, fg = palette.get(obj.status, ("#f1f5f9", "#334155"))
        return format_html(
            '<span style="display:inline-block;padding:2px 8px;border-radius:10px;font-size:11.5px;font-weight:700;background:{};color:{};">{}</span>',
            bg,
            fg,
            obj.get_status_display(),
        )

    @admin.display(description="S1-триаж / маршрут")
    def ai_triage_col(self, obj):
        tr = getattr(obj, "ai_triage", None) or {}
        if not tr or not tr.get("enabled"):
            return "—"
        intent_lbl = tr.get("intent_label") or tr.get("intent") or "—"
        terms = ", ".join(t.get("name", "") for t in (tr.get("routed_terms") or [])[:2] if t.get("name"))
        prio = tr.get("priority") or "normal"
        spam_pct = int(round(float(tr.get("combined_spam_probability") or 0) * 100))
        route_txt = f"{intent_lbl}" + (f" · {terms}" if terms else "")
        return format_html(
            '<div style="font-size:12px;line-height:1.35;"><strong>{}</strong><br>'
            '<span style="color:#64748b;">приоритет: {} · спам S1: {}%</span></div>',
            route_txt,
            prio,
            spam_pct,
        )

    @admin.display(description="Данные")
    def formatted_data_col(self, obj):
        pairs = obj.formatted_pairs()
        if not pairs:
            return "—"
        rows = []
        for lbl, val in pairs:
            disp = "Да" if val is True else ("Нет" if val is False else str(val))
            rows.append(format_html("<div><strong>{}:</strong> {}</div>", lbl, disp))
        return format_html("{}", mark_safe("".join(str(r) for r in rows)))

    @admin.display(description="Доставка")
    def delivery_col(self, obj):
        if obj.status in ("spam", "spam_quarantine"):
            return "Карантин S1" if obj.status == "spam_quarantine" else "Карантин"
        flags = []
        if obj.delivered_email:
            flags.append("E-mail ✓")
        if obj.delivered_webhook:
            flags.append("Webhook ✓")
        if obj.delivery_error:
            flags.append("Ошибка ⚠")
        return ", ".join(flags) if flags else "Только журнал"

    def get_urls(self):
        custom = [
            path(
                "export-csv/",
                self.admin_site.admin_view(self.export_filtered_csv_view),
                name=f"{self.model._meta.app_label}_{self.model._meta.model_name}_export_csv",
            ),
        ]
        return custom + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra = dict(extra_context or {})
        qs = request.META.get("QUERY_STRING", "")
        extra["export_csv_url"] = f"export-csv/?{qs}" if qs else "export-csv/"
        return super().changelist_view(request, extra_context=extra)

    def _render_csv_response(self, queryset):
        import csv
        from django.http import HttpResponse

        resp = HttpResponse(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="form_submissions.csv"'
        resp.write("\ufeff")  # UTF-8 BOM for Excel
        writer = csv.writer(resp, delimiter=";")
        rows = list(queryset.select_related("form_definition").order_by("-created_at", "-id")[:5000])

        extra_keys: list[str] = []
        key_labels: dict[str, str] = {}
        for r in rows:
            labels_map = r.field_labels or {}
            for k in (r.data or {}).keys():
                if k not in extra_keys:
                    extra_keys.append(k)
                if k not in key_labels and labels_map.get(k):
                    key_labels[k] = str(labels_map[k])

        header = ["ID", "Форма", "Дата создания", "Статус", "Страница", "Спам-скор"] + [
            key_labels.get(k, k) for k in extra_keys
        ]
        writer.writerow(header)
        for r in rows:
            d = r.data or {}
            writer.writerow(
                [
                    r.pk,
                    r.form_definition.slug if r.form_definition_id else "",
                    r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
                    r.get_status_display(),
                    r.page_url,
                    r.spam_score,
                ]
                + [d.get(k, "") for k in extra_keys]
            )
        return resp

    def export_filtered_csv_view(self, request):
        cl = self.get_changelist_instance(request)
        return self._render_csv_response(cl.get_queryset(request))

    @admin.action(description="Повторно отправить выбранные заявки (E-mail / Webhook)")
    def resend_delivery(self, request, queryset):
        from .forms_builder import deliver_submission

        sent_cnt = 0
        err_cnt = 0
        last_err = ""
        for sub in queryset.select_related("form_definition"):
            if not sub.form_definition_id or sub.status in ("spam", "spam_quarantine"):
                continue
            ok_mail, ok_hook, err = deliver_submission(
                sub.form_definition,
                sub.data or {},
                sub.field_labels or {},
                sub.page_url or "",
                ai_triage=getattr(sub, "ai_triage", None),
            )
            sub.delivered_email = sub.delivered_email or ok_mail
            sub.delivered_webhook = sub.delivered_webhook or ok_hook
            sub.delivery_error = err
            if (ok_mail or ok_hook) and sub.status == "new":
                sub.status = "delivered"
            sub.save(update_fields=["delivered_email", "delivered_webhook", "delivery_error", "status"])
            if ok_mail or ok_hook:
                sent_cnt += 1
            elif err:
                err_cnt += 1
                last_err = err
        if sent_cnt:
            self.message_user(request, f"Успешно отправлено заявок: {sent_cnt}.", level=messages.SUCCESS)
        if err_cnt:
            self.message_user(request, f"Не доставлено ({err_cnt}): {last_err}", level=messages.WARNING)

    @admin.action(description="Экспортировать выбранные записи в CSV")
    def export_selected_csv(self, request, queryset):
        return self._render_csv_response(queryset)

    @admin.action(description="Отметить как обработанные")
    def mark_processed(self, request, queryset):
        queryset.update(status="processed")

    @admin.action(description="Не спам: доставить письмо и обучить S1 (Active Learning)")
    def rehabilitate_deliver_and_train_s1(self, request, queryset):
        from .ai.form_triage import record_form_triage_gold
        from .forms_builder import deliver_submission

        restored = 0
        delivered = 0
        for sub in queryset.select_related("form_definition"):
            record_form_triage_gold(sub, is_spam_gold=False)
            triage = dict(getattr(sub, "ai_triage", None) or {})
            if triage:
                triage["verdict"] = "clean"
                triage["human_reviewed"] = "legitimate"
                if not triage.get("routed_terms") and triage.get("candidate_terms"):
                    triage["routed_terms"] = triage["candidate_terms"]
                sub.ai_triage = triage
            sub.status = "new"
            if sub.form_definition_id and not (sub.delivered_email or sub.delivered_webhook):
                ok_mail, ok_hook, err = deliver_submission(
                    sub.form_definition,
                    sub.data or {},
                    sub.field_labels or {},
                    sub.page_url or "",
                    ai_triage=triage or None,
                )
                sub.delivered_email = sub.delivered_email or ok_mail
                sub.delivered_webhook = sub.delivered_webhook or ok_hook
                sub.delivery_error = err
                if (ok_mail or ok_hook) and not err:
                    sub.status = "delivered"
                    delivered += 1
            sub.save(update_fields=["status", "ai_triage", "delivered_email", "delivered_webhook", "delivery_error"])
            restored += 1
        self.message_user(
            request,
            f"Реабилитировано заявок: {restored} (доставлено: {delivered}, записаны обезличенные примеры для дообучения S1).",
            level=messages.SUCCESS,
        )

    @admin.action(description="В спам-карантин S1 и обучить модель (Active Learning)")
    def quarantine_spam_and_train_s1(self, request, queryset):
        from .ai.form_triage import record_form_triage_gold

        cnt = 0
        for sub in queryset.select_related("form_definition"):
            record_form_triage_gold(sub, is_spam_gold=True)
            triage = dict(getattr(sub, "ai_triage", None) or {})
            triage["verdict"] = "quarantine"
            triage["human_reviewed"] = "spam"
            if triage.get("routed_terms") and not triage.get("candidate_terms"):
                triage["candidate_terms"] = triage["routed_terms"]
            triage["routed_terms"] = []
            sub.ai_triage = triage
            sub.status = "spam_quarantine"
            sub.save(update_fields=["status", "ai_triage"])
            cnt += 1
        self.message_user(
            request,
            f"Перемещено в S1-карантин: {cnt} (записаны обезличенные примеры спама в AIDecisionTrace).",
            level=messages.INFO,
        )

    @admin.action(description="Пометить как спам (в карантин)")
    def mark_as_spam(self, request, queryset):
        queryset.update(status="spam")

    @admin.action(description="Не спам (вернуть в «Новые»)")
    def restore_from_spam(self, request, queryset):
        queryset.update(status="new")


class BaseContentRevisionAdmin(admin.ModelAdmin):
    """Admin journal for ``ContentRevision`` snapshots, Shadow Drafts (``staged``), and 1-click rollback."""

    list_display = (
        "id",
        "entity_id",
        "entity_kind",
        "revision_number",
        "state_badge",
        "operation",
        "via",
        "actor_name",
        "diff_brief",
        "preview_links",
        "created_at",
        "applied_at",
    )
    list_filter = ("state", "entity_kind", "via", "operation")
    search_fields = ("=id", "=entity_id", "comment", "actor_name", "operation")
    readonly_fields = (
        "entity",
        "entity_kind",
        "revision_number",
        "state",
        "via",
        "actor",
        "actor_name",
        "operation",
        "preview_links",
        "diff_summary",
        "snapshot",
        "created_at",
        "applied_at",
    )
    actions = ("apply_selected_revisions", "reject_staged_revisions")

    def has_add_permission(self, request):
        return False

    @admin.display(description="Состояние")
    def state_badge(self, obj):
        colors = {
            "applied": ("#ecfdf5", "#047857"),
            "staged": ("#fffbeb", "#b45309"),
            "superseded": ("#f1f5f9", "#64748b"),
            "rejected": ("#fef2f2", "#b91c1c"),
        }
        bg, fg = colors.get(obj.state, ("#f1f5f9", "#334155"))
        return format_html(
            '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:{};color:{};">{}</span>',
            bg,
            fg,
            obj.get_state_display(),
        )

    @admin.display(description="Изменения")
    def diff_brief(self, obj):
        d = obj.diff_summary or {}
        if d.get("initial"):
            return f"Исходный ({d.get('blocks_count', d.get('new_blocks_count', 0))} бл.)"
        flds = d.get("changed_fields") or []
        pos = d.get("changed_block_positions") or []
        parts = []
        if flds:
            parts.append("поля: " + ", ".join(flds[:3]) + ("…" if len(flds) > 3 else ""))
        if pos or d.get("old_blocks_count") != d.get("new_blocks_count"):
            parts.append(f"блоки: {d.get('old_blocks_count', 0)}→{d.get('new_blocks_count', 0)} (поз. {pos[:4]})")
        if d.get("terms_changed"):
            parts.append("термины")
        return " · ".join(parts) if parts else "Без изменений"

    @admin.display(description="Предпросмотр ревизии")
    def preview_links(self, obj):
        from . import revisions

        url = revisions.revision_preview_url(obj)
        md_url = revisions.revision_preview_markdown_url(obj)
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">HTML ↗</a> &nbsp;·&nbsp; '
            '<a href="{}" target="_blank" rel="noopener">.md ↗</a>',
            url,
            md_url,
        )

    @admin.action(description="Применить выбранную ревизию на сайт (утвердить черновик / откатить)")
    def apply_selected_revisions(self, request, queryset):
        from . import revisions

        if not (request.user.is_superuser or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)):
            self.message_user(request, "Утверждение и откат ревизий доступны только главному редактору.", level=messages.ERROR)
            return
        applied_cnt = 0
        for rev in queryset.select_related("entity").order_by("created_at", "id"):
            op = "apply_staged" if rev.state == "staged" else "rollback"
            revisions.apply_snapshot_to_entity(
                rev.entity,
                rev.snapshot,
                user=request.user,
                via="admin",
                operation=op,
                comment=f"Применено в админке из ревизии #{rev.revision_number} (id={rev.pk})",
                source_revision=rev if rev.state == "staged" else None,
            )
            applied_cnt += 1
        if applied_cnt:
            self.message_user(request, f"Применено ревизий на сайт: {applied_cnt}.", level=messages.SUCCESS)

    @admin.action(description="Отклонить выбранные теневые ревизии (staged → rejected)")
    def reject_staged_revisions(self, request, queryset):
        updated = queryset.filter(state="staged").update(state="rejected")
        self.message_user(request, f"Отклонено теневых ревизий: {updated}.", level=messages.INFO)


class BaseKnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = (
        "id", "entity_kind", "entity_id", "title", "block_type",
        "chunk_index", "published_year", "vector_badge", "updated_at",
    )
    list_filter = ("entity_kind", "block_type", "embedding_model", "published_year")
    search_fields = ("=entity_id", "title", "heading_path", "content", "url")
    readonly_fields = (
        "entity", "entity_kind", "block_id", "block_type", "chunk_index",
        "title", "heading_path", "url", "published_year", "term_ids",
        "key_facts", "content", "content_hash", "embedding_model",
        "embedding_dim", "updated_at",
    )
    exclude = ("search_vector", "embedding_f16")
    actions = ("rebuild_hybrid_knowledge_index",)

    def has_add_permission(self, request):
        return False

    @admin.display(description="Вектор ONNX")
    def vector_badge(self, obj):
        if obj.embedding_f16 and obj.embedding_dim:
            return format_html(
                '<span style="color:#16a34a;font-weight:600;">✓ {}d ({})</span>',
                obj.embedding_dim,
                obj.embedding_model or "onnx",
            )
        return format_html('<span style="color:#64748b;">FTS only</span>')

    @admin.action(description="Пересобрать весь индекс базы знаний (Hybrid RAG)")
    def rebuild_hybrid_knowledge_index(self, request, queryset):
        from .knowledge.indexer import rebuild_knowledge_index

        stats = rebuild_knowledge_index(embed=True, force=False)
        if stats.get("ok"):
            self.message_user(
                request,
                f"Индекс обновлён: объектов={stats['entities_indexed']}, "
                f"фрагментов={stats['total_chunks']}, с векторами={stats['vector_ready_chunks']} "
                f"({stats['elapsed_ms']} мс).",
                level=messages.SUCCESS,
            )
        else:
            self.message_user(request, f"Ошибка пересборки: {stats.get('error')}", level=messages.ERROR)


class BaseLegacyRedirectAdmin(admin.ModelAdmin):
    list_display = (
        "old_path",
        "destination_col",
        "http_status",
        "legacy_source_id",
        "is_active",
        "hits_count",
        "updated_at",
    )
    list_filter = ("is_active", "http_status")
    search_fields = ("old_path", "legacy_source_id", "target_url", "note")
    raw_id_fields = ("target_entity", "target_file")
    readonly_fields = ("hits_count", "updated_at")
    list_per_page = 50

    @admin.display(description="Целевой URL")
    def destination_col(self, obj):
        if obj.http_status == 410:
            return format_html('<span style="color:#dc2626;font-weight:600;">410 Gone</span>')
        dest = obj.resolve_destination()
        if not dest:
            return format_html('<span style="color:#94a3b8;">—</span>')
        return format_html('<a href="{}" target="_blank" rel="noopener"><code>{}</code> ↗</a>', dest, dest)
