"""Person (author / editor / team member CV) and LayoutTemplate mixins."""
from __future__ import annotations

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from filer.fields.image import FilerImageField

from .. import conf
from ..roles import JOURNALIST, ROLE_CHOICES
from ..template_sandbox import TemplateSandboxError, audit_and_compile

_CYR_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify_person_name(value: str) -> str:
    low = "".join(_CYR_MAP.get(ch, ch) for ch in (value or "").strip().lower())
    return re.sub(r"[^a-z0-9]+", "-", low).strip("-")[:110]


def format_years_ru(years: int | None) -> str:
    if not years:
        return ""
    n = abs(int(years))
    mod100 = n % 100
    mod10 = n % 10
    if 11 <= mod100 <= 19:
        word = "лет"
    elif mod10 == 1:
        word = "год"
    elif 2 <= mod10 <= 4:
        word = "года"
    else:
        word = "лет"
    return f"{int(years)} {word}"


MCP_OVERRIDE_CHOICES = (
    ("inherit", "Наследовать из настроек сайта"),
    ("draft_only", "Только черновик / на утверждение (draft_only)"),
    ("allow_publish", "Разрешить прямую публикацию (allow_publish)"),
)


class PersonMixin(models.Model):
    name = models.CharField("Имя", max_length=255)
    slug = models.SlugField(
        "Слаг URL (CV / профиль)",
        max_length=120,
        blank=True,
        db_index=True,
        help_text="Например artem-yarovoy → /komanda/artem-yarovoy/. При пустом значении генерируется из имени.",
    )
    section_path = models.CharField(
        "Раздел профиля",
        max_length=255,
        blank=True,
        default="/komanda/",
        help_text="Базовый путь раздела персоналий, например /komanda/ или /authors/.",
    )
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="publisher_person",
                                verbose_name="Пользователь")
    role = models.CharField("Роль", max_length=20, choices=ROLE_CHOICES, default=JOURNALIST, db_index=True)
    position = models.CharField("Должность", max_length=255, blank=True)
    headline = models.CharField("Специализация / подзаголовок CV", max_length=255, blank=True)
    experience_years = models.PositiveSmallIntegerField("Стаж в отрасли (лет)", null=True, blank=True)
    bio = models.TextField("О себе / резюме", blank=True)
    geo_summary = models.TextField("Краткая выжимка профиля (GEO / мета-описание)", blank=True)
    key_facts = models.JSONField("Ключевые факты CV", default=list, blank=True)
    photo = FilerImageField(null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                            verbose_name="Фото")
    is_published = models.BooleanField("Профиль CV опубликован", default=False, db_index=True)
    sort_order = models.IntegerField("Порядок сортировки", default=100, db_index=True)
    layout_key = models.CharField("Шаблон CV (ключ)", max_length=64, blank=True, default="")
    seo_title = models.CharField("SEO title", max_length=255, blank=True)
    meta_description = models.CharField("Meta description", max_length=320, blank=True)
    no_index = models.BooleanField("Не индексировать профиль", default=False)
    is_anonymous = models.BooleanField("Служебный (не показывать как автора)", default=False)
    is_service_agent = models.BooleanField("Сервисный MCP-агент", default=False)
    mcp_publish_policy_override = models.CharField(
        "Политика публикации MCP (для сервисного агента)",
        max_length=20,
        choices=MCP_OVERRIDE_CHOICES,
        default="inherit",
    )

    class Meta:
        abstract = True

    @property
    def entity_name(self):
        return self.name

    @property
    def title(self):
        return self.name

    @property
    def is_ai_agent(self) -> bool:
        if (self.slug or "").strip().lower() in ("ai", "agentnyy-ii", "ai-contour", "ai-agents"):
            return True
        if self.pk and hasattr(self, "terms"):
            try:
                return any(
                    getattr(t, "active", True) and str(getattr(t, "path", "")).startswith("person-kind/ai")
                    for t in self.terms.all()
                )
            except Exception:
                return False
        return False

    @property
    def initials(self) -> str:
        parts = [p for p in re.split(r"\s+", (self.name or "").strip()) if p]
        if not parts:
            return "ИЛ"
        for token in parts:
            cleaned = token.strip("«»\"'().,-—").upper()
            if cleaned in ("ИИ", "AI"):
                return cleaned
        if len(parts) == 1:
            return parts[0][:2].upper()
        return (parts[0][0] + parts[1][0]).upper()

    @property
    def experience_years_display(self) -> str:
        return format_years_ru(self.experience_years)

    @property
    def stage_badge_label(self) -> str:
        if self.experience_years:
            return f"{self.experience_years_display} в ИТ"
        if self.is_ai_agent:
            return "24/7 в контуре"
        return ""

    @property
    def effective_section_path(self) -> str:
        raw = (self.section_path or conf.get("PERSON_SECTION_PATH") or "/komanda/").strip()
        if not raw.startswith("/"):
            raw = "/" + raw
        if not raw.endswith("/"):
            raw += "/"
        return raw

    @property
    def effective_layout(self) -> str:
        return self.layout_key or "person"

    def has_public_cv(self) -> bool:
        return bool(
            self.active
            and self.is_published
            and not self.is_anonymous
            and not self.is_service_agent
            and self.slug
        )

    def is_live(self) -> bool:
        return bool(self.active and not self.is_anonymous and not self.is_service_agent)

    def ensure_unique_slug(self) -> str:
        base = (self.slug or slugify_person_name(self.name) or f"person-{self.pk or 'new'}").strip("-")
        qs = type(self).objects.all()
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        cand = base
        idx = 2
        while qs.filter(slug=cand).exists():
            cand = f"{base[:100]}-{idx}"
            idx += 1
        self.slug = cand
        return cand

    def clean(self):
        super().clean()
        if self.slug:
            qs = type(self).objects.filter(slug=self.slug)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({"slug": "Персона с таким слагом уже существует."})
        elif self.is_published and not self.is_anonymous and not self.is_service_agent:
            self.ensure_unique_slug()

    def save(self, *args, **kwargs):
        if not self.slug and self.is_published and not self.is_anonymous and not self.is_service_agent:
            self.ensure_unique_slug()
        return super().save(*args, **kwargs)

    def get_detail_url(self, data_mart=None):
        if self.slug:
            return f"{self.effective_section_path}{self.slug}/"
        return f"{self.effective_section_path}#person-{self.pk}"

    def get_absolute_url(self, request=None, format=None):
        return self.get_detail_url()

    def get_markdown_url(self) -> str:
        if self.slug:
            return f"{self.effective_section_path}{self.slug}.md"
        return ""

    def get_short_subtitle(self, words: int = 28) -> str:
        from django.utils.text import Truncator

        src = self.headline or self.geo_summary or self.bio or self.position or ""
        return Truncator(src).words(words, truncate="\u2026")

    def __str__(self):
        return self.name

    def get_summary_extra(self, context=None):
        from django.utils.text import Truncator

        url_fn = getattr(self, "get_detail_url", None)
        short_bio = Truncator(self.geo_summary or self.bio or "").chars(210, truncate="\u2026")
        competencies: list[str] = []
        if self.pk and hasattr(self, "terms"):
            try:
                competencies = [
                    t.name
                    for t in self.terms.all()
                    if getattr(t, "active", True) and str(getattr(t, "path", "")).startswith("person-competency/")
                ]
            except Exception:
                competencies = []
        exp_disp = self.experience_years_display
        return {
            "url": url_fn() if callable(url_fn) else None,
            "position": self.position,
            "headline": self.headline,
            "experience_years": self.experience_years,
            "experience_years_display": exp_disp,
            "stage_badge_label": self.stage_badge_label,
            "is_ai_agent": self.is_ai_agent,
            "short_bio": short_bio,
            "short_subtitle": self.position or self.headline,
            "competencies": competencies,
            "initials": self.initials,
            "role": self.role,
        }


