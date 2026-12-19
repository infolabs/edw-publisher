"""Stage 3 MCP API view for Semantic Graph Gardener (`audit` & governed `apply`)."""
from __future__ import annotations

from typing import Any

from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods

from .. import editorial, gardener, revisions, roles
from ..cache import invalidate_entity
from .api import _json_error, _json_ok, _parse_json, diagnose_public_reachability, editorial_api
from .studio import _apply_or_stage_blocks, _can_direct_edit, _resolve_target_entity


def _bool_param(val: Any) -> bool:
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes")
    return bool(val)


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
    apply_links = _bool_param(body.get("apply"))
    apply_facets = _bool_param(body.get("apply_facets"))
    include_s1_facets = _bool_param(body.get("include_s1_facets")) or apply_facets
    raw_roots = body.get("s1_term_roots")
    if isinstance(raw_roots, str):
        s1_term_roots = [r.strip() for r in raw_roots.split(",") if r.strip()] or None
    elif isinstance(raw_roots, list):
        s1_term_roots = [str(r).strip() for r in raw_roots if str(r).strip()] or None
    else:
        s1_term_roots = None
    s1_min_conf = float(body.get("s1_min_confidence") or 0.85)
    s1_limit = max(1, min(int(body.get("s1_limit") or 12), 30))
    max_links = max(1, min(int(body.get("max_links") or 8), 25))

    kind = ""
    target = None
    if has_target:
        try:
            kind, target = _resolve_target_entity(body)
        except ValueError as exc:
            return _json_error(str(exc), status=400)

    if not apply_links and not apply_facets:
        report = gardener.audit_portal_or_entity(
            target_entity=target,
            target_kind=kind,
            max_links_per_entity=max_links,
            include_s1_facets=include_s1_facets,
            s1_term_roots=s1_term_roots,
            s1_min_confidence=s1_min_conf,
            s1_limit=s1_limit,
        )
        return _json_ok({"applied": False, **report})

    if apply_facets and not apply_links:
        if target is None:
            return _json_error(
                "Для обогащения фасетов S1 (apply_facets=true) укажите целевую сущность "
                "(path / page_id / publication_id / person_id / slug).",
                status=400,
            )
        if kind in ("page", "person") and not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для изменения фасетов страниц и профилей требуется роль editor.", status=403)

        pre_report = gardener.audit_portal_or_entity(
            target_entity=target,
            target_kind=kind,
            max_links_per_entity=max_links,
            include_s1_facets=True,
            s1_term_roots=s1_term_roots,
            s1_min_confidence=s1_min_conf,
            s1_limit=1,
        )
        facet_audit = pre_report.get("s1_facet_audit") or {}
        opps = facet_audit.get("missing_facet_opportunities") or []
        missing_terms = opps[0]["missing_terms"] if opps else []
        if not missing_terms:
            return _json_ok({
                "applied": False,
                "noop": True,
                "message": "Пропущенных высокоуверенных фасетов S1 для добавления не обнаружено.",
                **pre_report,
            })

        add_tids = [int(t["term_id"]) for t in missing_terms]
        policy = editorial.effective_mcp_publish_policy(request.user)
        can_direct = _can_direct_edit(kind, target, request.user)
        comment = str(body.get("comment") or "Обогащение пропущенных фасетов Term через S1")

        if not can_direct:
            if revisions.revision_model() is None:
                return _json_error("Политика draft_only требует настроенной модели ревизий.", status=403)
            snap = revisions.working_snapshot_for_staging(target)
            merged_tids = sorted(set(int(i) for i in (snap.get("term_ids") or [])) | set(add_tids))
            snap["term_ids"] = merged_tids
            srev = revisions.stage_revision(
                target,
                snap,
                user=request.user,
                via="mcp",
                operation="s1_facet_enrich",
                comment=comment,
            )
            return _json_ok(
                {
                    "staged": True,
                    "applied": False,
                    "entity_kind": kind,
                    "entity_id": target.pk,
                    "operation": "s1_facet_enrich",
                    "operation_detail": {"added_terms": missing_terms},
                    "mcp_publish_policy": policy,
                    "publish_deferred_by_policy": "draft_only",
                    "public_reachability": diagnose_public_reachability(kind, target, request, check_db=True),
                    "revision": revisions.serialize_revision(srev, request),
                    "s1_facet_audit": facet_audit,
                },
                status=202,
            )

        with transaction.atomic():
            revisions.ensure_baseline_revision(target, user=request.user)
            prev_snap = revisions.capture_snapshot(target)
            target.terms.add(*add_tids)
            rev = revisions.record_applied_revision(
                target,
                user=request.user,
                via="mcp",
                operation="s1_facet_enrich",
                comment=comment,
                prev_snapshot=prev_snap,
                supersede_staged=True,
            )
            editorial.log_event(
                target,
                request.user,
                "s1_facet_enrich",
                kind,
                kind,
                comment=comment,
                via="mcp",
                changed_fields={"added_term_ids": add_tids},
            )
        invalidate_entity(target)
        return _json_ok({
            "applied": True,
            "staged": False,
            "entity_kind": kind,
            "entity_id": target.pk,
            "operation": "s1_facet_enrich",
            "operation_detail": {"added_terms": missing_terms},
            "mcp_publish_policy": policy,
            "public_reachability": diagnose_public_reachability(kind, target, request, check_db=True),
            "revision": revisions.serialize_revision(rev, request) if rev else None,
            "s1_facet_audit": facet_audit,
        })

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
