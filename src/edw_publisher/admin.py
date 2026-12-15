"""Reusable Django 6.1 admin classes for ``edw-publisher`` built on ``edw.admin.modern``."""
from __future__ import annotations

from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseRedirect

from edw.admin.bulk_actions import EntityBulkActionsMixin
from edw.admin.modern import (
    EntityActiveListFilter,
    EntityRelationListFilter,
    EntityTermsTreeFilter,
    ModernDataMartAdmin,
    ModernEntityChildAdmin,
    ModernEntityParentAdmin,
    ModernTermAdmin,
    edw_entity_inlines,
)

from . import conf, editorial
from .blocks import registry as block_registry
from .models.publication import COMMENT_REQUIRED
from .views.public import preview_url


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


def _block_type_choices():
    return [(key, f"{label} ({key})") for key, label in block_registry.choices()]


class ContentBlockAdminForm(forms.ModelForm):
    block_type = forms.ChoiceField(label="Тип блока", choices=_block_type_choices)

    class Meta:
        fields = ("position", "block_type", "data", "skip_routing")


def make_block_inline(block_model):
    class ContentBlockInline(admin.StackedInline):
        model = block_model
        form = ContentBlockAdminForm
        fk_name = "entity"
        extra = 0
        ordering = ("position", "id")
        classes = ("collapse",)

    return ContentBlockInline


class BaseTermAdmin(ModernTermAdmin):
    pass


class BaseDataMartAdmin(ModernDataMartAdmin):
    pass


class BaseEntityParentAdmin(PublicationBulkTransitionMixin, ModernEntityParentAdmin):
    list_display = ("id", "get_entity_name", "get_entity_type", "get_fsm_status", "active", "created_at", "updated_at")
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_transition_publications")

    @admin.display(description="Статус FSM")
    def get_fsm_status(self, obj):
        real = obj.get_real_instance()
        if hasattr(real, "get_status_display"):
            return real.get_status_display()
        if hasattr(real, "is_published"):
            return "Опубликована" if real.is_published else "Скрыта"
        return "—"


