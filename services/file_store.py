# -*- coding: utf-8 -*-
"""services.file_store —— 上传校验、数据库 BLOB 存储与文件登记。

所有持久化文件内容只存在 ``jac_file_chunk``，``jac_file`` 是唯一的允许引用
白名单。客户端永远只拿服务端生成的 ``file_id``，不接受文件路径。

上传先写入仅当前进程可读的临时文件完成完整校验，通过后才写入数据库；
任何失败路径都会删除临时文件。
"""
from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from core import attachment_runtime as rt
from dao import base as dao_base

logger = logging.getLogger("jac_s800.file_store")

CHUNK_SIZE = 512 * 1024
FILE_PREFIX = "fil-"
MAX_IMAGE_PIXELS = 40_000_000
BLOCKED_EXTS = {
    ".php", ".php3", ".php4", ".php5", ".phtml", ".jsp", ".jspx", ".asp",
    ".aspx", ".ashx", ".asmx", ".html", ".htm", ".xhtml", ".shtml", ".svg",
    ".js", ".mjs", ".cjs", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".com",
    ".exe", ".dll", ".so", ".py", ".pyc", ".pl", ".cgi", ".war", ".jar",
}

_MIME = {
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".xml": "application/xml; charset=utf-8",
}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log"}
_OLE_MACRO = (b"macroenabled", b"vbaproject.bin", b"vbadata")


class FileValidationError(rt.AttachmentError):
    def __init__(self, message: str, *, code: str = "invalid_file"):
        super().__init__(message, code=code)


def new_file_id() -> str:
    return FILE_PREFIX + uuid.uuid4().hex[:20]


def _allowed_exts(purpose: str) -> dict[str, str]:
    if purpose == "attachment":
        raw = rt.limits().get("allowed_exts") or {}
        return {str(k).lower(): str(v) for k, v in raw.items()
                if str(k).lower() not in BLOCKED_EXTS}
    if purpose == "kb":
        return {ext: ("image" if ext in _IMAGE_EXTS else "document")
                for ext in (".txt", ".md", ".csv", ".json", ".log", ".docx", ".xlsx", ".pdf")}
    if purpose == "report":
        return {".md": "document"}
    if purpose == "vision_image":
        return {ext: "image" for ext in _IMAGE_EXTS}
    if purpose == "vision_annotation":
        return {".xml": "document", ".json": "document"}
    return {}


def max_bytes(purpose: str, kind: str) -> int:
    cfg = rt.limits()
    if purpose == "attachment":
        return rt.max_bytes(kind)
    if purpose == "kb":
        return int(float(cfg.get("max_mb") or 20) * 1024 * 1024)
    if purpose == "report":
        return 16 * 1024 * 1024
    if purpose == "vision_image":
        return 10 * 1024 * 1024
    if purpose == "vision_annotation":
        return 2 * 1024 * 1024
    return 20 * 1024 * 1024


def allowed_exts(purpose: str) -> list[str]:
    return sorted(_allowed_exts(purpose))


def _name_and_ext(filename: Any, purpose: str) -> tuple[str, str, str]:
    name = rt.sanitize_filename(filename)
    if not name or name == "file":
        if not str(filename or "").strip():
            raise FileValidationError("文件名不能为空", code="empty_filename")
    ext = Path(name).suffix.lower()
    if not ext:
        raise FileValidationError("文件缺少扩展名", code="unsupported_type")
    if ext in BLOCKED_EXTS:
        raise FileValidationError("不允许上传可执行或网页脚本类型", code="unsupported_type")
    # 阻止 evil.php.pdf、evil.aspx.jpg 这类双扩展名绕过
    for part in name.lower().split(".")[1:]:
        if f".{part}" in BLOCKED_EXTS:
            raise FileValidationError("文件名包含被禁止的扩展名", code="unsupported_type")
    allowed = _allowed_exts(purpose)
    if ext not in allowed:
        raise FileValidationError(
            "不支持的文件类型，允许：" + "、".join(sorted(allowed)),
            code="unsupported_type",
        )
    return name, ext, allowed[ext]


