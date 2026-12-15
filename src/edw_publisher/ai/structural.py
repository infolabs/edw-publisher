"""Structural tagger (Level 0): content-shape terms from blocks, no model.

Terms live under the ``content-shape`` folder (created by
``ensure_shape_terms``); slugs are stable so templates can rely on them.
"""
from __future__ import annotations

from ..blocks.loader import RenderedBlock, blocks_text

SHAPE_ROOT_SLUG = "content-shape"
LENGTH_SLUGS = ("shape-short", "shape-article", "shape-longread")
FLAG_SLUGS = (
    "has-figure", "has-gallery", "has-attachments", "has-video", "has-metrics-kpi",
    "has-faq", "has-datamart", "has-poll",
)
NAMES = {
    SHAPE_ROOT_SLUG: "Форма контента",
    "shape-length": "Объём",
    "shape-short": "Короткая заметка (до 1500 знаков)",
    "shape-article": "Статья (1500–8000 знаков)",
    "shape-longread": "Лонгрид (больше 8000 знаков)",
    "shape-features": "Элементы",
    "has-figure": "Есть иллюстрации",
    "has-gallery": "Есть галерея",
    "has-attachments": "Есть файлы",
    "has-video": "Есть видео",
    "has-metrics-kpi": "Есть ключевые показатели",
    "has-faq": "Есть FAQ",
    "has-datamart": "Есть витрина",
    "has-poll": "Есть опрос",
}


def shape_slugs(blocks: list[RenderedBlock], lead: str = "") -> set[str]:
    routed = [b for b in blocks]
    length = len(lead or "") + len(blocks_text(routed))
    slugs = {"shape-short" if length < 1500 else "shape-article" if length < 8000 else "shape-longread"}
    for b in routed:
        slugs.update(b.spec.shape_terms)
    return slugs & (set(LENGTH_SLUGS) | set(FLAG_SLUGS))


def ensure_shape_terms():
    """Create ``content-shape`` (AND) → ``shape-length`` (XOR) + ``shape-features`` (OR)."""
    from edw.models.term import TermModel

    def get_or_create(slug, parent, rule):
        term = TermModel.objects.filter(slug=slug, parent=parent).first()
        if term is None:
            term = TermModel.objects.create(slug=slug, parent=parent, name=NAMES[slug], semantic_rule=rule)
        return term

    root = get_or_create(SHAPE_ROOT_SLUG, None, TermModel.AND_RULE)
    length = get_or_create("shape-length", root, TermModel.XOR_RULE)
    features = get_or_create("shape-features", root, TermModel.OR_RULE)
    ids = {}
    for slug in LENGTH_SLUGS:
        ids[slug] = get_or_create(slug, length, TermModel.OR_RULE).pk
    for slug in FLAG_SLUGS:
        ids[slug] = get_or_create(slug, features, TermModel.OR_RULE).pk
    return ids


def shape_term_ids(slugs: set[str]) -> list[int]:
    from edw.models.term import TermModel

    return list(TermModel.objects.filter(slug__in=slugs, parent__parent__slug=SHAPE_ROOT_SLUG)
                .values_list("pk", flat=True))
