"""Feedback form with anti-spam (honeypot, signed time trap, rate limit,
optional Yandex SmartCaptcha). Messages are e-mailed, not stored (no PD at rest).
"""
from __future__ import annotations

import time

import httpx
from django import forms
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.core.mail import send_mail

from . import conf

TOKEN_SALT = "edwpub-feedback"


def issue_token() -> str:
    return signing.dumps({"t": int(time.time())}, salt=TOKEN_SALT)


class FeedbackForm(forms.Form):
    name = forms.CharField(label="Имя", max_length=120)
    contact = forms.CharField(label="Телефон или e-mail", max_length=200)
    message = forms.CharField(label="Сообщение", widget=forms.Textarea(attrs={"rows": 4}), max_length=4000)
    website = forms.CharField(required=False, label="", widget=forms.TextInput(attrs={
        "tabindex": "-1", "autocomplete": "off", "class": "hp-field"}))  # honeypot
    ts = forms.CharField(widget=forms.HiddenInput)
    page = forms.CharField(required=False, widget=forms.HiddenInput, max_length=500)

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial.setdefault("ts", issue_token())

    def clean(self):
        data = super().clean()
        cfg = conf.get("FEEDBACK")
        if data.get("website"):
            raise forms.ValidationError("spam")
        try:
            issued = signing.loads(data.get("ts") or "", salt=TOKEN_SALT, max_age=3600)["t"]
        except (signing.BadSignature, KeyError, TypeError):
            raise forms.ValidationError("Форма устарела, обновите страницу.") from None
        if time.time() - issued < cfg.get("min_fill_seconds", 3):
            raise forms.ValidationError("spam")
        if self.request is not None:
            ip = self.request.META.get("REMOTE_ADDR", "")
            key = f"edwpub:fb:rl:{ip}"
            count = cache.get(key, 0)
            if count >= cfg.get("rate_limit_per_hour", 5):
                raise forms.ValidationError("Слишком много сообщений, попробуйте позже.")
            cache.set(key, count + 1, 3600)
            secret = cfg.get("smartcaptcha_server_key")
            if secret and not self._smartcaptcha_ok(secret, ip):
                raise forms.ValidationError("Подтвердите, что вы не робот.")
        return data

    def _smartcaptcha_ok(self, secret, ip) -> bool:
        token = self.request.POST.get("smart-token", "")
        if not token:
            return False
        try:
            resp = httpx.get("https://smartcaptcha.yandexcloud.net/validate",
                             params={"secret": secret, "token": token, "ip": ip}, timeout=5)
            return resp.json().get("status") == "ok"
        except Exception:
            return True  # fail-open on captcha outage, other traps still apply

    def send(self):
        cfg = conf.get("FEEDBACK")
        recipients = cfg.get("recipients") or []
        if not recipients:
            return False
        d = self.cleaned_data
        body = f"Имя: {d['name']}\nКонтакт: {d['contact']}\nСтраница: {d.get('page') or '-'}\n\n{d['message']}"
        send_mail(f"Обращение с сайта: {d['name']}", body, getattr(settings, "DEFAULT_FROM_EMAIL", None),
                  recipients, fail_silently=False)
        return True
