"""Page: tree of sections and landings without MPTT/fluent-pages.

The tree is small (dozens of nodes), so a plain ``parent`` FK plus a
materialised unique ``path`` is enough and avoids MPTT on a polymorphic child
table.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.text import slugify
from filer.fields.image import FilerImageField

from ..typograph import typograph_text


class PageMixin(models.Model):
    title = models.CharField("Заголовок", max_length=255)
    menu_title = models.CharField("Название в меню", max_length=100, blank=True)
    slug = models.SlugField("Слаг", max_length=100, blank=True, allow_unicode=False)
    parent = models.ForeignKey("self", null=True, blank=True, related_name="children",
                               on_delete=models.PROTECT, verbose_name="Родитель")
    path = models.CharField("Путь", max_length=500, unique=True, db_index=True, editable=False)
    position = models.PositiveIntegerField("Порядок", default=0)
    in_navigation = models.BooleanField("Показывать в меню", default=True)
    in_sitemaps = models.BooleanField("Показывать в sitemap", default=True)
    is_published = models.BooleanField("Опубликована", default=True)
    lead = models.TextField("Лид", blank=True)
    geo_summary = models.TextField("Кратко (GEO-капсула)", blank=True)
    key_facts = models.JSONField("Ключевые факты", default=list, blank=True)
    layout_key = models.CharField("Шаблон", max_length=64, blank=True)
    seo_title = models.CharField("SEO title", max_length=255, blank=True)
    meta_description = models.CharField("Meta description", max_length=320, blank=True)
    meta_keywords = models.CharField("Meta keywords", max_length=255, blank=True)
    no_index = models.BooleanField("Не индексировать", default=False)
    og_image = FilerImageField(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Обложка Open Graph (ручная)",
        help_text=(
            "Индивидуальная иллюстрация 1200×630 для соцсетей и мессенджеров. "
            "Если не задана, автоматически генерируется брендированная карточка раздела или берётся обложка сайта."
        ),
    )
    og_image_path = models.CharField("Сгенерированная OG-обложка", max_length=255, blank=True, editable=False)
    legacy_url = models.CharField("Старый URL", max_length=500, blank=True, db_index=True)

    class Meta:
        abstract = True
        ordering = ("path",)

    @property
    def entity_name(self):
        return self.title

    def __str__(self):
        if self.title and self.path:
            return f"{self.title} ({self.path})"
        return self.title or self.path or f"Page #{self.pk}"

    @property
    def is_home(self) -> bool:
        return self.path == "/"

    def build_path(self) -> str:
        if self.parent_id is None and not self.slug:
            return "/"
        base = self.parent.path if self.parent_id else "/"
        return f"{base}{self.slug}/"

    def clean(self):
        super().clean()
        self.title = typograph_text(self.title)
        if self.parent_id and not self.slug:
            self.slug = slugify(self.title)[:100]
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError({"parent": "Страница не может быть родителем самой себя."})
        node = self.parent
        while node is not None:
            if node.pk == self.pk:
                raise ValidationError({"parent": "Цикл в дереве страниц."})
            node = node.parent

    def save(self, *args, **kwargs):
        old_path = None
        if self.pk:
            old_path = type(self).objects.filter(pk=self.pk).values_list("path", flat=True).first()
        self.path = self.build_path()
        with transaction.atomic():
            super().save(*args, **kwargs)
            if old_path and old_path != self.path:
                for child in self.children.all():
                    child.save()

    def get_absolute_url(self, request=None, format=None):
        return self.path

    def get_detail_url(self, data_mart=None):
        return self.path

    @property
    def breadcrumbs(self):
        chain, node = [], self
        while node is not None:
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    def get_navigation_children(self):
        return self.children.filter(in_navigation=True, is_published=True, active=True).order_by("position", "title")
