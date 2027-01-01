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
    polls: dict[int, Any] = field(default_factory=dict)
    forms: dict[str, Any] = field(default_factory=dict)
    index: int = 0
    incut_side: str = "right"
    skip_routing: bool = False

    @property
    def spec(self):
        return registry.get(self.block_type)

    def text(self) -> str:
        if self.block_type == "poll_embed":
            poll = self.polls.get(self.data.get("poll_id"))
            if poll:
                opts = ", ".join(o.text for o in poll.options.all())
                return f"Опрос: {poll.title}" + (f" ({opts})" if opts else "")
            return self.data.get("title") or ""
        try:
            return self.spec.to_text(self.data or {})
        except Exception:
            return ""

    def markdown(self) -> str:
        if self.block_type == "poll_embed":
            poll = self.polls.get(self.data.get("poll_id"))
            if poll:
                lines = [f"### Опрос: {poll.title}"]
                for o in poll.options.all():
                    lines.append(f"- {o.text} ({o.votes_count})")
                return "\n".join(lines)
            return f"**Опрос:** {self.data.get('title')}" if self.data.get("title") else ""
        return self.spec.markdown(self.data)


def block_model():
    return apps.get_model(conf.get("BLOCK_MODEL"))


def _load_referenced_entities(ref_ids: set[int], *, live_only: bool) -> dict[int, Any]:
    from edw.models.entity import EntityModel

    if not ref_ids:
        return {}
    entities: dict[int, Any] = {}
    for e in EntityModel.objects.filter(pk__in=ref_ids, active=True):
        real = e.get_real_instance() if hasattr(e, "get_real_instance") else e
        if live_only:
            if hasattr(real, "is_live"):
                if not real.is_live():
                    continue
            elif hasattr(real, "is_published"):
                if not bool(real.is_published):
                    continue
        entities[real.pk] = real
    return entities


def load_blocks(entity_ids: Iterable[int], live_only: bool = True) -> dict[int, list[RenderedBlock]]:
    from filer.models import File

    ids = list({int(i) for i in entity_ids})
    if not ids:
        return {}
    rows = list(block_model().objects.filter(entity_id__in=ids).order_by("entity_id", "position", "id"))

    file_ids: set[int] = set()
    ref_ids: set[int] = set()
    poll_ids: set[int] = set()
    form_slugs: set[str] = set()
    known = registry.all_types()
    for row in rows:
        spec = known.get(row.block_type)
        if not spec:
            continue
        file_ids.update(i for i in spec.media_ids(row.data) if i)
        ref_ids.update(i for i in spec.entity_ids(row.data) if i)
        if row.block_type == "poll_embed" and (row.data or {}).get("poll_id"):
            poll_ids.add(int(row.data["poll_id"]))
        if row.block_type == "form_embed" and (row.data or {}).get("form_slug"):
            form_slugs.add(str(row.data["form_slug"]).strip())

    files = {f.pk: f for f in File.objects.filter(pk__in=file_ids)} if file_ids else {}
    entities = _load_referenced_entities(ref_ids, live_only=live_only)

    polls: dict[int, Any] = {}
    poll_model_name = conf.get("POLL_MODEL")
    if poll_ids and poll_model_name:
        Poll = apps.get_model(poll_model_name)
        pqs = Poll.objects.filter(pk__in=poll_ids).prefetch_related("options")
        if live_only:
            pqs = pqs.filter(is_active=True)
        polls = {p.pk: p for p in pqs}

    forms: dict[str, Any] = {}
    form_model_name = conf.get("FORM_DEFINITION_MODEL")
    if form_slugs and form_model_name:
        FormDef = apps.get_model(form_model_name)
        fqs = FormDef.objects.filter(slug__in=form_slugs).prefetch_related("fields")
        if live_only:
            fqs = fqs.filter(is_active=True)
        forms = {f.slug: f for f in fqs}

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
            template=spec.template, files=files, entities=entities, polls=polls, forms=forms,
            index=len(lst), incut_side=incut_side,
            skip_routing=bool(getattr(row, "skip_routing", False)),
        ))
    return result


def hydrate_block_dicts(
    block_items: list[dict[str, Any]],
    *,
    entity_id: int = 0,
    live_only: bool = False,
) -> list[RenderedBlock]:
    """Hydrate in-memory block dicts (e.g. from a staged ``ContentRevision``) without N+1 queries."""
    from filer.models import File

    if not block_items:
        return []

    file_ids: set[int] = set()
    ref_ids: set[int] = set()
    poll_ids: set[int] = set()
    form_slugs: set[str] = set()
    known = registry.all_types()

    for item in block_items:
        btype = str(item.get("block_type") or "")
        bdata = item.get("data") or {}
        spec = known.get(btype)
        if not spec:
            continue
        file_ids.update(i for i in spec.media_ids(bdata) if i)
        ref_ids.update(i for i in spec.entity_ids(bdata) if i)
        if btype == "poll_embed" and bdata.get("poll_id"):
            poll_ids.add(int(bdata["poll_id"]))
        if btype == "form_embed" and bdata.get("form_slug"):
            form_slugs.add(str(bdata["form_slug"]).strip())

    files = {f.pk: f for f in File.objects.filter(pk__in=file_ids)} if file_ids else {}
    entities = _load_referenced_entities(ref_ids, live_only=live_only)

    polls: dict[int, Any] = {}
    poll_model_name = conf.get("POLL_MODEL")
    if poll_ids and poll_model_name:
        Poll = apps.get_model(poll_model_name)
        pqs = Poll.objects.filter(pk__in=poll_ids).prefetch_related("options")
        if live_only:
            pqs = pqs.filter(is_active=True)
        polls = {p.pk: p for p in pqs}

    forms: dict[str, Any] = {}
    form_model_name = conf.get("FORM_DEFINITION_MODEL")
    if form_slugs and form_model_name:
        FormDef = apps.get_model(form_model_name)
        fqs = FormDef.objects.filter(slug__in=form_slugs).prefetch_related("fields")
        if live_only:
            fqs = fqs.filter(is_active=True)
        forms = {f.slug: f for f in fqs}

    out: list[RenderedBlock] = []
    incut_seq = 0
    for idx, item in enumerate(block_items):
        btype = str(item.get("block_type") or "")
        bdata = item.get("data") or {}
        spec = known.get(btype)
        if not spec:
            continue
        incut_side = "right"
        if btype == "related_incut":
            req_side = bdata.get("side") or "auto"
            if req_side == "auto":
                incut_side = "right" if (incut_seq % 2 == 0) else "left"
                incut_seq += 1
            else:
                incut_side = req_side
        out.append(
            RenderedBlock(
                id=int(item.get("id") or (idx + 1)),
                position=int(item.get("position", idx)),
                block_type=btype,
                data=bdata,
                template=spec.template,
                files=files,
                entities=entities,
                polls=polls,
                forms=forms,
                index=len(out),
                incut_side=incut_side,
                skip_routing=bool(item.get("skip_routing", False)),
            )
        )
    return out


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
