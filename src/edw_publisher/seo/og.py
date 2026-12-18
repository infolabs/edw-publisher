"""Branded social OG-cover generator (1200x630 PNG via Pillow).

Replaces Alder's synchronous ``OgRenderer*`` template tag with pre-generation on
publication save/publish. Preset selection honours ``og-image-*`` EDW terms on
the entity (`og-image-dark`, `og-image-crimson`, `og-image-light`).
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.staticfiles import finders
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .. import conf
from .site import site_name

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
    "fonts/Open_Sans/OpenSans-Bold.ttf",
    "fonts/PT_Sans_Web/PTS75F_W.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_REGULAR_FONT_CANDIDATES = (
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


def _resolve_preset_and_rubric(pub) -> tuple[str, str]:
    og_cfg = conf.get("OG_IMAGE") or {}
    preset = str(og_cfg.get("default_preset") or "dark")
    rubric = ""
    try:
        for slug, name, path in pub.terms.filter(active=True).values_list("slug", "name", "path"):
            if slug.startswith("og-image-"):
                cand = slug.removeprefix("og-image-")
                if cand in PRESETS:
                    preset = cand
            elif not rubric and not path.startswith(("entity/", "added-", "content-shape/", "view-layout/")):
                rubric = name
    except Exception:
        pass
    if not rubric:
        section = (getattr(pub, "section_path", "") or "").strip("/")
        rubric = section.split("/")[-1].upper() if section else "МАТЕРИАЛ"
    return preset, rubric


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        trial = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), trial, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines - 1:
                break
    remaining_idx = sum(len(line.split()) for line in lines)
    tail = " ".join(words[remaining_idx:])
    if tail:
        while len(tail) > 4:
            bbox = draw.textbbox((0, 0), tail, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                break
            tail = tail.rsplit(" ", 1)[0] + "…"
        lines.append(tail)
    return lines[:max_lines]


def ensure_og_cover(pub, *, force: bool = False) -> str:
    """Generate or reuse a branded 1200x630 PNG OG cover and persist ``og_image_path``."""
    og_cfg = conf.get("OG_IMAGE") or {}
    if not og_cfg.get("enabled", True) or not getattr(pub, "pk", None):
        return getattr(pub, "og_image_path", "") or ""

    media_root = getattr(settings, "MEDIA_ROOT", None)
    if not media_root:
        return ""

    preset_name, rubric = _resolve_preset_and_rubric(pub)
    palette = PRESETS.get(preset_name, PRESETS["dark"])
    brand = (og_cfg.get("brand_label") or site_name() or "INFOLABS").strip()
    title = (getattr(pub, "title", "") or f"Материал #{pub.pk}").strip()
    subtitle = (getattr(pub, "subtitle", "") or getattr(pub, "lead", "") or "").strip()[:180]

    fingerprint = hashlib.sha256(
        f"v1|{preset_name}|{brand}|{rubric}|{title}|{subtitle}".encode("utf-8")
    ).hexdigest()[:10]
    rel_path = f"og_covers/pub_{pub.pk}_{fingerprint}.png"
    out_file = Path(media_root) / rel_path
    media_url = (getattr(settings, "MEDIA_URL", "/media/") or "/media/").rstrip("/") + "/"
    public_url = f"{media_url}{rel_path}"

    if not out_file.is_file() or force:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        # Clean stale covers for this publication pk
        for old in out_file.parent.glob(f"pub_{pub.pk}_*.png"):
            if old != out_file:
                try:
                    old.unlink()
                except OSError:
                    pass

        img = Image.new("RGB", (WIDTH, HEIGHT), palette["bg"])
        draw = ImageDraw.Draw(img)

        # Subtle inner card frame & left crimson accent bar
        draw.rounded_rectangle((44, 40, WIDTH - 44, HEIGHT - 40), radius=18, fill=palette["panel"])
        draw.rectangle((44, 40, 58, HEIGHT - 40), fill=palette["accent"])

        font_badge = _load_font(22, bold=True)
        font_title = _load_font(50 if len(title) <= 65 else 42, bold=True)
        font_sub = _load_font(26, bold=False)
        font_brand = _load_font(24, bold=True)

        # Rubric badge pill
        badge_text = rubric.upper()[:36]
        bb = draw.textbbox((0, 0), badge_text, font=font_badge)
        bw = (bb[2] - bb[0]) + 32
        bh = (bb[3] - bb[1]) + 18
        bx, by = 96, 78
        draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=8, fill=palette["badge_bg"])
        draw.text((bx + 16, by + 7), badge_text, font=font_badge, fill=palette["badge_fg"])

        # Wrapped title
        max_text_w = WIDTH - 192
        title_lines = _wrap_lines(draw, title, font_title, max_text_w, max_lines=4)
        cur_y = by + bh + 34
        line_step = 62 if len(title) <= 65 else 52
        for line in title_lines:
            draw.text((96, cur_y), line, font=font_title, fill=palette["title"])
            cur_y += line_step

        # Optional subtitle
        if subtitle and cur_y < HEIGHT - 175:
            cur_y += 14
            for sline in _wrap_lines(draw, subtitle, font_sub, max_text_w, max_lines=2):
                draw.text((96, cur_y), sline, font=font_sub, fill=palette["subtitle"])
                cur_y += 34

        # Bottom brand bar
        footer_y = HEIGHT - 96
        draw.line((96, footer_y - 16, WIDTH - 96, footer_y - 16), fill=palette["accent"], width=2)
        draw.text((96, footer_y), brand.upper(), font=font_brand, fill=palette["brand"])

        img.save(out_file, format="PNG", optimize=True)

    if getattr(pub, "og_image_path", "") != public_url:
        pub.og_image_path = public_url
        type(pub).objects.filter(pk=pub.pk).update(og_image_path=public_url)

    return public_url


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
    # Support both normalized 0..1 coordinates and Filer pixel coordinates ("px,py").
    fx = vx if (0.0 <= vx <= 1.0 and 0.0 <= vy <= 1.0 and ("." in left_s or "." in top_s)) else (vx / w)
    fy = vy if (0.0 <= vx <= 1.0 and 0.0 <= vy <= 1.0 and ("." in left_s or "." in top_s)) else (vy / h)
    return max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))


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
                    # Upper-middle portrait bias so head & eyes are never cropped off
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
