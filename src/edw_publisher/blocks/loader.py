"""Batch loading of blocks with their media and referenced entities.

Two to three queries for any number of entities and blocks: blocks, filer
files, referenced entities. No N+1 (the main Alder bottleneck).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from django.apps import apps

from .. import conf
from . import registry


@dataclass
class RenderedBlock:
    id: int
    position: int
    block_type: str
    data: dict
    template: str
    files: dict[int, Any] = field(default_factory=dict)
    entities: dict[int, Any] = field(default_factory=dict)
    index: int = 0
    incut_side: str = "right"

    @property
    def spec(self):
        return registry.get(self.block_type)

    def text(self) -> str:
        return self.spec.to_text(self.data)

    def markdown(self) -> str:
        return self.spec.markdown(self.data)


def block_model():
    return apps.get_model(conf.get("BLOCK_MODEL"))


def load_blocks(entity_ids: Iterable[int], live_only: bool = True) -> dict[int, list[RenderedBlock]]:
    from filer.models import File

    from edw.models.entity import EntityModel

    ids = list({int(i) for i in entity_ids})
    if not ids:
        return {}
    rows = list(block_model().objects.filter(entity_id__in=ids).order_by("entity_id", "position", "id"))

    file_ids: set[int] = set()
    ref_ids: set[int] = set()
    known = registry.all_types()
    for row in rows:
        spec = known.get(row.block_type)
        if not spec:
            continue
        file_ids.update(i for i in spec.media_ids(row.data) if i)
        ref_ids.update(i for i in spec.entity_ids(row.data) if i)

    files = {f.pk: f for f in File.objects.filter(pk__in=file_ids)} if file_ids else {}
    entities = {}
    if ref_ids:
        qs = EntityModel.objects.filter(pk__in=ref_ids, active=True)
        entities = {e.pk: e for e in qs}
        if live_only:
            entities = {k: v for k, v in entities.items() if not hasattr(v, "is_live") or v.is_live()}

    result: dict[int, list[RenderedBlock]] = {i: [] for i in ids}
    incut_counts: dict[int, int] = {i: 0 for i in ids}
    for row in rows:
        spec = known.get(row.block_type)
        if not spec:
            continue
        lst = result[row.entity_id]
        incut_side = "right"
        if row.block_type == "related_incut":
            req_side = (row.data or {}).get("side") or "auto"
            if req_side == "auto":
                seq = incut_counts[row.entity_id]
                incut_side = "right" if (seq % 2 == 0) else "left"
                incut_counts[row.entity_id] = seq + 1
            else:
                incut_side = req_side
        lst.append(RenderedBlock(
            id=row.pk, position=row.position, block_type=row.block_type, data=row.data,
            template=spec.template, files=files, entities=entities, index=len(lst),
            incut_side=incut_side,
        ))
    return result


def blocks_text(blocks: list[RenderedBlock]) -> str:
    return "\n\n".join(t for t in (b.text() for b in blocks) if t)


def blocks_markdown(blocks: list[RenderedBlock]) -> str:
    return "\n\n".join(t for t in (b.markdown() for b in blocks) if t)


def referenced_publication_ids(blocks: list[RenderedBlock]) -> list[int]:
    out: list[int] = []
    for b in blocks:
        if b.block_type == "related_incut":
            out.extend(b.data.get("publication_ids") or [])
        elif b.block_type == "rich_text":
            out.extend(registry.extract_entity_ref_ids((b.data or {}).get("html", "")))
    return out
