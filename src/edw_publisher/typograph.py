"""Minimal Russian typograph for plain-text fields (title, subtitle, lead).

Replaces the legacy ``chakert`` dependency. Rules are deliberately small and
idempotent: running the typograph twice gives the same result.
"""
from __future__ import annotations

import re

NBSP = "\u00a0"
MDASH = "\u2014"

_SHORT_WORDS = (
    "а|без|в|во|да|до|за|и|из|к|ко|ли|на|над|не|ни|но|о|об|от|по|под|при|про|с|со|у|же|бы|из-за|из-под"
)
_RE_SHORT = re.compile(rf"(?<![\w-])({_SHORT_WORDS})\s+(?=\S)", re.IGNORECASE)
_RE_DASH = re.compile(r"\s+[-\u2013\u2014]{1,2}\s+")
_RE_QUOTES = re.compile(r'"([^"]*)"')
_RE_ELLIPSIS = re.compile(r"\.\.\.")
_RE_SPACES = re.compile(r"[ \t]{2,}")
_RE_NUM_UNIT = re.compile(r"(\d)\s+(%|₽|руб\.|тыс\.|млн|млрд|г\.|кг|км|м|дн\.|ч\.)")


def typograph_text(value: str | None) -> str:
    if not value:
        return value or ""
    text = value.replace("\r\n", "\n").strip()
    text = _RE_SPACES.sub(" ", text)
    text = _RE_ELLIPSIS.sub("\u2026", text)
    text = _RE_QUOTES.sub(lambda m: f"\u00ab{m.group(1)}\u00bb", text)
    text = _RE_DASH.sub(f"{NBSP}{MDASH} ", text)
    text = _RE_SHORT.sub(lambda m: f"{m.group(1)}{NBSP}", text)
    text = _RE_NUM_UNIT.sub(lambda m: f"{m.group(1)}{NBSP}{m.group(2)}", text)
    return text


def strip_nbsp(value: str | None) -> str:
    return (value or "").replace(NBSP, " ")
