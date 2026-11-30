# -*- coding: utf-8 -*-
"""附件解析与上下文编排：表格 / Word / PDF / 图片 / 摘要 / 按需精读。

这些用例守的是「用户把现场导出的 xlsx / pdf / 图片拖进来，模型真能看到里面
的数，而不是对着空附件编答案」：

* 表格必须解析出**真实的行列数与列名**，浮点不能带 ``9.9800000000001`` 尾巴；
* 摘要只放前 N 行，长表靠 ``attachment_read`` 按行读；
* 图片走视觉模型，失败时明确告诉模型「不要根据图片内容下结论」；
* 扫描件 PDF 的文字层缺失页自动走视觉识别；
* 旧 ``parse_bytes`` 接口仍兼容，坏文件仍然抛 400。
"""
from __future__ import annotations

import io
from typing import Any, Iterator

import pytest

from core import attachment_parse, attachment_store
from core.api_errors import ApiError, ErrorCode
from core.attachment_store import _DEFAULTS

THREAD = "pytest-attach-parse"


# --------------------------------------------------------------------------- #
# 样本
# --------------------------------------------------------------------------- #
def _xlsx_bytes(rows: int = 3) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "扭矩"
    sheet.append(["工位", "产品编码", "扭矩(Nm)", "采集时间"])
    for i in range(rows):
        sheet.append([
            f"OP{i % 3}", f"P{i:03d}", 9.98 + i * 0.01,
            f"2026-11-20 08:{i:02d}:00",
        ])
    sheet.append([None, None, None, None])  # 整行空白：应被跳过
    second = book.create_sheet("汇总")
    second.append(["班次", "产量"])
    second.append(["白班", 120])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _docx_bytes() -> bytes:
    import docx

    document = docx.Document()
    document.add_heading("返修说明", level=1)
    document.add_paragraph("本批电芯在 OP20 工位出现扭矩偏低。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "批次"
    table.cell(0, 1).text = "不良数"
    table.cell(1, 0).text = "B20261120"
    table.cell(1, 1).text = "7"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _docx_with_image_bytes(*, text: bool = True) -> bytes:
    import docx
    from PIL import Image

    image = Image.effect_noise((240, 180), 90)
    image_buf = io.BytesIO()
    image.save(image_buf, format="PNG")
    image_buf.seek(0)

    document = docx.Document()
    if text:
        document.add_heading("图文报告", level=1)
        document.add_paragraph("正文说明：OP20 扭矩偏低。")
    document.add_picture(image_buf)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _pptx_bytes() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "扭矩评审"
    slide.placeholders[1].text = "OP20 扭矩偏低"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "批次"
    table.cell(0, 1).text = "不良数"
    table.cell(1, 0).text = "B20261120"
    table.cell(1, 1).text = "7"
    slide.notes_slide.notes_text_frame.text = "结论：先复核 OP20"
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _blank_pdf_bytes() -> bytes:
    """没有文字层的 PDF（等价于扫描件）。"""
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture()
def thread() -> Iterator[str]:
    """只清本用例自己的会话目录与索引，不碰真实附件。"""

    def wipe() -> None:
        for item in attachment_store.list_files(THREAD):
            attachment_store.delete(THREAD, item["stored_name"])
        try:
            (attachment_store.UPLOAD_ROOT / THREAD).rmdir()
        except OSError:
            pass

    wipe()
    yield THREAD
    wipe()


# --------------------------------------------------------------------------- #
# 配置契约
# --------------------------------------------------------------------------- #
def test_document_size_limit_is_100mb() -> None:
    attachment_store.check_file("big.xlsx", 100 * 1024 * 1024)
    with pytest.raises(ApiError) as info:
        attachment_store.check_file("too-big.xlsx", 100 * 1024 * 1024 + 1)
    assert info.value.code == ErrorCode.BAD_PARAM
    assert "100 MB" in info.value.hint


def test_config_allows_images_and_text_documents() -> None:
    allowed = set(_DEFAULTS["allowed_extensions"])
    assert {".xlsx", ".xls", ".pdf", ".docx", ".pptx", ".ppt"} <= allowed
    assert {".png", ".jpg", ".jpeg"} <= allowed
    # 文档单文件 100MB；图片有独立的 10MB 限额
    assert _DEFAULTS["max_file_bytes"] == 100 * 1024 * 1024
    assert _DEFAULTS["max_image_bytes"] == 10 * 1024 * 1024
    assert _DEFAULTS["max_files_per_request"] == 20
    assert _DEFAULTS["max_images_per_request"] == 10
    assert _DEFAULTS["max_documents_per_request"] == 10
    assert _DEFAULTS["docx_images_enabled"] is True
    assert _DEFAULTS["docx_image_max"] == 10
    # 图片已经能解析，就不该再给「暂不支持图片文字识别」的拒绝提示
    assert ".png" not in _DEFAULTS["rejected_with_hint"]
    assert "antiword" in _DEFAULTS["rejected_with_hint"][".doc"]


# --------------------------------------------------------------------------- #
# 旧解析入口（第三方脚本兼容）
# --------------------------------------------------------------------------- #
def test_xlsx_parses_sheets_headers_and_row_counts() -> None:
    parsed = attachment_parse.parse_bytes(_xlsx_bytes(), "扭矩抽样.xlsx")

    assert parsed["ok"] is True
    assert parsed["kind"] == "table"
    assert parsed["encoding"] == "binary"
    stats = parsed["stats"]
    assert stats["format"] == "xlsx"
    assert stats["sheets"] == 2
    assert stats["sheet_names"] == ["扭矩", "汇总"]
    assert stats["sheet"] == "扭矩"
    assert stats["rows"] == 3, "整行空白必须被跳过，不能算进数据行"
    assert stats["column_names"] == ["工位", "产品编码", "扭矩(Nm)", "采集时间"]
    assert stats["columns"] == 4


def test_xlsx_text_is_linear_and_numbers_are_clean() -> None:
    text = attachment_parse.parse_bytes(_xlsx_bytes(), "扭矩抽样.xlsx")["text"]

    assert "[扭矩]" in text and "[汇总]" in text
    assert "工位 | 产品编码 | 扭矩(Nm) | 采集时间" in text
    assert "9.98" in text
    assert "8.500000000000" not in text
    # 空白行不出现在正文里
    assert " |  |  | " not in text


def test_xlsx_cell_pipes_and_newlines_do_not_break_the_table() -> None:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["备注", "数量"])
    sheet.append(["A|B\n第二行", 3])
    buffer = io.BytesIO()
    book.save(buffer)

    text = attachment_parse.parse_bytes(buffer.getvalue(), "x.xlsx")["text"]
    body = [line for line in text.splitlines() if " | " in line]
    assert len(body) == 2, "表头 + 一行数据；竖线要转义、换行要压平"
    assert "A\\|B 第二行" in text


