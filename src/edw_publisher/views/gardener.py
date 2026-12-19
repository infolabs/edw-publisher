"""Stage 3 MCP API view for Semantic Graph Gardener (`audit` & governed `apply`)."""
from __future__ import annotations

from typing import Any

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods

from .. import gardener, roles
from .api import _json_error, _json_ok, _parse_json, editorial_api
from .studio import _apply_or_stage_blocks, _resolve_target_entity


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def mcp_gardener(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json(request) if request.method == "POST" else dict(request.GET.items())
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    has_target = any(
        body.get(k) not in (None, "")
        for k in ("entity_id", "page_id", "path", "page_path", "publication_id", "person_id", "slug", "person_slug")
    )
    apply_links = str(body.get("apply") or "").lower() in ("1", "true", "yes") if isinstance(body.get("apply"), str) else bool(body.get("apply"))
    max_links = max(1, min(int(body.get("max_links") or 8), 25))

    kind = ""
    target = None
    if has_target:
        try:
            kind, target = _resolve_target_entity(body)
        except ValueError as exc:
            return _json_error(str(exc), status=400)

    if not apply_links:
        report = gardener.audit_portal_or_entity(
            target_entity=target,
            target_kind=kind,
            max_links_per_entity=max_links,
        )
        return _json_ok({"applied": False, **report})

    if target is None:
        return _json_error(
            "Для автоматической расстановки ссылок (apply=true) укажите целевую страницу, публикацию или персону "
            "(path / page_id / publication_id / person_id / slug).",
            status=400,
        )
    if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
        return _json_error("Для автолинковки на страницах и профилях требуется роль editor.", status=403)

    catalog, _ = gardener.build_live_surface_catalog()
    injected_links: list[dict[str, Any]] = []

    def _mutate(blocks: list[dict[str, Any]]):
        linked_ids: set[int] = set()
        touched_positions: list[int] = []
        for idx, blk in enumerate(blocks):
            if len(injected_links) >= max_links:
                break
            if blk.get("block_type") != "rich_text":
                continue
            bdata = dict(blk.get("data") or {})
            html_in = str(bdata.get("html") or "")
            if not html_in:
                continue
            html_out, hits = gardener.scan_and_link_html(
                html_in,
                catalog,
                self_entity_id=target.pk,
                already_linked_ids=linked_ids,
                mutate=True,
                max_new_links=max_links - len(injected_links),
            )
            if hits and html_out != html_in:
                bdata["html"] = html_out
                blk["data"] = bdata
                touched_positions.append(idx)
                for h in hits:
                    injected_links.append({**h, "position": idx})
        return blocks, {
            "injected_links_count": len(injected_links),
            "touched_positions": touched_positions,
            "injected_links": injected_links,
        }

    # Dry-check first so we don't create a no-op revision when 0 new links exist
    pre_audit = gardener.audit_portal_or_entity(
        target_entity=target,
        target_kind=kind,
        max_links_per_entity=max_links,
    )
    if pre_audit["total_link_suggestions"] == 0:
        return _json_ok({
            "applied": False,
            "noop": True,
            "message": "Новых неразмеченных упоминаний сущностей для автолинковки не обнаружено.",
            **pre_audit,
        })

    mut_body = {
        **body,
        "stage_revision": body.get("stage_revision", True),
        "comment": str(body.get("comment") or "Автоматическая семантическая перелинковка data-entity-ref"),
    }
    return _apply_or_stage_blocks(request, kind, target, _mutate, operation="semantic_autolink", body=mut_body)