class BasePublicationAdmin(PublicationBulkTransitionMixin, ModernEntityChildAdmin):
    show_in_index = True
    actions = (*EntityBulkActionsMixin.EDW_BULK_ACTIONS, "bulk_transition_publications")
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
            "fields": ("title", "subtitle", "lead", "section_path", "tags", "active", "pinned", "working_terms"),
        }),
        ("GEO-капсула (для ИИ-поисковиков)", {
            "fields": ("geo_summary", "key_facts"),
            "classes": ("collapse",),
        }),
        ("Выпуск и шаблон", {
            "fields": (
                "status", "publish_at", "published_at", "unpublish_at", "archived_at",
                "layout_key", "pinned_layout", "origin_source", "erid",
            ),
        }),
        ("SEO и служебные поля", {
            "fields": (
                "seo_title", "meta_description", "no_index", "legacy_url", "og_image_path",
                "statistic", "created_at", "updated_at",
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
        editorial.log_event(
            obj, request.user, "update" if change else "create",
            obj.status, obj.status, via="admin",
            changed_fields={k: str(form.cleaned_data.get(k))[:120] for k in form.changed_data if k != "working_terms"},
        )

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        if obj is not None:
            context["publisher_transitions"] = editorial.available_transitions(obj, request.user)
            context["publisher_preview_url"] = preview_url(obj)
            context["publisher_live_url"] = obj.get_detail_url()
            context["publisher_md_url"] = obj.get_markdown_url()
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


class BasePageAdmin(ModernEntityChildAdmin):
    show_in_index = True
    list_display = ("id", "title", "path", "is_published", "in_navigation", "layout_key", "position", "active")
    list_display_links = ("id", "title")
    list_filter = (EntityTermsTreeFilter, "is_published", "in_navigation", EntityActiveListFilter, EntityRelationListFilter)
    search_fields = ("=id", "title", "menu_title", "path", "slug")
    readonly_fields = ("path", "created_at", "updated_at")
    fieldsets = (
        ("Страница и навигация", {
            "fields": (
                "parent", "title", "menu_title", "slug", "path", "position",
                "is_published", "in_navigation", "in_sitemaps", "layout_key", "lead",
                "active", "working_terms",
            ),
        }),
        ("GEO-капсула (для ИИ-поисковиков)", {
            "fields": ("geo_summary", "key_facts"),
            "classes": ("collapse",),
        }),
        ("SEO и служебные поля", {
            "fields": (
                "seo_title", "meta_description", "meta_keywords", "no_index",
                "legacy_url", "created_at", "updated_at",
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


class BasePersonAdmin(ModernEntityChildAdmin):
    show_in_index = True
    list_display = ("id", "name", "role", "position", "user", "is_anonymous", "is_service_agent", "active")
    list_display_links = ("id", "name")
    list_filter = (EntityTermsTreeFilter, "role", "is_anonymous", "is_service_agent", EntityActiveListFilter, EntityRelationListFilter)
    search_fields = ("=id", "name", "position", "bio")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Персона редакции / спикер", {
            "fields": (
                "name", "user", "role", "position", "photo", "bio",
                "is_anonymous", "is_service_agent", "active", "working_terms",
                "created_at", "updated_at",
            ),
        }),
    )

    def get_inlines(self, request, obj=None):
        return edw_entity_inlines()


class BaseLayoutTemplateAdmin(ModernEntityChildAdmin):
    show_in_index = True
    list_display = ("id", "key", "title", "target", "is_default", "active")
    list_display_links = ("id", "key", "title")
    list_filter = (EntityTermsTreeFilter, "target", "is_default", EntityActiveListFilter, EntityRelationListFilter)
    search_fields = ("=id", "key", "title", "description")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Шаблон вёрстки и правила семантической маршрутизации", {
            "fields": (
                "key", "title", "target", "is_default", "preview", "description",
                "active", "working_terms", "created_at", "updated_at",
            ),
        }),
    )

    def get_inlines(self, request, obj=None):
        return edw_entity_inlines()


class BaseSiteSettingsAdmin(admin.ModelAdmin):
    list_display = ("id", "site_name", "site_url", "allow_search_bots", "allow_training_bots")

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            ro.append("extra_head_html")
        return ro


class BaseSyndicationFeedAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "path", "adapter_key", "data_mart", "limit", "is_active")
    list_filter = ("adapter_key", "is_active")


class BaseEditorialEventAdmin(admin.ModelAdmin):
    list_display = ("id", "created_at", "entity", "actor", "actor_role", "via", "transition", "from_state", "to_state")
    list_filter = ("via", "actor_role", "transition", "to_state")
    search_fields = ("comment",)
    readonly_fields = (
        "entity", "actor", "actor_role", "via", "transition", "from_state", "to_state",
        "comment", "changed_fields", "created_at",
    )

    def has_add_permission(self, request):
        return False


class BaseAIJobAdmin(admin.ModelAdmin):
    list_display = ("id", "entity", "kind", "state", "backend", "taken_by", "created_at")
    list_filter = ("state", "kind", "backend")
    readonly_fields = ("created_at", "updated_at")


class BaseAIDecisionTraceAdmin(admin.ModelAdmin):
    list_display = ("id", "entity", "teacher_backend", "student_backend", "agreement", "gold_layout", "created_at")
    list_filter = ("teacher_backend", "student_backend")
    readonly_fields = (
        "entity", "term_tree_version", "questions", "teacher_backend", "teacher_answers",
        "student_backend", "student_answers", "gold_terms", "gold_layout", "agreement",
        "created_at", "gold_at",
    )

    def has_add_permission(self, request):
        return False


class BaseTelemetryRollupAdmin(admin.ModelAdmin):
    list_display = ("bucket", "route", "audience", "fmt", "hits", "errors_4xx", "errors_5xx", "total_ms", "db_queries")
    list_filter = ("audience", "fmt", "route")
    readonly_fields = (
        "bucket", "route", "audience", "fmt", "hits", "errors_4xx", "errors_5xx",
        "total_ms", "db_ms", "db_queries", "hist",
    )

    def has_add_permission(self, request):
        return False
