# -*- coding: utf-8 -*-
"""core.doc_parse 的统一解析契约。

上层只关心两件事：摘要需要的「表格骨架 + 文本开头」，以及
``attachment_read`` 需要的「全文线性文本」。所以这里守的是：

* 所有格式都返回同一形状，失败 ``ok=False`` 不抛异常；
* ``full=True`` 能读到摘要预览之外的行（长表精读的前提）；
* 扫描件 PDF 标出 ``empty_pages``，供上层决定是否走视觉识别。
"""
from __future__ import annotations

import io
import struct

import pytest

from core import doc_parse


def _xlsx_bytes(rows: int = 30) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "明细"
    sheet.append(["序号", "数值"])
    for i in range(rows):
        sheet.append([i, i * 1.5])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _pptx_bytes() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "扭矩评审"
    slide.placeholders[1].text = "OP20 扭矩偏低\n需要复核"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "批次"
    table.cell(0, 1).text = "不良数"
    table.cell(1, 0).text = "B20261120"
    table.cell(1, 1).text = "7"
    slide.notes_slide.notes_text_frame.text = "结论：先复核 OP20"
    second = prs.slides.add_slide(prs.slide_layouts[5])
    second.shapes.title.text = "第二页"
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _docx_with_image_bytes() -> bytes:
    import docx
    from PIL import Image

    image = Image.effect_noise((240, 180), 90)
    image_buf = io.BytesIO()
    image.save(image_buf, format="PNG")
    image_buf.seek(0)

    document = docx.Document()
    document.add_heading("图文报告", level=1)
    document.add_paragraph("正文说明：OP20 扭矩偏低。")
    document.add_picture(image_buf)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _ppt_record(rec_type: int, payload: bytes, *, container: bool = False) -> bytes:
    """造一条 PowerPoint 二进制记录（单测 OLE 文本抽取用）。"""
    rec_ver = 0xF if container else 0
    return struct.pack("<HHI", rec_ver, rec_type, len(payload)) + payload


def test_parse_bytes_matches_parse_file(tmp_path) -> None:
    data = "中文说明\n第二行".encode("gb18030")
    path = tmp_path / "说明.txt"
    path.write_bytes(data)

    from_bytes = doc_parse.parse_bytes(data, ".txt")
    from_file = doc_parse.parse_file(path, ".txt")
    assert from_bytes["ok"] and from_file["ok"]
    assert from_bytes["text"] == from_file["text"] == "中文说明\n第二行"
    assert from_file["encoding"] in ("gbk", "gb18030")


def test_csv_sniffs_delimiter_and_builds_table() -> None:
    parsed = doc_parse.parse_bytes(b"Code;Torque\nP001;9.98\nP002;10.02\n", ".csv")

    assert parsed["ok"] is True
    assert parsed["format"] == "csv"
    assert parsed["tables"][0]["headers"] == ["Code", "Torque"]
    assert parsed["tables"][0]["rows"] == 2
    assert parsed["rows"] == 2


def test_json_reports_syntax_error_without_raising() -> None:
    parsed = doc_parse.parse_bytes(b"{broken", ".json")
    assert parsed["ok"] is False
    assert "JSON 语法错误" in parsed["error"]


def test_html_extracts_tables_and_strips_scripts() -> None:
    html = """<html><body><script>alert(1)</script>
    <h1>日报</h1><p>今日产量 120。</p>
    <table><tr><th>班次</th><th>产量</th></tr><tr><td>白班</td><td>120</td></tr></table>
    </body></html>""".encode("utf-8")
    parsed = doc_parse.parse_bytes(html, ".html")

    assert parsed["ok"] is True
    assert "日报" in parsed["text"] and "今日产量" in parsed["text"]
    assert "alert" not in parsed["text"]
    assert parsed["tables"][0]["headers"] == ["班次", "产量"]


