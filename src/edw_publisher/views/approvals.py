"""Stage 3 views: mobile-first 1-tap editorial review UI & MCP approvals API."""
from __future__ import annotations

import json
from typing import Any

from django.core import signing
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseForbidden, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .. import approvals, editorial, revisions, roles
from .api import _json_error, _json_ok, _parse_json, editorial_api


def _set_private_headers(resp: HttpResponse) -> HttpResponse:
    resp["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    resp["Cache-Control"] = "private, no-store"
    resp["Referrer-Policy"] = "no-referrer"
    return resp


@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def editorial_review(request: HttpRequest, token: str) -> HttpResponse:
    """Cryptographically signed 1-tap approval/rejection page.

    - ``GET`` / ``HEAD`` never mutates state (safe for Telegram/Slack/MAX link previews).
    - ``POST`` verifies CSRF + signed token and applies ``approve`` or ``reject``.
    """
    cfg = approvals.approvals_config()
    if not cfg.get("enabled", True):
        raise Http404

    if cfg.get("require_staff_session"):
        user = getattr(request, "user", None)
        if not (user and user.is_authenticated and user.is_staff):
            return HttpResponseForbidden("Требуется авторизация сотрудника редакции.")

    try:
        payload = approvals.verify_approval_token(token)
    except signing.SignatureExpired:
        return _set_private_headers(
            HttpResponse("Срок действия ссылки приёмки истёк.", status=410, content_type="text/plain; charset=utf-8")
        )
    except signing.BadSignature as exc:
        raise Http404 from exc

    Rev = revisions.revision_model()
    if Rev is None:
        raise Http404
    rev = get_object_or_404(Rev, pk=int(payload["rev_id"]), entity_id=int(payload["entity_id"]))

    flash_message = ""
    flash_error = False
    wants_json = "application/json" in (request.META.get("HTTP_ACCEPT") or "")

    if request.method == "POST":
        if (request.content_type or "").startswith("application/json"):
            try:
                body = json.loads((request.body or b"{}").decode("utf-8"))
            except ValueError:
                body = {}
            decision = str(body.get("decision") or "")
            comment = str(body.get("comment") or "")
        else:
            decision = str(request.POST.get("decision") or "")
            comment = str(request.POST.get("comment") or "")

        actor = request.user if (getattr(request, "user", None) and request.user.is_authenticated) else None
        try:
            res = approvals.apply_approval_decision(
                rev,
                decision=decision,
                comment=comment,
                user=actor,
                via="1tap",
            )
            rev.refresh_from_db()
            if wants_json:
                return _set_private_headers(_json_ok({"result": res, "card": approvals.build_approval_card(rev, request)}))
            flash_message = (
                "Ревизия утверждена и опубликована на боевом сайте."
                if res["decision"] == "approve"
                else "Ревизия отклонена и возвращена ИИ-вебмастеру с вашим комментарием."
            )
        except ValueError as exc:
            flash_error = True
            flash_message = str(exc)
            if wants_json:
                return _set_private_headers(_json_error(flash_message, status=400))

    # Ensure CSRF cookie is issued on GET so 1-tap POST from mobile messenger succeeds
    get_token(request)
    card = approvals.build_approval_card(rev, request=request)
    resp = render(
        request,
        "edw_publisher/editorial/review_card.html",
        {
            "revision": rev,
            "card": card,
            "flash_message": flash_message,
            "flash_error": flash_error,
        },
    )
    from ..preview_access import attach_preview_access_cookie

    attach_preview_access_cookie(request, resp, entity_id=rev.entity_id, rev_id=rev.pk)
    return _set_private_headers(resp)


@editorial_api(roles.JOURNALIST)
@require_http_methods(["GET", "POST"])
def mcp_approvals(request: HttpRequest) -> JsonResponse:
    """MCP endpoint for listing pending approvals, dispatching cards, or applying decisions."""
    Rev = revisions.revision_model()
    if Rev is None:
        return _json_error("REVISION_MODEL не настроен.", status=400)

    if request.method == "GET":
        state_filter = (request.GET.get("state") or "staged").strip().lower()
        limit = max(1, min(int(request.GET.get("limit") or 25), 100))
        qs = Rev.objects.select_related("entity").order_by("-created_at", "-id")
        if state_filter != "all":
            states = [s.strip() for s in state_filter.split(",") if s.strip()]
            qs = qs.filter(state__in=states)
        cards: list[dict[str, Any]] = [
            approvals.build_approval_card(r, request=request) for r in qs[:limit]
        ]
        return _json_ok({"count": len(cards), "state_filter": state_filter, "results": cards})

    try:
        body = _parse_json(request)
    except ValueError as exc:
        return _json_error(str(exc), status=400)

    action = str(body.get("action") or "list").strip().lower()
    if action == "list":
        qs = Rev.objects.select_related("entity").filter(state="staged").order_by("-created_at", "-id")[:30]
        cards = [approvals.build_approval_card(r, request=request) for r in qs]
        return _json_ok({"count": len(cards), "results": cards})

    rev_id = body.get("revision_id")
    if not rev_id or not str(rev_id).isdigit():
        return _json_error("Укажите целочисленный 'revision_id'.", status=400)
    rev = get_object_or_404(Rev, pk=int(rev_id))

    if action == "notify":
        dry_run = body.get("dry_run")
        report = approvals.dispatch_approval_notification(
            rev,
            request=request,
            dry_run=(bool(dry_run) if dry_run is not None else None),
        )
        return _json_ok(report)

    if action == "decide":
        decision = str(body.get("decision") or "").strip().lower()
        if decision == "approve":
            policy = editorial.effective_mcp_publish_policy(request.user)
            can_approve = (policy == "allow_publish") or roles.has_role(request.user, roles.EDITOR_IN_CHIEF)
            if not can_approve:
                return _json_error(
                    "Политика MCP draft_only запрещает агенту самостоятельно утверждать свои staged-ревизии. "
                    f"Передайте главному редактору one-tap ссылку приёмки: {approvals.approval_review_url(rev, request)}",
                    status=403,
                )
        elif not roles.has_role(request.user, roles.EDITOR):
            return _json_error("Для отклонения теневой ревизии требуется роль editor.", status=403)

        try:
            res = approvals.apply_approval_decision(
                rev,
                decision=decision,
                comment=str(body.get("comment") or ""),
                user=request.user,
                via="mcp",
            )
        except ValueError as exc:
            return _json_error(str(exc), status=400)
        rev.refresh_from_db()
        return _json_ok({"result": res, "card": approvals.build_approval_card(rev, request=request)})

    return _json_error(f"Неизвестное действие action='{action}' (доступны: list, notify, decide).", status=400)
