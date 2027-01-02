"""Branded social OG-cover generator (1200x630 via Pillow) for Publications and Pages.

Supports three site-wide modes controllable via ``SiteSettings.og_style`` (or
``settings.EDW_PUBLISHER['OG_IMAGE']['style']``):
- ``photo_overlay`` (Newsroom / Alder Classic): composites the article's clean
  horizontal photograph (respecting Filer ``subject_location``), newsroom darkening
  or custom ``SiteSettings.og_overlay``, white brand watermark PNG
  (``SiteSettings.og_watermark`` or ``OG_IMAGE.watermark_static``), wrapped white
  headline, uppercase rubric/genre bottom-left, and canonical domain bottom-right.
- ``editorial_card`` (Corporate / B2B): clean typographic card on a solid preset
  surface (`dark`, `crimson`, `light`).
- ``raw_image`` (NGO / Portfolio): skips text compositing and serves the clean
  photograph (with ``SiteSettings.default_og_image`` fallback).

Anchor/section ``Page`` entities support manual ``Page.og_image``, automatic
branded 1200x630 section/homepage cards (``ensure_page_og_cover``), and
``SiteSettings.default_og_image`` fallback.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from django.apps import apps
from django.conf import settings
from django.contrib.staticfiles import finders
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .. import conf
from .site import site_name, site_settings, site_url

log = logging.getLogger(__name__)

WIDTH = 1200
HEIGHT = 630

PRESETS: dict[str, dict[str, Any]] = {
    "dark": {
        "bg": (12, 16, 26),
        "panel": (20, 27, 45),
        "accent": (222, 43, 65),
        "title": (248, 250, 252),
        "subtitle": (148, 163, 184),
        "badge_bg": (222, 43, 65),
        "badge_fg": (255, 255, 255),
        "brand": (226, 232, 240),
    },
    "crimson": {
        "bg": (136, 19, 55),
        "panel": (159, 18, 57),
        "accent": (255, 255, 255),
        "title": (255, 255, 255),
        "subtitle": (254, 205, 211),
        "badge_bg": (15, 23, 42),
        "badge_fg": (255, 255, 255),
        "brand": (255, 241, 242),
    },
    "light": {
        "bg": (248, 250, 252),
        "panel": (255, 255, 255),
        "accent": (222, 43, 65),
        "title": (15, 23, 42),
        "subtitle": (71, 85, 105),
        "badge_bg": (222, 43, 65),
        "badge_fg": (255, 255, 255),
        "brand": (30, 41, 59),
    },
}

_BOLD_FONT_CANDIDATES = (
    "edw_publisher/fonts/PTC75F_W.ttf",
    "edw_publisher/fonts/PTS75F_W.ttf",
    "fonts/Open_Sans/OpenSans-Bold.ttf",
    "fonts/PT_Sans_Web/PTS75F_W.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_REGULAR_FONT_CANDIDATES = (
    "edw_publisher/fonts/PTC55F_W.ttf",
    "edw_publisher/fonts/PTS55F_W.ttf",
    "fonts/Open_Sans/OpenSans-Regular.ttf",
    "fonts/PT_Sans_Web/PTS55F_W.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _load_font(size: int, *, bold: bool = False):
    og_cfg = conf.get("OG_IMAGE") or {}
    custom = og_cfg.get("font_bold" if bold else "font_regular")
    candidates = ([custom] if custom else []) + list(_BOLD_FONT_CANDIDATES if bold else _REGULAR_FONT_CANDIDATES)
    for cand in candidates:
        if not cand:
            continue
        p = Path(cand)
        resolved = str(p) if p.is_absolute() and p.is_file() else finders.find(cand)
        if resolved and Path(resolved).is_file():
            try:
                return ImageFont.truetype(resolved, size=size)
            except Exception:
                continue
    return ImageFont.load_default(size=size)


def _file_url_and_path(filer_obj) -> tuple[str, Path | None]:
    if filer_obj is None:
        return "", None
    url = ""
    path_obj: Path | None = None
    try:
        url = str(getattr(filer_obj, "url", "") or "")
    except Exception:
        url = ""
    try:
        f = getattr(filer_obj, "file", None)
        if f is not None and getattr(f, "path", None):
            p = Path(f.path)
            if p.is_file():
                path_obj = p
    except Exception:
        path_obj = None
    return url, path_obj


def site_branding_urls() -> dict[str, str]:
    """Return resolved public URLs for ``SiteSettings`` branding assets (empty string if unset)."""
    s = site_settings()
    out = {
        "favicon_url": "",
        "favicon_mime": "",
        "logo_url": "",
        "logo_inverse_url": "",
        "watermark_url": "",
        "default_og_image_url": "",
    }
    if s is None:
        return out
    for attr, key in (
        ("favicon", "favicon_url"),
        ("logo", "logo_url"),
        ("logo_inverse", "logo_inverse_url"),
        ("og_watermark", "watermark_url"),
        ("default_og_image", "default_og_image_url"),
    ):
        if getattr(s, f"{attr}_id", None):
            url, _ = _file_url_and_path(getattr(s, attr, None))
            if url:
                out[key] = url
    fav = out["favicon_url"].lower().split("?", 1)[0]
    if fav.endswith(".svg"):
        out["favicon_mime"] = "image/svg+xml"
    elif fav.endswith(".png"):
        out["favicon_mime"] = "image/png"
    elif fav.endswith(".ico"):
        out["favicon_mime"] = "image/x-icon"
    return out


def _effective_og_style() -> str:
    s = site_settings()
    s_style = str(getattr(s, "og_style", "") or "inherit").strip()
    if s_style in ("photo_overlay", "editorial_card", "raw_image"):
        return s_style
    og_cfg = conf.get("OG_IMAGE") or {}
    cfg_style = str(og_cfg.get("style") or "editorial_card").strip()
    return cfg_style if cfg_style in ("photo_overlay", "editorial_card", "raw_image") else "editorial_card"


def _effective_page_cards_enabled() -> bool:
    s = site_settings()
    if s is not None and hasattr(s, "og_page_cards_enabled"):
        return bool(s.og_page_cards_enabled)
    og_cfg = conf.get("OG_IMAGE") or {}
    return bool(og_cfg.get("page_cards_enabled", True))


def _canonical_domain_label() -> str:
    raw = site_url()
    host = urlsplit(raw).netloc.strip() if raw else ""
    if not host:
        try:
            if apps.is_installed("django.contrib.sites"):
                Site = apps.get_model("sites", "Site")
                site_row = Site.objects.filter(pk=getattr(settings, "SITE_ID", 1)).first()
                if site_row and site_row.domain:
                    host = site_row.domain.strip()
        except Exception:
            pass
    return (host or site_name() or "").upper()


def _resolve_watermark_source() -> tuple[Path | None, str]:
    s = site_settings()
    if s is not None and getattr(s, "og_watermark_id", None):
        _, p = _file_url_and_path(getattr(s, "og_watermark", None))
        if p is not None:
            sig = f"filer:{s.og_watermark_id}:{p.stat().st_size}:{int(p.stat().st_mtime)}"
            return p, sig
    og_cfg = conf.get("OG_IMAGE") or {}
    wm_static = str(og_cfg.get("watermark_static") or "").strip()
    if wm_static:
        cand = Path(wm_static)
        resolved = str(cand) if cand.is_absolute() and cand.is_file() else finders.find(wm_static)
        if resolved and Path(resolved).is_file():
            rp = Path(resolved)
            return rp, f"static:{wm_static}:{rp.stat().st_size}"
    return None, "none"


def _resolve_overlay_source() -> tuple[Path | None, str]:
    s = site_settings()
    if s is not None and getattr(s, "og_overlay_id", None):
        _, p = _file_url_and_path(getattr(s, "og_overlay", None))
        if p is not None:
            return p, f"overlay:{s.og_overlay_id}:{p.stat().st_size}"
    return None, "none"


def _resolve_default_og_fallback() -> tuple[str, int | None, int | None]:
    s = site_settings()
    if s is not None and getattr(s, "default_og_image_id", None):
        img = getattr(s, "default_og_image", None)
        url, _ = _file_url_and_path(img)
        if url:
            w = int(getattr(img, "_width", 0) or 0) or None
            h = int(getattr(img, "_height", 0) or 0) or None
            return url, w, h
    og_cfg = conf.get("OG_IMAGE") or {}
    def_img = str(og_cfg.get("default_image") or "").strip()
    if def_img:
        if def_img.startswith(("/", "http://", "https://")):
            return def_img, None, None
        base_static = (getattr(settings, "STATIC_URL", "/static/") or "/static/").rstrip("/")
        return f"{base_static}/{def_img.lstrip('/')}", None, None
    return "", None, None


def _resolve_preset_and_rubric(pub) -> tuple[str, str, str]:
    og_cfg = conf.get("OG_IMAGE") or {}
    preset = str(og_cfg.get("default_preset") or "dark")
    alder_renderer = ""
    microrubric = ""
    subject = ""
    genre = ""
    fallback_term = ""
    try:
        for slug, name, path in pub.terms.filter(active=True).order_by("path").values_list("slug", "name", "path"):
            p_str = str(path or "")
            if slug.startswith("og-image-"):
                cand = slug.removeprefix("og-image-")
                if cand in PRESETS:
                    preset = cand
                elif cand in ("nv1", "nv2", "bp1", "full"):
                    alder_renderer = cand
                continue
            if p_str.startswith((
                "entity/", "added-", "content-shape/", "view-layout/",
                "emocionalnaya-okraska", "gradient", "region",
            )):
                continue
            if slug in ("publication-subject", "microrubric", "publication-genre", "zhanr"):
                continue
            if p_str.startswith("microrubric/") and not microrubric:
                microrubric = name
            elif p_str.startswith("publication-subject/") and not subject:
                subject = name
            elif p_str.startswith("publication-genre/") and not genre:
                genre = name
            elif not fallback_term:
                fallback_term = name
    except Exception:
        pass

    rubric = microrubric or subject or genre or fallback_term
    if not rubric:
        sec_path = (getattr(pub, "section_path", "") or "").strip()
        if sec_path:
            try:
                page_model_name = conf.get("PAGE_MODEL")
                if page_model_name:
                    Page = apps.get_model(page_model_name)
                    sec_page = Page.objects.filter(path=sec_path).only("menu_title", "title").first()
                    if sec_page:
                        rubric = sec_page.menu_title or sec_page.title
            except Exception:
                pass
        if not rubric:
            seg = sec_path.strip("/")
            rubric = seg.split("/")[-1].upper() if seg else "МАТЕРИАЛ"
    return preset, rubric, alder_renderer


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    idx = 0
    while idx < len(words) and len(lines) < max_lines:
        is_last = len(lines) == max_lines - 1
        if is_last:
            rem = " ".join(words[idx:])
            if (draw.textbbox((0, 0), rem, font=font)[2] - draw.textbbox((0, 0), rem, font=font)[0]) <= max_width:
                lines.append(rem)
                break
            cur = words[idx]
            idx += 1
            while idx < len(words):
                trial = f"{cur} {words[idx]}…"
                bb = draw.textbbox((0, 0), trial, font=font)
                if (bb[2] - bb[0]) <= max_width:
                    cur = f"{cur} {words[idx]}"
                    idx += 1
                else:
                    break
            lines.append(cur.rstrip(".,;:—-") + "…")
            break
        cur = words[idx]
        idx += 1
        while idx < len(words):
            trial = f"{cur} {words[idx]}"
            bb = draw.textbbox((0, 0), trial, font=font)
            if (bb[2] - bb[0]) <= max_width:
                cur = trial
                idx += 1
            else:
                break
        lines.append(cur)
    return lines[:max_lines]


def _parse_focal_point(subject_location: str, w: int, h: int) -> tuple[float, float] | None:
    raw = (subject_location or "").strip()
    if not raw or "," not in raw or w <= 0 or h <= 0:
        return None
    left_s, top_s = raw.split(",", 1)
    try:
        vx = float(left_s.strip())
        vy = float(top_s.strip())
    except ValueError:
        return None
    fx = vx if (0.0 <= vx <= 1.0 and 0.0 <= vy <= 1.0 and ("." in left_s or "." in top_s)) else (vx / w)
    fy = vy if (0.0 <= vx <= 1.0 and 0.0 <= vy <= 1.0 and ("." in left_s or "." in top_s)) else (vy / h)
    return max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))


def resolve_publication_raw_image(pub) -> tuple[str, Path | None, str]:
    """Return ``(public_url, disk_path, focal_point_str)`` of a publication's clean horizontal photo."""
    candidates = []
    try:
        if hasattr(pub, "entityimage_set"):
            eis = list(pub.entityimage_set.select_related("image").order_by("order", "id"))
            primary = [ei.image for ei in eis if getattr(ei, "key", "") != "hero_thumb" and ei.image_id]
            secondary = [ei.image for ei in eis if getattr(ei, "key", "") == "hero_thumb" and ei.image_id]
            candidates.extend(primary or secondary)
    except Exception:
        pass

    if not candidates:
        block_model_name = conf.get("BLOCK_MODEL")
        if block_model_name and getattr(pub, "pk", None):
            try:
                from filer.models import File as FilerFile

                Block = apps.get_model(block_model_name)
                for b in Block.objects.filter(entity_id=pub.pk).order_by("position", "id"):
                    fid = None
                    if b.block_type == "figure":
                        fid = (b.data or {}).get("file_id")
                    elif b.block_type == "gallery" and (b.data or {}).get("items"):
                        fid = b.data["items"][0].get("file_id")
                    elif b.block_type == "video":
                        fid = (b.data or {}).get("poster_file_id")
                    if fid:
                        f_obj = FilerFile.objects.filter(pk=int(fid)).first()
                        if f_obj is not None:
                            candidates.append(f_obj)
                            break
            except Exception:
                pass

    for img_obj in candidates:
        url, p = _file_url_and_path(img_obj)
        if url or p is not None:
            subj = str(getattr(img_obj, "subject_location", "") or "")
            return url, p, subj
    return "", None, ""


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return fallback


