# -*- coding: utf-8 -*-
"""core.doc_parse —— 把用户上传的文档统一解析成「文本 + 表格 + 结构统计」。

## 为什么要统一形状

调用方（``services.attachment``）只有两种诉求：

1. **拼进 Prompt 的摘要** —— 需要能一眼看懂的骨架：标题层级、表头、前 N 行；
2. **按需精读** —— 需要原文/整表，交给 ``attachment_read`` 工具按区间取。

所以这里不追求"完美还原排版"，只保证同一份结果对象同时满足这两件事::

    {
      "ok": True,
      "format": "xlsx",          # text / markdown / csv / json / docx / xlsx / pdf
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
import io
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("jac_s800.doc_parse")

__all__ = ["parse_file", "MAX_TEXT_CHARS"]

#: 线性文本上限：再长的文档也只用前 40 万字符喂给 ``attachment_read``
#: （够覆盖 200 页正文；超出部分靠"未收录"提示，不静默丢）。
MAX_TEXT_CHARS = 400_000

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
        # 4 位足够用；避免 0.30000000000000004 这类浮点噪声进 Prompt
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
    text, enc = _decode(raw)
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


def _parse_docx(path: Path, limits: dict[str, Any]) -> dict[str, Any]:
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
    images = 0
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
            raw_rows: list[list[str]] = []
            for row in table.rows[: max_rows + 1]:
                raw_rows.append([cell.text for cell in row.cells])
            if raw_rows:
                t = _table(f"表格{len(tables) + 1}", raw_rows,
                           total_rows=max(0, len(table.rows) - 1))
                tables.append(t)
                lines.append("")
                lines.append(_table_to_text(t))
                lines.append("")
        elif tag == "sdt":
            # 内容控件里的段落（目录、封面常见），压平取文本
            text = " ".join("".join(child.itertext()).split())
            if text:
                lines.append(text)

    for rel in doc.part.rels.values():  # type: ignore[attr-defined]
        if "image" in str(getattr(rel, "reltype", "")):
            images += 1

    text = "\n".join(lines).strip()
    text, truncated = _clip(text)
    out = _empty("docx")
    out["text"] = text
    out["chars"] = len(text)
    out["tables"] = tables
    out["rows"] = len(lines)
    if images:
        out["warnings"].append(f"文档内含 {images} 张图片，仅统计未解析内容")
    if truncated:
        out["warnings"].append(f"正文超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not text:
        out["warnings"].append("未提取到文本（可能是扫描版/图片型文档）")
    return out


# ============================================================
# Excel
# ============================================================
def _parse_xlsx(path: Path, limits: dict[str, Any]) -> dict[str, Any]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return _empty("xlsx", "缺少 openpyxl 依赖（pip install openpyxl）")

    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - 损坏/加密工作簿
        return _empty("xlsx", f"Excel 解析失败：{type(e).__name__}: {e}")

    max_sheets = int(limits.get("inline_sheets") or 3)
    max_rows = int(limits.get("inline_table_rows") or 20)
    tables: list[dict[str, Any]] = []
    chunks: list[str] = []
    total_rows = 0
    sheet_names = list(getattr(wb, "sheetnames", []) or [])
    try:
        for idx, ws in enumerate(wb.worksheets):
            width = int(getattr(ws, "max_column", 0) or 0)
            height = int(getattr(ws, "max_row", 0) or 0)
            total_rows += max(0, height - 1)
            if idx >= max_sheets:
                chunks.append(f"[{ws.title}] 另有 {height} 行（未展开，已超出 {max_sheets} 张表的上限）")
                continue
            rows: list[list[Any]] = []
            for row in ws.iter_rows(max_row=max_rows + 1, values_only=True):
                rows.append(list(row))
            t = _table(ws.title, rows, total_rows=max(0, height - 1),
                       note=f"{width} 列" if width else "")
            tables.append(t)
            chunks.append(_table_to_text(t, limit=max_rows))
            chunks.append("")
            if height - 1 > max_rows:
                chunks.append(f"（仅预览前 {max_rows} 行，完整数据可用 attachment_read 读取）")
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
    out["rows"] = total_rows
    if out["sheets"] > max_sheets:
        out["warnings"].append(f"共 {out['sheets']} 张表，仅解析前 {max_sheets} 张")
    if truncated:
        out["warnings"].append(f"预览文本超过 {MAX_TEXT_CHARS} 字符，已截断")
    if not tables:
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
def parse_file(path: Path | str, ext: str, limits: dict[str, Any] | None = None) -> dict[str, Any]:
    """按后缀分派解析。**任何异常都转成** ``ok=False``，不向上抛。"""
    p = Path(path)
    suffix = str(ext or p.suffix or "").lower()
    cfg = limits or {}
    try:
        if suffix in (".docx", ".doc"):
            if suffix == ".doc":
                return _empty("doc", "旧版 .doc 格式不支持，请另存为 .docx 后重试")
            return _parse_docx(p, cfg)
        if suffix in (".xlsx", ".xls"):
            if suffix == ".xls":
                return _empty("xls", "旧版 .xls 格式不支持，请另存为 .xlsx 后重试")
            return _parse_xlsx(p, cfg)
        if suffix == ".pdf":
            return _parse_pdf(p)
        if suffix == ".csv":
            return _parse_csv(p)
        if suffix == ".json":
            return _parse_json(p)
        return _parse_plain(p, suffix)
    except Exception as e:  # noqa: BLE001 - 解析器再稳也要兜底
        logger.warning("[doc_parse] 解析失败 | %s | %s: %s", p.name, type(e).__name__, e)
        return _empty(suffix.lstrip(".") or "unknown", f"解析失败：{type(e).__name__}: {e}")
