# -*- coding: utf-8 -*-
"""core.doc_parse —— 把用户上传的文档统一解析成「文本 + 表格 + 结构统计」。

## 为什么要统一形状

调用方（``core.attachment_parse``）只有两种诉求：

1. **拼进 Prompt 的摘要** —— 需要能一眼看懂的骨架：标题层级、表头、前 N 行；
2. **按需精读** —— 需要原文/整表，交给 ``attachment_read`` 工具按区间取。

所以这里不追求「完美还原排版」，只保证同一份结果对象同时满足这两件事::

    {
      "ok": True,
      "format": "xlsx",          # text / markdown / csv / json / html / docx / xlsx / pdf
      "text": "...",             # 供 attachment_read 切片读取的线性文本
      "chars": 12345,
      "pages": 0, "sheets": 3, "rows": 1203,
      "tables": [{"name","cols","rows","headers","preview", "note"}],
      "warnings": ["第 2 页没有文本层，疑似扫描件"],
      "error": None,
    }

失败**不抛异常**：``ok=False`` + ``error`` 由调用方决定怎么降级 ——
附件解析不出来不该让整轮问答失败。

## 依赖

``python-docx`` / ``openpyxl`` / ``pypdf`` 全部**惰性导入**：缺包时只让对应
格式返回 ``ok=False``，不影响其它格式，也不影响服务启动。
"""
from __future__ import annotations

import csv
import html as html_mod
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("core.doc_parse")

__all__ = ["parse_file", "MAX_TEXT_CHARS"]

#: 线性文本上限：再长的文档也只用前 40 万字符喂给 ``attachment_read``
#: （够覆盖 200 页正文；超出部分靠「未收录」提示，不静默丢）。
MAX_TEXT_CHARS = 400_000

#: ``full=True`` 时（仅 ``attachment_read`` 使用）的单表/单 sheet 读取上限。
#: 内联摘要仍按 ``attachment_limits.json`` 的 20 行/3 sheet 预览，避免首条消息过大。
FULL_READ_MAX_ROWS = 5000
FULL_READ_MAX_SHEETS = 999

_TEXT_FORMATS = {
    ".txt": "text",
    ".md": "markdown",
    ".log": "text",
    ".csv": "csv",
    ".json": "json",
}

#: 编码回退顺序：BOM → 标准 UTF-8 → 中文 Windows 常见编码 → 兜底
_ENCODINGS = ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1")


