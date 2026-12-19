# -*- coding: utf-8 -*-
"""文件上传安全回归：类型/文件头/结构校验、数据库 BLOB、ID 引用。"""
from __future__ import annotations

import io
import zipfile

import pytest
from PIL import Image

from dao import base as db
from services import file_store
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, register_and_activate, username,
)


@pytest.fixture(scope="module", autouse=True)
def _db_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{exc}")


def _image_bytes(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (120, 150, 180)).save(buf, format=fmt)
    return buf.getvalue()


def _blank_pdf() -> bytes:
    from pypdf import PdfWriter

    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=100, height=100)
    w.write(buf)
    return buf.getvalue()


def _docx_bytes() -> bytes:
    from docx import Document

    buf = io.BytesIO()
    d = Document()
    d.add_paragraph("hello")
    d.save(buf)
    return buf.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    buf = io.BytesIO()
    wb = Workbook()
    wb.active.append(["a", "b"])
    wb.save(buf)
    return buf.getvalue()


def test_valid_document_and_image_types_store_in_database():
    cases = {
        "a.txt": b"hello", "a.md": b"# title", "a.csv": b"a,b\n1,2\n",
        "a.json": b'{"ok": true}', "a.pdf": _blank_pdf(),
        "a.docx": _docx_bytes(), "a.xlsx": _xlsx_bytes(),
        "a.png": _image_bytes("PNG"), "a.jpg": _image_bytes("JPEG"),
        "a.webp": _image_bytes("WEBP"), "a.bmp": _image_bytes("BMP"),
    }
    stored: list[str] = []
    try:
        for name, data in cases.items():
            meta = file_store.store_bytes(data, purpose="attachment", filename=name)
            stored.append(meta["file_id"])
            assert meta["file_id"].startswith("fil-")
            assert file_store.read_all(meta["file_id"], purpose="attachment") == data
    finally:
        for fid in stored:
            file_store.delete_file(fid)


@pytest.mark.parametrize("filename,data", [
    ("shell.php", b"<?php echo 1;"),
    ("shell.jsp", b"<% out.print(1); %>"),
    ("x.html", b"<html><script>alert(1)</script></html>"),
    ("x.svg", b"<svg onload=alert(1)></svg>"),
    ("x.sh", b"#!/bin/sh\nid\n"),
    ("fake.pdf", b"%PDF-1.4\nnot really a pdf"),
    ("fake.jpg", b"\xff\xd8\xff" + b"garbage" * 20),
    ("fake.webp", b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 20),
    ("bad.json", b"{not json"),
    ("x.html.txt", b"<script>alert(1)</script>"),
])
def test_disguised_or_active_files_rejected(filename, data):
    with pytest.raises(file_store.FileValidationError):
        file_store.store_bytes(data, purpose="attachment", filename=filename)


def test_double_extension_macro_zipbomb_and_path_names():
    pdf = _blank_pdf()
    with pytest.raises(file_store.FileValidationError):
        file_store.store_bytes(pdf, purpose="attachment", filename="evil.php.pdf")

    # 带宏的 docx
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"macro")
    with pytest.raises(file_store.FileValidationError):
        file_store.store_bytes(buf.getvalue(), purpose="attachment", filename="macro.docx")

    # ZIP 炸弹：高压缩比的大体积成员
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/media/big.bin", b"0" * (2 * 1024 * 1024))
    with pytest.raises(file_store.FileValidationError):
        file_store.store_bytes(buf.getvalue(), purpose="attachment", filename="bomb.docx")

    # 路径字符只进入展示名，不成为存储路径
    meta = file_store.store_bytes(b"hello", purpose="attachment", filename="../../etc/readme.txt")
    try:
        assert meta["filename"] == "readme.txt"
        assert "/" not in meta["filename"] and ".." not in meta["filename"]
        assert file_store.read_all(meta["file_id"], purpose="attachment") == b"hello"
    finally:
        file_store.delete_file(meta["file_id"])


def test_large_file_is_chunked_in_database():
    data = (b"0CHANGE_ME789abcdef" * 80_000)  # > 1 MB
    meta = file_store.store_bytes(data, purpose="attachment", filename="big.txt")
    try:
        assert meta["bytes"] == len(data)
        assert meta["chunk_count"] >= 2
        assert file_store.read_all(meta["file_id"], purpose="attachment") == data
        # 数据库只记录登记信息，不含文件系统路径
        row = db.query_one("SELECT * FROM jac_file WHERE file_id=%s", (meta["file_id"],))
        assert row and "stored_path" not in row
    finally:
        file_store.delete_file(meta["file_id"])


