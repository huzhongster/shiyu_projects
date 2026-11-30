# -*- coding: utf-8 -*-
"""core.doc_parse —— 把用户上传的文档统一解析成「文本 + 表格 + 结构统计」。

## 为什么统一形状

上层（``core.attachment_parse``）只有两种诉求：

1. **拼进 Prompt 的摘要** —— 需要一眼看懂的骨架：标题层级、表头、前 N 行；
2. **按需精读** —— 需要原文/整表，交给 ``attachment_read`` 工具按区间取。

所以这里不追求「完美还原排版」，只保证同一份结果对象同时满足这两件事::

    {
      "ok": True,
      "format": "xlsx",          # text / markdown / csv / tsv / json / html / docx / xlsx / xls / pdf / pptx / ppt
      "text": "...",             # 线性文本（attachment_read 切片读它）
      "chars": 12345,
      "pages": 0, "sheets": 3, "rows": 1203,
      "tables": [{"name","cols","rows","headers","preview","note"}],
      "warnings": ["第 2 页没有文本层，疑似扫描件"],
      "empty_pages": [2],
      "error": None,
    }

失败**不抛异常**：``ok=False`` + ``error`` 由调用方决定怎么降级 —— 附件解析
不出来不该让整轮问答失败。

``full=True`` 是给 ``attachment_read`` 用的：xlsx/xls 展开全部行、docx 展开
全部表格行、PDF 读取全部页（仍受 :data:`MAX_TEXT_CHARS` 上限约束）。默认
``full=False`` 只取摘要需要的表头 + 预览行，避免把几十万行读进内存。

## 依赖

``python-docx`` / ``python-pptx`` / ``openpyxl`` / ``xlrd`` / ``pypdf`` / ``olefile``
全部**惰性导入**：缺包时
只让对应格式返回 ``ok=False``，不影响其它格式，也不影响服务启动。
"""
from __future__ import annotations

import csv
import hashlib
import html as html_mod
import io
import json
import logging
import re
import shutil
import struct
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Union

logger = logging.getLogger("mes.doc_parse")

__all__ = ["parse_file", "parse_bytes", "MAX_TEXT_CHARS"]

Source = Union[Path, str, bytes, bytearray]

#: 线性文本上限：再长的文档也只用前 40 万字符喂给 ``attachment_read``
#: （够覆盖 200 页正文；超出部分靠「未收录」提示，不静默丢）。
MAX_TEXT_CHARS = 400_000

_TEXT_FORMATS = {
    ".txt": "text",
    ".log": "text",
    ".sql": "text",
    ".md": "markdown",
}

#: 编码回退顺序：BOM → 标准 UTF-8 → 中文 Windows 常见编码 → 兜底
_ENCODINGS = ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1")

_PDF_PAGE_LIMIT_HINT = 200


# ============================================================
# 工具
# ============================================================
def _empty(fmt: str, error: str | None = None) -> dict[str, Any]:
    return {
        "ok": error is None,
        "format": fmt,
        "text": "",
        "chars": 0,
        "text_chars": 0,
        "pages": 0,
        "sheets": 0,
        "rows": 0,
        "tables": [],
        "warnings": [],
        "empty_pages": [],
        "images": 0,
        "embedded_images": [],
        "encoding": "binary",
        "error": error,
    }


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_TEXT_CHARS:
        return text, False
    return text[:MAX_TEXT_CHARS], True


def _decode(raw: bytes) -> tuple[str, str]:
    """按 ``_ENCODINGS`` 逐个尝试，返回 ``(text, encoding)``。"""
    for enc in _ENCODINGS:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def _read_bytes(src: Source) -> bytes:
    if isinstance(src, (bytes, bytearray)):
        return bytes(src)
    return Path(src).read_bytes()


def _source_name(src: Source) -> str:
    return Path(src).name if not isinstance(src, (bytes, bytearray)) else "upload"