# ============================================================
# 工具
# ============================================================
def _empty(fmt: str, error: str | None = None) -> dict[str, Any]:
    return {
        "ok": error is None,
        "format": fmt,
        "text": "",
        "chars": 0,
        "pages": 0,
        "sheets": 0,
        "rows": 0,
        "tables": [],
        "images": [],
        "warnings": [],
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


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        # 6 位足够用；避免 0.30000000000000004 这类浮点噪声进 Prompt
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text or "0"
    return " ".join(str(value).split())


def _table(name: str, rows: list[list[Any]], *, total_rows: int | None = None,
           note: str = "") -> dict[str, Any]:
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


def _table_to_text(t: dict[str, Any], limit: int = 60) -> str:
    """把表格摘要序列化成 ``|`` 分隔的纯文本（供 attachment_read 读取）。"""
    lines = [f"[{t['name']}] {t['rows']} 行 × {t['cols']} 列"]
    if t.get("headers"):
        lines.append(" | ".join(t["headers"]))
    for row in (t.get("preview") or [])[:limit]:
        lines.append(" | ".join(row))
    return "\n".join(lines)


# ============================================================
# 纯文本类
# ============================================================
def _parse_plain(path: Path, ext: str) -> dict[str, Any]:
    raw = path.read_bytes()
    text, enc = _decode(raw)
    text, truncated = _clip(text)
    out = _empty(_TEXT_FORMATS.get(ext, "text"))
    out["text"] = text
    out["chars"] = len(text)
    out["rows"] = text.count("\n") + (1 if text else 0)
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    return out


def _parse_csv(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    text, enc = _decode(raw)
    sample = text[:4096]
    delimiter = ","
    best = 0
    for cand in (",", ";", "\t", "|"):
        n = sample.count(cand)
        if n > best:
            best, delimiter = n, cand
    rows: list[list[str]] = []
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            rows.append(row)
    except csv.Error as e:
        out = _empty("csv", f"CSV 解析失败：{e}")
        out["text"] = text[:MAX_TEXT_CHARS]
        return out

    table = _table(path.name, rows[:61], total_rows=max(0, len(rows) - 1))
    out = _empty("csv")
    out["text"], truncated = _clip(text)
    out["chars"] = len(out["text"])
    out["rows"] = max(0, len(rows) - 1)
    out["tables"] = [table]
    if enc not in ("utf-8", "utf-8-sig"):
        out["warnings"].append(f"按 {enc} 解码（原文不是 UTF-8）")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    return out


def _parse_json(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    text, _enc = _decode(raw)
    out = _empty("json")
    try:
        data = json.loads(text)
        pretty = json.dumps(data, ensure_ascii=False, indent=2)
    except (ValueError, TypeError) as e:
        out["ok"] = False
        out["error"] = f"JSON 语法错误：{e}"
        pretty = text
    pretty, truncated = _clip(pretty)
    out["text"] = pretty
    out["chars"] = len(pretty)
    out["rows"] = pretty.count("\n") + 1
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


def _parse_html(path: Path) -> dict[str, Any]:
    """极简 HTML 正文提取：去脚本样式 → 表格转摘要 → 其余压成纯文本。

    不引入 BeautifulSoup：附件里的 HTML 通常是导出的报告，能取到文字与表格
    结构即可，多一个解析库就多一处版本风险。
    """
    raw = path.read_bytes()
    text, enc = _decode(raw)
    body = _HTML_COMMENT.sub("", _HTML_DROP.sub("", text))

    tables: list[dict[str, Any]] = []
    for block in _HTML_TABLE.findall(body):
        rows: list[list[str]] = []
        for row_html in _HTML_ROW.findall(block):
            cells = [_strip_tags(c).strip() for c in _HTML_CELL.findall(row_html)]
            if any(cells):
                rows.append(cells)
        if rows:
            tables.append(_table(f"表格{len(tables) + 1}", rows))
        body = body.replace(block, "\n", 1)

    plain = _strip_tags(body)
    plain = "\n".join(line.strip() for line in plain.splitlines())
    plain = _BLANK.sub("\n\n", plain).strip()

    chunks = [plain]
    for t in tables:
        chunks.append("")
        chunks.append(_table_to_text(t))
    combined, truncated = _clip("\n".join(chunks).strip())

    out = _empty("html")
    out["text"] = combined
    out["chars"] = len(combined)
    out["rows"] = combined.count("\n") + (1 if combined else 0)
    out["tables"] = tables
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


#: docx 内嵌图片可交给视觉模型的 MIME → 后缀映射。
#: 刻意不收 EMF/WMF/TIFF：视觉模型多数端点不支持，强行发过去只会报错。
_DOC_IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/webp": ".webp",
}
_DOC_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}


def _docx_images(
    doc: Any,
    limits: dict[str, Any],
    *,
    include_bytes: bool = False,
) -> tuple[list[dict[str, Any]], int, str]:
    """从 docx 的图片关系里收集内嵌图片。

    Args:
        include_bytes: 为 ``True`` 时每项附带 ``data``（原始字节）。
            全文缓存/``attachment_read`` 路径用 ``False``，避免把几 MB 图片
            留在内存里。

    Returns:
        ``(images, total, warning)``：``images`` 是通过筛选且未超上限的图片列表，
        ``total`` 是文档里图片关系总数（含被跳过的），``warning`` 是给人看的
        统计说明（无图片时为空串）。
    """
    _max = limits.get("max_doc_images")
    _min = limits.get("doc_image_min_bytes")
    max_images = int(10 if _max is None else _max)
    min_bytes = int(2048 if _min is None else _min)
    candidates: list[dict[str, Any]] = []
    total = 0
    skipped_small = 0
    unsupported: set[str] = set()
    seen_names: set[str] = set()

    for rel in getattr(getattr(doc, "part", None), "rels", {}).values():
        if "image" not in str(getattr(rel, "reltype", "")):
            continue
        total += 1
        if getattr(rel, "is_external", False):  # 外链图片没有字节可取
            unsupported.add("外链")
            continue
        try:
            part = rel.target_part
            blob = part.blob
        except Exception as e:  # noqa: BLE001 - 单个关系坏了不影响其余图片
            logger.debug("[doc_parse.docx] 图片读取失败：%s", e)
            unsupported.add("读取失败")
            continue

        mime = str(getattr(part, "content_type", "") or "").lower()
        partname = str(getattr(part, "partname", "") or "")
        ext = _DOC_IMAGE_TYPES.get(mime, "")
        if not ext:
            suffix = Path(partname).suffix.lower()
            ext = suffix if suffix in _DOC_IMAGE_SUFFIXES else ""
        if not ext:
            unsupported.add(mime or Path(partname).suffix.lower() or "unknown")
            continue
        if len(blob) < min_bytes:
            skipped_small += 1
            continue

        name = Path(partname).name or f"image{len(candidates) + 1}{ext}"
        if name in seen_names:
            name = f"{len(candidates) + 1}_{name}"
        seen_names.add(name)
        item: dict[str, Any] = {
            "name": name, "ext": ext, "mime": mime or "application/octet-stream",
            "size": len(blob),
        }
        if include_bytes:
            item["data"] = blob
        candidates.append(item)

    images = candidates[:max_images]
    overflow = len(candidates) - len(images)
    if not total:
        return [], 0, ""

    parts = [f"文档内含 {total} 张图片"]
    if images:
        parts.append(f"已提取 {len(images)} 张供解析")
    if skipped_small:
        parts.append(f"{skipped_small} 张过小（疑似图标）已跳过")
    if unsupported:
        parts.append(f"{len(unsupported)} 张格式不支持（{'/'.join(sorted(unsupported))}）已跳过")
    if overflow:
        parts.append(f"{overflow} 张超出单文档 {max_images} 张上限未解析")
    return images, total, "，".join(parts)


def _parse_docx(path: Path, limits: dict[str, Any], *,
                include_images: bool = False, full: bool = False) -> dict[str, Any]:
    try:
        from docx import Document  # type: ignore
        from docx.table import Table  # type: ignore
        from docx.text.paragraph import Paragraph  # type: ignore
    except ImportError:
        return _empty("docx", "缺少 python-docx 依赖（pip install python-docx）")

    try:
        doc = Document(str(path))
    except Exception as e:  # noqa: BLE001 - 加密/损坏的 docx 都走这里
        return _empty("docx", f"Word 解析失败：{type(e).__name__}: {e}")

    lines: list[str] = []
    tables: list[dict[str, Any]] = []
    table_seq = 0
    max_rows = FULL_READ_MAX_ROWS if full else int(limits.get("inline_table_rows") or 20)
    used_chars = 0
    text_capped = False

    for child in doc.element.body.iterchildren():
        tag = str(child.tag).rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            text = " ".join((para.text or "").split())
            if not text:
                continue
            level = _heading_of(getattr(getattr(para, "style", None), "name", ""))
            line = ("#" * level + " " + text) if level else text
            lines.append(line)
            used_chars += len(line) + 1
        elif tag == "tbl":
            table = Table(child, doc)
            raw_rows: list[list[str]] = []
            for row in table.rows[: max_rows + 1]:
                raw_rows.append([cell.text for cell in row.cells])
            if raw_rows:
                table_seq += 1
                t = _table(f"表格{table_seq}", raw_rows,
                           total_rows=max(0, len(table.rows) - 1))
                if not full:
                    tables.append(t)
                block = _table_to_text(t, limit=max_rows)
                lines.append("")
                lines.append(block)
                lines.append("")
                used_chars += len(block) + 1
        elif tag == "sdt":
            # 内容控件里的段落（目录、封面常见），压平取文本
            text = " ".join("".join(child.itertext()).split())
            if text:
                lines.append(text)
                used_chars += len(text) + 1
        if full and used_chars > MAX_TEXT_CHARS:
            lines.append(f"（全文已达 {MAX_TEXT_CHARS} 字符上限，后续内容未收录）")
            text_capped = True
            break

    images, _image_total, image_warning = _docx_images(
        doc, limits, include_bytes=include_images
    )
    if images:
        # 在正文末尾标记图片位置：模型看到占位就知道「这里原本有图」，
        # 具体内容随后由 attachment_parse 调视觉模型补进摘要。
        lines.append("")
        for idx, img in enumerate(images, start=1):
            lines.append(f"[文档内图片{idx}：{img['name']}]")

    text = "\n".join(lines).strip()
    text, truncated = _clip(text)
    out = _empty("docx")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = tables
    out["rows"] = len(lines)
    out["images"] = images
    if image_warning:
        out["warnings"].append(image_warning)
    if text_capped:
        out["warnings"].append(f"全文超过 {MAX_TEXT_CHARS} 字符，后续内容未收录")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not text and not images:
        out["warnings"].append("未提取到文本（可能是扫描版/图片型文档）")
    return out


# ============================================================
# Excel
# ============================================================
def _parse_xlsx(path: Path, limits: dict[str, Any], *,
                full: bool = False) -> dict[str, Any]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return _empty("xlsx", "缺少 openpyxl 依赖（pip install openpyxl）")

    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - 损坏/加密工作簿
        return _empty("xlsx", f"Excel 解析失败：{type(e).__name__}: {e}")

    max_sheets = FULL_READ_MAX_SHEETS if full else int(limits.get("inline_sheets") or 3)
    max_rows = FULL_READ_MAX_ROWS if full else int(limits.get("inline_table_rows") or 20)
    tables: list[dict[str, Any]] = []
    chunks: list[str] = []
    sheet_names = list(getattr(wb, "sheetnames", []) or [])
    total_rows = sum(
        max(0, int(getattr(ws, "max_row", 0) or 0) - 1) for ws in wb.worksheets
    )
    used_chars = 0
    text_capped = False
    try:
        for idx, ws in enumerate(wb.worksheets):
            width = int(getattr(ws, "max_column", 0) or 0)
            height = int(getattr(ws, "max_row", 0) or 0)
            if idx >= max_sheets:
                chunks.append(
                    f"[{ws.title}] 另有 {height} 行（未展开，已超出 {max_sheets} 张表的上限）"
                )
                continue
            rows: list[list[Any]] = []
            for row in ws.iter_rows(max_row=max_rows + 1, values_only=True):
                rows.append(list(row))
            t = _table(ws.title, rows, total_rows=max(0, height - 1),
                       note=f"{width} 列" if width else "")
            if not full:
                tables.append(t)
            block = _table_to_text(t, limit=max_rows)
            chunks.append(block)
            chunks.append("")
            used_chars += len(block) + 1
            if not full and height - 1 > max_rows:
                chunks.append(f"（仅预览前 {max_rows} 行，完整数据可用 attachment_read 读取）")
            if full and used_chars > MAX_TEXT_CHARS:
                chunks.append(f"（全文已达 {MAX_TEXT_CHARS} 字符上限，后续行/表未收录）")
                text_capped = True
                break
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001  # pragma: no cover
            pass

    text, truncated = _clip("\n".join(chunks).strip())
    out = _empty("xlsx")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = [] if full else tables
    out["sheets"] = len(sheet_names)
    out["rows"] = total_rows
    if out["sheets"] > max_sheets:
        out["warnings"].append(f"共 {out['sheets']} 张表，仅解析前 {max_sheets} 张")
    if text_capped:
        out["warnings"].append(f"全文超过 {MAX_TEXT_CHARS} 字符，后续行/表未收录")
    if truncated:
        label = "全文" if full else "预览文本"
        out["warnings"].append(f"{label}超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not full and not tables:
        out["warnings"].append("工作表为空")
    return out


# ============================================================
# PDF
# ============================================================
def _parse_pdf(path: Path) -> dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return _empty("pdf", "缺少 pypdf 依赖（pip install pypdf）")

    try:
        reader = PdfReader(str(path))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception as e:  # noqa: BLE001
                return _empty("pdf", f"PDF 已加密，无法解析：{type(e).__name__}")
        pages = len(reader.pages)
    except Exception as e:  # noqa: BLE001
        return _empty("pdf", f"PDF 打开失败：{type(e).__name__}: {e}")

    chunks: list[str] = []
    empty_pages: list[int] = []
    total = 0
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as e:  # noqa: BLE001 - 单页失败不该毁掉整个文档
            text = ""
            logger.debug("[doc_parse.pdf] 第 %s 页取文本失败：%s", i, e)
        text = text.strip()
        if not text:
            empty_pages.append(i)
        chunks.append(f"--- 第 {i} 页 ---")
        chunks.append(text)
        total += len(text)
        if total > MAX_TEXT_CHARS:
            chunks.append("（已超过文本上限，后续页面未收录）")
            break

    out = _empty("pdf")
    out["text"], truncated = _clip("\n".join(chunks).strip())
    out["chars"] = len(out["text"])
    out["pages"] = pages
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
def parse_file(path: Path | str, ext: str, limits: dict[str, Any] | None = None,
               *, include_images: bool = False, full: bool = False) -> dict[str, Any]:
    """按后缀分派解析。**任何异常都转成** ``ok=False``，不向上抛。

    Args:
        include_images: 为 ``True`` 时 ``.docx`` 的 ``images`` 每项附带
            ``data``（原始字节），供调用方做视觉理解；默认 ``False``
            （全文缓存与 ``attachment_read`` 走这条，不背图片内存）。
        full: 为 ``True`` 时 Excel 读取全部 sheet / 最多 5000 行每表，
            Word 表格最多读取 5000 行；仅 ``attachment_read`` 使用。
            内联摘要仍走 ``full=False`` 的 20 行/3 sheet 预览。
    """
    p = Path(path)
    suffix = str(ext or p.suffix or "").lower()
    cfg = limits or {}
    try:
        if suffix in (".docx", ".doc"):
            if suffix == ".doc":
                return _empty("doc", "旧版 .doc 格式不支持，请另存为 .docx 后重试")
            return _parse_docx(p, cfg, include_images=include_images, full=full)
        if suffix in (".xlsx", ".xls"):
            if suffix == ".xls":
                return _empty("xls", "旧版 .xls 格式不支持，请另存为 .xlsx 后重试")
            return _parse_xlsx(p, cfg, full=full)
        if suffix == ".pdf":
            return _parse_pdf(p)
        if suffix == ".csv":
            return _parse_csv(p)
        if suffix == ".json":
            return _parse_json(p)
        if suffix in (".html", ".htm"):
            return _parse_html(p)
        return _parse_plain(p, suffix)
    except Exception as e:  # noqa: BLE001 - 解析器再稳也要兜底
        logger.warning("[doc_parse] 解析失败 | %s | %s: %s", p.name, type(e).__name__, e)
        return _empty(suffix.lstrip(".") or "unknown", f"解析失败：{type(e).__name__}: {e}")
