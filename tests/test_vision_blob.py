# -*- coding: utf-8 -*-
"""视觉检测图片改为存数据库（jac_vision_blob）的离线回归测试。

不依赖 MySQL/GaussDB 与视觉模型服务：用内存 Fake 替代 dao_base，覆盖
二进制存取、上传校验、标注图生成、旧路径回退以及样本图片读取。
"""
from __future__ import annotations

import hashlib
import io

import pytest

from services import vision, vision_blob as vb, vision_storage as vs


# ============================================================
# 测试图片
# ============================================================
def _png_bytes(size: tuple[int, int] = (32, 24), color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    from PIL import Image  # noqa: PLC0415

    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeUpload:
    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0

    def seek(self, pos: int = 0) -> int:
        self._pos = pos
        return pos

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            chunk = self._data[self._pos:]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk


class _FakeVisionDao:
    """只实现 vision_blob 用到的几条 SQL 的最小内存真源。"""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict] = {}

    def query_one(self, sql: str, params=None):
        key = tuple(params or ())
        if "SELECT id FROM jac_vision_blob" in sql:
            return {"id": 1} if key in self.rows else None
        if "SELECT mime, bytes, sha256, data FROM jac_vision_blob" in sql:
            row = self.rows.get(key)
            if row is None:
                return None
            # 模拟 psycopg2 返回 memoryview，验证 get_blob 归一化
            raw = row["data"].encode("utf-8") if isinstance(row["data"], str) else row["data"]
            return {**row, "data": memoryview(raw)}
        return None

    def execute(self, sql: str, params=None):
        params = list(params or ())
        if sql.lstrip().startswith("INSERT INTO jac_vision_blob"):
            owner_type, owner_id, kind, mime, size, digest, data, _c, _u = params
            self.rows[(owner_type, owner_id, kind)] = {
                "mime": mime, "bytes": size, "sha256": digest, "data": data,
            }
        elif sql.lstrip().startswith("UPDATE jac_vision_blob"):
            mime, size, digest, data, _u, owner_type, owner_id, kind = params
            self.rows[(owner_type, owner_id, kind)] = {
                "mime": mime, "bytes": size, "sha256": digest, "data": data,
            }
        elif sql.lstrip().startswith("DELETE FROM jac_vision_blob"):
            if len(params) == 3:
                self.rows.pop(tuple(params), None)
            elif len(params) == 2:
                for key in list(self.rows):
                    if key[:2] == tuple(params):
                        self.rows.pop(key, None)
        return 1


@pytest.fixture()
def fake_dao(monkeypatch):
    fake = _FakeVisionDao()
    monkeypatch.setattr(vb, "dao_base", fake)
    return fake


# ============================================================
# vision_blob 存取
# ============================================================
def test_blob_put_get_roundtrip_normalizes_memoryview(fake_dao):
    data = _png_bytes()
    meta = vb.put_blob(vb.OWNER_TASK_IMAGE, "VI-test-1", vb.KIND_ORIGINAL, data,
                       filename="a.png")
    assert meta["mime"] == "image/png"
    assert meta["bytes"] == len(data)
    assert meta["sha256"] == hashlib.sha256(data).hexdigest()
    assert vb.has_blob(vb.OWNER_TASK_IMAGE, "VI-test-1", vb.KIND_ORIGINAL)

    got = vb.get_blob(vb.OWNER_TASK_IMAGE, "VI-test-1", vb.KIND_ORIGINAL)
    assert got is not None
    assert isinstance(got["data"], bytes)
    assert got["data"] == data
    assert got["mime"] == "image/png"


def test_blob_put_overwrites_existing_key(fake_dao):
    vb.put_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE, _png_bytes(color=(1, 2, 3)),
                filename="a.png")
    new_data = _png_bytes(color=(9, 8, 7))
    vb.put_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE, new_data, filename="a.png")
    got = vb.get_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE)
    assert got is not None and got["data"] == new_data
    assert len(fake_dao.rows) == 1


def test_blob_delete(fake_dao):
    vb.put_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE, b"abc", filename="a.bin")
    vb.put_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_ANNOTATION, b"{}", filename="a.json")
    vb.delete_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_ANNOTATION)
    assert not vb.has_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_ANNOTATION)
    assert vb.has_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE)
    vb.delete_blobs(vb.OWNER_SAMPLE, "VS-1")
    assert vb.get_blob(vb.OWNER_SAMPLE, "VS-1", vb.KIND_IMAGE) is None


