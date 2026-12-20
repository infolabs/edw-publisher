"""Reusable WordPress (Gutenberg / Classic / Elementor) -> edw-publisher ETL engine.

Strictly Zero-PII by design: fetches only public content endpoints (`pages`, `posts`,
`categories`, `tags`, `media`) and never imports WordPress user accounts, comments,
or form submissions. Preserves 100% of historical permalinks, `/?p=<id>` links,
category archives, and `/wp-content/uploads/...` document/media URLs in
``BaseLegacyRedirect``.
"""
from __future__ import annotations

import hashlib
import html
import http.cookiejar
import io
import json
import logging
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone as dt_tz
from pathlib import Path
from typing import Any, Callable

from django.apps import apps
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image as PilImage

from . import conf
from .blocks import registry as block_registry
from .typograph import typograph_text

logger = logging.getLogger("edw_publisher.wordpress_importer")

_STYLE_RE = re.compile(r"<style[^>]*>.*?</style>", re.I | re.S)
_SCRIPT_RE = re.compile(r"<script[^>]*>.*?</script>", re.I | re.S)
_NOSCRIPT_RE = re.compile(r"<noscript[^>]*>.*?</noscript>", re.I | re.S)
_SVG_INLINE_RE = re.compile(r"<svg[^>]*>.*?</svg>", re.I | re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_SHORTCODE_RE = re.compile(r"\[/?[a-zA-Z0-9_]+(?:\s[^\]]*)?\]")
_IFRAME_RE = re.compile(r'<iframe[^>]+src=["\']([^"\']+)["\'][^>]*>.*?</iframe>', re.I | re.S)
_IMG_TAG_RE = re.compile(r"<img\b([^>]*)/?>", re.I | re.S)
_ATTR_RE = re.compile(r'([a-zA-Z0-9_:\-]+)\s*=\s*["\']([^"\']*)["\']')
_DOC_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+\.(?:pdf|docx?|xlsx?|pptx?|rtf|odt|zip))(?:\?[^"\']*)?["\'][^>]*>(.*?)</a>',
    re.I | re.S,
)
_WP_THUMB_SUFFIX_RE = re.compile(r"-(\d{2,4}x\d{2,4})(\.[a-zA-Z]{3,4})$")
_EMPTY_TAG_RE = re.compile(r"<(p|div|span|h[1-6])\b[^>]*>(?:\s|&nbsp;|&#160;|<br\s*/?>)*</\1>", re.I)
_WRAPPER_DIV_RE = re.compile(r"</?(?:div|section|article|header|footer|aside|main|span|figure|figcaption)\b[^>]*>", re.I)


def clean_wp_title(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = " ".join(txt.split()).strip()
    return typograph_text(txt)[:250]


_JUNK_MEDIA_CAPTION_RE = re.compile(
    r"^(?:"
    r".*% ?postname ?%.*"
    r"|снимок экрана\b.*"
    r"|screenshot\b.*"
    r"|.*\.(?:jpe?g|png|webp|gif|bmp|tiff?|svg)(?:__.*)?$"
    r"|(?:img|dsc|dscn|photo|image|pic|frame|mycollages|whatsapp|viber|telegram)[-_ ]?\d.*"
    r"|\d+(?:[-x_]\d+)*"
    r")$",
    re.I,
)


def clean_media_caption_text(raw: str | None) -> str:
    """Return human-readable image caption/alt, suppressing WP filename/hash artifacts."""
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = " ".join(txt.split()).strip()
    if not txt:
        return ""
    if _JUNK_MEDIA_CAPTION_RE.match(txt):
        return ""
    # Single token without spaces and without Cyrillic letters (e.g. VK/MD5 hashes)
    if " " not in txt and not re.search(r"[а-яёА-ЯЁ]", txt):
        return ""
    # Pure punctuation / emoji without any letters
    if not re.search(r"[a-zA-Zа-яёА-ЯЁ]", txt):
        return ""
    return typograph_text(txt)[:300]


def strip_wp_thumb_suffix(url: str) -> str:
    """Turn ``.../photo-800x533.png`` into ``.../photo.png`` to probe original full-res asset."""
    return _WP_THUMB_SUFFIX_RE.sub(r"\2", url)


def parse_wp_datetime(raw: str | None) -> datetime:
    if not raw:
        return timezone.now()
    s = raw.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return timezone.now()
    if timezone.is_naive(dt):
        dt = dt.replace(tzinfo=dt_tz.utc)
    return dt


def detect_embed_provider(url: str) -> str | None:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for provider, hosts in block_registry.EMBED_PROVIDERS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return provider
    return None


def parse_credentials_file(path: str | Path) -> tuple[str, str]:
    """Read two-line WordPress credentials safely without logging secrets."""
    lines = [
        ln.strip()
        for ln in Path(path).read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    vals: list[str] = []
    for ln in lines:
        if ln.startswith(("http://", "https://")):
            continue
        if ":" in ln:
            k, v = ln.split(":", 1)
            if k.strip().lower() in ("login", "user", "username", "логин", "password", "pass", "пароль"):
                vals.append(v.strip())
                continue
        if "=" in ln:
            _, v = ln.split("=", 1)
            vals.append(v.strip())
            continue
        vals.append(ln)
    if len(vals) < 2:
        raise ValueError("Credentials file must contain username and password lines.")
    return vals[0], vals[1]


class WordPressClient:
    """Zero-PII WordPress REST API client with local JSON snapshot caching."""

    def __init__(
        self,
        base_url: str,
        *,
        credentials_file: str = "",
        cache_dir: str = "",
        timeout: float = 25.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

        ctx = ssl.create_default_context()
        self._cj = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(self._cj),
        )
        self._opener.addheaders = [
            ("User-Agent", "Mozilla/5.0 (compatible; edw-publisher-wp-migrator/0.4)"),
        ]
        self._authenticated = False
        if credentials_file:
            self._login(credentials_file)

    def _login(self, credentials_file: str) -> None:
        user, pwd = parse_credentials_file(credentials_file)
        login_url = f"{self.base_url}/wp-login.php"
        try:
            self._opener.open(login_url, timeout=self.timeout).read()
            payload = urllib.parse.urlencode(
                {
                    "log": user,
                    "pwd": pwd,
                    "wp-submit": "Войти",
                    "redirect_to": f"{self.base_url}/wp-admin/",
                    "testcookie": "1",
                }
            ).encode("utf-8")
            resp = self._opener.open(urllib.request.Request(login_url, data=payload), timeout=self.timeout)
            html_out = resp.read().decode("utf-8", errors="replace")
            self._authenticated = ("adminmenu" in html_out) or ("wp-admin-bar-logout" in html_out)
        except Exception as exc:
            logger.warning("WP-Admin optional session login skipped (%s); continuing with public REST API.", type(exc).__name__)

    def fetch_bytes(self, url: str) -> bytes | None:
        full_url = url if url.startswith(("http://", "https://")) else f"{self.base_url}/{url.lstrip('/')}"
        # Percent-encode non-ASCII path segments safely
        parsed = urllib.parse.urlsplit(full_url)
        safe_path = urllib.parse.quote(urllib.parse.unquote(parsed.path), safe="/:@!$&'()*+,;=-._~")
        safe_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, safe_path, parsed.query, ""))
        try:
            with self._opener.open(safe_url, timeout=self.timeout) as resp:
                return resp.read()
        except Exception:
            return None

    def fetch_collection(self, endpoint: str, *, fields: str = "", force_refresh: bool = False) -> list[dict[str, Any]]:
        cache_file = self.cache_dir / f"{endpoint.replace('/', '_')}.json" if self.cache_dir else None
        if cache_file and cache_file.is_file() and not force_refresh:
            return json.loads(cache_file.read_text(encoding="utf-8"))

        items: list[dict[str, Any]] = []
        page = 1
        total_pages = 1
        while page <= total_pages:
            qs: dict[str, Any] = {"per_page": 100, "page": page}
            if fields:
                qs["_fields"] = fields
            url = f"{self.base_url}/wp-json/wp/v2/{endpoint}?{urllib.parse.urlencode(qs)}"
            try:
                with self._opener.open(url, timeout=self.timeout) as resp:
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    if page == 1:
                        total_pages = max(1, int(hdrs.get("x-wp-totalpages") or 1))
                    batch = json.loads(resp.read().decode("utf-8"))
                    if not isinstance(batch, list) or not batch:
                        break
                    items.extend(batch)
            except urllib.error.HTTPError as exc:
                if exc.code == 400:
                    break
                raise
            page += 1

        if cache_file:
            cache_file.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        return items


class FilerMediaImporter:
    """Downloads WordPress uploads into ``django-filer`` with SHA-256 deduplication & WebP optimization."""

    def __init__(
        self,
        wp_client: WordPressClient,
        *,
        media_cache_dir: str = "",
        folder_name: str = "WordPress Import",
        max_image_px: int = 1800,
        webp_quality: int = 84,
        skip_download: bool = False,
    ):
        self.wp = wp_client
        self.media_cache_dir = Path(media_cache_dir) if media_cache_dir else None
        if self.media_cache_dir:
            self.media_cache_dir.mkdir(parents=True, exist_ok=True)
        self.folder_name = folder_name
        self.max_image_px = max_image_px
        self.webp_quality = webp_quality
        self.skip_download = skip_download
        self._url_cache: dict[str, tuple[int, bool] | None] = {}
        self._sha_cache: dict[str, tuple[int, bool]] = {}
        self._folder = None

    def _get_folder(self):
        if self._folder is None:
            from filer.models import Folder

            self._folder, _ = Folder.objects.get_or_create(name=self.folder_name, parent=None)
        return self._folder

    def _download_cached(self, url: str) -> tuple[bytes | None, str]:
        parsed = urllib.parse.urlparse(url)
        rel_path = urllib.parse.unquote(parsed.path or "").lstrip("/")
        if not rel_path:
            return None, ""
        url_hash = hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:20]
        ext = Path(rel_path).suffix.lower()[:8] or ".bin"
        cache_path = self.media_cache_dir / f"{url_hash}{ext}" if self.media_cache_dir else None
        if cache_path and cache_path.is_file():
            return cache_path.read_bytes(), Path(rel_path).name

        if self.skip_download:
            return None, Path(rel_path).name

        # For raster thumbnails like photo-800x533.png, try original master first if < 8 MB
        master_url = strip_wp_thumb_suffix(url)
        raw = None
        chosen_name = Path(rel_path).name
        if master_url != url:
            master_bytes = self.wp.fetch_bytes(master_url)
            if master_bytes and len(master_bytes) <= 12 * 1024 * 1024:
                raw = master_bytes
                chosen_name = Path(urllib.parse.unquote(urllib.parse.urlparse(master_url).path)).name
        if raw is None:
            raw = self.wp.fetch_bytes(url)
        if raw and cache_path:
            cache_path.write_bytes(raw)
        return raw, chosen_name

    def import_url(self, url: str, *, title: str = "", register_redirect_cb: Callable[[str, int], None] | None = None) -> tuple[int, bool] | None:
        """Return ``(filer_file_id, is_image)`` or ``None`` if unavailable."""
        if not url:
            return None
        full_url = url if url.startswith(("http://", "https://")) else f"{self.wp.base_url}/{url.lstrip('/')}"
        parsed = urllib.parse.urlparse(full_url)
        host = (parsed.hostname or "").lower()
        base_host = (urllib.parse.urlparse(self.wp.base_url).hostname or "").lower()
        if host and base_host and host != base_host and not host.endswith("." + base_host):
            return None

        old_path = "/" + (parsed.path or "").lstrip("/")
        if old_path in self._url_cache:
            cached = self._url_cache[old_path]
            if cached and register_redirect_cb:
                register_redirect_cb(old_path, cached[0])
            return cached

        raw, filename = self._download_cached(full_url)
        if not raw:
            self._url_cache[old_path] = None
            return None

        sha = hashlib.sha256(raw).hexdigest()
        if sha in self._sha_cache:
            fid, is_img = self._sha_cache[sha]
            self._url_cache[old_path] = (fid, is_img)
            if register_redirect_cb:
                register_redirect_cb(old_path, fid)
            return fid, is_img

        from filer.models import File as FilerFile, Image as FilerImage

        existing = FilerFile.objects.filter(sha1=sha[:40]).first()
        if existing is not None:
            is_img = isinstance(existing, FilerImage) or existing.file.name.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".svg"))
            self._sha_cache[sha] = (existing.pk, is_img)
            self._url_cache[old_path] = (existing.pk, is_img)
            if register_redirect_cb:
                register_redirect_cb(old_path, existing.pk)
            return existing.pk, is_img

        ext = Path(filename).suffix.lower()
        folder = self._get_folder()
        is_raster = ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp")

        if is_raster:
            try:
                with PilImage.open(io.BytesIO(raw)) as im:
                    im.load()
                    if max(im.size) > self.max_image_px:
                        im.thumbnail((self.max_image_px, self.max_image_px), PilImage.Resampling.LANCZOS)
                    if im.mode not in ("RGB", "RGBA"):
                        im = im.convert("RGBA" if "A" in im.mode else "RGB")
                    buf = io.BytesIO()
                    im.save(buf, format="WEBP", quality=self.webp_quality, method=4)
                    webp_bytes = buf.getvalue()
                stem = slugify(Path(filename).stem)[:70] or sha[:12]
                out_name = f"{stem}.webp"
                img_obj = FilerImage(
                    folder=folder,
                    original_filename=out_name,
                    name=(title or Path(filename).stem)[:200],
                )
                img_obj.file.save(out_name, ContentFile(webp_bytes), save=False)
                img_obj.sha1 = sha[:40]
                img_obj.save()
                res = (img_obj.pk, True)
                self._sha_cache[sha] = res
                self._url_cache[old_path] = res
                if register_redirect_cb:
                    register_redirect_cb(old_path, img_obj.pk)
                return res
            except Exception as exc:
                logger.warning("Pillow WebP conversion skipped for %s (%s); storing as raw File.", filename, exc)

        safe_stem = slugify(Path(filename).stem)[:70] or sha[:12]
        safe_name = f"{safe_stem}{ext or '.bin'}"
        f_obj = FilerFile(
            folder=folder,
            original_filename=filename[:200],
            name=(title or Path(filename).stem)[:200],
        )
        f_obj.file.save(safe_name, ContentFile(raw), save=False)
        f_obj.sha1 = sha[:40]
        f_obj.save()
        is_svg = ext == ".svg"
        res = (f_obj.pk, is_svg)
        self._sha_cache[sha] = res
        self._url_cache[old_path] = res
        if register_redirect_cb:
            register_redirect_cb(old_path, f_obj.pk)
        return res


