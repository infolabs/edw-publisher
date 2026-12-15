"""Person (author / editor) and LayoutTemplate mixins."""
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from filer.fields.image import FilerImageField

from .. import conf
from ..roles import JOURNALIST, ROLE_CHOICES
from ..template_sandbox import TemplateSandboxError, audit_and_compile


class PersonMixin(models.Model):
    name = models.CharField("Имя", max_length=255)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="publisher_person",
                                verbose_name="Пользователь")
    role = models.CharField("Роль", max_length=20, choices=ROLE_CHOICES, default=JOURNALIST, db_index=True)
    position = models.CharField("Должность", max_length=255, blank=True)
    bio = models.TextField("О себе", blank=True)
    photo = FilerImageField(null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                            verbose_name="Фото")
    is_anonymous = models.BooleanField("Служебный (не показывать как автора)", default=False)
    is_service_agent = models.BooleanField("Сервисный MCP-агент", default=False)

    class Meta:
        abstract = True

    @property
    def entity_name(self):
        return self.name

    def __str__(self):
        return self.name

    def get_summary_extra(self, context=None):
        url_fn = getattr(self, "get_detail_url", None)
        return {
            "url": url_fn() if callable(url_fn) else None,
            "position": self.position,
            "role": self.role,
            "bio": self.bio,
        }


class LayoutTemplateMixin(models.Model):
    """Versioned component template (code lives in Git, optional sandboxed DB override).

    ``key`` resolves to ``<TEMPLATE_DIRS_PREFIX>/<key>.html`` unless an active
    sandboxed ``template_code`` override is present and ``ALLOW_DB_TEMPLATES``
    is enabled. Terms attached to the entity describe what content the layout
    fits; the resolver ranks layouts with ``semantic_similar(mode="routing")``.
    """

    TARGET_CHOICES = (("publication", "Публикация"), ("page", "Страница"))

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
