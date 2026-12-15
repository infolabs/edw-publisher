"""Typed content blocks of pages and publications (replaces fluent_contents).

One table, one ordered query per entity. ``data`` is validated against the
block-type registry (:mod:`edw_publisher.blocks`).
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models
from edw import deferred


class BaseContentBlock(models.Model, metaclass=deferred.ForeignKeyBuilder):
    entity = deferred.ForeignKey("BaseEntity", on_delete=models.CASCADE, related_name="content_blocks",
                                 verbose_name="Объект")
    position = models.PositiveIntegerField("Порядок", default=0)
    block_type = models.CharField("Тип блока", max_length=40, db_index=True)
    data = models.JSONField("Данные", default=dict, blank=True)
    # Exclude from the structural tagger / template routing (Alder:
    # BlockItem.not_use_for_template_calculate).
    skip_routing = models.BooleanField("Не учитывать при подборе шаблона", default=False)
    legacy_ref = models.CharField("Ссылка на источник миграции", max_length=64, blank=True, db_index=True)

    class Meta:
        abstract = True
        ordering = ("entity", "position", "id")
        verbose_name = "Блок контента"
        verbose_name_plural = "Блоки контента"

    def __str__(self):
        return f"{self.block_type} #{self.position}"

    def clean(self):
        from ..blocks import registry

        try:
            self.data = registry.validate(self.block_type, self.data)
        except ValueError as exc:
            raise ValidationError({"data": str(exc)}) from exc