def test_guess_mime_by_magic_and_extension():
    assert vb.guess_mime("x.bin", _png_bytes()).startswith("image/png")
    assert vb.guess_mime("x.jpg", b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert vb.guess_mime("x.webp", b"RIFF0000WEBPxxxx") == "image/webp"
    assert vb.guess_mime("anno.xml", b"<annotation/>") == "application/xml"
    assert vb.guess_mime("anno.json", b"{}") == "application/json"


# ============================================================
# 上传校验（内存，不落盘）
# ============================================================
def test_read_upload_bytes_validations():
    data = _png_bytes()
    meta = vs.read_upload_bytes(_FakeUpload(data), filename="ok.png",
                                max_bytes=1024 * 1024, allowed_exts=["png"],
                                require_image=True)
    assert meta["data"] == data
    assert meta["bytes"] == len(data)
    assert meta["sha256"] == hashlib.sha256(data).hexdigest()

    with pytest.raises(vs.VisionStorageError) as ei:
        vs.read_upload_bytes(_FakeUpload(data), filename="ok.exe",
                             max_bytes=1024, allowed_exts=["png"])
    assert ei.value.code == "unsupported_type"

    with pytest.raises(vs.VisionStorageError) as ei:
        vs.read_upload_bytes(_FakeUpload(data), filename="ok.png",
                             max_bytes=10, allowed_exts=["png"])
    assert ei.value.code == "file_too_large"

    with pytest.raises(vs.VisionStorageError) as ei:
        vs.read_upload_bytes(_FakeUpload(b"not a png"), filename="fake.png",
                             max_bytes=1024, allowed_exts=["png"], require_image=True)
    assert ei.value.code == "unsupported_type"

    with pytest.raises(vs.VisionStorageError) as ei:
        vs.read_upload_bytes(_FakeUpload(b""), filename="empty.png",
                             max_bytes=1024, allowed_exts=["png"])
    assert ei.value.code == "empty_file"


def test_save_task_image_returns_bytes_and_dimensions():
    data = _png_bytes((40, 30))
    meta = vision.save_task_image("VT-20261215-0001", _FakeUpload(data), "测试.png", seq=1)
    assert meta["data"] == data
    assert meta["width"] == 40 and meta["height"] == 30
    assert meta["mime"] == "image/png"
    assert meta["storedPath"].startswith("db://vision/tasks/VT-20261215-0001/originals/")
    assert meta["sha256"] == hashlib.sha256(data).hexdigest()


def test_draw_annotated_returns_png_bytes_without_disk(tmp_path):
    data = _png_bytes((64, 48))
    boxes = [{"label": "NG_SCRATCH", "score": 0.91,
              "box": {"x": 5, "y": 5, "width": 20, "height": 10}}]
    out = vision.draw_annotated(data, boxes, cfg={"draw": {"font_path": ""}})
    assert isinstance(out, bytes) and out.startswith(b"\x89PNG\r\n\x1a\n")
    from PIL import Image  # noqa: PLC0415

    with Image.open(io.BytesIO(out)) as img:
        assert img.size == (64, 48)
    # 不传 out_path 时不会在本地生成任何文件
    assert list(tmp_path.iterdir()) == []


# ============================================================
# 读取：优先 blob，旧路径回退
# ============================================================
def test_get_task_image_bytes_prefers_blob(monkeypatch):
    data = _png_bytes()
    monkeypatch.setattr(vision, "_image_row", lambda task_id, image_id: {
        "image_id": image_id, "filename": "src.png",
        "stored_path": "data/uploads/vision/tasks/t/originals/001_src.png",
        "annotated_path": None, "annotated_error": None,
        "status": "success",
    })
    monkeypatch.setattr(vb, "get_blob", lambda *a, **k: {
        "data": data, "mime": "image/png", "bytes": len(data), "sha256": "",
    })
    got, name, mime = vision.get_task_image_bytes("VT-1", "VI-1", "original")
    assert got == data and name == "src.png" and mime == "image/png"


def test_get_task_image_bytes_legacy_fallback(monkeypatch):
    data = _png_bytes()
    monkeypatch.setattr(vision, "_image_row", lambda task_id, image_id: {
        "image_id": image_id, "filename": "src.png",
        "stored_path": "data/uploads/vision/tasks/T/originals/001_src.png",
        "annotated_path": None, "annotated_error": None, "status": "success",
    })
    monkeypatch.setattr(vb, "get_blob", lambda *a, **k: None)
    monkeypatch.setattr(vision, "_read_legacy_file", lambda stored: data)
    got, name, mime = vision.get_task_image_bytes("VT-1", "VI-1", "original")
    assert got == data and name == "src.png" and mime == "image/png"


def test_read_legacy_file_ignores_db_locator():
    assert vision._read_legacy_file("db://vision/tasks/T/originals/001_src.png") is None
    assert vision._read_legacy_file("") is None


def test_get_task_image_bytes_missing_raises_not_found(monkeypatch):
    from core.api_errors import ApiError  # noqa: PLC0415

    monkeypatch.setattr(vision, "_image_row", lambda task_id, image_id: {
        "image_id": image_id, "filename": "src.png",
        "stored_path": "db://vision/tasks/T/originals/001_src.png",
        "annotated_path": None, "annotated_error": None, "status": "success",
    })
    monkeypatch.setattr(vb, "get_blob", lambda *a, **k: None)
    with pytest.raises(ApiError) as ei:
        vision.get_task_image_bytes("VT-1", "VI-1", "original")
    assert getattr(ei.value, "status_code", None) in (404, None)


def test_get_sample_file_bytes_reads_annotation_blob(monkeypatch):
    raw = b"<annotation><filename>a.jpg</filename></annotation>"
    monkeypatch.setattr(vision, "_sample_row", lambda sid: {
        "sample_id": sid, "filename": "a.jpg",
        "stored_path": "db://vision/samples/b/images/001_a.jpg",
        "annotation_path": "db://vision/samples/b/annotations/001_a.xml",
        "annotation_json": "[]",
    })
    monkeypatch.setattr(vb, "get_blob", lambda *a, **k: {
        "data": raw, "mime": "application/xml", "bytes": len(raw), "sha256": "",
    })
    got, name, mime = vision.get_sample_file_bytes("VS-1", "annotation")
    assert got == raw
    assert name == "001_a.xml"
    assert mime == "application/xml"


# ============================================================
# 迁移路径解析
# ============================================================
def test_migration_script_resolves_legacy_paths():
    from tools import migrate_vision_images_to_db as mig  # noqa: PLC0415

    base = "/old/deploy"
    assert mig._resolve_legacy(base, "data/uploads/vision/tasks/t/a.png") == \
        mig.Path("/old/deploy/data/uploads/vision/tasks/t/a.png")
    assert mig._resolve_legacy(base, "db://vision/tasks/t/a.png") is None
    assert mig._resolve_legacy(base, "") is None