def test_garbage_bytes_named_xlsx_is_400_not_500() -> None:
    with pytest.raises(ApiError) as info:
        attachment_parse.parse_bytes(b"MZ\x90\x00not a workbook", "fake.xlsx")
    assert info.value.code == ErrorCode.BAD_PARAM
    assert info.value.http_status == 400


def test_docx_extracts_paragraphs_and_tables() -> None:
    parsed = attachment_parse.parse_bytes(_docx_bytes(), "返修说明.docx")

    assert parsed["kind"] == "docx"
    assert parsed["encoding"] == "binary"
    assert "本批电芯在 OP20 工位出现扭矩偏低" in parsed["text"]
    assert "[表格1]" in parsed["text"]
    assert "批次 | 不良数" in parsed["text"]
    assert parsed["stats"]["tables"] == 1
    assert parsed["stats"]["paragraphs"] >= 2


def test_garbage_bytes_named_docx_is_400() -> None:
    with pytest.raises(ApiError) as info:
        attachment_parse.parse_bytes(b"just some text", "fake.docx")
    assert info.value.code == ErrorCode.BAD_PARAM


def test_pdf_without_text_layer_is_reported_as_scanned() -> None:
    parsed = attachment_parse.parse_bytes(_blank_pdf_bytes(), "扫描件.pdf")

    assert parsed["kind"] == "pdf"
    assert parsed["stats"]["pages"] == 1
    assert parsed["stats"]["scanned"] is True
    assert any("没有文本层" in w for w in parsed["stats"]["warnings"])


def test_garbage_bytes_named_pdf_is_400() -> None:
    with pytest.raises(ApiError) as info:
        attachment_parse.parse_bytes(b"%PDF-broken", "fake.pdf")
    assert info.value.code == ErrorCode.BAD_PARAM


@pytest.mark.parametrize("name", ["报表.doc", "包.zip"])
def test_legacy_and_binary_formats_are_rejected_with_hint(name: str) -> None:
    with pytest.raises(ApiError) as info:
        attachment_parse.parse_bytes(b"whatever", name)
    assert info.value.code == ErrorCode.BAD_PARAM
    assert info.value.hint, "被拒必须给用户一个可操作的建议"