def _check_image(path: Path, ext: str) -> None:
    from PIL import Image, UnidentifiedImageError

    expected = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG",
                ".webp": "WEBP", ".bmp": "BMP"}[ext]
    try:
        with Image.open(path) as im:
            if str(im.format or "").upper() != expected:
                raise FileValidationError("图片实际格式与扩展名不符", code="type_mismatch")
            width, height = im.size
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise FileValidationError("图片尺寸超过安全限制", code="image_too_large")
            im.verify()
        with Image.open(path) as im:
            im.load()
    except FileValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise FileValidationError("图片内容无效或已损坏", code="type_mismatch") from exc


def _check_pdf(path: Path) -> None:
    head = path.read_bytes()[:8]
    if not head.startswith(b"%PDF-"):
        raise FileValidationError("PDF 文件头无效", code="type_mismatch")
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise FileValidationError("服务器缺少 PDF 校验组件", code="validator_unavailable") from exc
    try:
        reader = PdfReader(str(path), strict=False)
        pages = len(reader.pages)
        if pages <= 0:
            raise FileValidationError("PDF 没有有效页面", code="type_mismatch")
        # 访问第一页的可读结构，拒绝仅伪造头部的空壳 PDF
        _ = reader.pages[0].mediabox
    except FileValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FileValidationError("PDF 结构无效或已损坏", code="type_mismatch") from exc


def _check_ooxml(path: Path, ext: str) -> None:
    required = {"[Content_Types].xml",
                "word/document.xml" if ext == ".docx" else "xl/workbook.xml"}
    max_uncompressed = 100 * 1024 * 1024
    max_ratio = 120.0
    max_entries = 4096
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                raise FileValidationError("Office 文档内部文件数量异常", code="zip_bomb")
            total = sum(int(i.file_size) for i in infos)
            packed = sum(int(i.compress_size) for i in infos) or 1
            if total > max_uncompressed or (total / packed) > max_ratio:
                raise FileValidationError("Office 文档解压规模超过安全限制", code="zip_bomb")
            names = {i.filename for i in infos}
            if not required.issubset(names):
                raise FileValidationError("Office 文档结构与扩展名不符", code="type_mismatch")
            for info in infos:
                name = info.filename
                if name.startswith("/") or ".." in Path(name).parts:
                    raise FileValidationError("Office 文档包含非法内部路径", code="type_mismatch")
                low = name.lower()
                if "vbaproject" in low or low.endswith("vbadata.xml"):
                    raise FileValidationError("不允许上传带宏的 Office 文档", code="macro_forbidden")
            ct = zf.read("[Content_Types].xml").lower()
            if any(token in ct for token in _OLE_MACRO):
                raise FileValidationError("不允许上传带宏的 Office 文档", code="macro_forbidden")
    except FileValidationError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
        raise FileValidationError("Office 文档内容无效或已损坏", code="type_mismatch") from exc


def _check_text(path: Path, ext: str) -> None:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise FileValidationError("文本文件包含二进制内容", code="type_mismatch")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileValidationError("文本文件必须是 UTF-8 编码", code="type_mismatch") from exc
    for ch in text:
        if ord(ch) < 32 and ch not in "\t\n\r":
            raise FileValidationError("文本文件包含非法控制字符", code="type_mismatch")
    if ext == ".json":
        try:
            json.loads(text)
        except (ValueError, TypeError) as exc:
            raise FileValidationError("JSON 内容语法无效", code="type_mismatch") from exc
    elif ext == ".csv":
        try:
            for idx, _ in enumerate(csv.reader(io.StringIO(text))):
                if idx >= 200:
                    break
        except csv.Error as exc:
            raise FileValidationError("CSV 内容结构无效", code="type_mismatch") from exc


def _check_xml(path: Path) -> None:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise FileValidationError("XML 包含二进制内容", code="type_mismatch")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileValidationError("XML 必须是 UTF-8 编码", code="type_mismatch") from exc
    low = text.lower()
    if "<!doctype" in low or "<!entity" in low:
        raise FileValidationError("XML 不允许声明 DOCTYPE 或外部实体", code="type_mismatch")
    try:
        ET.fromstring(text)
    except ET.ParseError as exc:
        raise FileValidationError("XML 内容语法无效", code="type_mismatch") from exc


