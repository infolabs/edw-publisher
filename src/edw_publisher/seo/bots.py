"""User-agent classification shared by robots.txt, telemetry and feeds."""
from __future__ import annotations

import re

SEARCH_BOTS = ("Yandex", "Googlebot", "bingbot", "Applebot", "DuckDuckBot", "Mail.RU_Bot", "SputnikBot")
ANSWER_BOTS = ("OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Perplexity-User", "Claude-SearchBot",
               "Claude-User", "YandexAdditional", "DuckAssistBot")
TRAINING_BOTS = ("GPTBot", "ClaudeBot", "Google-Extended", "CCBot", "Applebot-Extended", "Bytespider",
                 "meta-externalagent")
RSS_AGENTS = ("Feedly", "Inoreader", "NewsBlur", "Feedbin", "Zen", "YandexNews", "rss", "RSS")

_LLM_RE = re.compile("|".join(re.escape(b) for b in ANSWER_BOTS + TRAINING_BOTS), re.I)
_SEARCH_RE = re.compile("|".join(re.escape(b) for b in SEARCH_BOTS), re.I)
_RSS_RE = re.compile("|".join(re.escape(b) for b in RSS_AGENTS))
_GENERIC_BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|fetch|python-requests|python-urllib|urllib|"
    r"curl|wget|httpx|aiohttp|go-http-client|okhttp|undici|headlesschrome",
    re.I,
)


def classify(user_agent: str | None) -> str:
    ua = user_agent or ""
    if not ua:
        return "other"
    if _LLM_RE.search(ua):
        return "llm"
    if _SEARCH_RE.search(ua):
        return "search"
    if _RSS_RE.search(ua):
        return "rss"
    if _GENERIC_BOT_RE.search(ua):
        return "other"
    return "human"