def _cell(value: Any) -> str:
    """单元格值 → 一行文本（去浮点尾巴、日期格式化、转义竖线）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.hour == value.minute == value.second == 0:
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):  # NaN / Inf
            return ""
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text or "0"
    text = str(value)
    return text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("|", "\\|").strip()


def _table(
    name: str,
    rows: list[list[Any]],
    *,
    total_rows: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """从二维原始行构造表格摘要（表头 + 预览行）。"""
    body = [[_cell(c) for c in row] for row in rows]
    headers = body[0] if body else []
    cols = max((len(r) for r in body), default=0)
    return {
        "name": name,
        "cols": cols,
        "rows": int(total_rows if total_rows is not None else max(0, len(body) - 1)),
        "headers": headers,
        "preview": body[1:] if len(body) > 1 else [],
        "note": note,
    }


def _table_to_text(t: dict[str, Any], limit: int | None = 60) -> str:
    """把表格摘要序列化成 ``|`` 分隔的纯文本（供 attachment_read 读取）。"""
    lines = [f"[{t['name']}] {t['rows']} 行 × {t['cols']} 列"]
    if t.get("headers"):
        lines.append(" | ".join(t["headers"]))
    rows = t.get("preview") or []
    if limit is not None:
        rows = rows[:limit]
    for row in rows:
        lines.append(" | ".join(row))
    return "\n".join(lines)


def _row_line(row: list[Any]) -> str:
    return " | ".join(_cell(c) for c in row).strip()


# ============================================================
# 纯文本类
# ============================================================
def _parse_plain(src: Source, ext: str) -> dict[str, Any]:
    raw = _read_bytes(src)
    text, enc = _decode(raw)
    text, truncated = _clip(text)
    out = _empty(_TEXT_FORMATS.get(ext, "text"))
    out["text"] = text
    out["chars"] = len(text)
    out["rows"] = text.count("\n") + (1 if text else 0)
    out["encoding"] = enc
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    return out


def _parse_delimited(src: Source, fmt: str, ext: str, limits: dict[str, Any],
                     *, full: bool) -> dict[str, Any]:
    """CSV / TSV：分隔符嗅探 + 表头摘要 + 线性文本。"""
    raw = _read_bytes(src)
    text, enc = _decode(raw)
    sample = text[:8192]
    if ext == ".tsv":
        delimiter = "\t"
    else:
        delimiter = ","
        best = 0
        for cand in (",", ";", "\t", "|"):
            n = sample.count(cand)
            if n > best:
                best, delimiter = n, cand

    rows: list[list[str]] = []
    total = 0
    text_lines: list[str] = []
    used = 0
    max_preview = int(limits.get("inline_table_rows") or 20)
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            total += 1
            if total <= max_preview + 1:
                rows.append([str(cell) for cell in row])
            if full and used < MAX_TEXT_CHARS:
                line = _row_line(row)
                text_lines.append(line)
                used += len(line) + 1
    except csv.Error as exc:
        out = _empty(fmt, f"CSV 解析失败：{exc}")
        out["text"] = text[:MAX_TEXT_CHARS]
        return out

    name = _source_name(src)
    table = _table(name, rows, total_rows=max(0, total - 1), note=f"分隔符 {delimiter!r}")
    out = _empty(fmt)
    out["rows"] = max(0, total - 1)
    out["tables"] = [table]
    if full:
        body, truncated = _clip("\n".join(text_lines))
    else:
        # 摘要模式：表格已经提供骨架，线性文本只保留表头 + 预览行
        body, truncated = _clip(_table_to_text(table, limit=None))
    out["text"] = body
    out["chars"] = len(body)
    out["encoding"] = enc
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    return out


def _parse_json(src: Source) -> dict[str, Any]:
    raw = _read_bytes(src)
    text, enc = _decode(raw)
    out = _empty("json")
    try:
        data = json.loads(text)
        pretty = json.dumps(data, ensure_ascii=False, indent=2)
    except (ValueError, TypeError) as exc:
        out["ok"] = False
        out["error"] = f"JSON 语法错误：{exc}"
        pretty = text
    pretty, truncated = _clip(pretty)
    out["text"] = pretty
    out["chars"] = len(pretty)
    out["rows"] = pretty.count("\n") + (1 if pretty else 0)
    out["encoding"] = enc
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    return out


# ============================================================
# HTML
# ============================================================
_HTML_DROP = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.I | re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HTML_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.I | re.S)
_HTML_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_HTML_CELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.I | re.S)
_HTML_BREAK = re.compile(r"<br\b[^>]*>|</(p|div|li|h[1-6]|tr|section|article)>", re.I)
_HTML_TAG = re.compile(r"<[^>]+>", re.S)
_BLANK = re.compile(r"\n{3,}")


def _strip_tags(fragment: str) -> str:
    text = _HTML_BREAK.sub("\n", fragment)
    text = _HTML_TAG.sub("", text)
    return html_mod.unescape(text)


def _parse_html(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """极简 HTML 正文提取：去脚本样式 → 表格转摘要 → 其余压成纯文本。

    不引入 BeautifulSoup：附件里的 HTML 通常是导出的报告，能取到文字与表格
    结构即可，多一个解析库就多一处版本风险。
    """
    raw = _read_bytes(src)
    text, enc = _decode(raw)
    body = _HTML_COMMENT.sub("", _HTML_DROP.sub("", text))
    max_preview = int(limits.get("inline_table_rows") or 20)

    tables: list[dict[str, Any]] = []
    for block in _HTML_TABLE.findall(body):
        rows: list[list[str]] = []
        total = 0
        for row_html in _HTML_ROW.findall(block):
            cells = [_strip_tags(c).strip() for c in _HTML_CELL.findall(row_html)]
            if any(cells):
                total += 1
                if full or total <= max_preview + 1:
                    rows.append(cells)
        if rows:
            tables.append(_table(f"表格{len(tables) + 1}", rows,
                                 total_rows=max(0, total - 1)))
        body = body.replace(block, "\n", 1)

    plain = _strip_tags(body)
    plain = "\n".join(line.strip() for line in plain.splitlines())
    plain = _BLANK.sub("\n\n", plain).strip()

    chunks = [plain]
    for t in tables:
        chunks.append("")
        chunks.append(_table_to_text(t, limit=None if full else max_preview))
    combined, truncated = _clip("\n".join(chunks).strip())

    out = _empty("html")
    out["text"] = combined
    out["chars"] = len(combined)
    out["rows"] = combined.count("\n") + (1 if combined else 0)
    out["tables"] = tables
    out["encoding"] = enc
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not combined:
        out["warnings"].append("未提取到文本（页面可能由脚本动态渲染）")
    return out


# ============================================================
# Word
# ============================================================
def _heading_of(style_name: str) -> int:
    """``Heading 2`` / ``标题 2`` → 2；非标题返回 0。"""
    text = str(style_name or "")
    for token in ("Heading", "标题"):
        if text.startswith(token):
            digits = "".join(ch for ch in text[len(token):] if ch.isdigit())
            try:
                return max(1, min(6, int(digits or 1)))
            except ValueError:
                return 1
    return 0


_DOCX_IMAGE_MIME_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/webp": ".webp",
}
_DOCX_BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
_DOCX_R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"


def _docx_image_ext(part: Any) -> str:
    mime = str(getattr(part, "content_type", "") or "").lower()
    if mime in _DOCX_IMAGE_MIME_EXT:
        return _DOCX_IMAGE_MIME_EXT[mime]
    name = str(getattr(getattr(part, "partname", None), "name", "") or "")
    ext = Path(name).suffix.lower()
    if ext in set(_DOCX_IMAGE_MIME_EXT.values()):
        return ext
    return ""


def _docx_embedded_images(doc: Any, limits: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    """按正文出现顺序提取 docx 内嵌图片。

    Returns:
        ``(images, total, skipped)``；images 元素为
        ``{"name", "ext", "bytes", "sha256"}``，只包含可交给视觉模型的格式。
    """
    enabled = bool(limits.get("docx_images_enabled", True))
    # 注意用 dict.get 的默认值而不是 ``or``：显式配置 0 表示「不限/不过滤」
    max_images = max(0, int(limits.get("docx_image_max", 10)))
    min_bytes = max(0, int(limits.get("docx_image_min_bytes", 4096)))

    images: list[dict[str, Any]] = []
    total = 0
    skipped = 0
    seen: set[str] = set()
    try:
        blips = list(doc.element.body.iter(_DOCX_BLIP))
    except Exception:  # noqa: BLE001 - 结构异常时退回关系表统计
        blips = []

    for blip in blips:
        rid = blip.get(_DOCX_R_EMBED)
        if not rid:
            continue
        try:
            part = doc.part.related_parts.get(rid)
        except Exception:  # noqa: BLE001
            part = None
        blob = getattr(part, "blob", None) if part is not None else None
        if not blob:
            continue
        total += 1
        if not enabled:
            continue
        ext = _docx_image_ext(part)
        if not ext:
            skipped += 1
            continue
        if len(blob) < min_bytes:
            skipped += 1
            continue
        digest = hashlib.sha1(blob).hexdigest()
        if digest in seen:
            continue  # 同一张图被复用，只识别一次
        seen.add(digest)
        if len(images) >= max_images:
            skipped += 1
            continue
        name = str(getattr(getattr(part, "partname", None), "name", "") or f"image{len(images) + 1}{ext}")
        images.append({"name": name, "ext": ext, "bytes": blob, "sha256": digest})

    if total == 0:
        # 没有正文 blip（可能是旧式 DrawingML 或图片全在页眉页脚）：只统计关系数
        try:
            total = sum(
                1 for rel in doc.part.rels.values()
                if "image" in str(getattr(rel, "reltype", ""))
            )
        except Exception:  # noqa: BLE001
            total = 0
    return images, total, skipped


def _parse_docx(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    try:
        from docx import Document  # type: ignore
        from docx.table import Table  # type: ignore
        from docx.text.paragraph import Paragraph  # type: ignore
    except ImportError:
        return _empty("docx", "缺少 python-docx 依赖（pip install python-docx）")

    try:
        source = str(src) if not isinstance(src, (bytes, bytearray)) else io.BytesIO(bytes(src))
        doc = Document(source)
    except Exception as exc:  # noqa: BLE001 - 加密/损坏的 docx 都走这里
        return _empty("docx", f"Word 解析失败：{type(exc).__name__}: {exc}")

    lines: list[str] = []
    tables: list[dict[str, Any]] = []
    embedded_images, image_total, image_skipped = _docx_embedded_images(doc, limits)
    max_rows = int(limits.get("inline_table_rows") or 20)

    for child in doc.element.body.iterchildren():
        tag = str(child.tag).rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            text = " ".join((para.text or "").split())
            if not text:
                continue
            level = _heading_of(getattr(getattr(para, "style", None), "name", ""))
            lines.append(("#" * level + " " + text) if level else text)
        elif tag == "tbl":
            table = Table(child, doc)
            rows: list[list[str]] = []
            total = max(0, len(table.rows) - 1)
            for row_idx, row in enumerate(table.rows):
                if not full and row_idx > max_rows:
                    break
                rows.append([cell.text for cell in row.cells])
            if rows:
                t = _table(f"表格{len(tables) + 1}", rows, total_rows=total)
                tables.append(t)
                lines.append("")
                lines.append(_table_to_text(t, limit=None if full else max_rows))
                lines.append("")
        elif tag == "sdt":
            # 内容控件里的段落（目录、封面常见），压平取文本
            text = " ".join("".join(child.itertext()).split())
            if text:
                lines.append(text)

    text = "\n".join(lines).strip()
    text, truncated = _clip(text)
    out = _empty("docx")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = tables
    out["rows"] = len(lines)
    out["images"] = image_total
    out["embedded_images"] = embedded_images
    if image_total:
        if not bool(limits.get("docx_images_enabled", True)):
            out["warnings"].append(
                f"文档内含 {image_total} 张图片，图片多模态解析已关闭（docx_images_enabled=false）"
            )
        elif embedded_images:
            out["warnings"].append(
                f"文档内含 {image_total} 张图片，其中 {len(embedded_images)} 张已提取待视觉识别"
            )
        else:
            out["warnings"].append(f"文档内含 {image_total} 张图片，但没有可识别的图片格式")
        if image_skipped:
            out["warnings"].append(f"有 {image_skipped} 张图片因尺寸过小/超出数量限制被跳过")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not text:
        out["warnings"].append("未提取到文本（可能是扫描版/图片型文档）")
    return out


# ============================================================
# Excel
# ============================================================
def _parse_xlsx(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return _empty("xlsx", "缺少 openpyxl 依赖（pip install openpyxl）")

    try:
        source = str(src) if not isinstance(src, (bytes, bytearray)) else io.BytesIO(bytes(src))
        wb = load_workbook(source, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - 损坏/加密工作簿
        return _empty("xlsx", f"Excel 解析失败：{type(exc).__name__}: {exc}")

    max_sheets = int(limits.get("inline_sheets") or 3)
    max_rows = int(limits.get("inline_table_rows") or 20)
    tables: list[dict[str, Any]] = []
    chunks: list[str] = []
    total_rows = 0
    used = 0
    sheet_names = list(getattr(wb, "sheetnames", []) or [])
    try:
        for idx, ws in enumerate(wb.worksheets):
            height = int(getattr(ws, "max_row", 0) or 0)
            width = int(getattr(ws, "max_column", 0) or 0)
            # max_row 含表头；空白行在下面按实际内容再扣
            preview_rows: list[list[Any]] = []
            data_rows = 0
            chunk_lines: list[str] = []
            for row in ws.iter_rows(values_only=True):
                values = list(row or [])
                if all(_cell(cell) == "" for cell in values):
                    continue  # 跳过整行空白（Excel 文件尾部常见几万行空行）
                data_rows += 1
                if len(preview_rows) <= max_rows:
                    preview_rows.append(values)
                if full and used < MAX_TEXT_CHARS:
                    line = _row_line(values)
                    chunk_lines.append(line)
                    used += len(line) + 1
            total_rows += max(0, data_rows - 1)
            if idx >= max_sheets and not full:
                chunks.append(
                    f"[{ws.title}] 另有 {max(0, data_rows - 1)} 行（未展开，"
                    f"已超出 {max_sheets} 张表的上限）"
                )
                continue
            if not preview_rows and not chunk_lines:
                tables.append(_table(ws.title, [], total_rows=0, note="空表"))
                chunks.append(f"[{ws.title}] 空表")
                continue
            t = _table(ws.title, preview_rows,
                       total_rows=max(0, data_rows - 1),
                       note=f"{width} 列" if width else "")
            tables.append(t)
            if full:
                # 全量模式直接给线性行文本（attachment_read 按行切片），
                # 保留 [sheet] 标记，selector 才能定位到某张表
                chunks.append(f"[{ws.title}] {max(0, data_rows - 1)} 行 × {t.get('cols') or 0} 列")
                if chunk_lines:
                    chunks.extend(chunk_lines)
                else:
                    chunks.append(_table_to_text(t, limit=None))
            else:
                chunks.append(_table_to_text(t, limit=max_rows))
            chunks.append("")
            if data_rows - 1 > max_rows and not full:
                chunks.append(
                    f"（仅预览前 {max_rows} 行，完整数据可用 attachment_read 读取）"
                )
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001  # pragma: no cover
            pass

    text, truncated = _clip("\n".join(chunks).strip())
    out = _empty("xlsx")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = tables
    out["sheets"] = len(sheet_names)
    out["sheet_names"] = sheet_names
    out["rows"] = total_rows
    if out["sheets"] > max_sheets and not full:
        out["warnings"].append(f"共 {out['sheets']} 张表，仅解析前 {max_sheets} 张")
    if truncated:
        out["warnings"].append(f"预览文本超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not tables:
        out["warnings"].append("工作表为空")
    return out


def _parse_xls(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    try:
        import xlrd  # type: ignore
    except ImportError:
        return _empty("xls", "缺少 xlrd 依赖（pip install xlrd）")

    try:
        if isinstance(src, (bytes, bytearray)):
            wb = xlrd.open_workbook(file_contents=bytes(src))
        else:
            wb = xlrd.open_workbook(str(src))
    except Exception as exc:  # noqa: BLE001 - XLRDError / 加密 / 伪装
        return _empty("xls", f"Excel(.xls) 解析失败：{type(exc).__name__}: {exc}")

    max_sheets = int(limits.get("inline_sheets") or 3)
    max_rows = int(limits.get("inline_table_rows") or 20)
    tables: list[dict[str, Any]] = []
    chunks: list[str] = []
    total_rows = 0
    used = 0
    names = list(wb.sheet_names())
    for idx, name in enumerate(names):
        sheet = wb.sheet_by_name(name)
        preview_rows: list[list[str]] = []
        data_rows = 0
        chunk_lines: list[str] = []
        for row_index in range(sheet.nrows):
            values: list[str] = []
            for col in range(sheet.ncols):
                cell_type = sheet.cell_type(row_index, col)
                raw = sheet.cell_value(row_index, col)
                if cell_type == xlrd.XL_CELL_DATE:
                    try:
                        values.append(_cell(xlrd.xldate_as_datetime(raw, wb.datemode)))
                    except (ValueError, OverflowError):
                        values.append(str(raw))
                elif cell_type in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    values.append("")
                elif cell_type == xlrd.XL_CELL_BOOLEAN:
                    values.append("TRUE" if raw else "FALSE")
                elif cell_type == xlrd.XL_CELL_ERROR:
                    values.append("")
                else:
                    values.append(_cell(raw))
            if all(not cell for cell in values):
                continue
            data_rows += 1
            if len(preview_rows) <= max_rows:
                preview_rows.append(values)
            if full and used < MAX_TEXT_CHARS:
                line = " | ".join(values)
                chunk_lines.append(line)
                used += len(line) + 1
        total_rows += max(0, data_rows - 1)
        if idx >= max_sheets and not full:
            chunks.append(
                f"[{name}] 另有 {max(0, data_rows - 1)} 行（未展开，"
                f"已超出 {max_sheets} 张表的上限）"
            )
            continue
        if not preview_rows and not chunk_lines:
            tables.append(_table(name, [], total_rows=0, note="空表"))
            chunks.append(f"[{name}] 空表")
            continue
        t = _table(name, preview_rows, total_rows=max(0, data_rows - 1))
        tables.append(t)
        if full:
            chunks.append(f"[{name}] {max(0, data_rows - 1)} 行 × {t.get('cols') or 0} 列")
            if chunk_lines:
                chunks.extend(chunk_lines)
            else:
                chunks.append(_table_to_text(t, limit=None))
        else:
            chunks.append(_table_to_text(t, limit=max_rows))
        chunks.append("")
        if data_rows - 1 > max_rows and not full:
            chunks.append(
                f"（仅预览前 {max_rows} 行，完整数据可用 attachment_read 读取）"
            )

    text, truncated = _clip("\n".join(chunks).strip())
    out = _empty("xls")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = tables
    out["sheets"] = len(names)
    out["sheet_names"] = names
    out["rows"] = total_rows
    if out["sheets"] > max_sheets and not full:
        out["warnings"].append(f"共 {out['sheets']} 张表，仅解析前 {max_sheets} 张")
    if truncated:
        out["warnings"].append(f"预览文本超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not tables:
        out["warnings"].append("工作表为空")
    return out


# ============================================================
# PowerPoint
# ============================================================
def _pptx_shape_text(shape: Any) -> str:
    try:
        if getattr(shape, "has_text_frame", False):
            return str(shape.text_frame.text or "").strip()
    except Exception:  # noqa: BLE001 - 个别占位符没有 text_frame
        return ""
    return ""


def _parse_pptx(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """PowerPoint（.pptx）：逐页提取文本、表格、备注，统计图片/图表。"""
    try:
        from pptx import Presentation  # type: ignore
        from pptx.enum.shapes import MSO_SHAPE_TYPE  # type: ignore
    except ImportError:
        return _empty("pptx", "缺少 python-pptx 依赖（pip install python-pptx）")

    try:
        source = str(src) if not isinstance(src, (bytes, bytearray)) else io.BytesIO(bytes(src))
        prs = Presentation(source)
    except Exception as exc:  # noqa: BLE001 - 损坏/加密/伪装成 pptx
        return _empty("pptx", f"PPT 解析失败：{type(exc).__name__}: {exc}")

    max_rows = int(limits.get("inline_table_rows") or 20)
    lines: list[str] = []
    tables: list[dict[str, Any]] = []
    images = 0
    charts = 0
    slides = 0

    for slide_index, slide in enumerate(prs.slides, start=1):
        slides += 1
        slide_lines: list[str] = []

        def walk(shapes: Any) -> None:
            nonlocal images, charts
            for shape in shapes:
                shape_type = getattr(shape, "shape_type", None)
                if shape_type == MSO_SHAPE_TYPE.GROUP and hasattr(shape, "shapes"):
                    walk(shape.shapes)
                    continue
                if getattr(shape, "has_table", False):
                    raw_rows: list[list[str]] = []
                    for row in shape.table.rows:
                        raw_rows.append([(cell.text or "").strip() for cell in row.cells])
                    if raw_rows:
                        table = _table(
                            f"第{slide_index}页表格{len(tables) + 1}",
                            raw_rows if full else raw_rows[: max_rows + 1],
                            total_rows=max(0, len(raw_rows) - 1),
                        )
                        tables.append(table)
                        slide_lines.append("")
                        slide_lines.append(_table_to_text(table, limit=None if full else max_rows))
                        slide_lines.append("")
                    continue
                if getattr(shape, "has_chart", False):
                    charts += 1
                    try:
                        chart_type = str(getattr(shape.chart, "chart_type", "") or "")
                    except Exception:  # noqa: BLE001
                        chart_type = ""
                    slide_lines.append(f"[图表] {chart_type}".strip())
                    continue
                if shape_type == MSO_SHAPE_TYPE.PICTURE:
                    images += 1
                    continue
                text = _pptx_shape_text(shape)
                if text:
                    slide_lines.extend(line.strip() for line in text.splitlines() if line.strip())

        walk(slide.shapes)

        # 演讲者备注：对「按备注讲口径」的培训/评审 PPT 很有用
        try:
            if getattr(slide, "has_notes_slide", False):
                notes = str(slide.notes_slide.notes_text_frame.text or "").strip()
                if notes:
                    slide_lines.append("【备注】" + " ".join(notes.splitlines()))
        except Exception:  # noqa: BLE001 - 备注结构异常不影响正文
            pass

        lines.append(f"--- 第 {slide_index} 页幻灯片 ---")
        lines.extend(slide_lines)

    text, truncated = _clip("\n".join(lines).strip())
    out = _empty("pptx")
    out["text"] = text
    out["chars"] = len(text)
    out["pages"] = slides
    out["rows"] = len(lines)
    out["tables"] = tables
    if images:
        out["warnings"].append(f"演示文稿内含 {images} 张图片，仅统计未解析内容")
    if charts:
        out["warnings"].append(f"演示文稿内含 {charts} 个图表，仅记录类型未展开数据")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not text:
        out["warnings"].append("未提取到文本（幻灯片可能只有图片/图表）")
    return out


def _ppt_bytes_text(raw: bytes) -> str:
    """旧版 .ppt 的 ``TextBytesAtom`` 是 8 位字符：优先按中文代码页解。"""
    best = ""
    best_score = -10**9
    for enc in ("gb18030", "cp1252", "latin-1"):
        try:
            candidate = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        cjk = sum(1 for ch in candidate if "\u4e00" <= ch <= "\u9fff")
        ctrl = sum(1 for ch in candidate if ord(ch) < 32 and ch not in "\r\n\t")
        score = cjk * 3 - ctrl
        if score > best_score:
            best, best_score = candidate, score
    return best


def _ppt_walk_records(
    data: bytes,
    start: int,
    end: int,
    depth: int,
    chunks: list[str],
    counters: dict[str, int],
) -> None:
    """遍历 PowerPoint Document 二进制记录树，抓 ``TextCharsAtom`` / ``TextBytesAtom``。

    记录头 8 字节：``recVer(4bit)|recInstance(12bit)``、``recType(uint16)``、
    ``recLen(uint32)``；``recVer == 0xF`` 的是容器，payload 里还有子记录。
    """
    if depth > 32:
        return
    pos = start
    limit = min(end, len(data))
    while pos + 8 <= limit:
        word, rec_type, rec_len = struct.unpack_from("<HHI", data, pos)
        rec_ver = word & 0xF
        payload_start = pos + 8
        payload_end = min(limit, payload_start + int(rec_len))
        if payload_end < payload_start:
            break
        try:
            if rec_type == 4000:  # TextCharsAtom：UTF-16LE
                text = data[payload_start:payload_end].decode("utf-16-le", errors="ignore")
                if text.strip():
                    chunks.append(text)
            elif rec_type == 4008:  # TextBytesAtom：8 位字符
                text = _ppt_bytes_text(data[payload_start:payload_end])
                if text.strip():
                    chunks.append(text)
            elif rec_type == 1011:  # SlidePersistAtom
                counters["slides"] += 1
            elif rec_ver == 0xF and rec_len > 0:
                _ppt_walk_records(data, payload_start, payload_end, depth + 1, chunks, counters)
        except Exception as exc:  # noqa: BLE001 - 单条记录坏了继续走
            logger.debug("[doc_parse.ppt] 记录解析失败 type=%s：%s", rec_type, exc)
        if payload_end <= pos:
            break
        pos = payload_end


def _ppt_text_from_stream(stream: bytes) -> tuple[str, int]:
    """从 PowerPoint Document 流提取纯文本，返回 ``(text, slide_count)``。"""
    chunks: list[str] = []
    counters = {"slides": 0}
    _ppt_walk_records(stream, 0, len(stream), 0, chunks, counters)

    raw = "\n".join(chunks)
    raw = raw.replace("\x00", "").replace("\x0b", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in raw.splitlines():
        text = " ".join(line.split())
        if text and (not lines or lines[-1] != text):
            lines.append(text)
    return "\n".join(lines), int(counters["slides"])


def _convert_ppt_with_soffice(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any] | None:
    """有 LibreOffice 时先转 pptx（保留表格/版式）；没有就返回 None 走 OLE 兜底。"""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="ppt-convert-") as tmp:
            tmp_dir = Path(tmp)
            if isinstance(src, (bytes, bytearray)):
                input_path = tmp_dir / "input.ppt"
                input_path.write_bytes(bytes(src))
            else:
                input_path = Path(src)
            out_dir = tmp_dir / "out"
            out_dir.mkdir()
            profile = (tmp_dir / "profile").as_uri()
            cmd = [
                exe, f"-env:UserInstallation={profile}", "--headless", "--norestore",
                "--convert-to", "pptx", "--outdir", str(out_dir), str(input_path),
            ]
            subprocess.run(cmd, timeout=90, check=False, capture_output=True)
            converted = out_dir / (input_path.stem + ".pptx")
            if not converted.is_file():
                return None
            parsed = _parse_pptx(converted, limits, full=full)
            if parsed.get("ok"):
                parsed["format"] = "ppt"
                parsed["warnings"].insert(0, "旧版 .ppt 已通过 LibreOffice 转换为 pptx 后解析")
                return parsed
            return None
    except Exception as exc:  # noqa: BLE001 - 转换失败就回退 OLE
        logger.debug("[doc_parse.ppt] LibreOffice 转换失败：%s", exc)
        return None


def _parse_ppt(src: Source, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """旧版 PowerPoint（.ppt）：LibreOffice 优先，缺失时用 olefile 抽文本。"""
    converted = _convert_ppt_with_soffice(src, limits, full=full)
    if converted is not None:
        return converted

    try:
        import olefile  # type: ignore
    except ImportError:
        return _empty(
            "ppt",
            "旧版 .ppt 解析需要 olefile 或 LibreOffice；请安装 olefile，"
            "或把文件另存为 .pptx 后重试",
        )

    raw = _read_bytes(src)
    try:
        ole = olefile.OleFileIO(io.BytesIO(raw))
    except Exception as exc:  # noqa: BLE001 - 不是 OLE/已损坏/加密
        return _empty(
            "ppt",
            f"旧版 .ppt 打开失败：{type(exc).__name__}: {exc}；"
            "可能不是 PowerPoint 97-2003 文件，请另存为 .pptx 后重试",
        )
    try:
        if not ole.exists("PowerPoint Document"):
            return _empty("ppt", "这不是有效的 PowerPoint 97-2003 文件（缺少 PowerPoint Document 流）")
        stream = ole.openstream("PowerPoint Document").read()
    except Exception as exc:  # noqa: BLE001
        return _empty("ppt", f"旧版 .ppt 读取失败：{type(exc).__name__}: {exc}")
    finally:
        try:
            ole.close()
        except Exception:  # noqa: BLE001  # pragma: no cover
            pass

    text, slides = _ppt_text_from_stream(stream)
    out = _empty("ppt")
    out["text"], truncated = _clip(text)
    out["chars"] = len(out["text"])
    out["pages"] = slides
    out["rows"] = out["text"].count("\n") + (1 if out["text"] else 0)
    out["warnings"].append("旧版 .ppt 采用兼容文本抽取，版式/表格可能不完整；建议另存为 .pptx")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not out["text"]:
        return _empty(
            "ppt",
            "未从旧版 .ppt 提取到文本（可能只有图片/图表，或格式已损坏）；"
            "请另存为 .pptx 后重试",
        )
    return out


# ============================================================
# PDF
# ============================================================
def _parse_pdf(src: Source, *, full: bool) -> dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return _empty("pdf", "缺少 pypdf 依赖（pip install pypdf）")

    try:
        source = str(src) if not isinstance(src, (bytes, bytearray)) else io.BytesIO(bytes(src))
        reader = PdfReader(source)
        if getattr(reader, "is_encrypted", False):
            try:
                if not reader.decrypt(""):
                    return _empty("pdf", "PDF 已加密，需要密码才能解析")
            except Exception as exc:  # noqa: BLE001
                return _empty("pdf", f"PDF 已加密，无法解析：{type(exc).__name__}")
        pages = len(reader.pages)
    except Exception as exc:  # noqa: BLE001
        return _empty("pdf", f"PDF 打开失败：{type(exc).__name__}: {exc}")

    chunks: list[str] = []
    empty_pages: list[int] = []
    total = 0
    read_pages = 0
    for i, page in enumerate(reader.pages, start=1):
        if total > MAX_TEXT_CHARS:
            chunks.append("（已超过文本上限，后续页面未收录）")
            break
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - 单页失败不该毁掉整个文档
            text = ""
            logger.debug("[doc_parse.pdf] 第 %s 页取文本失败：%s", i, exc)
        read_pages = i
        text = text.replace("\x00", "").strip()
        if not text:
            empty_pages.append(i)
        chunks.append(f"--- 第 {i} 页 ---")
        chunks.append(text)
        total += len(text)

    out = _empty("pdf")
    out["text"], truncated = _clip("\n".join(chunks).strip())
    out["chars"] = len(out["text"])
    out["text_chars"] = total
    out["pages"] = pages
    out["rows"] = read_pages
    out["empty_pages"] = empty_pages
    if empty_pages:
        preview = "、".join(str(p) for p in empty_pages[:8])
        more = " 等" if len(empty_pages) > 8 else ""
        out["warnings"].append(
            f"{len(empty_pages)}/{pages} 页没有文本层（第 {preview}{more} 页），疑似扫描件"
        )
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not out["chars"]:
        out["warnings"].append("未提取到任何文本，可能是纯扫描件")
    return out


# ============================================================
# 入口
# ============================================================
def _dispatch(src: Source, ext: str, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    result = _dispatch_inner(src, ext, limits, full=full)
    # PDF 的 text_chars 是「真实抽到的正文长度」，0 就是 0（全扫描件）；
    # 其它格式没有单独统计，直接用 chars 兜底。
    if result.get("format") != "pdf" and not result.get("text_chars"):
        result["text_chars"] = int(result.get("chars") or 0)
    return result


def _dispatch_inner(src: Source, ext: str, limits: dict[str, Any], *, full: bool) -> dict[str, Any]:
    suffix = str(ext or "").lower()
    if suffix == ".docx":
        return _parse_docx(src, limits, full=full)
    if suffix == ".doc":
        return _empty("doc", "旧版 .doc 格式不支持，请另存为 .docx 后重试")
    if suffix == ".pptx":
        return _parse_pptx(src, limits, full=full)
    if suffix == ".ppt":
        return _parse_ppt(src, limits, full=full)
    if suffix == ".xlsx":
        return _parse_xlsx(src, limits, full=full)
    if suffix == ".xls":
        return _parse_xls(src, limits, full=full)
    if suffix == ".pdf":
        return _parse_pdf(src, full=full)
    if suffix == ".csv":
        return _parse_delimited(src, "csv", suffix, limits, full=full)
    if suffix == ".tsv":
        return _parse_delimited(src, "tsv", suffix, limits, full=full)
    if suffix == ".json":
        return _parse_json(src)
    if suffix in (".html", ".htm"):
        return _parse_html(src, limits, full=full)
    return _parse_plain(src, suffix)


def parse_file(
    path: Path | str,
    ext: str = "",
    limits: dict[str, Any] | None = None,
    *,
    full: bool = False,
) -> dict[str, Any]:
    """按后缀分派解析磁盘文件。**任何异常都转成** ``ok=False``，不向上抛。"""
    p = Path(path)
    suffix = str(ext or p.suffix or "").lower()
    cfg = limits or {}
    try:
        return _dispatch(p, suffix, cfg, full=full)
    except Exception as exc:  # noqa: BLE001 - 解析器再稳也要兜底
        logger.warning("[doc_parse] 解析失败 | %s | %s: %s", p.name, type(exc).__name__, exc)
        return _empty(suffix.lstrip(".") or "unknown", f"解析失败：{type(exc).__name__}: {exc}")


def parse_bytes(
    data: bytes,
    ext: str = "",
    limits: dict[str, Any] | None = None,
    *,
    full: bool = False,
) -> dict[str, Any]:
    """同 :func:`parse_file`，但输入是内存字节（上传路由用）。"""
    suffix = str(ext or "").lower()
    cfg = limits or {}
    try:
        return _dispatch(bytes(data), suffix, cfg, full=full)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[doc_parse] 解析失败 | bytes | %s: %s", type(exc).__name__, exc)
        return _empty(suffix.lstrip(".") or "unknown", f"解析失败：{type(exc).__name__}: {exc}")
