"""Public endpoints for Dynamic Form Designer (render/refresh & AJAX submit)."""
from __future__ import annotations

from django.http import Http404, HttpResponseBadRequest, HttpResponseNotAllowed, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie

from ..forms_builder import (
    get_form_definition_model,
    issue_form_challenge,
    process_form_submission,
)


def _get_active_form_or_404(slug: str):
    Model = get_form_definition_model()
    if Model is None:
        raise Http404("Form designer is not configured.")
    obj = Model.objects.prefetch_related("fields").filter(slug=slug, is_active=True).first()
    if obj is None:
        raise Http404("Form not found.")
    return obj


@never_cache
@ensure_csrf_cookie
def form_render(request, slug: str):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    form_def = _get_active_form_or_404(slug)
    csrf_tok = get_token(request)
    if request.GET.get("csrf_only") in ("1", "true"):
        return JsonResponse({
            "ok": True,
            "slug": form_def.slug,
            "csrf_token": csrf_tok,
        })
    challenge = issue_form_challenge(form_def.slug)
    page_url = (request.GET.get("page") or request.META.get("HTTP_REFERER") or "")[:500]
    is_modal = request.GET.get("modal") in ("1", "true")
    html = render_to_string(
        "edw_publisher/partials/dynamic_form.html",
        {
            "form_def": form_def,
            "fields": list(form_def.fields.all().order_by("position", "id")),
            "challenge": challenge,
            "page_url": page_url,
            "is_modal": is_modal,
        },
        request=request,
    )
    return JsonResponse({
        "ok": True,
        "slug": form_def.slug,
        "title": form_def.title,
        "csrf_token": csrf_tok,
        "challenge": challenge,
        "html": html,
    })


@never_cache
def form_submit(request, slug: str):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    form_def = _get_active_form_or_404(slug)
    outcome = process_form_submission(form_def, request)
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )
    if wants_json:
        payload = {
            "ok": outcome.ok,
            "message": outcome.message,
            "errors": outcome.field_errors,
            "require_captcha": outcome.require_captcha,
            "smartcaptcha_client_key": outcome.smartcaptcha_client_key,
        }
        if outcome.fresh_challenge:
            payload["challenge"] = outcome.fresh_challenge
        return JsonResponse(payload, status=outcome.status_code)

    if outcome.ok:
        return redirect((request.POST.get("_page") or "/") + f"?form_sent={form_def.slug}")
    return HttpResponseBadRequest(outcome.message or "Ошибка отправки формы.")