class LayoutTemplateMixin(models.Model):
    """Versioned component template (code lives in Git, optional sandboxed DB override).

    ``key`` resolves to ``<TEMPLATE_DIRS_PREFIX>/<key>.html`` unless an active
    sandboxed ``template_code`` override is present and ``ALLOW_DB_TEMPLATES``
    is enabled. Terms attached to the entity describe what content the layout
    fits; the resolver ranks layouts with ``semantic_similar(mode="routing")``.
    """

    TARGET_CHOICES = (("publication", "Публикация"), ("page", "Страница"), ("person", "Персона / CV"))

    key = models.SlugField("Ключ шаблона", max_length=64, unique=True)
    title = models.CharField("Название", max_length=255)
    description = models.TextField("Когда применять", blank=True)
    target = models.CharField("Для чего", max_length=20, choices=TARGET_CHOICES, default="publication")
    is_default = models.BooleanField("Шаблон по умолчанию", default=False)
    preview = FilerImageField(null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              verbose_name="Превью")
    template_code = models.TextField(
        "Код шаблона (переопределение в БД)",
        blank=True,
        default="",
        help_text=(
            "Необязательный HTML/Django-код шаблона в изолированной песочнице. "
            "Если поле пустое — используется штатный файловый шаблон из Git."
        ),
    )
    template_updated_at = models.DateTimeField("Код обновлён", null=True, blank=True, editable=False)
    template_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
        verbose_name="Кем обновлён код",
    )

    class Meta:
        abstract = True

    @property
    def entity_name(self):
        return self.title

    @property
    def has_db_override(self) -> bool:
        return bool((self.template_code or "").strip())

    @property
    def is_db_override_active(self) -> bool:
        return bool(self.active and self.has_db_override and conf.get("ALLOW_DB_TEMPLATES"))

    def clean(self):
        super().clean()
        code = (self.template_code or "").strip()
        if code:
            try:
                audit_and_compile(code)
            except TemplateSandboxError as exc:
                raise ValidationError({"template_code": exc.message}) from exc
        else:
            self.template_code = ""

    def __str__(self):
        return f"{self.title} ({self.key})"
