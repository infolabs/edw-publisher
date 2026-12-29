"""Unit tests for Zero-Coupling ``media_intake`` sandbox, magic bytes, and streaming multipart."""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import threading
import zipfile
from pathlib import Path

import pytest

from edw_publisher.media_intake import (
    MediaAccessDeniedError,
    MediaValidationError,
    open_sandboxed_upload_source,
    sniff_and_validate_media,
    storage_safe_ascii_filename,
)


def test_storage_safe_ascii_filename_prevents_filer_dotfiles():
    assert storage_safe_ascii_filename("регламент.docx") == "reglament.docx"
    assert storage_safe_ascii_filename("Положение о конкурсе 2027.pdf") == "polozhenie-o-konkurse-2027.pdf"
    assert storage_safe_ascii_filename("漢字.pdf") == "attachment.pdf"
    assert storage_safe_ascii_filename("dog-friend_01.webp") == "dog-friend_01.webp"


def _make_docx_bytes(*, with_vba_macro: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types></Types>')
        zf.writestr("word/document.xml", "<w:document><w:body/></w:document>")
        if with_vba_macro:
            zf.writestr("word/vbaProject.bin", b"\xd0\xcf\x11\xe0macro")
    return buf.getvalue()


def test_fail_closed_when_upload_roots_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("EDW_MCP_UPLOAD_ROOTS", raising=False)
    sample = tmp_path / "doc.pdf"
    sample.write_bytes(b"%PDF-1.7\n%%EOF\n")

    with pytest.raises(MediaAccessDeniedError, match="EDW_MCP_UPLOAD_ROOTS"):
        open_sandboxed_upload_source(str(sample))


def test_sandbox_blocks_outside_root_traversal_and_symlinks(tmp_path: Path):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    secret_pdf = outside / "secret.pdf"
    secret_pdf.write_bytes(b"%PDF-1.7\nsecret\n%%EOF\n")

    # 1. Direct outside path rejected
    with pytest.raises(MediaAccessDeniedError, match="вне разрешённых"):
        open_sandboxed_upload_source(str(secret_pdf), allowed_roots=[str(allowed)])

    # 2. ../ traversal rejected
    with pytest.raises(MediaAccessDeniedError, match="вне разрешённых"):
        open_sandboxed_upload_source("../outside/secret.pdf", allowed_roots=[str(allowed)], base_dir=allowed)

    # 3. Symlink file inside allowed root rejected
    sym_file = allowed / "link.pdf"
    sym_file.symlink_to(secret_pdf)
    with pytest.raises(MediaAccessDeniedError, match="символические ссылки"):
        open_sandboxed_upload_source(str(sym_file), allowed_roots=[str(allowed)])

    # 4. Symlink intermediate directory inside allowed root rejected
    sym_dir = allowed / "sub"
    sym_dir.symlink_to(outside)
    with pytest.raises(MediaAccessDeniedError, match="символические ссылки"):
        open_sandboxed_upload_source(str(sym_dir / "secret.pdf"), allowed_roots=[str(allowed)])


def test_txt_and_vba_macros_and_fake_signatures_rejected(tmp_path: Path):
    allowed = tmp_path / "chat_buf"
    allowed.mkdir()

    # 1. .txt rejected per ADR-03 with read_document guidance
    txt_file = allowed / "01-документ 4.txt"
    txt_file.write_text("Проект пресс-релиза", encoding="utf-8")
    with pytest.raises(MediaValidationError, match="ADR-03"):
        open_sandboxed_upload_source(str(txt_file), allowed_roots=[str(allowed)])

    # 2. Plain text disguised as .pdf rejected by magic bytes
    fake_pdf = allowed / "spoof.pdf"
    fake_pdf.write_text("not really a pdf", encoding="utf-8")
    with pytest.raises(MediaValidationError, match="Magic Bytes"):
        open_sandboxed_upload_source(str(fake_pdf), allowed_roots=[str(allowed)])

    # 3. Macro-enabled OOXML disguised as .docx rejected
    macro_docx = allowed / "report.docx"
    macro_docx.write_bytes(_make_docx_bytes(with_vba_macro=True))
    with pytest.raises(MediaValidationError, match="VBA"):
        open_sandboxed_upload_source(str(macro_docx), allowed_roots=[str(allowed)])

    # 4. Clean DOCX passes
    clean_docx = allowed / "02-Отчёт за год.docx"
    raw_docx = _make_docx_bytes(with_vba_macro=False)
    clean_docx.write_bytes(raw_docx)
    with open_sandboxed_upload_source(str(clean_docx), allowed_roots=[str(allowed)]) as prep:
        assert prep.kind == "file"
        assert prep.media_format == "docx"
        assert prep.filename == "Отчёт за год.docx"
        assert prep.client_sha256 == hashlib.sha256(raw_docx).hexdigest()


def test_dsh_im_batch_prefix_and_dsh_uploads_manifest_recovery(tmp_path: Path):
    im_root = tmp_path / "dsh_im_chat"
    up_root = tmp_path / "dsh_uploads_sess"
    nonexistent_root = tmp_path / "not_created_yet"
    im_root.mkdir()
    up_root.mkdir()

    roots = os.pathsep.join([str(nonexistent_root), str(im_root), str(up_root)])

    # 1. .dsh-im batch prefix stripped + mismatched extension corrected to actual WebP magic bytes
    webp_bytes = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
    im_photo = im_root / "01-image-1.jpg"
    im_photo.write_bytes(webp_bytes)
    with open_sandboxed_upload_source(str(im_photo), allowed_roots=roots) as prep_im:
        assert prep_im.kind == "image"
        assert prep_im.filename == "image-1.webp"
        assert prep_im.size == len(webp_bytes)
        assert prep_im.client_sha256 == hashlib.sha256(webp_bytes).hexdigest()

    # 2. @.dsh-uploads/<sid>/<storageName> recovers original Cyrillic filename from manifest.json
    pdf_bytes = b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"
    stored_pdf = up_root / "1798560000-a1b2c3.pdf"
    stored_pdf.write_bytes(pdf_bytes)
    (up_root / "manifest.json").write_text(
        json.dumps([{"name": "Положение о конкурсе 2027.pdf", "storageName": "1798560000-a1b2c3.pdf"}]),
        encoding="utf-8",
    )
    rel_chip = f"@{up_root.name}/1798560000-a1b2c3.pdf"
    with open_sandboxed_upload_source(rel_chip, allowed_roots=roots, base_dir=tmp_path) as prep_up:
        assert prep_up.kind == "file"
        assert prep_up.filename == "Положение о конкурсе 2027.pdf"
        assert prep_up.client_sha256 == hashlib.sha256(pdf_bytes).hexdigest()


def test_size_limits_20mb_image_vs_50mb_video():
    mp4_head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    # 35 MiB MP4 is allowed (exceeds Django's 28 MB JSON memory limit, within 50 MiB video limit)
    res_vid = sniff_and_validate_media(mp4_head, 35 * 1024 * 1024, filename="clip.mp4")
    assert res_vid["kind"] == "video"

    # 51 MiB MP4 is rejected
    with pytest.raises(MediaValidationError, match="50 МБ"):
        sniff_and_validate_media(mp4_head, 51 * 1024 * 1024, filename="clip.mp4")

    # 21 MiB PNG is rejected
    png_head = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    with pytest.raises(MediaValidationError, match="20 МБ"):
        sniff_and_validate_media(png_head, 21 * 1024 * 1024, filename="huge.png")


def test_stdlib_http_multipart_streaming_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from edw_publisher.mcp_ext import register_extension

    allowed = tmp_path / "uploads"
    allowed.mkdir()
    mp4_payload = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"V" * 150_000)
    vid_path = allowed / "03-городской-репортаж.mp4"
    vid_path.write_bytes(mp4_payload)

    received: dict[str, object] = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            received["path"] = self.path
            received["content_type"] = self.headers.get("Content-Type", "")
            received["auth"] = self.headers.get("Authorization", "")
            received["body_len"] = len(raw_body)
            received["has_binary_mp4"] = mp4_payload in raw_body
            received["has_cyrillic_name"] = "городской-репортаж.mp4".encode("utf-8") in raw_body
            resp = json.dumps({
                "ok": True,
                "status": "uploaded",
                "reused": False,
                "file_id": 9001,
                "kind": "video",
                "filename": "городской-репортаж.mp4",
                "size": len(mp4_payload),
                "sha1": hashlib.sha1(mp4_payload).hexdigest(),
                "client_sha256": hashlib.sha256(mp4_payload).hexdigest(),
                "subject_location": "",
                "url": "https://ob.infolabs.ru/media/filer_public/report.mp4",
            }).encode("utf-8")
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, fmt, *args):
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.handle_request, daemon=True)
    t.start()

    class _Client:
        base_url = f"http://127.0.0.1:{port}"
        timeout = 10
        _ssl_ctx = None

        def _auth_header(self):
            return "Basic dGVzdDp0ZXN0"

    class _Srv:
        def __init__(self):
            self.tools = {}

        def register_tool(self, spec):
            self.tools[spec.name] = spec

        def register_resource(self, rspec):
            pass

    monkeypatch.setenv("EDW_MCP_UPLOAD_ROOTS", str(allowed))
    monkeypatch.setenv("EDW_MCP_DEFAULT_MEDIA_FOLDER", "Редакция MAX")

    srv = _Srv()
    register_extension(srv, client=_Client())
    res = srv.tools["publisher_attach_media"].handler({
        "source_path": str(vid_path),
        "title": "Репортаж",
    })
    t.join(timeout=5)
    httpd.server_close()

    assert res.is_error is False
    assert res.structured_content["file_id"] == 9001
    assert res.structured_content["kind"] == "video"
    assert received["path"] == "/api/publisher/mcp/media/attach/"
    assert str(received["content_type"]).startswith("multipart/form-data; boundary=")
    assert received["auth"] == "Basic dGVzdDp0ZXN0"
    assert received["has_binary_mp4"] is True
    assert received["has_cyrillic_name"] is True
