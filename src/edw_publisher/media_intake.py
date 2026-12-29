"""Zero-coupling media intake sandbox, magic-byte sniffing, and filename hygiene.

Pure Python stdlib module (no Django imports) shared between:
- ``edw_publisher.mcp_ext`` (client-side ``EDW_MCP_UPLOAD_ROOTS`` sandbox, ``O_NOFOLLOW``
  descriptor opening, streaming ``client_sha256``, and filename cleanup for ``.dsh-im``
  and ``.dsh-uploads`` buffers);
- ``edw_publisher.views.api`` (server-side magic-byte & OOXML container verification
  and size enforcement on ``POST /api/publisher/mcp/media/attach/``).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

MAX_IMAGE_FILE_BYTES = 20 * 1024 * 1024  # 20 MiB
MAX_VIDEO_BYTES = 50 * 1024 * 1024  # 50 MiB
STREAM_CHUNK_BYTES = 64 * 1024  # 64 KiB

TEXT_LIKE_EXTENSIONS = frozenset({"txt", "md", "markdown", "csv", "tsv", "log"})
DANGEROUS_EXTENSIONS = frozenset({
    "html", "htm", "xhtml", "svg", "svgz", "xml", "js", "mjs", "cjs",
    "php", "phtml", "py", "sh", "bash", "zsh", "exe", "dll", "so", "dylib",
    "bat", "cmd", "ps1", "jar", "war",
})

HEIC_AVIF_BRANDS = frozenset({
    b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1", b"avic", b"avif", b"avis",
})

FORMAT_ALLOWED_EXTS: dict[str, tuple[str, ...]] = {
    "jpeg": ("jpg", "jpeg"),
    "png": ("png",),
    "webp": ("webp",),
    "gif": ("gif",),
    "mp4": ("mp4", "m4v", "mov"),
    "webm": ("webm",),
    "pdf": ("pdf",),
    "rtf": ("rtf",),
    "docx": ("docx",),
    "xlsx": ("xlsx",),
    "pptx": ("pptx",),
    "odt": ("odt",),
}

_BATCH_PREFIX_RE = re.compile(r"^\d{2}-(?=\S)")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ASCII_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")
_CYRILLIC_TRANSLIT_MAP = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "u",
})


class MediaIntakeError(ValueError):
    """Base error for media validation or sandbox rejection."""


class MediaAccessDeniedError(MediaIntakeError):
    """Raised when ``source_path`` violates ``EDW_MCP_UPLOAD_ROOTS`` or symlink policy."""


class MediaValidationError(MediaIntakeError):
    """Raised when file signature, container structure, extension, or size is invalid."""


@dataclass
class PreparedMediaUpload:
    """Validated open file handle ready for streaming ``multipart/form-data`` upload."""

    fp: BinaryIO
    filename: str
    size: int
    kind: str
    mime_type: str
    media_format: str
    client_sha256: str
    resolved_path: Path

    def __enter__(self) -> "PreparedMediaUpload":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.fp.close()
        except Exception:
            pass


def extract_clean_basename(raw_name: str, *, strip_batch_prefix: bool = False) -> str:
    """Return a clean basename without path separators, control chars, or technical prefixes."""
    cleaned = _CTRL_CHARS_RE.sub("", (raw_name or "").strip())
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1].strip().lstrip(".")
    if strip_batch_prefix:
        cleaned = _BATCH_PREFIX_RE.sub("", cleaned).lstrip(".")
    return cleaned or "attachment"


def sanitize_filename_for_format(
    raw_name: str,
    detected_format: str,
    default_ext: str,
    *,
    strip_batch_prefix: bool = False,
) -> str:
    """Normalize filename and guarantee its extension matches the verified binary format."""
    base = extract_clean_basename(raw_name, strip_batch_prefix=strip_batch_prefix)
    allowed_exts = FORMAT_ALLOWED_EXTS.get(detected_format, (default_ext,))
    if "." in base:
        stem, ext = base.rsplit(".", 1)
        stem = stem.strip() or "attachment"
        ext_low = ext.lower().strip()
        if ext_low in allowed_exts:
            return f"{stem}.{ext_low}"
        return f"{stem}.{default_ext}"
    return f"{base}.{default_ext}"


def storage_safe_ascii_filename(filename: str) -> str:
    """Transliterate Cyrillic stems to clean ASCII slugs so ``django-filer`` never produces ``/.ext`` dotfiles."""
    base = extract_clean_basename(filename, strip_batch_prefix=False)
    if "." in base:
        stem, ext = base.rsplit(".", 1)
        ext_clean = re.sub(r"[^a-z0-9]+", "", ext.lower()) or "bin"
    else:
        stem, ext_clean = base, "bin"

    translit = stem.lower().translate(_CYRILLIC_TRANSLIT_MAP)
    translit = translit.replace(" ", "-").replace(".", "-")
    ascii_stem = _ASCII_SLUG_CLEAN_RE.sub("-", translit)
    ascii_stem = _MULTI_DASH_RE.sub("-", ascii_stem).strip("-_") or "attachment"
    return f"{ascii_stem[:110]}.{ext_clean}"


def _inspect_zip_office_container(zip_source: Any) -> dict[str, str]:
    if zip_source is None:
        raise MediaValidationError(
            "Не удалось проверить структуру контейнера Office Open XML (отсутствует поток чтения)."
        )
    if isinstance(zip_source, (bytes, bytearray, memoryview)):
        stream: Any = io.BytesIO(zip_source)
        restore_pos: int | None = None
    else:
        stream = zip_source
        restore_pos = stream.tell() if hasattr(stream, "tell") else 0

    try:
        if restore_pos is not None and hasattr(stream, "seek"):
            stream.seek(0)
        try:
            with zipfile.ZipFile(stream, "r") as zf:
                infos = zf.infolist()
                if not infos or len(infos) > 10_000:
                    raise MediaValidationError("Некорректное число записей в ZIP-контейнере документа.")
                names = {info.filename for info in infos}
                lower_names = [n.lower() for n in names]
                if any(n.endswith("vbaproject.bin") for n in lower_names):
                    raise MediaValidationError(
                        "Документы Office с макросами VBA (.docm/.xlsm/.pptm) запрещены политикой безопасности."
                    )
                if "[Content_Types].xml" in names:
                    if "word/document.xml" in names or any(n.startswith("word/") for n in names):
                        return {
                            "kind": "file",
                            "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            "format": "docx",
                            "ext": "docx",
                        }
                    if "xl/workbook.xml" in names or any(n.startswith("xl/") for n in names):
                        return {
                            "kind": "file",
                            "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            "format": "xlsx",
                            "ext": "xlsx",
                        }
                    if "ppt/presentation.xml" in names or any(n.startswith("ppt/") for n in names):
                        return {
                            "kind": "file",
                            "mime": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                            "format": "pptx",
                            "ext": "pptx",
                        }
                    raise MediaValidationError(
                        "ZIP-контейнер с [Content_Types].xml не распознан как DOCX, XLSX или PPTX."
                    )
                if "mimetype" in names and "content.xml" in names:
                    mime_raw = zf.read("mimetype")[:128]
                    if b"application/vnd.oasis.opendocument.text" in mime_raw:
                        return {
                            "kind": "file",
                            "mime": "application/vnd.oasis.opendocument.text",
                            "format": "odt",
                            "ext": "odt",
                        }
                raise MediaValidationError(
                    "Произвольные ZIP-архивы не разрешены для прямой загрузки — поддерживаются PDF, DOCX, XLSX, PPTX, ODT, RTF."
                )
        except zipfile.BadZipFile as exc:
            raise MediaValidationError("Повреждённый контейнер документа (BadZipFile).") from exc
    finally:
        if restore_pos is not None and hasattr(stream, "seek"):
            stream.seek(restore_pos)


def sniff_and_validate_media(
    head: bytes,
    size: int,
    *,
    filename: str = "",
    requested_kind: str = "",
    zip_source: Any = None,
) -> dict[str, str]:
    """Verify binary signature (Magic Bytes), container safety, extension policy, and size limits."""
    if size <= 0 or not head:
        raise MediaValidationError("Файл пуст (0 байт).")

    clean_base = extract_clean_basename(filename, strip_batch_prefix=False)
    ext = clean_base.rsplit(".", 1)[-1].lower() if "." in clean_base else ""
    if ext in TEXT_LIKE_EXTENSIONS:
        raise MediaValidationError(
            f"Загрузка текстовых файлов (.{ext}) в django-filer запрещена (ADR-03). "
            "Прочитайте документ текстовым инструментом (read_document) и перенесите согласованный текст "
            "или цитату в контент-блоки публикации."
        )
    if ext in DANGEROUS_EXTENSIONS:
        raise MediaValidationError(
            f"Загрузка исполняемых, скриптовых и разметочных файлов (.{ext}) запрещена политикой безопасности."
        )

    detected: dict[str, str] | None = None
    if head.startswith(b"\xff\xd8\xff"):
        detected = {"kind": "image", "mime": "image/jpeg", "format": "jpeg", "ext": "jpg"}
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = {"kind": "image", "mime": "image/png", "format": "png", "ext": "png"}
    elif len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        detected = {"kind": "image", "mime": "image/webp", "format": "webp", "ext": "webp"}
    elif head.startswith((b"GIF87a", b"GIF89a")):
        detected = {"kind": "image", "mime": "image/gif", "format": "gif", "ext": "gif"}
    elif len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12].lower()
        if brand in HEIC_AVIF_BRANDS:
            raise MediaValidationError(
                "Форматы HEIC/AVIF не поддерживаются для прямой публикации — используйте JPEG, PNG или WebP."
            )
        detected = {"kind": "video", "mime": "video/mp4", "format": "mp4", "ext": "mp4"}
    elif head.startswith(b"\x1a\x45\xdf\xa3"):
        detected = {"kind": "video", "mime": "video/webm", "format": "webm", "ext": "webm"}
    elif head.startswith(b"%PDF-"):
        detected = {"kind": "file", "mime": "application/pdf", "format": "pdf", "ext": "pdf"}
    elif head.startswith(b"{\\rtf"):
        detected = {"kind": "file", "mime": "application/rtf", "format": "rtf", "ext": "rtf"}
    elif head.startswith(b"PK\x03\x04"):
        detected = _inspect_zip_office_container(zip_source)

    if detected is None:
        raise MediaValidationError(
            "Неподдерживаемый или небезопасный формат файла (проверка Magic Bytes не пройдена). "
            "Разрешены: JPEG, PNG, WebP, GIF (до 20 МБ); PDF, DOCX, XLSX, PPTX, ODT, RTF (до 20 МБ); "
            "MP4, WebM (до 50 МБ)."
        )

    max_bytes = MAX_VIDEO_BYTES if detected["kind"] == "video" else MAX_IMAGE_FILE_BYTES
    if size > max_bytes:
        raise MediaValidationError(
            f"Размер файла превышает лимит {max_bytes // (1024 * 1024)} МБ."
        )

    req_k = (requested_kind or "").strip().lower()
    if req_k and req_k != detected["kind"]:
        raise MediaValidationError(
            f"Указанный kind='{req_k}' не совпадает с фактической сигнатурой файла "
            f"(определён '{detected['kind']}', {detected['mime']})."
        )
    return detected


def _parse_configured_root_entries(allowed_roots: list[str] | str | None = None) -> list[str]:
    if allowed_roots is None:
        raw = os.environ.get("EDW_MCP_UPLOAD_ROOTS", "")
        entries = [part.strip() for part in raw.split(os.pathsep) if part.strip()]
    elif isinstance(allowed_roots, str):
        entries = [part.strip() for part in allowed_roots.split(os.pathsep) if part.strip()]
    else:
        entries = [str(part).strip() for part in allowed_roots if str(part).strip()]

    if not entries:
        raise MediaAccessDeniedError(
            "Загрузка через source_path отключена (fail-closed): не задана переменная окружения EDW_MCP_UPLOAD_ROOTS."
        )
    for entry in entries:
        if not os.path.isabs(entry):
            raise MediaAccessDeniedError(
                f"Некорректный корень в EDW_MCP_UPLOAD_ROOTS (требуется абсолютный путь): '{entry}'."
            )
    return entries


def _lookup_manifest_original_name(resolved_file: Path, root_real: Path) -> str:
    """Recover original human filename from a sibling ``manifest.json`` if present.

    Compatible with ``.dsh-uploads/<sessionId>/manifest.json`` (list of
    ``{"name": ..., "storageName": ...}``) without coupling to any external plugin.
    """
    parent = resolved_file.parent
    if parent != root_real and not parent.is_relative_to(root_real):
        return ""
    manifest_path = parent / "manifest.json"
    try:
        st = os.lstat(manifest_path)
    except OSError:
        return ""
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > 512 * 1024:
        return ""
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if not isinstance(raw, list):
        return ""
    target_storage = resolved_file.name
    for item in raw:
        if isinstance(item, dict) and item.get("storageName") == target_storage:
            orig = str(item.get("name") or "").strip()
            if orig:
                return orig
    return ""


def open_sandboxed_upload_source(
    source_path: str,
    *,
    requested_kind: str = "",
    explicit_filename: str = "",
    allowed_roots: list[str] | str | None = None,
    base_dir: str | Path | None = None,
) -> PreparedMediaUpload:
    """Open and validate a local file strictly inside ``EDW_MCP_UPLOAD_ROOTS`` without TOCTOU."""
    root_entries = _parse_configured_root_entries(allowed_roots)

    raw_src = (source_path or "").strip()
    if raw_src.startswith("@"):
        raw_src = raw_src[1:].strip()
    if not raw_src or "\x00" in raw_src:
        raise MediaValidationError("Параметр 'source_path' пуст или содержит недопустимые символы.")

    effective_base = Path(
        base_dir
        or os.environ.get("EDW_MCP_UPLOAD_BASE_DIR")
        or os.getcwd()
    )
    cand_input = Path(raw_src) if os.path.isabs(raw_src) else (effective_base / raw_src)
    cand_abs = Path(os.path.abspath(str(cand_input)))

    matched_root_real: Path | None = None
    matched_rel_parts: tuple[str, ...] | None = None

    for entry in root_entries:
        root_lexical = Path(os.path.abspath(entry))
        try:
            root_real = Path(entry).resolve(strict=True)
        except OSError:
            continue
        if not root_real.is_dir():
            continue
        if cand_abs.is_relative_to(root_lexical):
            rel_parts = cand_abs.relative_to(root_lexical).parts
        elif cand_abs.is_relative_to(root_real):
            rel_parts = cand_abs.relative_to(root_real).parts
        else:
            continue
        if not rel_parts or any(p in ("", ".", "..") for p in rel_parts):
            continue
        matched_root_real = root_real
        matched_rel_parts = rel_parts
        break

    if matched_root_real is None or matched_rel_parts is None:
        raise MediaAccessDeniedError(
            "Доступ запрещён: указанный 'source_path' находится вне разрешённых директорий EDW_MCP_UPLOAD_ROOTS."
        )

    cur = matched_root_real
    last_stat: os.stat_result | None = None
    for part in matched_rel_parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError as exc:
            raise MediaValidationError(f"Файл не найден по пути '{source_path}'.") from exc
        except OSError as exc:
            raise MediaAccessDeniedError(f"Ошибка доступа к пути '{source_path}': {exc}") from exc
        if stat.S_ISLNK(st.st_mode):
            raise MediaAccessDeniedError(
                "Доступ запрещён: символические ссылки внутри EDW_MCP_UPLOAD_ROOTS не допускаются."
            )
        last_stat = st

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cur, open_flags)
    except OSError as exc:
        raise MediaAccessDeniedError(f"Не удалось безопасно открыть файл '{source_path}': {exc}") from exc

    fp: BinaryIO | None = None
    try:
        fd_stat = os.fstat(fd)
        if not stat.S_ISREG(fd_stat.st_mode):
            raise MediaAccessDeniedError("Доступ запрещён: 'source_path' должен указывать на обычный файл.")
        if last_stat is not None and (fd_stat.st_dev, fd_stat.st_ino) != (last_stat.st_dev, last_stat.st_ino):
            raise MediaAccessDeniedError("Обнаружена подмена дескриптора файла (TOCTOU).")

        fp = os.fdopen(fd, "rb")
    except Exception:
        if fp is not None:
            fp.close()
        else:
            os.close(fd)
        raise

    try:
        file_size = int(fd_stat.st_size)
        manifest_orig = "" if explicit_filename.strip() else _lookup_manifest_original_name(cur, matched_root_real)
        candidate_name = explicit_filename.strip() or manifest_orig or cur.name

        head = fp.read(64)
        fp.seek(0)
        detected = sniff_and_validate_media(
            head,
            file_size,
            filename=candidate_name,
            requested_kind=requested_kind,
            zip_source=fp,
        )

        fp.seek(0)
        hasher = hashlib.sha256()
        total_read = 0
        while True:
            chunk = fp.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > (MAX_VIDEO_BYTES if detected["kind"] == "video" else MAX_IMAGE_FILE_BYTES):
                raise MediaValidationError("Файл изменил размер во время чтения и превысил допустимый лимит.")
            hasher.update(chunk)
        fp.seek(0)

        clean_filename = sanitize_filename_for_format(
            candidate_name,
            detected["format"],
            detected["ext"],
            strip_batch_prefix=not bool(explicit_filename.strip() or manifest_orig),
        )
        return PreparedMediaUpload(
            fp=fp,
            filename=clean_filename,
            size=total_read,
            kind=detected["kind"],
            mime_type=detected["mime"],
            media_format=detected["format"],
            client_sha256=hasher.hexdigest(),
            resolved_path=cur,
        )
    except Exception:
        fp.close()
        raise