def decompile_wordpress_html(
    raw_html: str,
    *,
    base_url: str,
    media_importer: FilerMediaImporter | None = None,
    register_file_redirect_cb: Callable[[str, int], None] | None = None,
    featured_file_id: int | None = None,
) -> tuple[list[tuple[str, dict[str, Any]]], str, list[str]]:
    """Convert Elementor / Gutenberg / Classic WP HTML into typed ``ContentBlock`` payloads.

    Returns ``(blocks_list, extracted_lead, extracted_key_facts)``.
    """
    s = raw_html or ""
    s = _COMMENT_RE.sub("", s)
    s = _STYLE_RE.sub("", s)
    s = _SCRIPT_RE.sub("", s)
    s = _NOSCRIPT_RE.sub("", s)
    s = _SVG_INLINE_RE.sub("", s)
    s = _SHORTCODE_RE.sub("", s)

    blocks: list[tuple[str, dict[str, Any]]] = []

    # 1. Prepend featured image as hero figure if provided
    seen_image_file_ids: set[int] = set()
    if featured_file_id:
        seen_image_file_ids.add(featured_file_id)
        blocks.append(("figure", {"file_id": featured_file_id, "caption": "", "alt": "", "align": "wide"}))

    # 2. Extract downloadable documents (PDF, DOCX, XLSX, etc.) into file_attachments
    doc_items: list[dict[str, Any]] = []
    seen_doc_urls: set[str] = set()

    def _strip_doc_link(m: re.Match[str]) -> str:
        href = html.unescape(m.group(1)).strip()
        lbl = clean_wp_title(m.group(2)) or Path(urllib.parse.unquote(urllib.parse.urlparse(href).path)).name
        if href in seen_doc_urls:
            return ""
        seen_doc_urls.add(href)
        if media_importer is not None:
            imported = media_importer.import_url(href, title=lbl, register_redirect_cb=register_file_redirect_cb)
            if imported is not None:
                fid, _ = imported
                doc_items.append({"file_id": fid, "title": lbl[:200], "description": ""})
                return ""
        return m.group(0)

    s = _DOC_LINK_RE.sub(_strip_doc_link, s)

    # 3. Extract trusted iframes into embed blocks
    embed_blocks: list[tuple[str, dict[str, Any]]] = []
    for m in _IFRAME_RE.finditer(s):
        src = html.unescape(m.group(1)).strip()
        prov = detect_embed_provider(src)
        if prov:
            embed_blocks.append(("embed", {"provider": prov, "url": src, "title": "", "caption": ""}))
    s = _IFRAME_RE.sub("", s)

    # 4. Extract inline images -> gallery (when >= 3 images) or figure blocks
    extracted_images: list[dict[str, Any]] = []

    def _extract_img(m: re.Match[str]) -> str:
        attrs = {k.lower(): html.unescape(v).strip() for k, v in _ATTR_RE.findall(m.group(1))}
        src = attrs.get("data-src") or attrs.get("data-lazy-src") or attrs.get("src") or ""
        if not src or src.startswith("data:") or "emoji" in src.lower() or src.lower().endswith(".svg"):
            return ""
        alt = clean_media_caption_text(attrs.get("alt") or "")
        if media_importer is not None:
            imp = media_importer.import_url(src, title=alt, register_redirect_cb=register_file_redirect_cb)
            if imp is not None and imp[1]:
                fid = imp[0]
                if fid not in seen_image_file_ids:
                    seen_image_file_ids.add(fid)
                    extracted_images.append({"file_id": fid, "caption": alt[:200], "author": "", "alt": alt[:200]})
                return ""
        return ""

    s = _IMG_TAG_RE.sub(_extract_img, s)

    # 5. Clean Elementor wrapper divs & empty tags, then sanitize semantic HTML
    s = _WRAPPER_DIV_RE.sub("\n", s)
    for _ in range(3):
        s = _EMPTY_TAG_RE.sub("", s)

    # Rewrite absolute links pointing to base_url into clean root-relative paths
    base_host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    if base_host:
        s = re.sub(
            rf'href=["\']https?://(?:www\.)?{re.escape(base_host)}(/[^"\']*)["\']',
            r'href="\1"',
            s,
            flags=re.I,
        )

    cleaned_html = block_registry.sanitize_html(s).strip()
    plain_text = " ".join(block_registry.html_to_text(cleaned_html).split())

    if plain_text:
        blocks.append(("rich_text", {"html": cleaned_html}))

    if len(extracted_images) >= 3:
        blocks.append(("gallery", {"title": "Фотоматериалы", "items": extracted_images[:24]}))
    elif extracted_images:
        for img_it in extracted_images:
            blocks.append(
                (
                    "figure",
                    {
                        "file_id": img_it["file_id"],
                        "caption": img_it["caption"],
                        "alt": img_it["alt"],
                        "align": "center",
                    },
                )
            )

    blocks.extend(embed_blocks)
    if doc_items:
        blocks.append(("file_attachments", {"title": "Документы и материалы", "items": doc_items[:40]}))

    # Synthesize lead & key_facts for GEO Readiness
    paragraphs = [
        " ".join(block_registry.html_to_text(p_m).split())
        for p_m in re.findall(r"<p\b[^>]*>(.*?)</p>", cleaned_html, re.I | re.S)
    ]
    paragraphs = [p for p in paragraphs if len(p) >= 45]
    lead = (paragraphs[0] if paragraphs else plain_text)[:300].strip()

    facts: list[str] = []
    for li_m in re.findall(r"<li\b[^>]*>(.*?)</li>", cleaned_html, re.I | re.S):
        ft = " ".join(block_registry.html_to_text(li_m).split()).strip(" ;,.")
        if 25 <= len(ft) <= 180 and ft not in facts:
            facts.append(ft)
            if len(facts) >= 4:
                break
    if len(facts) < 3:
        for d_it in doc_items[:3]:
            ft = f"Документ: {d_it['title']}"
            if ft not in facts:
                facts.append(ft)
    if len(facts) < 3:
        for p_txt in paragraphs[1:4]:
            sent = p_txt.split(". ")[0].strip(" .")
            if 30 <= len(sent) <= 180 and sent not in facts:
                facts.append(sent)

    return blocks, lead, facts[:5]