def validate_file(path: Path, *, purpose: str, filename: str, ext: str) -> None:
    """完整校验文件内容；“扩展名 + 头部 + 结构”三层校验。"""
    size = path.stat().st_size
    if size <= 0:
        raise FileValidationError("文件为空", code="empty_file")
    kind = _allowed_exts(purpose).get(ext, "document")
    if size > max_bytes(purpose, kind):
        raise FileValidationError("文件超过大小限制", code="file_too_large")
    head = path.read_bytes()[:16]
    if ext in _IMAGE_EXTS:
        sig_ok = {
            ".png": head.startswith(b"\x89PNG\r\n\x1a\n"),
            ".jpg": head.startswith(b"\xff\xd8\xff"),
            ".jpeg": head.startswith(b"\xff\xd8\xff"),
            ".webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP",
            ".bmp": head.startswith(b"BM"),
        }[ext]
        if not sig_ok:
            raise FileValidationError("图片文件头与扩展名不符", code="type_mismatch")
        _check_image(path, ext)
    elif ext == ".pdf":
        _check_pdf(path)
    elif ext in (".docx", ".xlsx"):
        if not zipfile.is_zipfile(path):
            raise FileValidationError("Office 文档不是有效 ZIP 包", code="type_mismatch")
        _check_ooxml(path, ext)
    elif ext == ".xml":
        _check_xml(path)
    elif ext in _TEXT_EXTS:
        _check_text(path, ext)
    else:  # pragma: no cover - 白名单已限制
        raise FileValidationError("不支持的文件类型", code="unsupported_type")


def _insert_file(file_id: str, purpose: str, filename: str, ext: str,
                 mime: str, size: int, sha256: str, chunk_count: int,
                 chunks: list[tuple[int, bytes]]) -> None:
    with dao_base.transaction() as cur:
        cur.execute(
            "INSERT INTO jac_file "
            "(file_id, purpose, filename, ext, mime, bytes, sha256, chunk_count, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ready')",
            (file_id, purpose, filename, ext, mime, size, sha256, chunk_count),
        )
        for seq, raw in chunks:
            cur.execute(
                "INSERT INTO jac_file_chunk (file_id, seq, data, bytes) VALUES (%s, %s, %s, %s)",
                (file_id, seq, base64.b64encode(raw).decode("ascii"), len(raw)),
            )


def store_path(path: Path, *, purpose: str, filename: str) -> dict[str, Any]:
    """校验已落临时文件的完整内容并写入数据库，返回文件元数据。"""
    name, ext, kind = _name_and_ext(filename, purpose)
    validate_file(path, purpose=purpose, filename=name, ext=ext)
    data = path.read_bytes()
    size = len(data)
    sha = hashlib.sha256(data).hexdigest()
    mime = _MIME.get(ext) or rt.mime_of(ext)
    file_id = new_file_id()
    chunks = [(i, data[i:i + CHUNK_SIZE]) for i in range(0, size, CHUNK_SIZE)]
    _insert_file(file_id, purpose, name, ext, mime, size, sha, len(chunks), chunks)
    return {
        "file_id": file_id, "filename": name, "ext": ext, "mime": mime,
        "bytes": size, "sha256": sha, "kind": kind, "purpose": purpose,
        "chunk_count": len(chunks),
    }