def _brand_tokens() -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    ds = conf.get("DESIGN_SYSTEM") or {}
    tokens = ds.get("tokens") or {}
    primary = _hex_to_rgb(tokens.get("brand_primary", ""), (13, 41, 60))
    eyes = _hex_to_rgb(tokens.get("brand_eyes", ""), (54, 153, 198))
    accent = _hex_to_rgb(tokens.get("brand_accent", ""), (196, 59, 30))
    return primary, eyes, accent


def _build_editorial_backdrop(width: int = WIDTH, height: int = HEIGHT) -> Image.Image:
    """Render a refined deep brand backdrop with subtle horizon architecture lines when no photo is present."""
    primary, eyes, accent = _brand_tokens()
    r0, g0, b0 = primary
    r1 = min(255, int(r0 * 1.45) + 8)
    g1 = min(255, int(g0 * 1.45) + 16)
    b1 = min(255, int(b0 * 1.45) + 24)

    grad_1d = Image.new("RGB", (1, height))
    px = grad_1d.load()
    for y in range(height):
        t = y / max(1, height - 1)
        px[0, y] = (
            int(r0 + (r1 - r0) * t),
            int(g0 + (g1 - g0) * t),
            int(b0 + (b1 - b0) * t),
        )
    canvas = grad_1d.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    line_col = (*eyes, 34)
    # Subtle architectural skyline motif along the lower horizon
    base_y = height - 108
    d.line((0, base_y, width, base_y), fill=(*eyes, 44), width=2)
    silhouettes = [
        (70, base_y - 54, 130, base_y),
        (146, base_y - 92, 188, base_y),
        (210, base_y - 42, 290, base_y),
        (890, base_y - 68, 955, base_y),
        (970, base_y - 118, 1016, base_y),
        (1034, base_y - 52, 1120, base_y),
    ]
    for x0, y0, x1, y1 in silhouettes:
        d.rectangle((x0, y0, x1, y1), outline=line_col, width=2)
    # Delicate ferris-wheel / dome arc accent on the right
    d.arc((760, base_y - 136, 876, base_y - 20), start=180, end=360, fill=line_col, width=2)
    d.ellipse((782, base_y - 114, 854, base_y - 42), outline=(*eyes, 24), width=2)
    # Top thin brand accent bar
    d.rectangle((0, 0, width, 6), fill=(*accent, 235))
    return Image.alpha_composite(canvas, overlay)


