"""Interactive editorial poll voting & state endpoint (zero-PII HMAC voter token)."""
from __future__ import annotations

import hashlib
import hmac
import json

from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.http import HttpRequest, HttpResponseRedirect, JsonResponse
from django.views.decorators.http import require_http_methods

from .. import conf

COOKIE_PREFIX = "edw_poll_"


def _poll_models():
    poll_m = conf.get("POLL_MODEL")
    opt_m = conf.get("POLL_OPTION_MODEL")
    vote_m = conf.get("POLL_VOTE_MODEL")
    if not (poll_m and opt_m and vote_m):
        return None, None, None
    return apps.get_model(poll_m), apps.get_model(opt_m), apps.get_model(vote_m)


def compute_voter_token(request: HttpRequest | None, poll_id: int) -> str:
    """Deterministic zero-PII HMAC-SHA256 voter token (never stores raw IP or UA)."""
    key = (getattr(settings, "SECRET_KEY", "") or "edw-publisher-poll").encode("utf-8")
    if request is None:
        raw = f"anon:{poll_id}"
    else:
        cookie_tok = request.COOKIES.get("edw_voter_seed", "")
        sess_key = getattr(getattr(request, "session", None), "session_key", "") or ""
        uid = str(request.user.pk) if getattr(getattr(request, "user", None), "is_authenticated", False) else ""
        ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
        ua = (request.META.get("HTTP_USER_AGENT") or "")[:120]
        seed = uid or cookie_tok or sess_key or f"{ip}|{ua}"
        raw = f"poll:{poll_id}:{seed}"
    return hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()


def voted_option_ids(request: HttpRequest | None, poll) -> set[int]:
    if poll is None:
        return set()
    _, _, PollVote = _poll_models()
    out: set[int] = set()
    if request is not None:
        raw_cookie = request.COOKIES.get(f"{COOKIE_PREFIX}{poll.pk}", "")
        for part in raw_cookie.split(","):
            if part.strip().isdigit():
                out.add(int(part.strip()))
    if PollVote is not None and request is not None:
        tok = compute_voter_token(request, poll.pk)
        out.update(PollVote.objects.filter(poll_id=poll.pk, voter_token=tok).values_list("option_id", flat=True))
    return out


@require_http_methods(["GET", "POST"])
def poll_vote(request: HttpRequest, poll_id: int):
    Poll, PollOption, PollVote = _poll_models()
    if Poll is None:
        return JsonResponse({"ok": False, "error": "Модуль опросов не подключён."}, status=404)

    poll = Poll.objects.filter(pk=poll_id, is_active=True).prefetch_related("options").first()
    if poll is None:
        return JsonResponse({"ok": False, "error": "Опрос не найден."}, status=404)

    tok = compute_voter_token(request, poll.pk)
    already = set(PollVote.objects.filter(poll_id=poll.pk, voter_token=tok).values_list("option_id", flat=True))

    if request.method == "GET":
        return JsonResponse({
            "ok": True,
            "poll_id": poll.pk,
            "is_open": poll.is_open(),
            "voted_option_ids": sorted(already),
            "total_votes": poll.total_votes(),
            "options": poll.options_summary(already),
        })

    if not poll.is_open():
        return JsonResponse({"ok": False, "error": "Голосование по этому опросу завершено."}, status=400)

    raw_ids: list[int] = []
    if request.content_type and "application/json" in request.content_type:
        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except ValueError:
            body = {}
        val = body.get("option_ids") or body.get("option_id")
        if isinstance(val, list):
            raw_ids = [int(x) for x in val if str(x).isdigit()]
        elif val is not None and str(val).isdigit():
            raw_ids = [int(val)]
    else:
        raw_ids = [int(x) for x in request.POST.getlist("option_id") if str(x).isdigit()]

    if not raw_ids:
        return JsonResponse({"ok": False, "error": "Выберите вариант ответа."}, status=400)
    if not poll.allow_multiple:
        raw_ids = raw_ids[:1]

    valid_opts = {o.pk: o for o in poll.options.all()}
    chosen = [oid for oid in dict.fromkeys(raw_ids) if oid in valid_opts]
    if not chosen:
        return JsonResponse({"ok": False, "error": "Некорректный вариант ответа."}, status=400)

    with transaction.atomic():
        existing = set(
            PollVote.objects.select_for_update()
            .filter(poll_id=poll.pk, voter_token=tok)
            .values_list("option_id", flat=True)
        )
        if existing and not poll.allow_multiple:
            already_voted = True
        else:
            already_voted = False
            new_ids = [oid for oid in chosen if oid not in existing]
            if not new_ids:
                already_voted = True
            for oid in new_ids:
                PollVote.objects.create(poll_id=poll.pk, option_id=oid, voter_token=tok)
                PollOption.objects.filter(pk=oid, poll_id=poll.pk).update(votes_count=F("votes_count") + 1)
                existing.add(oid)

    poll = Poll.objects.filter(pk=poll.pk).prefetch_related("options").first()
    is_ajax = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
        or "application/json" in (request.content_type or "")
    )
    if not is_ajax:
        resp = HttpResponseRedirect(request.META.get("HTTP_REFERER") or "/")
    else:
        resp = JsonResponse({
            "ok": True,
            "already_voted": already_voted,
            "poll_id": poll.pk,
            "is_open": poll.is_open(),
            "voted_option_ids": sorted(existing),
            "total_votes": poll.total_votes(),
            "options": poll.options_summary(existing),
        })
    resp.set_cookie(
        f"{COOKIE_PREFIX}{poll.pk}",
        ",".join(str(x) for x in sorted(existing)),
        max_age=180 * 24 * 3600,
        httponly=True,
        samesite="Lax",
    )
    return resp