def test_http_upload_is_id_based_and_path_download_is_gone(server_module):
    app = server_module.app
    c = SignedTestClient(app)
    name = username("filehttp")
    try:
        r = register_and_activate(c, name)
        assert r.status_code == 200, r.text
        res = c.post(
            "/api/v1/attachments",
            data={"thread_id": "pytest-file-sec"},
            files={"files": ("note.txt", b"hello via http", "text/plain")},
        )
        assert res.status_code == 200, res.text
        body = res.json()["data"]
        assert body["accepted"] == 1
        aid = body["items"][0]["attachmentId"]
        got = c.get(f"/api/v1/attachments/{aid}/content?download=1")
        assert got.status_code == 200
        assert got.content == b"hello via http"
        assert got.headers.get("x-content-type-options") == "nosniff"
        assert "attachment" in got.headers.get("content-disposition", "")

        bad = c.post(
            "/api/v1/attachments",
            data={"thread_id": "pytest-file-sec"},
            files={"files": ("shell.php", b"<?php echo 1;", "application/x-php")},
        )
        assert bad.status_code == 200
        assert bad.json()["data"]["accepted"] == 0
        assert bad.json()["data"]["rejected"]

        gone = c.get("/download", params={"path": "../../etc/passwd"})
        assert gone.status_code == 410
        c.delete(f"/api/v1/attachments/{aid}")
    finally:
        cleanup_user(name)
        c.close()


def test_report_live_file_uses_registered_file_id(server_module):
    app = server_module.app
    c = SignedTestClient(app)
    name = username("file_report")
    try:
        r = register_and_activate(c, name)
        assert r.status_code == 200, r.text
        meta = file_store.store_bytes(b"# Report\nhello", purpose="report", filename="r.md")
        try:
            resp = c.get(f"/api/v1/files/{meta['file_id']}")
            assert resp.status_code == 200
            assert resp.content == b"# Report\nhello"
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert "attachment" in resp.headers.get("content-disposition", "")
            # 任何客户端擅自传入文件名/路径都不会被接受为寻址参数
            bad = c.get("/api/v1/files/not-a-real-file-id")
            assert bad.status_code == 404
        finally:
            file_store.delete_file(meta["file_id"])
    finally:
        cleanup_user(name)
        c.close()


def test_kb_upload_stores_bytes_in_database_and_rejects_active_types(server_module):
    app = server_module.app
    c = SignedTestClient(app)
    name = username("kb_http")
    try:
        r = register_and_activate(c, name)
        assert r.status_code == 200, r.text
        content = "# 工艺说明\n\n参数正常".encode("utf-8")
        res = c.post(
            "/api/v1/kb/upload",
            data={"title": "文件安全测试", "category": "工艺规范", "version": "v1"},
            files={"file": ("工艺.md", content, "text/markdown")},
        )
        assert res.status_code == 200, res.text
        doc_id = res.json()["data"]["docId"]
        got = c.get(f"/api/v1/kb/documents/{doc_id}/download")
        assert got.status_code == 200
        assert got.content == content
        assert "attachment" in got.headers.get("content-disposition", "")
        assert got.headers.get("x-content-type-options") == "nosniff"

        bad = c.post(
            "/api/v1/kb/upload",
            data={"title": "bad", "category": "工艺规范"},
            files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")},
        )
        assert bad.status_code in (400, 422)
        c.delete(f"/api/v1/kb/documents/{doc_id}")
    finally:
        cleanup_user(name)
        c.close()


def test_report_download_by_report_id_has_no_paths(server_module):
    from services import report as report_service

    app = server_module.app
    c = SignedTestClient(app)
    name = username("report_id")
    rid = 0
    fid = ""
    try:
        r = register_and_activate(c, name)
        assert r.status_code == 200, r.text
        meta = file_store.store_bytes(b"# Report\n\nsafe", purpose="report", filename="r.md")
        fid = meta["file_id"]
        rid = report_service.save_report("pytest-report", "安全报告", fid, size=meta["bytes"])
        resp = c.get(f"/api/v1/reports/{rid}/download?fmt=md")
        assert resp.status_code == 200
        assert resp.content == b"# Report\n\nsafe"
        assert resp.headers.get("x-content-type-options") == "nosniff"
        item = report_service.list_reports(thread_id="pytest-report")["items"][0]
        assert "mdPath" not in item and "htmlPath" not in item
        assert item["fileId"] == fid
    finally:
        if rid:
            db.execute("DELETE FROM jac_report WHERE id=%s", (rid,))
        if fid:
            file_store.delete_file(fid)
        cleanup_user(name)
        c.close()