def register_legacy_redirect(
    old_path_or_url: str,
    *,
    target_entity: Any = None,
    target_file_id: int | None = None,
    target_url: str = "",
    legacy_source_id: str = "",
    http_status: int = 301,
    note: str = "",
) -> Any:
    """Idempotently register a ``BaseLegacyRedirect`` row if ``LEGACY_REDIRECT_MODEL`` is configured."""
    mname = conf.get("LEGACY_REDIRECT_MODEL")
    if not mname:
        return None
    RedirectModel = apps.get_model(mname)
    norm_old = RedirectModel.normalize_old_path(old_path_or_url)
    if not norm_old or norm_old == "/":
        # Never register root '/' as a path redirect; WP /?p=<id> uses non-root or legacy_source_id
        if not legacy_source_id:
            return None
        norm_old = f"/__wp_id__/{legacy_source_id.replace(':', '-')}/"

    # Skip self-redirect when old_path already equals canonical entity URL and no WP query ID is needed
    if target_entity is not None:
        canon = getattr(target_entity, "path", "") or (
            target_entity.get_absolute_url() if hasattr(target_entity, "get_absolute_url") else ""
        )
        if canon == norm_old and not legacy_source_id:
            return None

    defaults: dict[str, Any] = {
        "target_entity": target_entity,
        "target_file_id": target_file_id,
        "target_url": target_url,
        "http_status": http_status,
        "is_active": True,
    }
    if legacy_source_id:
        defaults["legacy_source_id"] = legacy_source_id[:80]
    if note:
        defaults["note"] = note[:200]

    obj, _ = RedirectModel.objects.update_or_create(old_path=norm_old, defaults=defaults)
    return obj
