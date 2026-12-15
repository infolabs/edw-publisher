"""Sandboxed Django template engine, code inspector, and fail-safe DB override loader.

Security invariants for DB-stored ``LayoutTemplate.template_code``:
1. Only ``superuser`` may create/update/reset ``template_code`` in admin, gated
   additionally by ``EDW_PUBLISHER["ALLOW_DB_TEMPLATES"]`` (default ``True``).
2. Compilation runs inside an isolated ``django.template.Engine`` with an explicit
   ``libraries`` allowlist (no automatic ``INSTALLED_APPS`` tag discovery) and
   ``debug=False``.
3. Token-level static audit rejects ``{% ssi %}``, ``{% debug %}``, non-allowlisted
   ``{% load %}``, path traversal in ``{% extends %}`` / ``{% include %}``, and
   verifies referenced static parent/included templates exist at save time.
4. Runtime rendering on the public portal is wrapped in ``SafeFallbackTemplate``:
   any runtime error logs the traceback and seamlessly falls back to the
   Git/filesystem template instead of returning HTTP 500.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.template import Engine, TemplateDoesNotExist, TemplateSyntaxError
from django.template.backends.django import Template as BackendTemplate
from django.template.base import Lexer, TokenType
from django.template.loader import get_template, select_template

from . import cache as pub_cache
from . import conf

logger = logging.getLogger(__name__)

ALLOWED_LIBRARIES: dict[str, str] = {
    "publisher_tags": "edw_publisher.templatetags.publisher_tags",
    "static": "django.templatetags.static",
    "i18n": "django.templatetags.i18n",
    "l10n": "django.templatetags.l10n",
    "tz": "django.templatetags.tz",
}
# Optional contrib.humanize if installed
if apps.is_installed("django.contrib.humanize"):
    ALLOWED_LIBRARIES["humanize"] = "django.contrib.humanize.templatetags.humanize"

FORBIDDEN_TAGS: frozenset[str] = frozenset({"ssi", "debug"})

SAFE_CONTEXT_PROCESSORS: list[str] = [
    "django.template.context_processors.request",
    "django.template.context_processors.csrf",
    "django.template.context_processors.static",
    "django.template.context_processors.media",
    "django.template.context_processors.i18n",
    "django.template.context_processors.tz",
]

SAFE_BUILTINS: list[str] = [
    "django.template.defaulttags",
    "django.template.defaultfilters",
    "django.template.loader_tags",
]

MAX_TEMPLATE_CODE_BYTES = 256 * 1024  # 256 KB ceiling against accidental huge pastes

_ENGINE_LOCK = Lock()
_ENGINE_CACHE: tuple[tuple[str, ...], Engine] | None = None
_COMPILED_CACHE: dict[str, BackendTemplate] = {}
_COMPILED_MAX = 64


class TemplateSandboxError(ValueError):
    """Human-readable validation or sandbox violation error (with optional line number)."""

    def __init__(self, message: str, *, lineno: int | None = None):
        super().__init__(message)
        self.message = message
        self.lineno = lineno


class _SandboxBackendShim:
    """Minimal backend shim expected by ``django.template.backends.django.Template``."""

    def __init__(self, engine: Engine):
        self.engine = engine


def get_sandbox_engine() -> Engine:
    """Return a cached, library-restricted ``django.template.Engine``."""
    global _ENGINE_CACHE
    dirs: list[str] = []
    for tpl_cfg in getattr(settings, "TEMPLATES", ()):
        if tpl_cfg.get("BACKEND") == "django.template.backends.django.DjangoTemplates":
            dirs = [str(d) for d in tpl_cfg.get("DIRS", ())]
            break
    dirs_key = tuple(dirs)
    with _ENGINE_LOCK:
        if _ENGINE_CACHE is not None and _ENGINE_CACHE[0] == dirs_key:
            return _ENGINE_CACHE[1]
        libs = dict(ALLOWED_LIBRARIES)
        if apps.is_installed("django.contrib.humanize"):
            libs["humanize"] = "django.contrib.humanize.templatetags.humanize"
        engine = Engine(
            dirs=list(dirs_key),
            app_dirs=True,
            context_processors=list(SAFE_CONTEXT_PROCESSORS),
            libraries=libs,
            builtins=list(SAFE_BUILTINS),
            autoescape=True,
            debug=False,
        )
        _ENGINE_CACHE = (dirs_key, engine)
        return engine


def _unquote_literal(raw: str) -> str | None:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        return raw[1:-1]
    return None


def _validate_ref_path(ref: str, tag_name: str, lineno: int, engine: Engine) -> None:
    norm = ref.strip()
    if not norm or norm.startswith("/") or "\\" in norm or ".." in Path(norm).parts:
        raise TemplateSandboxError(
            f"Строка {lineno}: недопустимый путь шаблона «{ref}» в теге {{% {tag_name} %}}.",
            lineno=lineno,
        )
    try:
        engine.get_template(norm)
    except TemplateDoesNotExist as exc:
        raise TemplateSandboxError(
            f"Строка {lineno}: шаблон «{norm}», указанный в {{% {tag_name} %}}, не найден.",
            lineno=lineno,
        ) from exc


@dataclass
class TemplateAuditReport:
    parent_template: str | None
    blocks: list[tuple[str, int]]
    loaded_libraries: list[str]
    included_templates: list[str]
    line_count: int


def audit_and_compile(code: str) -> tuple[BackendTemplate, TemplateAuditReport]:
    """Audit tokens, verify referenced templates, and compile inside ``SandboxedEngine``."""
    if not isinstance(code, str):
        raise TemplateSandboxError("Код шаблона должен быть строкой.")
    if len(code.encode("utf-8")) > MAX_TEMPLATE_CODE_BYTES:
        raise TemplateSandboxError("Размер шаблона превышает допустимый лимит 256 КБ.")

    engine = get_sandbox_engine()
    allowed_libs = set(engine.libraries.keys())

    try:
        tokens = Lexer(code).tokenize()
    except Exception as exc:
        raise TemplateSandboxError(f"Ошибка лексического разбора шаблона: {exc}") from exc

    parent_template: str | None = None
    blocks: list[tuple[str, int]] = []
    loaded_libs: list[str] = []
    includes: list[str] = []

    for tok in tokens:
        if tok.token_type == TokenType.VAR:
            expr = tok.contents.strip()
            if "__" in expr or "._" in expr:
                raise TemplateSandboxError(
                    f"Строка {tok.lineno}: обращение к приватным/системным атрибутам запрещено («{expr}»).",
                    lineno=tok.lineno,
                )
        elif tok.token_type == TokenType.BLOCK:
            parts = tok.split_contents()
            if not parts:
                continue
            tag = parts[0]
            if tag in FORBIDDEN_TAGS:
                raise TemplateSandboxError(
                    f"Строка {tok.lineno}: тег {{% {tag} %}} запрещён политикой безопасности песочницы.",
                    lineno=tok.lineno,
                )
            if tag == "autoescape" and len(parts) > 1 and parts[1].lower() == "off":
                raise TemplateSandboxError(
                    f"Строка {tok.lineno}: отключение автоэкранирования ({{% autoescape off %}}) запрещено в БД-шаблонах.",
                    lineno=tok.lineno,
                )
            if tag == "load":
                if len(parts) >= 4 and parts[-2] == "from":
                    req_libs = [parts[-1]]
                else:
                    req_libs = parts[1:]
                for lib in req_libs:
                    if lib not in allowed_libs:
                        allowed_str = ", ".join(sorted(allowed_libs))
                        raise TemplateSandboxError(
                            f"Строка {tok.lineno}: библиотека «{lib}» не разрешена в песочнице. "
                            f"Доступные библиотеки: {allowed_str}.",
                            lineno=tok.lineno,
                        )
                    if lib not in loaded_libs:
                        loaded_libs.append(lib)
            elif tag == "extends" and len(parts) >= 2:
                lit = _unquote_literal(parts[1])
                if lit is None:
                    raise TemplateSandboxError(
                        f"Строка {tok.lineno}: в {{% extends %}} требуется строковый путь к базовому шаблону.",
                        lineno=tok.lineno,
                    )
                _validate_ref_path(lit, "extends", tok.lineno, engine)
                if parent_template is None:
                    parent_template = lit
            elif tag == "include" and len(parts) >= 2:
                lit = _unquote_literal(parts[1])
                if lit is None:
                    raise TemplateSandboxError(
                        f"Строка {tok.lineno}: в {{% include %}} требуется явный строковый путь к шаблону.",
                        lineno=tok.lineno,
                    )
                _validate_ref_path(lit, "include", tok.lineno, engine)
                if lit not in includes:
                    includes.append(lit)
            elif tag == "block" and len(parts) >= 2:
                blocks.append((parts[1], tok.lineno))

    try:
        raw_tpl = engine.from_string(code)
    except TemplateSyntaxError as exc:
        lineno = getattr(getattr(exc, "token", None), "lineno", None)
        prefix = f"Строка {lineno}: " if lineno else ""
        raise TemplateSandboxError(f"{prefix}Синтаксическая ошибка Django-шаблона: {exc}", lineno=lineno) from exc

    wrapped = BackendTemplate(raw_tpl, _SandboxBackendShim(engine))
    report = TemplateAuditReport(
        parent_template=parent_template,
        blocks=blocks,
        loaded_libraries=loaded_libs,
        included_templates=includes,
        line_count=len(code.splitlines()) or 1,
    )
    return wrapped, report


def compile_cached(code: str) -> BackendTemplate:
    """Compile ``code`` in the sandboxed engine with an in-process SHA-256 cache."""
    digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
    with _ENGINE_LOCK:
        cached = _COMPILED_CACHE.get(digest)
        if cached is not None:
            return cached
    compiled, _ = audit_and_compile(code)
    with _ENGINE_LOCK:
        if len(_COMPILED_CACHE) >= _COMPILED_MAX:
            _COMPILED_CACHE.clear()
        _COMPILED_CACHE[digest] = compiled
    return compiled


class SafeFallbackTemplate:
    """Wraps a sandboxed DB template with automatic fail-safe fallback to file template."""

    def __init__(self, primary: BackendTemplate, fallback, *, layout_key: str):
        self.primary = primary
        self.fallback = fallback
        self.layout_key = layout_key

    def render(self, context=None, request=None):
        try:
            return self.primary.render(context, request)
        except Exception:
            logger.exception(
                "DB LayoutTemplate '%s' failed during render; falling back to filesystem template.",
                self.layout_key,
            )
            return self.fallback.render(context, request)


def candidate_template_names(kind: str, key: str) -> list[str]:
    prefix = conf.get("TEMPLATE_DIRS_PREFIX")
    names = [f"{prefix}/{key}.html"] if key else []
    names += [f"{prefix}/{kind}.html", f"edw_publisher/layouts/{kind}.html"]
    return names


def select_filesystem_template(kind: str, key: str):
    return select_template(candidate_template_names(kind, key))


def _lookup_db_template_code(kind: str, key: str) -> str:
    """Return active DB ``template_code`` for ``(kind, key)`` (cached in Redis/Django cache)."""
    if not key or not conf.get("ALLOW_DB_TEMPLATES"):
        return ""
    layout_model_name = conf.get("LAYOUT_MODEL")
    if not layout_model_name:
        return ""
    cache_key = f"{pub_cache.LAYOUT_PREFIX}code:{kind}:{key}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    LayoutModel = apps.get_model(layout_model_name)
    row = (
        LayoutModel.objects.filter(key=key, active=True)
        .values("target", "template_code")
        .first()
    )
    code = ""
    if row and (not kind or row["target"] == kind) and row.get("template_code"):
        code = row["template_code"].strip()
    cache.set(cache_key, code, 300)
    return code


def resolve_layout_template(kind: str, key: str):
    """Resolve effective template for ``(kind, key)``: sandboxed DB override -> filesystem."""
    file_tpl = select_filesystem_template(kind, key)
    code = _lookup_db_template_code(kind, key)
    if not code:
        return file_tpl
    try:
        db_tpl = compile_cached(code)
    except Exception:
        logger.exception(
            "Stored DB LayoutTemplate '%s' failed sandbox compilation; using filesystem template.",
            key,
        )
        return file_tpl
    return SafeFallbackTemplate(db_tpl, file_tpl, layout_key=key)


# --- Filesystem Template & Inheritance Chain Inspector ---------------------------

def _friendly_origin_path(origin_name: str) -> str:
    if not origin_name:
        return ""
    p = Path(origin_name)
    base_dir = getattr(settings, "BASE_DIR", None)
    if base_dir:
        try:
            return str(p.resolve().relative_to(Path(base_dir).resolve()))
        except ValueError:
            pass
    parts = p.parts
    for marker in ("templates", "edw_publisher", "site-packages"):
        if marker in parts:
            idx = parts.index(marker)
            start = max(0, idx - 1) if marker == "templates" else idx
            return "/".join(parts[start:])
    return p.name


def _extract_source_and_meta(django_tpl) -> dict[str, Any]:
    raw = getattr(django_tpl, "template", django_tpl)
    origin_name = getattr(getattr(raw, "origin", None), "name", "") or ""
    source = getattr(raw, "source", None)
    if source is None and origin_name and Path(origin_name).is_file():
        source = Path(origin_name).read_text(encoding="utf-8")
    source = source or ""

    parent_name: str | None = None
    blocks: list[dict[str, Any]] = []
    try:
        for tok in Lexer(source).tokenize():
            if tok.token_type == TokenType.BLOCK:
                parts = tok.split_contents()
                if not parts:
                    continue
                if parts[0] == "extends" and len(parts) >= 2 and parent_name is None:
                    parent_name = _unquote_literal(parts[1])
                elif parts[0] == "block" and len(parts) >= 2:
                    blocks.append({"name": parts[1], "line": tok.lineno})
    except Exception:
        pass

    return {
        "name": getattr(raw, "name", "") or _friendly_origin_path(origin_name),
        "origin_display": _friendly_origin_path(origin_name),
        "source": source,
        "line_count": len(source.splitlines()) or 1,
        "blocks": blocks,
        "extends": parent_name,
    }


def inspect_filesystem_chain(kind: str, key: str, *, max_depth: int = 6) -> dict[str, Any]:
    """Return resolved filesystem template + full ``{% extends %}`` chain for admin UI."""
    candidates = candidate_template_names(kind, key)
    primary_name = candidates[0] if key else candidates[0]
    dedicated_exists = False
    if key:
        try:
            get_template(candidates[0])
            dedicated_exists = True
        except TemplateDoesNotExist:
            dedicated_exists = False

    resolved = select_template(candidates)
    chain: list[dict[str, Any]] = []
    seen: set[str] = set()

    cur_meta = _extract_source_and_meta(resolved)
    cur_meta["is_entry"] = True
    chain.append(cur_meta)
    if cur_meta["name"]:
        seen.add(cur_meta["name"])

    nxt = cur_meta.get("extends")
    while nxt and nxt not in seen and len(chain) < max_depth:
        seen.add(nxt)
        try:
            parent_tpl = get_template(nxt)
        except TemplateDoesNotExist:
            chain.append({
                "name": nxt,
                "origin_display": "(не найден)",
                "source": "",
                "line_count": 0,
                "blocks": [],
                "extends": None,
                "is_entry": False,
                "missing": True,
            })
            break
        p_meta = _extract_source_and_meta(parent_tpl)
        p_meta["is_entry"] = False
        chain.append(p_meta)
        nxt = p_meta.get("extends")

    return {
        "candidates": candidates,
        "expected_dedicated": primary_name if key else "",
        "dedicated_exists": dedicated_exists,
        "resolved_name": chain[0]["name"] if chain else "",
        "resolved_origin": chain[0]["origin_display"] if chain else "",
        "chain": chain,
    }