def store_bytes(data: bytes, *, purpose: str, filename: str) -> dict[str, Any]:
    fd, raw_path = tempfile.mkstemp(prefix="jac-file-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return store_path(Path(raw_path), purpose=purpose, filename=filename)
    finally:
        with contextlib.suppress(OSError):
            Path(raw_path).unlink(missing_ok=True)


class BlobUploadSink:
    """接收流式上传 → 临时文件校验 → 数据库分块存储。"""

    def __init__(self, purpose: str, filename: Any, *, max_total: int | None = None):
        self.purpose = purpose
        self.filename, self.ext, self.kind = _name_and_ext(filename, purpose)
        self.limit = max_bytes(purpose, self.kind)
        if max_total is not None:
            self.limit = min(self.limit, max(1, int(max_total)))
        self._file_id = new_file_id()
        fd, raw_path = tempfile.mkstemp(prefix="jac-upload-", suffix=self.ext)
        self._path = Path(raw_path)
        self._fh: BinaryIO | None = os.fdopen(fd, "wb")
        self._sha = hashlib.sha256()
        self.bytes = 0
        self._done = False
        self._meta: dict[str, Any] | None = None

    def write(self, chunk: bytes) -> None:
        if not chunk or self._done or self._fh is None:
            return
        self.bytes += len(chunk)
        if self.bytes > self.limit:
            self.abort()
            raise FileValidationError("文件超过大小限制", code="file_too_large")
        self._sha.update(chunk)
        self._fh.write(chunk)

    def close(self) -> dict[str, Any]:
        if self._done and self._meta is not None:
            return self._meta
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        try:
            validate_file(self._path, purpose=self.purpose, filename=self.filename, ext=self.ext)
            data = self._path.read_bytes()
            size = len(data)
            mime = _MIME.get(self.ext) or rt.mime_of(self.ext)
            chunks = [(i, data[i:i + CHUNK_SIZE]) for i in range(0, size, CHUNK_SIZE)]
            _insert_file(self._file_id, self.purpose, self.filename, self.ext, mime,
                         size, hashlib.sha256(data).hexdigest(), len(chunks), chunks)
            self._meta = {
                "file_id": self._file_id, "filename": self.filename, "ext": self.ext,
                "mime": mime, "bytes": size, "sha256": hashlib.sha256(data).hexdigest(),
                "kind": self.kind, "purpose": self.purpose, "chunk_count": len(chunks),
            }
            self._done = True
            return self._meta
        finally:
            self.abort()

    def abort(self) -> None:
        with contextlib.suppress(Exception):
            if self._fh is not None:
                self._fh.close()
                self._fh = None
        with contextlib.suppress(OSError):
            self._path.unlink(missing_ok=True)
        self._done = True

    def meta(self) -> dict[str, Any]:
        return self._meta or {}


def get_file(file_id: str, *, purpose: str | None = None) -> dict[str, Any] | None:
    row = dao_base.query_one(
        "SELECT file_id, purpose, filename, ext, mime, bytes, sha256, chunk_count, status, created_at "
        "FROM jac_file WHERE file_id=%s",
        (str(file_id or "").strip(),),
    )
    if not row:
        return None
    if purpose and str(row.get("purpose") or "") != purpose:
        return None
    if str(row.get("status") or "") != "ready":
        return None
    return row


def read_all(file_id: str, *, purpose: str | None = None) -> bytes:
    row = get_file(file_id, purpose=purpose)
    if not row:
        raise FileValidationError("文件不存在或不可用", code="not_found")
    chunks = dao_base.query(
        "SELECT seq, data FROM jac_file_chunk WHERE file_id=%s ORDER BY seq",
        (row["file_id"],),
    )
    if len(chunks) != int(row.get("chunk_count") or 0):
        raise FileValidationError("文件内容不完整", code="corrupt")
    out = bytearray()
    for item in chunks:
        try:
            out.extend(base64.b64decode(str(item.get("data") or "")))
        except Exception as exc:  # noqa: BLE001
            raise FileValidationError("文件内容损坏", code="corrupt") from exc
    if len(out) != int(row.get("bytes") or 0):
        raise FileValidationError("文件大小校验失败", code="corrupt")
    if hashlib.sha256(bytes(out)).hexdigest() != str(row.get("sha256") or ""):
        raise FileValidationError("文件摘要校验失败", code="corrupt")
    return bytes(out)


def iter_bytes(file_id: str, *, purpose: str | None = None) -> Iterator[bytes]:
    row = get_file(file_id, purpose=purpose)
    if not row:
        raise FileValidationError("文件不存在或不可用", code="not_found")
    chunks = dao_base.query(
        "SELECT seq, data FROM jac_file_chunk WHERE file_id=%s ORDER BY seq",
        (row["file_id"],),
    )
    for item in chunks:
        yield base64.b64decode(str(item.get("data") or ""))


@contextlib.contextmanager
def temporary_file(file_id: str, *, purpose: str | None = None) -> Iterator[Path]:
    """把数据库文件还原为私有临时文件（解析用），退出时立即删除。"""
    row = get_file(file_id, purpose=purpose)
    if not row:
        raise FileValidationError("文件不存在或不可用", code="not_found")
    data = read_all(file_id, purpose=purpose)
    fd, raw_path = tempfile.mkstemp(prefix="jac-parse-", suffix=str(row.get("ext") or ".bin"))
    path = Path(raw_path)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        yield path
    finally:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def delete_file(file_id: str) -> None:
    with dao_base.transaction() as cur:
        cur.execute("DELETE FROM jac_file_chunk WHERE file_id=%s", (str(file_id or ""),))
        cur.execute("DELETE FROM jac_file WHERE file_id=%s", (str(file_id or ""),))
