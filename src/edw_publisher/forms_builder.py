"""Dynamic Form Designer runtime & Variant B multi-layer anti-spam engine.

Layers:
1. Signed challenge token bound to ``form_slug`` + timestamp (``min_fill_seconds``, ``max_age``)
   + one-time nonce burned atomically in Django cache (prevents replay & GET-bot floods).
2. CSS/ARIA honeypot (``company_website``) + JS interaction proof (``js_touch``).
3. Invisible client-side WebCrypto SHA-256 Micro-PoW (``pow_nonce`` with ``d`` leading zero bits).
4. Content & entropy heuristic guard:
   - mixed-case random token detector (e.g. ``DCilipEYDyMIgHbRzl``, ``krTDfFuDDYWmGQanYVcn``);
   - Gmail dot-trick normalizer & detector (e.g. ``ye.w.iku.s.55.5@gmail.com``);
   - link/BBCode spam detector;
   - sliding Redis rate-limit over HMAC-SHA256 IP hash + canonical contact deduplication.
5. Adaptive Step-Up to Yandex SmartCaptcha (when configured) and Spam Quarantine
   (``status="spam"`` without triggering outbound e-mail/webhook noise), plus optional
   ``purge_after_delivery`` to delete records immediately after confirmed delivery.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from django.apps import apps
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.core.mail import send_mail
from django.core.validators import validate_email

from . import conf

FORM_CHALLENGE_SALT = "edwpub-form-challenge-v1"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[0-9()\-\s]{7,25}$")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|\[url=|<a\s+href=)", re.I)
_LATIN_WORD_RE = re.compile(r"^[A-Za-z]{10,}$")
_CONSONANT_RUN_RE = re.compile(r"[bcdfghjklmnpqrstvwxzBCDFGHJKLMNPQRSTVWXZ]{6,}")


def get_form_definition_model():
    name = conf.get("FORM_DEFINITION_MODEL")
    return apps.get_model(name) if name else None


def get_form_submission_model():
    name = conf.get("FORM_SUBMISSION_MODEL")
    return apps.get_model(name) if name else None


def sender_ip_hash(request) -> str:
    if request is None:
        return ""
    xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    raw_ip = xff or (request.META.get("REMOTE_ADDR") or "").strip()
    if not raw_ip:
        return ""
    key = (getattr(settings, "SECRET_KEY", "") or "edw-publisher").encode("utf-8")
    return hmac.new(key, f"form-ip:{raw_ip}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def issue_form_challenge(form_slug: str, pow_bits: int | None = None, issued_at: int | None = None) -> dict[str, Any]:
    cfg = conf.get("FORMS") or {}
    bits = int(cfg.get("pow_difficulty_bits", 12) if pow_bits is None else pow_bits)
    if not cfg.get("pow_required", True):
        bits = 0
    payload = {
        "s": str(form_slug),
        "t": int(time.time() if issued_at is None else issued_at),
        "n": secrets.token_hex(8),
        "d": max(0, min(22, bits)),
    }
    token = signing.dumps(payload, salt=FORM_CHALLENGE_SALT)
    return {"token": token, "pow_bits": payload["d"]}


def count_leading_zero_bits(digest: bytes) -> int:
    zeros = 0
    for byte in digest:
        if byte == 0:
            zeros += 8
        else:
            zeros += 8 - byte.bit_length()
            break
    return zeros


def verify_pow(challenge_token: str, pow_nonce: str, required_bits: int) -> bool:
    if required_bits <= 0:
        return True
    if not challenge_token or not pow_nonce or len(str(pow_nonce)) > 64:
        return False
    digest = hashlib.sha256(f"{challenge_token}:{pow_nonce}".encode("utf-8")).digest()
    return count_leading_zero_bits(digest) >= required_bits


def solve_pow(challenge_token: str, required_bits: int, max_iters: int = 2_000_000) -> str:
    """Deterministic SHA-256 Micro-PoW solver for tests and trusted CLI/MCP clients."""
    if required_bits <= 0:
        return "0"
    prefix = f"{challenge_token}:".encode("utf-8")
    for idx in range(max_iters):
        nonce = format(idx, "x")
        digest = hashlib.sha256(prefix + nonce.encode("ascii")).digest()
        if count_leading_zero_bits(digest) >= required_bits:
            return nonce
    raise RuntimeError("PoW max_iters exceeded")


def canonicalize_email_and_detect_dot_trick(value: str) -> tuple[str, int]:
    """Return ``(canonical_contact, dot_count_in_gmail_local)``."""
    s = (value or "").strip().lower()
    if "@" not in s:
        digits = re.sub(r"\D+", "", s)
        return (digits if len(digits) >= 7 else s), 0
    local, _, domain = s.partition("@")
    local_base = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        dot_count = local_base.count(".")
        return f"{local_base.replace('.', '')}@gmail.com", dot_count
    return f"{local_base}@{domain}", 0


def is_gibberish_mixed_case(value: str) -> bool:
    """Detect automated random strings like ``DCilipEYDyMIgHbRzl`` or ``krTDfFuDDYWmGQanYVcn``."""
    s = (value or "").strip()
    if not s:
        return False
    for token in s.split():
        clean = token.strip(".,;:!?()[]{}\"'")
        if len(clean) >= 10 and _LATIN_WORD_RE.match(clean):
            transitions = 0
            for a, b in zip(clean, clean[1:]):
                if a.isupper() != b.isupper():
                    transitions += 1
            # Legitimate CamelCase ("McDonald") has <= 3 transitions; random 14-22 char bot strings have 4..12
            if transitions >= 4:
                return True
            if sum(1 for c in clean if c.isupper()) >= 4 and len(clean) >= 12:
                return True
            if _CONSONANT_RUN_RE.search(clean):
                return True
    return False


def evaluate_content_heuristics(cleaned_fields: dict[str, Any], field_specs: list[Any]) -> tuple[int, list[str], str]:
    score = 0
    reasons: list[str] = []
    canonical_contact = ""

    spec_by_name = {f.name: f for f in field_specs}
    for fname, raw_val in cleaned_fields.items():
        val = str(raw_val or "").strip()
        if not val:
            continue
        spec = spec_by_name.get(fname)
        ftype = getattr(spec, "field_type", "text")

        if ftype in ("text", "textarea") and is_gibberish_mixed_case(val):
            score += 65
            if "gibberish_mixed_case" not in reasons:
                reasons.append("gibberish_mixed_case")

        if ftype in ("email", "contact") or ("@" in val and "." in val):
            canon, gmail_dots = canonicalize_email_and_detect_dot_trick(val)
            if canon and not canonical_contact:
                canonical_contact = canon
            if gmail_dots >= 4:
                score += 55
                if "gmail_dot_trick" not in reasons:
                    reasons.append("gmail_dot_trick")
            elif gmail_dots == 3 and re.search(r"\.\d+\.\d+$", val.split("@", 1)[0]):
                score += 55
                if "gmail_dot_trick" not in reasons:
                    reasons.append("gmail_dot_trick")
        elif ftype == "phone" and not canonical_contact:
            canon, _ = canonicalize_email_and_detect_dot_trick(val)
            canonical_contact = canon

        url_hits = len(_URL_IN_TEXT_RE.findall(val))
        if ftype != "textarea" and url_hits >= 1 and ftype in ("text", "phone"):
            score += 45
            if "unexpected_url_in_short_field" not in reasons:
                reasons.append("unexpected_url_in_short_field")
        elif url_hits >= 3 or "[url=" in val.lower() or "<a href=" in val.lower():
            score += 60
            if "link_spam" not in reasons:
                reasons.append("link_spam")

    return score, reasons, canonical_contact


def verify_smartcaptcha(secret: str, token: str, remote_ip: str = "") -> bool:
    if not token:
        return False
    try:
        resp = httpx.get(
            "https://smartcaptcha.yandexcloud.net/validate",
            params={"secret": secret, "token": token, "ip": remote_ip},
            timeout=5.0,
        )
        return resp.json().get("status") == "ok"
    except Exception:
        return True  # fail-open on external outage; local PoW & heuristics remain active


@dataclass
class SubmissionOutcome:
    ok: bool
    status_code: int = 200
    message: str = ""
    field_errors: dict[str, str] = field(default_factory=dict)
    require_captcha: bool = False
    smartcaptcha_client_key: str = ""
    quarantined: bool = False
    purged_after_delivery: bool = False
    submission_id: int | None = None
    fresh_challenge: dict[str, Any] | None = None


def validate_dynamic_fields(form_def, post_data) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    cleaned: dict[str, Any] = {}
    labels: dict[str, str] = {}
    errors: dict[str, str] = {}

    fields = list(form_def.fields.all().order_by("position", "id"))
    for f in fields:
        labels[f.name] = f.label
        if f.field_type == "checkbox":
            raw = post_data.get(f.name)
            val_bool = str(raw or "").lower() in ("1", "true", "on", "yes")
            if f.required and not val_bool:
                errors[f.name] = f"Поле «{f.label}» обязательно для заполнения."
            cleaned[f.name] = val_bool
            continue

        val = str(post_data.get(f.name) or "").strip()
        if not val and f.default_value and f.field_type == "hidden":
            val = f.default_value

        if f.required and not val:
            errors[f.name] = f"Заполните поле «{f.label}»."
            continue

        if not val:
            cleaned[f.name] = ""
            continue

        if f.min_length and len(val) < f.min_length:
            errors[f.name] = f"Минимальная длина поля «{f.label}» — {f.min_length} симв."
            continue
        effective_max = f.max_length or (4000 if f.field_type == "textarea" else 300)
        if len(val) > effective_max:
            errors[f.name] = f"Максимальная длина поля «{f.label}» — {effective_max} симв."
            continue

        if f.field_type == "email":
            try:
                validate_email(val)
            except Exception:
                errors[f.name] = "Укажите корректный адрес электронной почты."
                continue
        elif f.field_type == "phone":
            digits = re.sub(r"\D+", "", val)
            if not _PHONE_RE.match(val) or len(digits) < 7:
                errors[f.name] = "Укажите корректный номер телефона."
                continue
        elif f.field_type == "contact":
            digits = re.sub(r"\D+", "", val)
            is_mail = bool(_EMAIL_RE.match(val))
            is_tel = bool(_PHONE_RE.match(val) and len(digits) >= 7)
            if not (is_mail or is_tel):
                errors[f.name] = "Укажите корректный телефон или e-mail."
                continue
        elif f.field_type == "number":
            try:
                float(val.replace(",", "."))
            except ValueError:
                errors[f.name] = "Введите числовое значение."
                continue
        elif f.field_type in ("select", "radio"):
            allowed = {k for k, _ in f.parsed_choices()}
            if allowed and val not in allowed:
                errors[f.name] = "Выберите допустимое значение из списка."
                continue

        if f.validation_regex:
            try:
                if not re.search(f.validation_regex, val):
                    errors[f.name] = f"Неверный формат поля «{f.label}»."
                    continue
            except re.error:
                pass

        cleaned[f.name] = val

    if form_def.require_consent:
        consent_ok = str(post_data.get("_consent") or "").lower() in ("1", "true", "on", "yes")
        if not consent_ok:
            errors["_consent"] = "Необходимо подтвердить согласие на обработку данных."

    return cleaned, labels, errors


def deliver_submission(
    form_def,
    cleaned: dict[str, Any],
    labels: dict[str, str],
    page_url: str,
    ai_triage: dict[str, Any] | None = None,
) -> tuple[bool, bool, str]:
    from .ai.form_triage import format_triage_subject_prefix, resolve_routed_recipients

    delivered_email = False
    delivered_webhook = False
    errors: list[str] = []

    if form_def.send_email:
        recipients, matched_rules = resolve_routed_recipients(form_def, ai_triage)
        if recipients:
            backend = str(getattr(settings, "EMAIL_BACKEND", "") or "")
            if backend.endswith((".console.EmailBackend", ".dummy.EmailBackend")):
                errors.append("email: SMTP-сервер не настроен (заявка сохранена в журнале)")
            else:
                lines = [f"Форма: {form_def.title} ({form_def.slug})"]
                if page_url:
                    lines.append(f"Страница: {page_url}")
                if ai_triage and ai_triage.get("enabled"):
                    term_str = ", ".join(t["name"] for t in (ai_triage.get("routed_terms") or []) if t.get("name")) or "—"
                    triage_line = (
                        f"S1-триаж: {ai_triage.get('intent_label', '—')} | "
                        f"Направление: {term_str} | "
                        f"Приоритет: {ai_triage.get('priority', 'normal')} | "
                        f"Спам-вероятность: {int(round(float(ai_triage.get('combined_spam_probability') or 0) * 100))}%"
                    )
                    if matched_rules:
                        triage_line += f" (маршрут: {', '.join(matched_rules)})"
                    lines.append(triage_line)
                lines.append("")
                for k, v in cleaned.items():
                    lbl = labels.get(k) or k
                    disp = "Да" if v is True else ("Нет" if v is False else str(v))
                    lines.append(f"{lbl}: {disp}")
                base_subject = (form_def.mail_subject or f"Заявка с сайта: {form_def.title}").strip()
                subject = f"{format_triage_subject_prefix(ai_triage)}{base_subject}"[:250]
                try:
                    send_mail(
                        subject,
                        "\n".join(lines),
                        getattr(settings, "DEFAULT_FROM_EMAIL", None),
                        recipients,
                        fail_silently=False,
                    )
                    delivered_email = True
                except Exception as exc:
                    errors.append(f"email: {exc}")

    if form_def.webhook_url:
        hook_triage = None
        if ai_triage and ai_triage.get("enabled"):
            hook_triage = {
                "verdict": ai_triage.get("verdict"),
                "intent": ai_triage.get("intent"),
                "intent_label": ai_triage.get("intent_label"),
                "priority": ai_triage.get("priority"),
                "routed_terms": ai_triage.get("routed_terms") or [],
                "spam_probability": ai_triage.get("combined_spam_probability"),
            }
        try:
            resp = httpx.post(
                form_def.webhook_url,
                json={
                    "form": form_def.slug,
                    "title": form_def.title,
                    "page_url": page_url,
                    "data": cleaned,
                    "ai_triage": hook_triage,
                },
                timeout=6.0,
            )
            if 200 <= resp.status_code < 300:
                delivered_webhook = True
            else:
                errors.append(f"webhook HTTP {resp.status_code}")
        except Exception as exc:
            errors.append(f"webhook: {exc}")

    return delivered_email, delivered_webhook, "; ".join(errors)


def process_form_submission(form_def, request) -> SubmissionOutcome:
    cfg = conf.get("FORMS") or {}
    post = request.POST
    ip_hash = sender_ip_hash(request)
    raw_ip = (request.META.get("REMOTE_ADDR") or "") if request is not None else ""

    # 1. Honeypot check (hard reject)
    if (post.get("company_website") or "").strip() or (post.get("website") or "").strip():
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Отправка отклонена защитой от спама.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    # 2. Signed challenge token + min_fill_seconds + atomic replay check (delayed burn until fields validate)
    raw_token = (post.get("_challenge") or "").strip()
    max_age = int(cfg.get("max_token_age_seconds", 3600))
    try:
        ch_payload = signing.loads(raw_token, salt=FORM_CHALLENGE_SALT, max_age=max_age)
    except (signing.BadSignature, TypeError, ValueError):
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Форма устарела, попробуйте отправить ещё раз.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    if ch_payload.get("s") != form_def.slug:
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Некорректный токен формы.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    nonce_key = f"edwpub:fnonce:{ch_payload.get('n')}"
    if cache.get(nonce_key):
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Эта заявка уже была отправлена.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    elapsed = time.time() - int(ch_payload.get("t") or 0)
    min_fill = float(cfg.get("min_fill_seconds", 3))
    if elapsed < min_fill:
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Пожалуйста, заполните форму внимательнее и повторите отправку.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    # 3. Sliding rate-limit check (before field processing)
    rl_limit = int(cfg.get("rate_limit_per_hour", 10))
    rl_key = f"edwpub:form:rl:{form_def.slug}:{ip_hash or 'anon'}"
    rl_count = int(cache.get(rl_key, 0) or 0)
    if rl_count >= rl_limit:
        return SubmissionOutcome(
            ok=False,
            status_code=429,
            message="Слишком много отправок за короткое время. Попробуйте позже.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    # 4. Field schema validation (do NOT burn nonce yet if user simply made a typo in phone/email!)
    fields = list(form_def.fields.all().order_by("position", "id"))
    cleaned, labels, field_errors = validate_dynamic_fields(form_def, post)
    if field_errors:
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message=form_def.error_message or "Проверьте правильность заполнения полей.",
            field_errors=field_errors,
        )

    # 5. Multi-signal spam scoring: Micro-PoW + JS interaction + Content/Entropy heuristics
    spam_score = 0
    spam_reasons: list[str] = []

    required_pow_bits = int(ch_payload.get("d") or 0) if (form_def.require_pow and cfg.get("pow_required", True)) else 0
    pow_nonce = (post.get("_pow") or "").strip()
    if required_pow_bits > 0 and not verify_pow(raw_token, pow_nonce, required_pow_bits):
        spam_score += 55
        spam_reasons.append("missing_or_invalid_pow")

    if (post.get("_js_touch") or "") != "1":
        spam_score += 20
        spam_reasons.append("no_js_interaction")

    heur_score, heur_reasons, canonical_contact = evaluate_content_heuristics(cleaned, fields)
    spam_score += heur_score
    spam_reasons.extend(heur_reasons)

    if canonical_contact:
        dup_key = f"edwpub:form:dup:{form_def.slug}:{hashlib.sha256(canonical_contact.encode('utf-8')).hexdigest()[:20]}"
        dup_hits = int(cache.get(dup_key, 0) or 0)
        if dup_hits >= 3:
            spam_score += 35
            spam_reasons.append("repeated_contact_flood")

    # 6. Optional Adaptive Step-Up to Yandex SmartCaptcha
    sc_client = (cfg.get("smartcaptcha_client_key") or "").strip()
    sc_server = (cfg.get("smartcaptcha_server_key") or "").strip()
    step_up_threshold = int(cfg.get("step_up_threshold", 30))
    smart_token = (post.get("smart-token") or "").strip()
    if sc_client and sc_server and spam_score >= step_up_threshold:
        if not smart_token:
            return SubmissionOutcome(
                ok=False,
                status_code=400,
                message="Пожалуйста, подтвердите, что вы не робот.",
                require_captcha=True,
                smartcaptcha_client_key=sc_client,
            )
        if verify_smartcaptcha(sc_server, smart_token, raw_ip):
            # Human solved SmartCaptcha: clear technical PoW/JS suspicion, keep hard content spam score halved
            spam_score = max(0, heur_score // 2)
            spam_reasons.append("smartcaptcha_passed")
        else:
            return SubmissionOutcome(
                ok=False,
                status_code=400,
                message="Проверка капчи не пройдена. Попробуйте ещё раз.",
                require_captcha=True,
                smartcaptcha_client_key=sc_client,
            )

    # Burn one-time challenge nonce atomically & increment rate limiters
    if not cache.add(nonce_key, 1, max_age):
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Эта заявка уже была отправлена.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )
    cache.set(rl_key, rl_count + 1, 3600)
    if canonical_contact:
        dup_key = f"edwpub:form:dup:{form_def.slug}:{hashlib.sha256(canonical_contact.encode('utf-8')).hexdigest()[:20]}"
        cache.set(dup_key, int(cache.get(dup_key, 0) or 0) + 1, 3600)

    reject_threshold = int(cfg.get("reject_threshold", 90))
    quarantine_threshold = int(cfg.get("quarantine_threshold", 50))
    page_url = str(post.get("_page") or post.get("page") or "")[:500]

    if spam_score >= reject_threshold:
        return SubmissionOutcome(
            ok=False,
            status_code=400,
            message="Отправка отклонена защитой от спама.",
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    SubmissionModel = get_form_submission_model()
    is_heuristic_quarantined = spam_score >= quarantine_threshold

    if is_heuristic_quarantined:
        sub_id = None
        if SubmissionModel is not None and form_def.log_submissions:
            sub = SubmissionModel.objects.create(
                form_definition=form_def,
                status=SubmissionModel.STATUS_SPAM,
                data=cleaned,
                field_labels=labels,
                page_url=page_url,
                spam_score=min(spam_score, 999),
                spam_reasons=spam_reasons,
                sender_hash=ip_hash,
            )
            sub_id = sub.pk
        # Return neutral 200 without sending email/webhook so spam bots cannot oracle-probe heuristics
        return SubmissionOutcome(
            ok=True,
            status_code=200,
            message=form_def.success_message,
            quarantined=True,
            submission_id=sub_id,
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    # 7. Stage C — Local System-One (S1) semantic anti-spam & topic/intent triage (Zero-PII)
    from .ai.form_triage import triage_form_submission

    ai_triage = triage_form_submission(
        form_def,
        cleaned,
        field_specs=fields,
        page_url=page_url,
        heuristic_spam_score=spam_score,
    )
    if ai_triage.get("verdict") == "quarantine":
        s1_pct = int(round(float(ai_triage.get("combined_spam_probability") or 0.8) * 100))
        s1_cls = str(ai_triage.get("spam_class") or "commercial_promo")
        spam_reasons.append(f"s1_quarantine:{s1_cls}:{s1_pct}")
        spam_score = max(spam_score, s1_pct)
        sub_id = None
        if SubmissionModel is not None and form_def.log_submissions:
            q_status = getattr(SubmissionModel, "STATUS_SPAM_QUARANTINE", SubmissionModel.STATUS_SPAM)
            sub = SubmissionModel.objects.create(
                form_definition=form_def,
                status=q_status,
                data=cleaned,
                field_labels=labels,
                page_url=page_url,
                spam_score=min(spam_score, 999),
                spam_reasons=spam_reasons,
                ai_triage=ai_triage,
                sender_hash=ip_hash,
            )
            sub_id = sub.pk
        return SubmissionOutcome(
            ok=True,
            status_code=200,
            message=form_def.success_message,
            quarantined=True,
            submission_id=sub_id,
            fresh_challenge=issue_form_challenge(form_def.slug),
        )

    if ai_triage.get("verdict") == "suspect":
        s1_pct = int(round(float(ai_triage.get("combined_spam_probability") or 0.5) * 100))
        spam_reasons.append(f"s1_suspect:{ai_triage.get('spam_class')}:{s1_pct}")
        spam_score = max(spam_score, s1_pct)

    # Legitimate (or suspect gray-zone) submission: log -> deliver -> optionally purge after confirmed delivery
    sub_obj = None
    if SubmissionModel is not None and form_def.log_submissions:
        sub_obj = SubmissionModel.objects.create(
            form_definition=form_def,
            status=SubmissionModel.STATUS_NEW,
            data=cleaned,
            field_labels=labels,
            page_url=page_url,
            spam_score=min(spam_score, 999),
            spam_reasons=spam_reasons,
            ai_triage=ai_triage,
            sender_hash=ip_hash,
        )

    delivered_email, delivered_webhook, delivery_err = deliver_submission(
        form_def, cleaned, labels, page_url, ai_triage=ai_triage
    )
    any_delivered = delivered_email or delivered_webhook
    purged = False

    if sub_obj is not None:
        if form_def.purge_after_delivery and any_delivered and not delivery_err:
            sub_obj.delete()
            sub_obj = None
            purged = True
        else:
            sub_obj.delivered_email = delivered_email
            sub_obj.delivered_webhook = delivered_webhook
            sub_obj.delivery_error = delivery_err
            if any_delivered and not delivery_err:
                sub_obj.status = SubmissionModel.STATUS_DELIVERED
            sub_obj.save(update_fields=["delivered_email", "delivered_webhook", "delivery_error", "status"])

    return SubmissionOutcome(
        ok=True,
        status_code=200,
        message=form_def.success_message,
        purged_after_delivery=purged,
        submission_id=sub_obj.pk if sub_obj is not None else None,
        fresh_challenge=issue_form_challenge(form_def.slug),
    )
