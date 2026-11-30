# -*- coding: utf-8 -*-
"""core.attachment_parse —— 问答附件的业务编排（落盘 → 解析 → 内联 → 按需精读）。

## 一轮问答里附件走过的路

    AskComposer.vue ──POST /api/v1/portal/upload(multipart)──► ingest()
                                                              ├─ 每文件写盘 + sha256
                                                              ├─ doc_parse 或 mm_runtime 解析
                                                              └─ 摘要写 meta.json + SQLite → DTO

    /chat/stream {attachments:[file_id]} ──► build_context()
                                             ├─ 取解析摘要拼成 markdown 段落
                                             ├─ 注册「本轮活跃」白名单（供工具读）
                                             └─ 交给 routes.chat_routes 塞进 HumanMessage

## 为什么摘要落库、全文按需重解析

摘要要跟着会话历史走（重开会话还能看到当时的附件结论），而全文只在
``attachment_read`` 工具调用时才需要。把几十万字符的全文塞进 SQLite 是浪费，
重新解析一次 xlsx 只要几十毫秒 —— 所以库里只存摘要，全文按需重算并做进程内缓存。

## 「本轮活跃」白名单

``attachment_read`` 是给 Agent 用的工具，无法可靠拿到 HTTP 请求上下文
（工具跑在 sync worker 线程里，contextvar 未必传播）。因此用模块级 TTL 白名单：
``build_context`` 把本轮用到的 ID 放进去，工具只认这些 ID。即使模型编造出一个
不存在的 ID，也读不到别的会话的文件。

## 兼容

旧前端把 ``stored_name`` 当附件标识传，旧 meta.json 也没有 ``file_id``。这里
统一由 :func:`core.attachment_store.resolve_ref` 归一，新旧两种引用都能用；
旧的 ``parse_bytes`` / ``parse_file`` 签名保留，避免第三方脚本与旧测试立即失效。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from core import attachment_repo as repo
from core import attachment_store as store
from core import doc_parse, mm_runtime
from core.api_errors import ApiError, ErrorCode

logger = logging.getLogger("mes.attachment")

__all__ = [
    "limits", "ingest", "parse_record", "build_context", "recent_context",
    "read_slice", "activate", "active_ids", "purge_expired", "to_dto",
    "parse_bytes", "parse_file",
]

#: 本轮活跃附件：file_id → 过期 monotonic 时间
_ACTIVE: dict[str, float] = {}
_ACTIVE_TTL = 1800.0
_ACTIVE_LOCK = threading.RLock()

#: 全文解析缓存：key = "{file_id}:{mtime_ns}:{size}" → (expire, parsed)
_TEXT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TEXT_CACHE_MAX = 32
_TEXT_CACHE_TTL = 900.0
_TEXT_LOCK = threading.RLock()

#: 惰性清理节流（每 10 分钟最多清一次，避免每次上传都扫一遍）
_LAST_PURGE = 0.0
_PURGE_LOCK = threading.Lock()

_FORMAT_LABEL = {
    "text": "纯文本", "markdown": "Markdown", "csv": "CSV 表格",
    "tsv": "TSV 表格", "json": "JSON", "html": "HTML", "docx": "Word 文档",
    "xlsx": "Excel 工作簿", "xls": "Excel 工作簿", "pdf": "PDF 文档",
    "pptx": "PPT 演示文稿", "ppt": "PPT 演示文稿", "image": "图片",
}

_LEGACY_KIND = {
    "csv": "table", "tsv": "table", "xlsx": "table", "xls": "table",
    "json": "json", "html": "html", "pdf": "pdf", "docx": "docx",
    "pptx": "pptx", "ppt": "ppt", "markdown": "text", "text": "text",
}


def limits() -> dict[str, Any]:
    return store.limits()


# ============================================================
# 活跃白名单
# ============================================================
def activate(ids: Iterable[str]) -> None:
    expire = time.monotonic() + _ACTIVE_TTL
    with _ACTIVE_LOCK:
        for aid in ids:
            key = str(aid or "").strip()
            if key:
                _ACTIVE[key] = expire


def active_ids() -> list[str]:
    now = time.monotonic()
    with _ACTIVE_LOCK:
        dead = [k for k, exp in _ACTIVE.items() if exp <= now]
        for k in dead:
            _ACTIVE.pop(k, None)
        return list(_ACTIVE)


def _is_active(aid: str) -> bool:
    now = time.monotonic()
    with _ACTIVE_LOCK:
        exp = _ACTIVE.get(str(aid or "").strip())
        return bool(exp and exp > now)


# ============================================================
# DTO / 描述
# ============================================================
def to_dto(row: dict[str, Any] | None, *, preview_base: str = "") -> dict[str, Any] | None:
    """行/记录 → 对外 DTO。记录已经是 DTO 形状时直接返回。"""
    if not row:
        return None
    if "file_id" in row and "summaryLine" in row:
        return dict(row)
    return repo.to_dto(row, preview_base=preview_base)


def _summary_line(row: dict[str, Any]) -> str:
    text = str(row.get("summary") or "").strip()
    if not text:
        return str(row.get("parse_error") or "")
    first = " ".join(text.splitlines()[0].split())
    return first[:160]


def _desc(row: dict[str, Any]) -> str:
    kind = str(row.get("kind") or "document")
    fmt = str(row.get("format") or "").lower()
    head = "图片" if kind == "image" else (_FORMAT_LABEL.get(fmt) or (fmt.upper() or "文档"))
    bits = [head]
    if int(row.get("sheets") or 0):
        bits.append(f"{int(row['sheets'])} 张表")
    if int(row.get("pages") or 0):
        bits.append(f"{int(row['pages'])} 页")
    if int(row.get("rows") or 0) and not int(row.get("pages") or 0):
        bits.append(f"{int(row['rows'])} 行")
    return " · ".join(bits)


# ============================================================
# 摘要构建
# ============================================================
def _md_cell(value: Any) -> str:
    text = str(value or "").replace("|", "\\|")
    return text or " "


def _table_block(table: dict[str, Any], *, max_rows: int, fid: str) -> list[str]:
    lines: list[str] = []
    headers = table.get("headers") or []
    preview = table.get("preview") or []
    name = table.get("name") or "表"
    lines.append(f"- 表「{name}」：{table.get('cols') or 0} 列 × {table.get('rows') or 0} 行")
    if headers:
        lines.append("")
        lines.append("| " + " | ".join(_md_cell(h) for h in headers) + " |")
        lines.append("|" + "|".join(["---"] * len(headers)) + "|")
        for row in preview[:max_rows]:
            padded = list(row) + [""] * (len(headers) - len(row))
            lines.append("| " + " | ".join(_md_cell(c) for c in padded[: len(headers)]) + " |")
        lines.append("")
    elif preview:
        for row in preview[:max_rows]:
            lines.append("  " + " | ".join(str(c) for c in row))
    total = int(table.get("rows") or 0)
    if total > max_rows:
        lines.append(
            f"（仅预览前 {min(max_rows, len(preview))} 行；其余可用 "
            f'attachment_read(attachment_id="{fid}", selector="{name}", '
            f"offset={max_rows}, limit=100) 按解析后文本行继续读取）"
        )
    return lines


def _summary_for(parsed: dict[str, Any], cfg: dict[str, Any], fid: str) -> str:
    max_rows = int(cfg.get("inline_table_rows") or 20)
    fmt = str(parsed.get("format") or "").lower()
    lines: list[str] = []
    if not parsed.get("ok") and parsed.get("error"):
        # 解析失败也要在摘要首行说清楚，模型才知道「这份文件读不出来」
        lines.append(f"（解析失败：{parsed['error']}）")
    for warning in (parsed.get("warnings") or [])[:4]:
        lines.append(f"> 注意：{warning}")
    if parsed.get("warnings"):
        lines.append("")

    tables = parsed.get("tables") or []
    for table in tables[: int(cfg.get("inline_sheets") or 3)]:
        lines.extend(_table_block(table, max_rows=max_rows, fid=fid))
        lines.append("")

    text = str(parsed.get("text") or "")
    if text and (not tables or fmt not in ("xlsx", "xls", "csv", "tsv", "docx")):
        # 没有结构化表格（txt/md/pdf/html）：取开头若干行做骨架；
        # PDF/HTML 即使有表也补一段正文，避免丢掉表格之外的说明。
        head = text.splitlines()[:40]
        lines.extend(head)
        if len(text.splitlines()) > 40:
            lines.append(
                f'（共 {parsed.get("chars") or len(text)} 字符；其余可用 '
                f'attachment_read(attachment_id="{fid}", offset=40, limit=100) '
                "按解析后文本行读取）"
            )

    image_notes = parsed.get("image_notes") or []
    if image_notes:
        lines.append("")
        lines.append("### 文档内图片（视觉识别）")
        for note in image_notes:
            lines.append(str(note))
        lines.append("")

    if not lines:
        lines.append("（无可提取的文本内容）")
    inline_chars = int(cfg.get("inline_chars") or 6000)
    summary = "\n".join(lines).strip()
    if len(summary) > inline_chars:
        summary = summary[:inline_chars].rstrip() + "\n（摘要已截断）"
    return summary


def _summary_for_image(mm: dict[str, Any]) -> str:
    if mm.get("ok"):
        return str(mm.get("text") or "").strip() or "（视觉模型返回空内容）"
    return (
        "（图片未能解析：{err}。本轮只能依据文件名/大小等元信息参考，"
        "请勿根据图片内容下结论。）"
    ).format(err=mm.get("error") or "未知原因")


# ============================================================
# 解析
# ============================================================
def parse_record(record: dict[str, Any], *, question: str = "") -> dict[str, Any]:
    """解析一个已落盘的附件记录，返回**只含解析列**的补丁。

    永不抛异常：解析失败体现在 ``parse_status='failed'`` + ``parse_error``。
    """
    cfg = limits()
    kind = str(record.get("kind") or "document")
    ext = str(record.get("ext") or "")
    now = datetime.now().isoformat(timespec="seconds")
    path = Path(str(record.get("path") or ""))
    if not path.is_file() and record.get("stored_path"):
        path = Path(str(record["stored_path"]))
    if not path.is_file():
        return {
            "parse_status": "failed", "format": str(record.get("format") or kind),
            "parse_error": "附件文件不存在或已被清理", "parsed_at": now,
            "pages": 0, "sheets": 0, "row_count": 0, "chars": 0,
            "summary": "（附件文件不存在或已被清理）",
        }

    if kind == "image":
        mm = mm_runtime.describe_image(
            path, question=question, ext=ext,
            timeout_s=float(cfg.get("mm_timeout_s") or 60),
        )
        text = str(mm.get("text") or "").strip()
        return {
            "parse_status": "ready" if mm.get("ok") else "failed",
            "format": "image",
            "pages": 0,
            "sheets": 0,
            "row_count": 0,
            "chars": len(text),
            "summary": _summary_for_image(mm),
            "parse_error": None if mm.get("ok") else str(mm.get("error") or "")[:500],
            "parsed_at": now,
        }

    parsed = doc_parse.parse_file(path, ext, cfg, full=False)

    # 扫描件 PDF：没有文字层的页渲染成图片走视觉识别（可配置关闭）
    if (
        ext == ".pdf"
        and parsed.get("empty_pages")
        and bool(cfg.get("pdf_vision_enabled", True))
        and mm_runtime.mm_enabled()
    ):
        try:
            vision = mm_runtime.describe_pdf_pages(
                path,
                parsed.get("empty_pages") or [],
                question=question,
                max_pages=int(cfg.get("pdf_vision_pages") or 3),
                timeout_s=float(cfg.get("mm_timeout_s") or 60),
            )
        except Exception as exc:  # noqa: BLE001 - 视觉回退失败不影响文字层
            vision = {"ok": False, "text": "", "error": f"{type(exc).__name__}: {exc}"}
        if vision.get("ok"):
            vision_text = str(vision.get("text") or "").strip()
            parsed["text"] = (
                (str(parsed.get("text") or "") + "\n\n## 扫描页视觉识别\n" + vision_text)
            ).strip()
            parsed["chars"] = len(parsed["text"])
            parsed["text_chars"] = len(vision_text)
            parsed["warnings"].append(
                f"扫描页已用视觉模型识别（共 {len(vision.get('pages') or [])} 页）"
            )
        else:
            parsed["warnings"].append(
                f"扫描页视觉识别未成功：{vision.get('error') or '未知原因'}"
            )
        for warning in vision.get("warnings") or []:
            parsed["warnings"].append(str(warning))

    # Word 文档内嵌图片：抽出 word/media 的图片，逐张走视觉模型。
    # 只识别可支持格式、且大图优先（docx_image_min_bytes 过滤图标/logo）。
    if ext == ".docx":
        embedded = parsed.get("embedded_images") or []
        if embedded:
            if not bool(cfg.get("docx_images_enabled", True)):
                parsed["warnings"].append("文档内图片未识别：docx_images_enabled=false")
            elif not mm_runtime.mm_enabled():
                parsed["warnings"].append("文档内图片未识别：多模态能力未启用")
            else:
                notes: list[str] = []
                failed = 0
                max_images = int(cfg.get("docx_image_max") or 10)
                for index, image in enumerate(embedded[:max_images], start=1):
                    try:
                        mm = mm_runtime.describe_image(
                            image.get("bytes") or b"",
                            question=question,
                            ext=str(image.get("ext") or ""),
                            timeout_s=float(cfg.get("mm_timeout_s") or 60),
                        )
                    except Exception as exc:  # noqa: BLE001 - 单张图失败不影响正文
                        failed += 1
                        parsed["warnings"].append(
                            f"文档图片 {index} 识别失败：{type(exc).__name__}: {exc}"
                        )
                        continue
                    if mm.get("ok"):
                        notes.append(
                            f"### 文档图片 {index}（{image.get('name') or 'image'}）\n"
                            f"{str(mm.get('text') or '').strip()}"
                        )
                    else:
                        failed += 1
                        parsed["warnings"].append(
                            f"文档图片 {index} 识别失败：{mm.get('error') or '未知原因'}"
                        )
                parsed["image_notes"] = notes
                if notes:
                    parsed["warnings"].append(f"文档内图片已视觉识别 {len(notes)} 张")
                if failed:
                    parsed["warnings"].append(f"文档内图片另有 {failed} 张未识别")
        parsed.pop("embedded_images", None)

    text = str(parsed.get("text") or "")
    tables = parsed.get("tables") or []
    has_rows = any(int(t.get("rows") or 0) > 0 for t in tables)
    empty_tables = bool(tables) and not has_rows
    # PDF 的 text 里即使没有文字也有「--- 第 N 页 ---」分隔行，不能拿它判空
    image_note_chars = sum(len(str(note)) for note in (parsed.get("image_notes") or []))
    content_chars = int(parsed.get("text_chars") or 0) + image_note_chars
    ok = bool(parsed.get("ok")) and content_chars > 0 and not empty_tables
    if not ok:
        error = parsed.get("error")
        if not error:
            if empty_tables:
                error = "工作表为空，没有可分析的数据"
            else:
                error = "未提取到可读文本（可能是扫描件/图片型文档/空文件）"
        return {
            "parse_status": "failed",
            "format": str(parsed.get("format") or ext.lstrip(".") or "text"),
            "pages": int(parsed.get("pages") or 0),
            "sheets": int(parsed.get("sheets") or 0),
            "row_count": int(parsed.get("rows") or 0),
            "chars": len(text) + image_note_chars,
            "summary": _summary_for(parsed, cfg, str(record.get("file_id") or "")),
            "parse_error": str(error)[:500],
            "parsed_at": now,
        }

    return {
        "parse_status": "ready",
        "format": str(parsed.get("format") or ext.lstrip(".") or "text"),
        "pages": int(parsed.get("pages") or 0),
        "sheets": int(parsed.get("sheets") or 0),
        "row_count": int(parsed.get("rows") or 0),
        "chars": int(parsed.get("chars") or len(text)) + image_note_chars,
        "summary": _summary_for(parsed, cfg, str(record.get("file_id") or "")),
        "parse_error": None,
        "parsed_at": now,
    }


def _index_row(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_id": str(record.get("file_id") or ""),
        "thread_id": str(record.get("thread_id") or ""),
        "name": str(record.get("name") or ""),
        "stored_name": str(record.get("stored_name") or ""),
        "ext": str(record.get("ext") or ""),
        "kind": str(record.get("kind") or "document"),
        "format": record.get("format"),
        "mime": str(record.get("mime") or "application/octet-stream"),
        "bytes": int(record.get("bytes") or record.get("size") or 0),
        "sha256": record.get("sha256"),
        "stored_path": str(record.get("stored_path") or ""),
        "status": str(record.get("status") or "sent"),
        "created_at": str(record.get("created_at") or datetime.now().isoformat(timespec="seconds")),
        "parse_status": record.get("parse_status"),
        "pages": int(record.get("pages") or 0),
        "sheets": int(record.get("sheets") or 0),
        "row_count": int(record.get("rows") or record.get("row_count") or 0),
        "chars": int(record.get("chars") or 0),
        "summary": str(record.get("summary") or ""),
        "parse_error": record.get("parse_error"),
        "parsed_at": record.get("parsed_at"),
    }


def _persist_patch(record: dict[str, Any], patch: dict[str, Any]) -> None:
    """补丁同时写回 meta.json 与 SQLite（磁盘是兜底真身）。"""
    record.update(patch)
    path = Path(str(record.get("path") or ""))
    if path.is_file():
        try:
            meta = store.read_meta(path)
            meta.update({"file_id": record.get("file_id"), "thread_id": record.get("thread_id")})
            meta.update(patch)
            store.write_meta(path, meta)
        except OSError as exc:  # noqa: BLE001
            logger.warning("附件 meta 写回失败 | file_id=%s error=%s",
                           record.get("file_id"), exc)
    try:
        affected = repo.update_parse(str(record.get("file_id") or ""), patch)
        if affected == 0:
            repo.insert(_index_row(record))
    except Exception as exc:  # noqa: BLE001
        logger.warning("附件索引写回失败 | file_id=%s error=%s",
                       record.get("file_id"), exc)
    # 同步内部记录字段
    record["summaryLine"] = _desc(record) if record.get("parse_status") else ""


def reparse(record: dict[str, Any], *, question: str = "") -> dict[str, Any]:
    """重新解析并把结果写回两个存储。失败也不抛。"""
    try:
        patch = parse_record(record, question=question)
        _persist_patch(record, patch)
    except Exception as exc:  # noqa: BLE001
        logger.warning("附件补解析失败 | file_id=%s error=%s", record.get("file_id"), exc)
    return record


# ============================================================
# 上传入口
# ============================================================
def _dto_with_preview(record: dict[str, Any], *, duplicated: bool = False) -> dict[str, Any]:
    # 内部记录是 snake_case；对外的 parseStatus/summaryLine/previewUrl 由 repo 统一翻译
    dto = {**record, **(repo.to_dto(_index_row(record)) or {})}
    text = str(record.get("summary") or "").strip()
    if not text and record.get("parse_error"):
        text = f"（解析失败：{record['parse_error']}）"
    limit = int(limits().get("max_preview_chars") or 2000)
    dto["preview"] = text[:limit]
    dto["duplicated"] = duplicated
    return dto


def ingest(
    thread_id: str,
    filename: str,
    data: bytes,
    *,
    question: str = "",
    file_id: str | None = None,
) -> dict[str, Any]:
    """把一个**完整字节**的附件登记、解析并落索引，返回 DTO。

    Raises:
        ApiError: 文件名/后缀/大小不合规（这些不该落盘）。
    """
    if not data:
        raise ApiError(ErrorCode.BAD_PARAM, f"空文件：{filename}", hint="换一个非空文件")
    started = time.monotonic()
    store.check_file(filename, len(data))
    kind = store.kind_of(Path(str(filename)).suffix.lower())
    logger.info(
        "附件处理开始 | thread=%s | name=%s | bytes=%d | kind=%s | question_chars=%d",
        thread_id, filename, len(data), kind, len(str(question or "")),
    )

    # 同会话同内容去重：内容一样的文件不重复解析、不重复入库
    import hashlib

    digest = hashlib.sha256(data).hexdigest()
    try:
        store.list_files(thread_id)  # 顺手回填旧附件索引
        existing = repo.find_by_sha(store.safe_thread(thread_id), digest)
    except Exception as exc:  # noqa: BLE001
        logger.warning("附件去重查询失败 | thread=%s error=%s", thread_id, exc)
        existing = None
    if existing:
        from core.paths import PROJECT_ROOT

        physical = Path(str(existing.get("stored_path") or ""))
        if not physical.is_absolute():
            physical = PROJECT_ROOT / physical
        if physical.is_file():
            record = store.to_record(existing, absolute_path=True)
            activate([record.get("file_id")])
            logger.info(
                "附件去重命中 | thread=%s | name=%s | file_id=%s | elapsed=%.0fms",
                thread_id, filename, record.get("file_id"),
                (time.monotonic() - started) * 1000,
            )
            return _dto_with_preview(record, duplicated=True)

    meta = store.save(filename, data, thread_id=thread_id, file_id=file_id)
    record = store.record_of(meta)
    patch = parse_record(record, question=question)
    record.update(patch)
    # meta.json 与索引都写最终结果
    try:
        final_meta = dict(meta)
        final_meta.update(patch)
        store.write_meta(Path(str(meta["path"])), final_meta)
    except OSError as exc:  # noqa: BLE001
        logger.warning("附件 meta 写入失败 | file_id=%s error=%s",
                       meta.get("file_id"), exc)
    try:
        repo.insert(_index_row(record))
    except Exception as exc:  # noqa: BLE001 - 索引失败不能丢掉已落盘的文件
        logger.warning("附件索引写入失败 | file_id=%s error=%s",
                       meta.get("file_id"), exc)
    activate([str(meta.get("file_id") or "")])
    _maybe_purge()
    record["summaryLine"] = _desc(record) if record.get("parse_status") else ""
    logger.info(
        "附件处理完成 | thread=%s | name=%s | file_id=%s | format=%s | status=%s | "
        "rows=%s | pages=%s | chars=%s | elapsed=%.2fs",
        thread_id, filename, record.get("file_id"), record.get("format"),
        record.get("parse_status"), record.get("rows"), record.get("pages"),
        record.get("chars"), time.monotonic() - started,
    )
    return _dto_with_preview(record, duplicated=False)


def _maybe_purge() -> None:
    global _LAST_PURGE
    now = time.monotonic()
    if now - _LAST_PURGE < 600:
        return
    if not _PURGE_LOCK.acquire(blocking=False):
        return
    try:
        _LAST_PURGE = now
        purge_expired()
    finally:
        _PURGE_LOCK.release()


def purge_expired() -> dict[str, int]:
    """清理超过 TTL 的记录与文件（best-effort，永不抛异常）。"""
    days = float(limits().get("ttl_days") or 7)
    out = {"rows": 0, "files": 0}
    try:
        paths = repo.purge_older_than(days)
        out["rows"] = len(paths)
        for rel in paths:
            try:
                target = Path(rel)
                if not target.is_absolute():
                    from core.paths import PROJECT_ROOT

                    target = PROJECT_ROOT / rel
                target.unlink(missing_ok=True)
                target.with_suffix(target.suffix + ".meta.json").unlink(missing_ok=True)
                out["files"] += 1
            except OSError:
                continue
    except Exception as exc:  # noqa: BLE001
        logger.warning("[attachment.purge] 清理失败 | %s: %s", type(exc).__name__, exc)
    return out


# ============================================================
# 上下文拼装
# ============================================================
def _resolve_items(thread_id: str, refs: Iterable[str]) -> tuple[list[dict[str, Any]], list[str]]:
    items: list[dict[str, Any]] = []
    missing: list[str] = []
    seen: set[str] = set()
    for raw in refs or []:
        ref = str(raw or "").strip()
        if not ref or ref in seen:
            continue
        seen.add(ref)
        try:
            record = store.resolve_ref(thread_id, ref)
        except ApiError as exc:
            logger.info("[attachment.ctx] 附件未找到 | ref=%s error=%s", ref, exc.message)
            missing.append(ref)
            continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("[attachment.ctx] 解析失败 | ref=%s error=%s", ref, exc)
            missing.append(ref)
            continue
        fid = str(record.get("file_id") or "")
        if fid in {str(x.get("file_id")) for x in items}:
            continue
        items.append(record)
    return items, missing


def build_context(
    thread_id: str,
    refs: Iterable[str],
    question: str = "",
) -> dict[str, Any]:
    """把附件解析结果拼成本轮 Prompt 的前缀。

    Returns:
        ``{"text": str, "events": [attachment_parse...], "items": [dto],
        "missing": [ref], "chars": int}``
    """
    cfg = limits()
    items, missing = _resolve_items(thread_id, refs)
    if not items:
        note = ""
        if missing:
            note = "（以下附件未找到或不属于本会话，已忽略：" + "、".join(missing) + "）"
        return {"text": note, "events": [], "items": [], "missing": missing, "chars": 0}

    # 未解析 / 解析失败且没有摘要：发送时补一次（上传时偶发超时是常见问题）
    for record in items:
        status = record.get("parse_status")
        if status not in ("ready",) and not str(record.get("summary") or "").strip():
            reparse(record, question=question)

    total_limit = int(cfg.get("inline_total_chars") or 12000)
    blocks: list[str] = []
    events: list[dict[str, Any]] = []
    dtos: list[dict[str, Any]] = []
    used = 0

    for index, record in enumerate(items, start=1):
        fid = str(record.get("file_id") or "")
        body = str(record.get("summary") or "").strip()
        if not body:
            body = "（解析失败：%s）" % (record.get("parse_error") or "未知原因")
        header = (
            f"### 附件 {index}：{record.get('name') or '未命名'}（{_desc(record)}"
            f"，attachment_id={fid}）"
        )
        block = header + "\n" + body
        remain = total_limit - used
        if remain <= 200:
            block = header + "\n（本轮附件总字数已达上限，本附件仅列元信息；"
            block += f'需要时可用 attachment_read(attachment_id="{fid}") 读取）'
        elif len(block) > remain:
            block = block[:remain].rstrip() + "\n（内容已按本轮字数上限截断）"
        used += len(block)
        blocks.append(block)

        dto = {**record, **(repo.to_dto(_index_row(record)) or {})}
        dto["summaryLine"] = _desc(record) if record.get("parse_status") else ""
        dtos.append(dto)
        ok = str(record.get("parse_status")) == "ready"
        events.append({
            "type": "attachment_parse",
            "file_id": fid,
            "attachment_id": fid,
            "name": dto.get("name") or "",
            "kind": dto.get("kind") or "document",
            "format": dto.get("format") or "",
            "status": dto.get("status") or "",
            "parse_status": record.get("parse_status"),
            "rows": int(record.get("rows") or 0),
            "chars": int(record.get("chars") or 0),
            "index": index,
            "message": (
                f"已解析 {dto.get('name')}（{_desc(record)}）" if ok
                else f"{dto.get('name')} 解析失败：{record.get('parse_error') or '未知原因'}"
            ),
        })

    activate([str(r.get("file_id") or "") for r in items])

    text = "\n\n".join(blocks)
    if missing:
        text += "\n\n（以下附件未找到或不属于本会话，已忽略：" + "、".join(missing) + "）"
    preamble = (
        "## 用户本轮上传的附件（已由后台解析，内容如下，请以这些内容为准）\n\n"
        "引用附件内容时请说明来自「附件 N」或文件名；附件里没有的信息不要臆测。"
        "需要查看表格靠后行或文档更多内容时，调用 attachment_read 工具按行读取。"
    )
    return {
        "text": preamble + "\n\n" + text if text else preamble,
        "events": events,
        "items": dtos,
        "missing": missing,
        "chars": used,
    }


def recent_context(
    thread_id: str,
    *,
    exclude: Iterable[str] = (),
    max_chars: int = 800,
    hours: float = 2,
) -> str:
    """把本会话最近的附件摘要压成几行，供「追问时没有重新上传附件」的场景。"""
    skip = {str(x) for x in (exclude or []) if x}
    try:
        store.list_files(thread_id)  # 旧附件回填索引
        rows = repo.list_recent(thread_id, hours=hours, limit=6)
    except Exception as exc:  # noqa: BLE001 - 归档库不可用时静默降级
        logger.debug("[attachment.recent] 查询失败：%s", exc)
        return ""
    picked = [
        r for r in rows
        if str(r.get("file_id") or "") not in skip
        and str(r.get("stored_name") or "") not in skip
    ]
    if not picked:
        return ""
    lines = ["## 本会话此前上传过的附件（摘要，用户本轮未重复上传）"]
    used = len(lines[0])
    for row in picked:
        dto = repo.to_dto(row) or {}
        desc = _desc(dto)
        line = f"- {dto.get('name')}（{desc}）：{_summary_line(row) or '（无摘要）'}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    if len(lines) == 1:
        return ""
    lines.append("如需完整内容，可用 attachment_read 按 attachment_id 读取。")
    return "\n".join(lines)


# ============================================================
# 按需精读（attachment_read 工具的后端）
# ============================================================
def _full_text(record: dict[str, Any]) -> dict[str, Any]:
    """取（并缓存）附件全文解析结果。缓存键含 mtime/size，文件被替换会自动失效。"""
    fid = str(record.get("file_id") or "")
    path = Path(str(record.get("path") or ""))
    if not path.is_file() and record.get("stored_path"):
        from core.paths import PROJECT_ROOT

        path = PROJECT_ROOT / str(record["stored_path"])
    try:
        stat = path.stat()
    except OSError as exc:
        return {"ok": False, "text": "", "error": f"附件文件不可读：{exc}"}

    key = f"{fid}:{stat.st_mtime_ns}:{stat.st_size}"
    now = time.monotonic()
    with _TEXT_LOCK:
        hit = _TEXT_CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]

    parsed = doc_parse.parse_file(path, str(record.get("ext") or ""), limits(), full=True)
    # 扫描件 PDF：全文解析仍然只有页分隔线，视觉识别的文字在摘要里。
    # 没有正文时用摘要兜底，attachment_read 才能读到视觉识别结果。
    if not int(parsed.get("text_chars") or 0) and str(record.get("summary") or "").strip():
        summary = str(record["summary"])
        parsed = dict(parsed)
        parsed.update({"text": summary, "text_chars": len(summary), "ok": True})
    with _TEXT_LOCK:
        if len(_TEXT_CACHE) >= _TEXT_CACHE_MAX:
            _TEXT_CACHE.pop(next(iter(_TEXT_CACHE)), None)
        _TEXT_CACHE[key] = (now + _TEXT_CACHE_TTL, parsed)
    return parsed


def read_slice(
    attachment_id: str,
    *,
    selector: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """按行区间读取附件文本（仅限本轮活跃的附件）。

    Returns:
        ``{"ok": bool, "text": str, "from": int, "to": int, "total": int,
        "name": str, "error": str|None}``
    """
    aid = str(attachment_id or "").strip()
    empty = {"ok": False, "text": "", "from": 0, "to": 0, "total": 0, "name": ""}
    if not aid:
        return {**empty, "error": "attachment_id 不能为空"}
    try:
        row = repo.get(aid)
    except Exception as exc:  # noqa: BLE001
        return {**empty, "error": f"归档库不可用：{type(exc).__name__}: {exc}"}
    if not row:
        return {**empty, "error": f"附件 {aid} 不存在"}
    name = str(row.get("name") or "")
    if not _is_active(aid):
        return {**empty, "name": name,
                "error": "该附件不在本轮上下文中，请让用户重新上传"}

    record = store.to_record(row, absolute_path=True)
    if str(record.get("kind")) == "image":
        text = str(record.get("summary") or "")
        total = text.count("\n") + 1 if text else 0
        return {"ok": bool(text), "text": text, "from": 0, "to": total,
                "total": total, "name": name,
                "error": None if text else "该图片没有可读取的文本描述"}

    parsed = _full_text(record)
    text = str(parsed.get("text") or "")
    if not text:
        return {**empty, "name": name,
                "error": parsed.get("error") or "未提取到文本"}

    sel = str(selector or "").strip()
    if sel:
        # 表格选择器：[sheet 名] 由 doc_parse 写在每张表的首行
        marker = f"[{sel}]"
        idx = text.find(marker)
        if idx > 0:
            text = text[idx:]

    lines = text.splitlines()
    start = max(0, int(offset or 0))
    span = max(1, min(int(limit or 100), 400))
    end = min(len(lines), start + span)
    return {
        "ok": True,
        "text": "\n".join(lines[start:end]),
        "from": start,
        "to": end,
        "total": len(lines),
        "name": name,
        "error": None,
    }


# ============================================================
# 旧接口兼容（第三方脚本 / 旧测试）
# ============================================================
def parse_bytes(
    data: bytes,
    filename: str,
    *,
    max_chars: int | None = None,
) -> dict[str, Any]:
    """旧版解析入口：返回 ``{ok, kind, text, chars, truncated, encoding, stats}``。

    新链路请用 :func:`ingest`（会落盘 + 写摘要 + 建索引）。这里保留是为了
    兼容旧脚本；解析失败仍按旧语义抛 ``ApiError``。
    """
    from pathlib import Path as _Path

    ext = _Path(str(filename or "")).suffix.lower()
    cfg = limits()
    allowed = [str(item).lower() for item in cfg.get("allowed_extensions") or []]
    if ext not in allowed:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的文件类型：{ext or '(无扩展名)'}",
            hint=store.reject_hint(ext),
            detail={"allowed": allowed},
        )

    if store.kind_of(ext) == "image":
        return {
            "ok": True,
            "name": filename,
            "ext": ext,
            "kind": "image",
            "text": "",
            "chars": 0,
            "truncated": False,
            "encoding": "binary",
            "stats": {"format": "image", "tables": 0, "warnings": ["图片需通过上传接口做视觉解析"]},
        }

    parsed = doc_parse.parse_bytes(data, ext, cfg)
    if not parsed.get("ok"):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            parsed.get("error") or "附件解析失败",
            hint="确认文件能正常打开；损坏/加密文件请另存后重试",
        )
    text = str(parsed.get("text") or "")
    truncated = False
    if max_chars and len(text) > int(max_chars):
        text = text[: int(max_chars)]
        truncated = True
    fmt = str(parsed.get("format") or ext.lstrip(".") or "text")
    tables = parsed.get("tables") or []
    first = tables[0] if tables else {}
    rows = int(parsed.get("rows") or 0)
    stats = {
        "format": fmt,
        "sheets": int(parsed.get("sheets") or 0),
        "sheet_names": parsed.get("sheet_names") or [t.get("name") for t in tables],
        "sheet": first.get("name"),
        "rows": int(first.get("rows") or rows or 0),
        "columns": int(first.get("cols") or 0),
        "column_names": first.get("headers") or [],
        "pages": int(parsed.get("pages") or 0),
        "scanned": bool(fmt == "pdf" and int(parsed.get("text_chars") or 0) == 0),
        "tables": len(tables),
        "paragraphs": rows if fmt == "docx" else 0,
        "valid_json": bool(fmt == "json" and parsed.get("ok")),
        "warnings": parsed.get("warnings") or [],
        "truncated": truncated or bool(parsed.get("chars") and parsed["chars"] >= doc_parse.MAX_TEXT_CHARS),
    }
    return {
        "ok": True,
        "name": filename,
        "ext": ext,
        "kind": _LEGACY_KIND.get(fmt, "text"),
        "text": text,
        "chars": len(text),
        "truncated": bool(stats["truncated"]),
        "encoding": str(parsed.get("encoding") or "binary"),
        "stats": stats,
    }


def parse_file(path: str | Path, *, max_chars: int | None = None) -> dict[str, Any]:
    """旧版文件解析入口（内部转 :func:`parse_bytes`）。"""
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"附件读取失败：{target.name}",
            detail=str(exc),
        ) from exc
    meta = store.read_meta(target)
    return parse_bytes(data, str(meta.get("name") or target.name), max_chars=max_chars)