def _apply_newsroom_scrim(base_rgba: Image.Image, overlay_path: Path | None = None) -> Image.Image:
    """Darken a news photograph and apply a smooth vertical readability scrim (Alder OgRenderer fidelity)."""
    rgb = base_rgba.convert("RGB")
    darkened = ImageEnhance.Brightness(rgb).enhance(0.40).convert("RGBA")

    if overlay_path is not None and overlay_path.is_file():
        try:
            with Image.open(overlay_path) as ov_raw:
                ov = ImageOps.fit(ov_raw.convert("RGBA"), (WIDTH, HEIGHT), Image.Resampling.LANCZOS)
            return Image.alpha_composite(darkened, ov)
        except Exception:
            pass

    scrim_1d = Image.new("RGBA", (1, HEIGHT), (0, 0, 0, 0))
    spx = scrim_1d.load()
    for y in range(HEIGHT):
        t = y / max(1, HEIGHT - 1)
        if t < 0.25:
            alpha = int(84 * (1.0 - t / 0.25) + 24)
        elif t < 0.55:
            alpha = int(24 + 48 * ((t - 0.25) / 0.30))
        else:
            alpha = int(72 + 96 * ((t - 0.55) / 0.45))
        spx[0, y] = (8, 18, 28, min(185, alpha))
    scrim = scrim_1d.resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
    return Image.alpha_composite(darkened, scrim)