def test_docx_keeps_heading_levels_and_tables() -> None:
    import docx

    document = docx.Document()
    document.add_heading("返修说明", level=1)
    document.add_paragraph("OP20 扭矩偏低。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "批次"
    table.cell(0, 1).text = "不良数"
    table.cell(1, 0).text = "B20261120"
    table.cell(1, 1).text = "7"
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = doc_parse.parse_bytes(buffer.getvalue(), ".docx")
    assert parsed["ok"] is True
    assert "# 返修说明" in parsed["text"]
    assert parsed["tables"][0]["headers"] == ["批次", "不良数"]
    assert parsed["tables"][0]["rows"] == 1


def test_docx_extracts_embedded_images() -> None:
    parsed = doc_parse.parse_bytes(_docx_with_image_bytes(), ".docx")

    assert parsed["ok"] is True
    assert parsed["images"] == 1
    assert len(parsed["embedded_images"]) == 1
    image = parsed["embedded_images"][0]
    assert image["ext"] == ".png"
    assert image["bytes"]
    assert "图文报告" in parsed["text"]
    assert any("已提取待视觉识别" in w for w in parsed["warnings"])


def test_docx_image_only_has_empty_text_but_image_bytes() -> None:
    import docx
    from PIL import Image

    image = Image.effect_noise((240, 180), 90)
    image_buf = io.BytesIO()
    image.save(image_buf, format="PNG")
    image_buf.seek(0)
    document = docx.Document()
    document.add_picture(image_buf)
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = doc_parse.parse_bytes(buffer.getvalue(), ".docx")
    assert parsed["images"] == 1
    assert parsed["text"] == ""
    assert len(parsed["embedded_images"]) == 1


def test_docx_tiny_image_is_skipped_by_min_bytes() -> None:
    import docx
    from PIL import Image

    image = Image.new("RGB", (2, 2), (255, 255, 255))
    image_buf = io.BytesIO()
    image.save(image_buf, format="PNG")
    image_buf.seek(0)
    document = docx.Document()
    document.add_picture(image_buf)
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = doc_parse.parse_bytes(buffer.getvalue(), ".docx")
    assert parsed["images"] == 1
    assert parsed["embedded_images"] == []
    assert any("尺寸过小" in w for w in parsed["warnings"])


def test_xlsx_summary_mode_only_previews_first_rows() -> None:
    parsed = doc_parse.parse_bytes(_xlsx_bytes(rows=30), ".xlsx")

    assert parsed["ok"] is True
    table = parsed["tables"][0]
    assert table["rows"] == 30
    assert len(table["preview"]) == 20, "摘要模式只保留 inline_table_rows 行"
    assert "完整数据可用 attachment_read 读取" in parsed["text"]


def test_xlsx_full_mode_reads_beyond_preview() -> None:
    parsed = doc_parse.parse_bytes(_xlsx_bytes(rows=30), ".xlsx", full=True)

    assert parsed["ok"] is True
    assert "29 | 43.5" in parsed["text"]
    assert parsed["tables"][0]["rows"] == 30
    # full 模式不只有预览 20 行
    assert parsed["text"].count("\n") > 25


def test_blank_pdf_reports_empty_pages() -> None:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)

    parsed = doc_parse.parse_bytes(buffer.getvalue(), ".pdf")
    assert parsed["ok"] is True
    assert parsed["pages"] == 1
    assert parsed["empty_pages"] == [1]
    assert parsed["text_chars"] == 0
    assert any("没有文本层" in w for w in parsed["warnings"])


@pytest.mark.parametrize(
    "data,name,needle",
    [
        (b"MZ\x90\x00", ".xlsx", "Excel 解析失败"),
        (b"not a docx", ".docx", "Word 解析失败"),
        (b"%PDF-broken", ".pdf", "PDF 打开失败"),
    ],
)
def test_corrupt_binary_returns_ok_false(data: bytes, name: str, needle: str) -> None:
    parsed = doc_parse.parse_bytes(data, name)
    assert parsed["ok"] is False
    assert needle in str(parsed["error"])


def test_pptx_extracts_slides_text_tables_and_notes() -> None:
    parsed = doc_parse.parse_bytes(_pptx_bytes(), ".pptx")

    assert parsed["ok"] is True
    assert parsed["format"] == "pptx"
    assert parsed["pages"] == 2
    assert "第 1 页幻灯片" in parsed["text"]
    assert "扭矩评审" in parsed["text"]
    assert "【备注】结论：先复核 OP20" in parsed["text"]
    assert parsed["tables"][0]["headers"] == ["批次", "不良数"]
    assert parsed["tables"][0]["rows"] == 1
    assert "第二页" in parsed["text"]


def test_pptx_full_mode_keeps_all_table_rows() -> None:
    parsed = doc_parse.parse_bytes(_pptx_bytes(), ".pptx", full=True)
    assert parsed["ok"] is True
    assert "B20261120 | 7" in parsed["text"]


def test_corrupt_pptx_is_ok_false() -> None:
    parsed = doc_parse.parse_bytes(b"not a pptx", ".pptx")
    assert parsed["ok"] is False
    assert "PPT 解析失败" in str(parsed["error"])


def test_legacy_ppt_text_records_are_extracted() -> None:
    """不依赖真 .ppt 文件：直接验证 TextCharsAtom / TextBytesAtom 的记录遍历。"""
    stream = b"".join(
        [
            _ppt_record(4000, "旧版演示文稿".encode("utf-16-le")),
            _ppt_record(1011, b"\x00" * 4),
            _ppt_record(4008, "第二段".encode("gb18030")),
        ]
    )
    text, slides = doc_parse._ppt_text_from_stream(stream)
    assert "旧版演示文稿" in text
    assert "第二段" in text
    assert slides == 1


def test_corrupt_ppt_is_ok_false_with_actionable_hint() -> None:
    parsed = doc_parse.parse_bytes(b"not an ole file", ".ppt")
    assert parsed["ok"] is False
    assert "旧版 .ppt" in str(parsed["error"])
    assert "另存为 .pptx" in str(parsed["error"])


def test_legacy_doc_is_rejected_with_clear_reason() -> None:
    parsed = doc_parse.parse_bytes(b"whatever", ".doc")
    assert parsed["ok"] is False
    assert "另存为 .docx" in parsed["error"]
