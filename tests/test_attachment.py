# -*- coding: utf-8 -*-
"""tests/test_attachment.py —— AI智能问答「附件上传」链路的回归钉子。

分两层，互不牵连：

A. **离线层**（无 ``slow`` 标记）：限额配置、类型判定、magic bytes、落盘接收器、
   ``core.doc_parse`` 对 txt/csv/xlsx/docx/pdf 的解析与对 .doc/.xls 的拒绝。全部用
   ``tmp_path`` 现造文件，不碰数据库、不碰网络。
B. **在线层**（``pytestmark = slow``）：``services.attachment`` 的入库/去重/上下文
   拼装/按需精读/删除，以及 ``/api/v1/attachments*`` 的 HTTP 契约。

**自清理**：所有用例的 ``thread_id`` 都带 ``pytest-att-`` 前缀，fixture 结束时按前缀
删记录、删落盘文件，重复跑不会往演示库里堆垃圾。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

PREFIX = "pytest-att-"


# ============================================================
# 造文件的小工具（离线层用）
# ============================================================
def _make_xlsx(path: Path) -> None:
    from openpyxl import Workbook  # noqa: PLC0415

    wb = Workbook()
    ws = wb.active
    ws.title = "膜厚"
    ws.append(["工位", "膜厚μm", "判定"])
    for i in range(1, 6):
        ws.append([f"OP{i:02d}", 40 + i, "OK" if i % 2 else "NOK"])
    ws2 = wb.create_sheet("温度")
    ws2.append(["工位", "温度℃"])
    ws2.append(["OP01", 21.5])
    wb.save(path)
    wb.close()


def _make_docx(path: Path) -> None:
    from docx import Document  # noqa: PLC0415

    doc = Document()
    doc.add_heading("焊接工艺说明", level=1)
    doc.add_paragraph("电流 180A，电压 22V，焊速 6mm/s。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "参数"
    table.cell(0, 1).text = "标准值"
    table.cell(1, 0).text = "预热温度"
    table.cell(1, 1).text = "≥120℃"
    doc.save(str(path))


def _make_pdf(path: Path) -> None:
    """生成一页**空白** PDF（没有文本层，用于验证「扫描件」告警分支）。"""
    from pypdf import PdfWriter  # noqa: PLC0415

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with path.open("wb") as fh:
        writer.write(fh)


# ============================================================
# A. 离线层：限额 / 类型 / 落盘 / 解析
# ============================================================
def test_limits_are_loaded() -> None:
    """限额来自 ``conf/attachment_limits.json``，且白名单覆盖文档与图片两类。"""
    from core import attachment_runtime as rt  # noqa: PLC0415

    cfg = rt.limits()
    assert int(cfg["max_files"]) >= 1
    assert int(cfg["max_mb"]) > 0
    assert int(cfg["max_image_mb"]) > 0
    assert cfg.get("recent_context") is True
    exts = cfg["allowed_exts"]
    for ext in (".txt", ".csv", ".docx", ".xlsx", ".pdf"):
        assert exts.get(ext) == "document", ext
    for ext in (".png", ".jpg", ".jpeg"):
        assert exts.get(ext) == "image", ext


def test_classify_and_mime() -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415

    assert rt.classify("报告.XLSX") == ("document", ".xlsx")
    assert rt.classify("现场照片.png") == ("image", ".png")
    assert rt.mime_of(".xlsx").startswith("application/vnd.openxml")
    assert rt.mime_of(".png") == "image/png"
    # 未知后缀 → 明确拒绝（错误码给前端做多语言/图标映射）
    with pytest.raises(rt.UnsupportedType) as ei:
        rt.classify("payload.exe")
    assert ei.value.code == "unsupported_type"
    assert "不支持" in ei.value.reason


def test_sanitize_filename_strips_path_and_keeps_cjk() -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415

    assert rt.sanitize_filename("../../etc/passwd") == "passwd"
    assert rt.sanitize_filename("C:\\temp\\膜厚 报告.xlsx") == "膜厚_报告.xlsx"
    assert rt.sanitize_filename("   ") == "file"
    long = "很长的文件名" * 40 + ".txt"
    assert len(rt.sanitize_filename(long)) <= 120
    assert rt.sanitize_filename(long).endswith(".txt")


def test_sniff_ok_checks_magic_bytes() -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415

    assert rt.sniff_ok(b"%PDF-1.7\n", ".pdf") is True
    assert rt.sniff_ok(b"not a pdf at all", ".pdf") is False
    assert rt.sniff_ok(b"\x89PNG\r\n\x1a\n", ".png") is True
    # 纯文本类：只要不含 NUL 就算合理
    assert rt.sniff_ok("工位,膜厚\nOP01,41".encode("utf-8"), ".csv") is True
    assert rt.sniff_ok(b"abc\x00def", ".txt") is False


def test_blob_upload_sink_rejects_oversize(monkeypatch) -> None:
    from services import file_store  # noqa: PLC0415

    monkeypatch.setattr(file_store, "max_bytes", lambda purpose, kind: 16)
    sink = file_store.BlobUploadSink("attachment", "big.txt")
    try:
        with pytest.raises(rt_error_type()) as ei:
            sink.write(b"x" * 64)
        assert ei.value.code == "file_too_large"
    finally:
        sink.abort()


def test_blob_upload_sink_rejects_empty() -> None:
    from services import file_store  # noqa: PLC0415

    sink = file_store.BlobUploadSink("attachment", "empty.txt")
    try:
        with pytest.raises(rt_error_type()) as ei:
            sink.close()
        assert ei.value.code == "empty_file"
    finally:
        sink.abort()


def test_no_client_paths_in_file_storage() -> None:
    from services import file_store  # noqa: PLC0415

    # 路径不会成为存储位置，文件名只保留 basename；无允许后缀直接拒绝
    with pytest.raises(rt_error_type()) as ei:
        file_store.BlobUploadSink("attachment", "../../etc/passwd")
    assert ei.value.code == "unsupported_type"


def rt_error_type():
    from core import attachment_runtime as rt  # noqa: PLC0415

    return rt.AttachmentError


def test_parse_text_gbk(tmp_path) -> None:
    """GBK 编码的 txt 也要能读（国内现场导出的日志经常不是 UTF-8）。"""
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "log.txt"
    path.write_bytes("设备报警：膜厚超上限".encode("gbk"))
    out = doc_parse.parse_file(path, ".txt", rt.limits())
    assert out["ok"] is True
    assert "膜厚超上限" in out["text"]


def test_parse_csv_marks_rows(tmp_path) -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "data.csv"
    path.write_text("工位,膜厚μm\nOP01,41\nOP02,42\n", encoding="utf-8")
    out = doc_parse.parse_file(path, ".csv", rt.limits())
    assert out["ok"] is True
    assert out["rows"] == 2  # 不含表头
    assert "OP02" in out["text"]


def test_parse_xlsx_tables(tmp_path) -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "膜厚.xlsx"
    _make_xlsx(path)
    out = doc_parse.parse_file(path, ".xlsx", rt.limits())
    assert out["ok"] is True
    assert out["format"] == "xlsx"
    assert out["sheets"] == 2
    assert out["rows"] > 0
    assert out["tables"], "至少要抽出一张表"
    names = [t.get("name") for t in out["tables"]]
    assert "膜厚" in names
    assert "OP01" in out["text"]


def test_parse_docx_paragraphs_and_tables(tmp_path) -> None:
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "工艺.docx"
    _make_docx(path)
    out = doc_parse.parse_file(path, ".docx", rt.limits())
    assert out["ok"] is True
    assert "焊接工艺说明" in out["text"]
    assert "预热温度" in out["text"]
    assert out["tables"], "表格要单独抽出来"


def test_parse_pdf_without_text_layer(tmp_path) -> None:
    """空白 PDF 仍算「解析成功」，但必须给 OCR 提示（不能静默返回空串）。"""
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "blank.pdf"
    _make_pdf(path)
    out = doc_parse.parse_file(path, ".pdf", rt.limits())
    assert out["ok"] is True
    assert out["pages"] == 1
    assert any("扫描" in w or "OCR" in w.upper() for w in out["warnings"])


def test_parse_legacy_office_files_are_rejected(tmp_path) -> None:
    """老格式 .doc/.xls 一律引导另存，不静默失败。"""
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "old.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0old")
    out = doc_parse.parse_file(path, ".doc", rt.limits())
    assert out["ok"] is False
    assert "另存" in (out["error"] or "")


def test_parse_never_raises_on_garbage(tmp_path) -> None:
    """坏文件只能返回 ``ok=False``，不能把异常抛给调用方。"""
    from core import attachment_runtime as rt  # noqa: PLC0415
    from core import doc_parse  # noqa: PLC0415

    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"this is definitely not a zip archive")
    out = doc_parse.parse_file(path, ".xlsx", rt.limits())
    assert out["ok"] is False
    assert out["error"]


# ============================================================
# B. 在线层：入库 / 去重 / 上下文 / 精读 / 删除 / HTTP
# ============================================================
slow = pytest.mark.slow


@pytest.fixture(scope="module")
def store():
    """归档库可用性探测 + 建表 + 结束清理（按 thread 前缀）。"""
    from core import config_manager  # noqa: PLC0415
    from dao import base  # noqa: PLC0415

    try:
        base.scalar("SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(e).__name__}: {e}")

    try:  # 表结构幂等补齐（CI 里可能是空库）
        import db_schema  # noqa: PLC0415

        conn = config_manager.get_connection("archive_mysql")
        try:
            db_schema.init_all_tables(conn)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_attachment 建表失败：{type(e).__name__}: {e}")

    yield base

    try:
        rows = base.query(
            "SELECT stored_path FROM jac_attachment WHERE thread_id LIKE %s",
            (PREFIX + "%",),
        )
        for row in rows:
            raw = str(row.get("stored_path") or "")
            if not raw:
                continue
            try:
                (Path(__file__).resolve().parents[1] / raw).unlink(missing_ok=True)
            except OSError:
                pass
        base.execute("DELETE FROM jac_attachment WHERE thread_id LIKE %s", (PREFIX + "%",))
    except Exception:  # noqa: BLE001 - 清理失败不该让整套变红
        pass


@pytest.fixture()
def tid(store, request):
    return f"{PREFIX}{request.node.name.replace('_', '-')[:40]}"


@slow
def test_ingest_build_context_and_read_slice(tid, tmp_path) -> None:
    """上传 → 入库 → 拼上下文（含 markdown 表）→ 按行精读 → 删除。"""
    from services import attachment as svc  # noqa: PLC0415

    path = tmp_path / "膜厚.xlsx"
    _make_xlsx(path)
    data = path.read_bytes()

    dto = svc.ingest_bytes(tid, "膜厚.xlsx", data)
    assert dto["attachmentId"].startswith("att-")
    assert dto["kind"] == "document"
    assert dto["status"] == "ready", dto.get("error")
    assert dto["sheets"] == 2
    assert dto["rows"] > 0
    assert dto["previewUrl"] == f"/api/v1/attachments/{dto['attachmentId']}/content"

    # 内容存数据库，file_id 指向登记表；sha256 与原文一致
    from services import file_store  # noqa: PLC0415

    row = svc.dao.get(dto["attachmentId"])
    assert row and row["file_id"].startswith("fil-")
    assert row["sha256"] == hashlib.sha256(data).hexdigest()
    assert file_store.read_all(row["file_id"], purpose="attachment") == data

    ctx = svc.build_context(tid, [dto["attachmentId"]], question="看一下膜厚")
    assert ctx["chars"] > 0
    assert dto["attachmentId"] in ctx["text"]
    assert "| 工位 |" in ctx["text"], "表格要以 markdown 表内联"
    assert ctx["events"] and ctx["events"][0]["type"] == "attachment_parse"
    assert ctx["events"][0]["attachment_id"] == dto["attachmentId"]  # 事件与 SSE 同用蛇形键
    assert ctx["missing"] == []

    # 精读：offset 是**解析后文本行**，selector 定位到具体表
    cut = svc.read_slice(dto["attachmentId"], selector="膜厚", offset=0, limit=3)
    assert cut["ok"] is True, cut.get("error")
    assert cut["total"] >= cut["to"] >= 1
    assert cut["from"] == 0

    # 会话维度的列表 / 详情
    assert [x["attachmentId"] for x in svc.list_for_thread(tid)] == [dto["attachmentId"]]
    assert svc.get_dto(dto["attachmentId"])["name"] == "膜厚.xlsx"

    # 删除后记录与文件都要消失
    assert svc.remove(dto["attachmentId"]) is True
    assert svc.get_dto(dto["attachmentId"]) is None
    assert file_store.get_file(row["file_id"], purpose="attachment") is None
    assert svc.read_slice(dto["attachmentId"])["ok"] is False


@slow
def test_same_file_is_deduplicated(tid, tmp_path) -> None:
    """同一会话重复上传同一份字节 → 复用旧记录，不重复占盘。"""
    from services import attachment as svc  # noqa: PLC0415

    path = tmp_path / "data.csv"
    path.write_text("工位,膜厚μm\nOP01,41\n", encoding="utf-8")
    data = path.read_bytes()

    first = svc.ingest_bytes(tid, "data.csv", data)
    second = svc.ingest_bytes(tid, "data(1).csv", data)
    assert second["duplicated"] is True
    assert second["attachmentId"] == first["attachmentId"]
    assert len(svc.list_for_thread(tid)) == 1
    svc.remove(first["attachmentId"])


@slow
def test_build_context_reports_missing_and_other_thread(tid, tmp_path) -> None:
    from services import attachment as svc  # noqa: PLC0415

    path = tmp_path / "a.txt"
    path.write_text("膜厚上限 120μm", encoding="utf-8")
    dto = svc.ingest_bytes(tid, "a.txt", path.read_bytes())

    ctx = svc.build_context(tid, ["att-not-exists"])
    assert ctx["missing"] == ["att-not-exists"]
    assert "已忽略" in ctx["text"]
    assert ctx["items"] == []

    # 换个会话拿同一个 id → 视为不属于本会话
    other = svc.build_context(tid + "-other", [dto["attachmentId"]])
    assert other["missing"] == [dto["attachmentId"]]
    assert other["items"] == []
    svc.remove(dto["attachmentId"])


@slow
def test_corrupt_office_is_rejected_before_storage(tid, tmp_path) -> None:
    """伪造 ZIP 头但不是有效 Office 的文件，在校验阶段拒绝且不写数据库。"""
    from core import attachment_runtime as rt  # noqa: PLC0415
    from services import attachment as svc  # noqa: PLC0415

    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"PK\x03\x04" + b"garbage" * 32)
    with pytest.raises(rt.AttachmentError):
        svc.ingest_bytes(tid, "broken.xlsx", path.read_bytes())
    assert svc.list_for_thread(tid) == []


@slow
def test_recent_context_summarises_earlier_uploads(tid, tmp_path) -> None:
    from services import attachment as svc  # noqa: PLC0415

    path = tmp_path / "b.txt"
    path.write_text("温度上限 80℃", encoding="utf-8")
    dto = svc.ingest_bytes(tid, "b.txt", path.read_bytes())

    text = svc.recent_context(tid)
    assert "b.txt" in text
    assert svc.recent_context(tid, exclude=[dto["attachmentId"]]) == ""
    svc.remove(dto["attachmentId"])


# ------------------------------------------------------------
# HTTP 契约（需要活体后端）
# ------------------------------------------------------------
@slow
def test_http_upload_list_get_delete(live, tmp_path) -> None:
    """POST 多文件 → GET 列表 → GET 详情 → DELETE，全程走统一包络。"""
    from conftest import assert_envelope  # noqa: PLC0415
    import httpx  # noqa: PLC0415

    tid = PREFIX + "http"
    xlsx = tmp_path / "http.xlsx"
    _make_xlsx(xlsx)
    txt = tmp_path / "说明.txt"
    txt.write_text("本批次膜厚上限 120μm", encoding="utf-8")

    with httpx.Client(base_url=live.base, headers=live._headers(), timeout=60.0) as client:
        resp = client.post(
            "/api/v1/attachments",
            files=[
                ("files", (xlsx.name, xlsx.read_bytes(),
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                ("files", (txt.name, txt.read_bytes(), "text/plain")),
            ],
            data={"thread_id": tid},
        )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert_envelope(payload, ok=True)
        data = payload["data"]
        assert data["threadId"] == tid
        assert data["accepted"] == 2 and data["failed"] == 0
        assert data["limits"]["maxFiles"] >= 1
        ids = [item["attachmentId"] for item in data["items"]]

        listed = client.get("/api/v1/attachments", params={"thread_id": tid}).json()
        assert_envelope(listed, ok=True)
        assert {x["attachmentId"] for x in listed["data"]["items"]} == set(ids)

        detail = client.get(f"/api/v1/attachments/{ids[0]}").json()
        assert_envelope(detail, ok=True)
        assert detail["data"]["attachmentId"] == ids[0]

        # 原文件：内联预览不改字节，附件下载带 filename*
        raw = client.get(detail["data"]["previewUrl"])
        assert raw.status_code == 200, raw.text
        assert raw.content == xlsx.read_bytes()
        assert "filename*=UTF-8''" in raw.headers.get("content-disposition", "")

        for aid in ids:
            gone = client.delete(f"/api/v1/attachments/{aid}").json()
            assert_envelope(gone, ok=True)
            assert gone["data"]["removed"] is True

        missing = client.get(f"/api/v1/attachments/{ids[0]}")
        assert missing.status_code == 404
        assert_envelope(missing.json(), ok=False)


@slow
def test_http_upload_rejects_bad_type(live, tmp_path) -> None:
    """非法后缀走「部分成功」语义：整单 200，但 accepted=0 且给出原因。"""
    from conftest import assert_envelope  # noqa: PLC0415
    import httpx  # noqa: PLC0415

    exe = tmp_path / "virus.exe"
    exe.write_bytes(b"MZ\x90\x00payload")

    with httpx.Client(base_url=live.base, headers=live._headers(), timeout=60.0) as client:
        resp = client.post(
            "/api/v1/attachments",
            files=[("files", (exe.name, exe.read_bytes(), "application/octet-stream"))],
            data={"thread_id": PREFIX + "http-bad"},
        )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert_envelope(payload, ok=True)
        data = payload["data"]
        assert data["accepted"] == 0
        assert data["failed"] == 1
        assert data["rejected"], "必须说明被拒原因"
        assert "不支持" in json.dumps(data["rejected"], ensure_ascii=False)


@slow
def test_http_upload_requires_files(live) -> None:
    """一个文件都不带 → 400 ``bad_param``，不要静默 200。"""
    from conftest import assert_envelope  # noqa: PLC0415
    import httpx  # noqa: PLC0415

    with httpx.Client(base_url=live.base, headers=live._headers(), timeout=30.0) as client:
        resp = client.post("/api/v1/attachments", data={"thread_id": PREFIX + "http-empty"})
    assert resp.status_code in (400, 422), resp.text
    assert_envelope(resp.json(), ok=False)


@slow
def test_http_download_blocks_traversal(live) -> None:
    """``/download?path=`` 必须挡路径穿越（附件预览走的就是这个端点）。"""
    import httpx  # noqa: PLC0415

    with httpx.Client(base_url=live.base, timeout=30.0) as client:
        escaped = client.get("/download", params={"path": "../../etc/passwd"})
        missing = client.get("/download", params={"path": "data/uploads/nope.png"})
    assert escaped.status_code in (400, 403), escaped.text
    assert missing.status_code == 404, missing.text