def test_docx_embedded_image_is_parsed_by_vision(
    thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_describe(data, **kwargs):
        assert data
        return {"ok": True, "text": "图表：扭矩趋势上升，末点超差", "error": None}

    monkeypatch.setattr(attachment_parse.mm_runtime, "describe_image", fake_describe)
    dto = attachment_parse.ingest(thread, "图文报告.docx", _docx_with_image_bytes())

    assert dto["parseStatus"] == "ready"
    assert "图文报告" in dto["summary"]
    assert "文档内图片（视觉识别）" in dto["summary"]
    assert "扭矩趋势上升" in dto["summary"]
    assert dto["chars"] > len("正文说明：OP20 扭矩偏低。")


def test_docx_with_only_image_is_ready_when_vision_succeeds(
    thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda data, **kwargs: {"ok": True, "text": "图片内容：检测报告", "error": None},
    )
    dto = attachment_parse.ingest(thread, "纯图片.docx", _docx_with_image_bytes(text=False))

    assert dto["parseStatus"] == "ready"
    assert dto["chars"] > 0
    assert "检测报告" in dto["summary"]


def test_docx_image_vision_failure_keeps_text_available(
    thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda data, **kwargs: {"ok": False, "text": "", "error": "视觉模型超时"},
    )
    dto = attachment_parse.ingest(thread, "图文报告.docx", _docx_with_image_bytes())

    assert dto["parseStatus"] == "ready"
    assert "正文说明" in dto["summary"]
    assert "视觉模型超时" in dto["summary"]


def test_docx_without_images_still_parses_normally(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "纯文本.docx", _docx_bytes())
    assert dto["parseStatus"] == "ready"
    assert "批次" in dto["summary"] and "不良数" in dto["summary"]


def test_pptx_legacy_entry_is_recognized() -> None:
    parsed = attachment_parse.parse_bytes(_pptx_bytes(), "评审.pptx")
    assert parsed["kind"] == "pptx"
    assert parsed["stats"]["pages"] == 1
    assert "扭矩评审" in parsed["text"]


def test_pptx_ingest_returns_presentation_summary(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "评审.pptx", _pptx_bytes())

    assert dto["kind"] == "document"
    assert dto["format"] == "pptx"
    assert dto["parseStatus"] == "ready"
    assert dto["pages"] == 1
    assert dto["summaryLine"].startswith("PPT 演示文稿")
    assert "第 1 页幻灯片" in dto["summary"]
    assert "先复核 OP20" in dto["summary"]


def test_image_legacy_entry_is_recognized() -> None:
    parsed = attachment_parse.parse_bytes(b"\x89PNG\r\n\x1a\nfake", "截图.png")
    assert parsed["kind"] == "image"
    assert parsed["stats"]["format"] == "image"


def test_text_parsing_still_works_after_dispatch_change() -> None:
    """二进制分支不能把原来的文本/表格/JSON 路径挤坏。"""
    csv_out = attachment_parse.parse_bytes(b"Code,Torque\nP001,9.98\n", "a.csv")
    assert csv_out["kind"] == "table" and csv_out["encoding"].startswith("utf-8")
    txt_out = attachment_parse.parse_bytes("中文说明".encode("gb18030"), "a.txt")
    # gbk / gb18030 都能正确解出同一段中文，不必强求具体哪个名字
    assert txt_out["kind"] == "text" and txt_out["encoding"] in ("gbk", "gb18030")
    json_out = attachment_parse.parse_bytes(b'{"a": 1}', "a.json")
    assert json_out["kind"] == "json" and json_out["stats"]["valid_json"] is True


def test_parse_bytes_respects_char_limit() -> None:
    payload = "\n".join(f"第{i}行内容" for i in range(2000)).encode("utf-8")
    parsed: dict[str, Any] = attachment_parse.parse_bytes(payload, "long.txt", max_chars=200)
    assert parsed["chars"] <= 200
    assert parsed["truncated"] is True


# --------------------------------------------------------------------------- #
# 新链路：ingest → 摘要 → build_context → read_slice
# --------------------------------------------------------------------------- #
def test_ingest_returns_dto_with_summary_and_table_preview(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes(rows=30))

    assert dto["file_id"]
    assert dto["kind"] == "document"
    assert dto["format"] == "xlsx"
    assert dto["parseStatus"] == "ready"
    assert dto["rows"] == 31, "两张表的数据行合计（扭矩 30 + 汇总 1）"
    assert dto["summaryLine"].startswith("Excel 工作簿")
    assert "attachment_read" in dto["summary"]
    assert "P000" in dto["summary"]
    # 摘要只放前 20 行，第 25 行必须读不到
    assert "P025 |" not in dto["summary"]
    assert dto["duplicated"] is False


def test_build_context_injects_summary_and_activates_attachment(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes(rows=30))
    ctx = attachment_parse.build_context(thread, [dto["file_id"]], question="分析扭矩")

    assert ctx["missing"] == []
    assert f"attachment_id={dto['file_id']}" in ctx["text"]
    assert "用户本轮上传的附件" in ctx["text"]
    assert "attachment_read" in ctx["text"]
    assert ctx["events"][0]["parse_status"] == "ready"
    assert ctx["items"][0]["parseStatus"] == "ready"
    assert dto["file_id"] in attachment_parse.active_ids()


def test_read_slice_reads_beyond_preview(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes(rows=30))
    attachment_parse.build_context(thread, [dto["file_id"]])
    result = attachment_parse.read_slice(dto["file_id"], offset=25, limit=5)

    assert result["ok"] is True
    assert result["from"] == 25
    assert result["to"] == 30
    assert "P023" in result["text"]
    assert "P027" in result["text"]


def test_read_slice_supports_sheet_selector(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes(rows=3))
    attachment_parse.build_context(thread, [dto["file_id"]])

    result = attachment_parse.read_slice(dto["file_id"], selector="汇总")
    assert result["ok"] is True
    assert "[汇总]" in result["text"]
    assert "班次 | 产量" in result["text"]
    assert "[扭矩]" not in result["text"]


def test_read_slice_requires_active_attachment(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes())
    attachment_parse._ACTIVE.clear()
    result = attachment_parse.read_slice(dto["file_id"])
    assert result["ok"] is False
    assert "不在本轮上下文" in result["error"]


def test_build_context_reports_missing_attachment(thread: str) -> None:
    ctx = attachment_parse.build_context(thread, ["no-such-attachment"])
    assert ctx["items"] == []
    assert ctx["missing"] == ["no-such-attachment"]
    assert "未找到" in ctx["text"]


def test_duplicate_content_reuses_existing_record(thread: str) -> None:
    # 同一次生成的字节：openpyxl 每次保存都会写当前时间，跨秒重造会得到不同 sha
    payload = _xlsx_bytes()
    first = attachment_parse.ingest(thread, "a.xlsx", payload)
    second = attachment_parse.ingest(thread, "a-copy.xlsx", payload)

    assert second["duplicated"] is True
    assert second["file_id"] == first["file_id"]
    assert len(attachment_store.list_files(thread)) == 1


def test_image_is_parsed_by_vision(thread: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_describe(path, **kwargs):
        return {"ok": True, "text": "图片类型：检测报告截图\n可见文字：扭矩 9.98 Nm", "error": None}

    monkeypatch.setattr(attachment_parse.mm_runtime, "describe_image", fake_describe)
    dto = attachment_parse.ingest(thread, "现场.png", b"\x89PNG\r\n\x1a\nfake-image")

    assert dto["kind"] == "image"
    assert dto["format"] == "image"
    assert dto["parseStatus"] == "ready"
    assert "扭矩 9.98" in dto["summary"]
    ctx = attachment_parse.build_context(thread, [dto["file_id"]])
    assert "图片类型" in ctx["text"]
    assert ctx["events"][0]["kind"] == "image"


def test_image_vision_failure_degrades_without_blocking(
    thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_describe(path, **kwargs):
        return {"ok": False, "text": "", "error": "模型不支持图片"}

    monkeypatch.setattr(attachment_parse.mm_runtime, "describe_image", fake_describe)
    dto = attachment_parse.ingest(thread, "现场.png", b"\x89PNG\r\n\x1a\nfake-image")

    assert dto["parseStatus"] == "failed"
    assert "请勿根据图片内容下结论" in dto["summary"]
    assert "模型不支持图片" in dto["error"]


def test_scanned_pdf_uses_vision_fallback(thread: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(attachment_parse.mm_runtime, "mm_enabled", lambda: True)

    def fake_pages(path, pages, **kwargs):
        return {
            "ok": True,
            "text": "### 第 1 页（视觉识别）\n检测报告：扭矩 9.98 Nm，判定 OK",
            "pages": [{"page": 1, "ok": True, "text": "扭矩 9.98 Nm"}],
            "warnings": [],
            "error": None,
        }

    monkeypatch.setattr(attachment_parse.mm_runtime, "describe_pdf_pages", fake_pages)
    dto = attachment_parse.ingest(thread, "扫描件.pdf", _blank_pdf_bytes())

    assert dto["format"] == "pdf"
    assert dto["parseStatus"] == "ready"
    assert "视觉识别" in dto["summary"]
    assert "9.98" in dto["summary"]

    # 全文解析仍只有页分隔线时，attachment_read 要用摘要里的视觉文本兜底
    attachment_parse.build_context(thread, [dto["file_id"]])
    result = attachment_parse.read_slice(dto["file_id"])
    assert result["ok"] is True
    assert "9.98" in result["text"]


def test_delete_removes_file_and_index(thread: str) -> None:
    dto = attachment_parse.ingest(thread, "扭矩抽样.xlsx", _xlsx_bytes())
    attachment_store.delete(thread, dto["stored_name"])

    assert attachment_store.list_files(thread) == []
    assert attachment_store.get_by_id(dto["file_id"]) is None