def _paste_watermark(
    canvas: Image.Image,
    wm_path: Path | None,
    *,
    x: int,
    y: int,
    target_h: int = 88,
    max_w: int = 390,
    centered_x: bool = False,
    fallback_label: str = "",
) -> tuple[int, int]:
    """Paste RGBA brand watermark and return ``(rendered_w, rendered_h)``."""
    if wm_path is not None and wm_path.is_file():
        try:
            with Image.open(wm_path) as wm_raw:
                wm = wm_raw.convert("RGBA")
                scale = min(target_h / max(1, wm.height), max_w / max(1, wm.width))
                nw = max(1, int(round(wm.width * scale)))
                nh = max(1, int(round(wm.height * scale)))
                wm_resized = wm.resize((nw, nh), Image.Resampling.LANCZOS)
                px = (WIDTH - nw) // 2 if centered_x else x
                canvas.alpha_composite(wm_resized, dest=(px, y))
                return nw, nh
        except Exception as exc:
            log.warning("OG watermark load failed (%s): %s", wm_path, exc)

    label = (fallback_label or site_name() or "").strip()
    if not label:
        return 0, 0
    draw = ImageDraw.Draw(canvas)
    font_wm = _load_font(34, bold=True)
    bb = draw.textbbox((0, 0), label.upper(), font=font_wm)
    tw, th = int(bb[2] - bb[0]), int(bb[3] - bb[1])
    px = (WIDTH - tw) // 2 if centered_x else x
    draw.text((px, y), label.upper(), font=font_wm, fill=(255, 255, 255, 255))
    return tw, th


