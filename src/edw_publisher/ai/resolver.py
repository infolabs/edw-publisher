"""Template (layout) resolver on top of ``semantic_similar(mode="routing")``."""
from __future__ import annotations

import logging

from django.apps import apps
from django.core.cache import cache

from .. import conf

log = logging.getLogger(__name__)


def layout_model():
    name = conf.get("LAYOUT_MODEL")
    return apps.get_model(name) if name else None


def _cache_key(term_ids, target):
    return f"edwpub:layout:{target}:{','.join(str(i) for i in sorted(set(term_ids)))}"


def rank_layouts(term_ids: list[int], target: str = "publication", limit: int = 3) -> list[dict]:
    """Return ``[{key, title, score, explanation}]`` best first."""
    Layout = layout_model()
    if Layout is None:
        return []
    key = _cache_key(term_ids, target)
    cached = cache.get(key)
    if cached is not None:
        return cached
    qs = Layout.objects.filter(active=True, target=target)
    ranked: list[dict] = []
    if term_ids:
        try:
            for row in qs.semantic_similar(like_terms=list(term_ids), mode="routing", limit=max(limit, 5),
                                           exclude_self=False):
                ent, sim = row["entity"], row.get("similarity", {})
                exact_matches = sim.get("exact_matches", [])
                xor_conflicts = sim.get("xor_conflicts", [])
                # Never pick a non-default specialized layout (e.g. longread) solely on sideways
                # sibling generalization (such as has-figure <-> has-gallery) when an XOR axis conflicts.
                if not getattr(ent, "is_default", False) and not exact_matches and xor_conflicts:
                    continue
                ranked.append({
                    "key": ent.key, "title": ent.title, "score": sim.get("score", 0.0),
                    "explanation": {
                        "exact": exact_matches,
                        "generalized": sim.get("generalized_matches", []),
                        "missing": sim.get("missing_terms", []),
                        "conflicts": xor_conflicts,
                    },
                })
                if len(ranked) >= limit:
                    break
        except Exception as exc:  # routing must never break rendering
            log.warning("semantic_similar routing failed: %s", exc)
    if not ranked:
        default = qs.filter(is_default=True).first() or qs.first()
        if default is not None:
            ranked = [{"key": default.key, "title": default.title, "score": 0.0,
                       "explanation": {"fallback": True}}]
    cache.set(key, ranked, 3600)
    return ranked


def resolve_layout(entity, target: str = "publication") -> str:
    pinned = getattr(entity, "pinned_layout", "")
    if pinned:
        return pinned
    term_ids = list(entity.terms.values_list("id", flat=True)) if entity.pk else []
    ranked = rank_layouts(term_ids, target=target, limit=1)
    return ranked[0]["key"] if ranked else conf.get("DEFAULT_LAYOUT")


def invalidate():
    try:
        cache.delete_pattern("edwpub:layout:*")  # django-redis
    except AttributeError:
        cache.clear()