def _draw_shadowed_lines(
    canvas: Image.Image,
    lines: list[str],
    *,
    x: int,
    y: int,
    font,
    line_step: int,
    centered_x: bool = False,
    fill: tuple[int, int, int, int] = (255, 255, 255, 255),
) -> Image.Image:
    if not lines:
        return canvas
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    cur_y = y
    positions: list[tuple[int, int, str]] = []
    for line in lines:
        bb = sdraw.textbbox((0, 0), line, font=font)
        lw = int(bb[2] - bb[0])
        lx = (WIDTH - lw) // 2 if centered_x else x
        sdraw.text((lx + 1, cur_y + 2), line, font=font, fill=(0, 0, 0, 128))
        positions.append((lx, cur_y, line))
        cur_y += line_step
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=2.2))
    out = Image.alpha_composite(canvas, shadow)
    tdraw = ImageDraw.Draw(out)
    for lx, ly, line in positions:
        tdraw.text((lx, ly), line, font=font, fill=fill)
    return out


def ensure_og_cover(pub, *, force: bool = False) -> str:
    """Generate or reuse a branded 1200x630 OG cover for ``Publication`` and persist ``og_image_path``."""
    og_cfg = conf.get("OG_IMAGE") or {}
    if not og_cfg.get("enabled", True) or not getattr(pub, "pk", None):
        return getattr(pub, "og_image_path", "") or ""

    style = _effective_og_style()
    if style == "raw_image":
        raw_url, _, _ = resolve_publication_raw_image(pub)
        if not raw_url:
            raw_url, _, _ = _resolve_default_og_fallback()
        return raw_url

    media_root = getattr(settings, "MEDIA_ROOT", None)
    if not media_root:
        return ""

    preset_name, rubric, alder_renderer = _resolve_preset_and_rubric(pub)
    brand = (og_cfg.get("brand_label") or site_name() or "INFOLABS").strip()
    domain_label = _canonical_domain_label()
    title = (getattr(pub, "title", "") or f"Материал #{pub.pk}").strip()
    subtitle = (getattr(pub, "subtitle", "") or getattr(pub, "lead", "") or "").strip()[:180]

    if style == "photo_overlay":
        _, photo_path, subj_loc = resolve_publication_raw_image(pub)
        wm_path, wm_sig = _resolve_watermark_source()
        ov_path, ov_sig = _resolve_overlay_source()
        photo_sig = (
            f"{photo_path.name}:{photo_path.stat().st_size}:{subj_loc}"
            if photo_path is not None and photo_path.is_file()
            else "no-photo"
        )
        fingerprint = hashlib.sha256(
            f"v2|photo_overlay|{alder_renderer}|{domain_label}|{rubric}|{title}|{photo_sig}|{wm_sig}|{ov_sig}".encode(
                "utf-8"
            )
        ).hexdigest()[:10]
        rel_path = f"og_covers/pub_{pub.pk}_{fingerprint}.jpg"
        out_file = Path(media_root) / rel_path
        media_url = (getattr(settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
        public_url = f"{media_url}{rel_path}"

        if not out_file.is_file() or force:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            for old in out_file.parent.glob(f"pub_{pub.pk}_*.*"):
                if old != out_file:
                    try:
                        old.unlink()
                    except OSError:
                        pass

            if photo_path is not None and photo_path.is_file():
                try:
                    with Image.open(photo_path) as raw_im:
                        im = ImageOps.exif_transpose(raw_im).convert("RGBA")
                        focal = _parse_focal_point(subj_loc, im.width, im.height) or (0.5, 0.42)
                        fitted = ImageOps.fit(im, (WIDTH, HEIGHT), Image.Resampling.LANCZOS, centering=focal)
                    canvas = _apply_newsroom_scrim(fitted, overlay_path=ov_path)
                except Exception as exc:
                    log.warning("OG photo open fallback for pub #%s: %s", pub.pk, exc)
                    canvas = _build_editorial_backdrop(WIDTH, HEIGHT)
            else:
                canvas = _build_editorial_backdrop(WIDTH, HEIGHT)

            margin_x = 64
            wm_top = 48
            wm_right_aligned = alder_renderer in ("nv1", "nv2")
            if wm_right_aligned and wm_path is not None and wm_path.is_file():
                # Honour legacy NV1/NV2 top-right watermark placement
                try:
                    with Image.open(wm_path) as wm_tmp:
                        sc = min(84 / max(1, wm_tmp.height), 380 / max(1, wm_tmp.width))
                        est_w = int(round(wm_tmp.width * sc))
                except Exception:
                    est_w = 240
                _, wm_h = _paste_watermark(
                    canvas, wm_path, x=WIDTH - margin_x - est_w, y=wm_top, target_h=84, fallback_label=brand
                )
            else:
                _, wm_h = _paste_watermark(
                    canvas, wm_path, x=margin_x, y=wm_top, target_h=90, fallback_label=brand
                )

            draw = ImageDraw.Draw(canvas)
            font_meta = _load_font(23, bold=True)
            title_size = 56 if len(title) <= 68 else (48 if len(title) <= 105 else 42)
            font_title = _load_font(title_size, bold=False)
            line_step = int(round(title_size * 1.24))

            max_text_w = WIDTH - margin_x * 2
            title_lines = _wrap_lines(draw, title, font_title, max_text_w, max_lines=4)
            block_h = len(title_lines) * line_step

            top_zone = wm_top + max(wm_h, 72) + 28
            bottom_meta_y = HEIGHT - 76
            avail_h = max(block_h, (bottom_meta_y - 28) - top_zone)
            title_y = top_zone + max(0, (avail_h - block_h) // 2)

            canvas = _draw_shadowed_lines(
                canvas, title_lines, x=margin_x, y=title_y, font=font_title, line_step=line_step
            )
            draw = ImageDraw.Draw(canvas)

            if alder_renderer != "bp1":
                rub_txt = (rubric or "").strip().upper()[:40]
                if rub_txt:
                    draw.text((margin_x, bottom_meta_y), rub_txt, font=font_meta, fill=(255, 255, 255, 245))
                if domain_label:
                    dbb = draw.textbbox((0, 0), domain_label, font=font_meta)
                    dw = dbb[2] - dbb[0]
                    draw.text(
                        (WIDTH - margin_x - dw, bottom_meta_y),
                        domain_label,
                        font=font_meta,
                        fill=(255, 255, 255, 245),
                    )

            canvas.convert("RGB").save(out_file, format="JPEG", quality=88, subsampling=0, optimize=True)

        if getattr(pub, "og_image_path", "") != public_url:
            pub.og_image_path = public_url
            type(pub).objects.filter(pk=pub.pk).update(og_image_path=public_url)
        return public_url

    # Default corporate / B2B typographic card ("editorial_card")
    palette = PRESETS.get(preset_name, PRESETS["dark"])
    fingerprint = hashlib.sha256(
        f"v1|{preset_name}|{brand}|{rubric}|{title}|{subtitle}".encode("utf-8")
    ).hexdigest()[:10]
    rel_path = f"og_covers/pub_{pub.pk}_{fingerprint}.png"
    out_file = Path(media_root) / rel_path
    media_url = (getattr(settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
    public_url = f"{media_url}{rel_path}"

    if not out_file.is_file() or force:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        for old in out_file.parent.glob(f"pub_{pub.pk}_*.*"):
            if old != out_file:
                try:
                    old.unlink()
                except OSError:
                    pass

        img = Image.new("RGB", (WIDTH, HEIGHT), palette["bg"])
        draw = ImageDraw.Draw(img)

        draw.rounded_rectangle((44, 40, WIDTH - 44, HEIGHT - 40), radius=18, fill=palette["panel"])
        draw.rectangle((44, 40, 58, HEIGHT - 40), fill=palette["accent"])

        font_badge = _load_font(22, bold=True)
        font_title = _load_font(50 if len(title) <= 65 else 42, bold=True)
        font_sub = _load_font(26, bold=False)
        font_brand = _load_font(24, bold=True)

        badge_text = rubric.upper()[:36]
        bb = draw.textbbox((0, 0), badge_text, font=font_badge)
        bw = (bb[2] - bb[0]) + 32
        bh = (bb[3] - bb[1]) + 18
        bx, by = 96, 78
        draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=8, fill=palette["badge_bg"])
        draw.text((bx + 16, by + 7), badge_text, font=font_badge, fill=palette["badge_fg"])

        max_text_w = WIDTH - 192
        title_lines = _wrap_lines(draw, title, font_title, max_text_w, max_lines=4)
        cur_y = by + bh + 34
        line_step = 62 if len(title) <= 65 else 52
        for line in title_lines:
            draw.text((96, cur_y), line, font=font_title, fill=palette["title"])
            cur_y += line_step

        if subtitle and cur_y < HEIGHT - 175:
            cur_y += 14
            for sline in _wrap_lines(draw, subtitle, font_sub, max_text_w, max_lines=2):
                draw.text((96, cur_y), sline, font=font_sub, fill=palette["subtitle"])
                cur_y += 34

        footer_y = HEIGHT - 96
        draw.line((96, footer_y - 16, WIDTH - 96, footer_y - 16), fill=palette["accent"], width=2)
        draw.text((96, footer_y), brand.upper(), font=font_brand, fill=palette["brand"])

        img.save(out_file, format="PNG", optimize=True)

    if getattr(pub, "og_image_path", "") != public_url:
        pub.og_image_path = public_url
        type(pub).objects.filter(pk=pub.pk).update(og_image_path=public_url)

    return public_url


def ensure_page_og_cover(page, *, force: bool = False) -> str:
    """Generate or reuse a branded 1200x630 OG card for an anchor/section ``Page`` (Variant A)."""
    og_cfg = conf.get("OG_IMAGE") or {}
    if (
        not og_cfg.get("enabled", True)
        or not _effective_page_cards_enabled()
        or _effective_og_style() == "raw_image"
        or not getattr(page, "pk", None)
    ):
        return ""

    if getattr(page, "og_image_id", None):
        url, _ = _file_url_and_path(getattr(page, "og_image", None))
        if url:
            return url

    media_root = getattr(settings, "MEDIA_ROOT", None)
    if not media_root:
        return ""

    is_home = bool(getattr(page, "is_home", False) or getattr(page, "path", "") == "/")
    brand = (og_cfg.get("brand_label") or site_name() or "INFOLABS").strip()
    domain_label = _canonical_domain_label()
    title = (getattr(page, "seo_title", "") if is_home else getattr(page, "title", "")) or brand
    title = title.strip()
    lead = (getattr(page, "lead", "") or getattr(page, "meta_description", "") or "").strip()[:180]
    parent_title = ""
    if not is_home and getattr(page, "parent_id", None):
        try:
            p_obj = page.parent
            if p_obj is not None and getattr(p_obj, "path", "/") != "/":
                parent_title = (p_obj.menu_title or p_obj.title or "").strip()
        except Exception:
            pass

    wm_path, wm_sig = _resolve_watermark_source()
    fingerprint = hashlib.sha256(
        f"v2|page|{is_home}|{domain_label}|{brand}|{parent_title}|{title}|{lead}|{wm_sig}".encode("utf-8")
    ).hexdigest()[:10]
    rel_path = f"og_covers/page_{page.pk}_{fingerprint}.jpg"
    out_file = Path(media_root) / rel_path
    media_url = (getattr(settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
    public_url = f"{media_url}{rel_path}"

    if not out_file.is_file() or force:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        for old in out_file.parent.glob(f"page_{page.pk}_*.*"):
            if old != out_file:
                try:
                    old.unlink()
                except OSError:
                    pass

        canvas = _build_editorial_backdrop(WIDTH, HEIGHT)
        _, eyes, accent = _brand_tokens()

        if is_home:
            # Square-crop safe (central 580x580 zone) so Telegram 1:1 chat list never clips logo or tagline
            _, wm_h = _paste_watermark(
                canvas, wm_path, x=0, y=126, target_h=124, max_w=500, centered_x=True, fallback_label=brand
            )
            draw = ImageDraw.Draw(canvas)
            rule_y = 126 + max(wm_h, 90) + 34
            draw.rounded_rectangle(((WIDTH - 96) // 2, rule_y, (WIDTH + 96) // 2, rule_y + 4), radius=2, fill=(*accent, 240))

            tagline = lead or title
            font_sub = _load_font(30, bold=False)
            sub_lines = _wrap_lines(draw, tagline, font_sub, max_width=560, max_lines=3)
            canvas = _draw_shadowed_lines(
                canvas,
                sub_lines,
                x=0,
                y=rule_y + 30,
                font=font_sub,
                line_step=40,
                centered_x=True,
                fill=(240, 246, 250, 250),
            )
            draw = ImageDraw.Draw(canvas)
            if domain_label:
                font_dom = _load_font(22, bold=True)
                dbb = draw.textbbox((0, 0), domain_label, font=font_dom)
                dw = dbb[2] - dbb[0]
                draw.text(((WIDTH - dw) // 2, HEIGHT - 76), domain_label, font=font_dom, fill=(*eyes, 245))
        else:
            margin_x = 84
            _, wm_h = _paste_watermark(
                canvas, wm_path, x=margin_x, y=56, target_h=88, max_w=380, fallback_label=brand
            )
            draw = ImageDraw.Draw(canvas)
            kicker = f"РУБРИКА · {parent_title.upper()}" if parent_title else "РАЗДЕЛ ПОРТАЛА"
            font_kicker = _load_font(21, bold=True)
            ky = 56 + max(wm_h, 72) + 38
            draw.text((margin_x, ky), kicker, font=font_kicker, fill=(*eyes, 245))

            title_size = 62 if len(title) <= 34 else 50
            font_title = _load_font(title_size, bold=True)
            t_step = int(round(title_size * 1.2))
            t_lines = _wrap_lines(draw, title, font_title, WIDTH - margin_x * 2, max_lines=2)
            ty = ky + 38
            canvas = _draw_shadowed_lines(canvas, t_lines, x=margin_x, y=ty, font=font_title, line_step=t_step)
            draw = ImageDraw.Draw(canvas)

            cur_y = ty + len(t_lines) * t_step + 18
            if lead and cur_y < HEIGHT - 155:
                font_lead = _load_font(27, bold=False)
                l_lines = _wrap_lines(draw, lead, font_lead, WIDTH - margin_x * 2, max_lines=2)
                for l_line in l_lines:
                    draw.text((margin_x, cur_y), l_line, font=font_lead, fill=(214, 226, 236, 240))
                    cur_y += 36

            font_meta = _load_font(22, bold=True)
            bottom_y = HEIGHT - 76
            draw.text((margin_x, bottom_y), brand.upper()[:42], font=font_meta, fill=(255, 255, 255, 220))
            if domain_label:
                dbb = draw.textbbox((0, 0), domain_label, font=font_meta)
                dw = dbb[2] - dbb[0]
                draw.text((WIDTH - margin_x - dw, bottom_y), domain_label, font=font_meta, fill=(255, 255, 255, 245))

        canvas.convert("RGB").save(out_file, format="JPEG", quality=88, subsampling=0, optimize=True)

    if getattr(page, "og_image_path", "") != public_url:
        page.og_image_path = public_url
        type(page).objects.filter(pk=page.pk).update(og_image_path=public_url)
    return public_url


def resolve_page_og_image(
    page,
    *,
    first_block_image: str = "",
    allow_generate: bool = True,
) -> tuple[str, int | None, int | None]:
    """Resolve ``(url, width, height)`` for ``Page`` OG metadata following Variant A priority."""
    if getattr(page, "og_image_id", None):
        img = getattr(page, "og_image", None)
        url, _ = _file_url_and_path(img)
        if url:
            w = int(getattr(img, "_width", 0) or 0) or None
            h = int(getattr(img, "_height", 0) or 0) or None
            return url, w, h

    if first_block_image:
        return first_block_image, None, None

    if _effective_page_cards_enabled() and _effective_og_style() != "raw_image":
        existing = getattr(page, "og_image_path", "") or ""
        media_root = getattr(settings, "MEDIA_ROOT", None)
        media_url = (getattr(settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
        if existing and media_root and existing.startswith(media_url):
            disk_p = Path(media_root) / existing.removeprefix(media_url)
            if disk_p.is_file():
                return existing, WIDTH, HEIGHT
        if allow_generate:
            gen_url = ensure_page_og_cover(page)
            if gen_url:
                return gen_url, WIDTH, HEIGHT

    return _resolve_default_og_fallback()


def person_avatar_url(person, size: int = 240) -> str:
    """Return a cached, lightweight square WebP portrait derivative (< 20 KB) for ``Person.photo``."""
    if person is None or not getattr(person, "photo_id", None):
        return ""
    photo = getattr(person, "photo", None)
    if photo is None or not getattr(photo, "file", None):
        return ""
    try:
        src_path = Path(photo.file.path)
    except Exception:
        return ""
    if not src_path.is_file():
        return ""

    size = max(64, min(int(size or 240), 1024))
    subj_loc = (getattr(photo, "subject_location", "") or "").strip()
    fp_suffix = f":fp={subj_loc}" if subj_loc else ""
    src_sig = f"{getattr(photo, 'sha1', '')}:{photo.file.name}:{src_path.stat().st_size}:{size}:v2{fp_suffix}"
    digest = hashlib.sha256(src_sig.encode("utf-8")).hexdigest()[:12]
    rel_path = f"avatars/person-{person.pk or 'x'}-{digest}-{size}.webp"
    media_root = Path(settings.MEDIA_ROOT)
    out_file = media_root / rel_path
    public_url = f"{settings.MEDIA_URL.rstrip('/')}/{rel_path}"

    if not out_file.exists():
        try:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(src_path) as raw_im:
                im = ImageOps.exif_transpose(raw_im)
                if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                    im = Image.alpha_composite(bg, rgba).convert("RGB")
                elif im.mode != "RGB":
                    im = im.convert("RGB")

                w, h = im.size
                side = min(w, h)
                focal = _parse_focal_point(subj_loc, w, h)
                if focal is not None:
                    fx, fy = focal
                    cx = int(round(fx * w))
                    cy = int(round(fy * h))
                    left = max(0, min(w - side, cx - side // 2))
                    top = max(0, min(h - side, cy - side // 2))
                    im = im.crop((left, top, left + side, top + side))
                elif w > h:
                    left = (w - h) // 2
                    im = im.crop((left, 0, left + h, h))
                elif h > w:
                    top = int((h - w) * 0.20)
                    im = im.crop((0, top, w, top + w))

                if im.size != (size, size):
                    im = im.resize((size, size), Image.Resampling.LANCZOS)
                im.save(out_file, format="WEBP", quality=84, method=6)
        except Exception as exc:
            log.warning("person_avatar_url fallback for person #%s: %s", getattr(person, "pk", None), exc)
            try:
                return photo.url
            except Exception:
                return ""

    return public_url
