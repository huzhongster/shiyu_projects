# -*- coding: utf-8 -*-
"""services.attachment —— 问答附件的业务编排（上传 → 解析 → 内联 → 按需精读）。

## 一轮问答里附件走过的路

    Qa.vue ──POST /api/v1/attachments(multipart)──► ingest()
                                                      ├─ file_store 校验并写数据库 BLOB
                                                      ├─ doc_parse 或 mm_runtime 解析
                                                      └─ attachment_dao 落记录 → dto

    Qa.vue ──POST /api/v1/qa/stream {attachments:[aid]}──► build_context()
                                                      ├─ 取解析摘要拼成 markdown 段落
                                                      ├─ 注册「本轮活跃」白名单（供工具读）
                                                      └─ 交给 services.qa 塞进 HumanMessage

## 为什么摘要落库、全文按需重解析

摘要要跟着会话历史走（重开会话还能看到当时的附件结论），而全文只在
``attachment_read`` 工具调用时才需要。把 40 万字符的全文塞进 MySQL 是浪费，
重新解析一次 xlsx 只要几十毫秒 —— 所以库里只存摘要。

## 「本轮活跃」白名单

``attachment_read`` 是给 Agent 用的工具，无法可靠拿到 HTTP 请求上下文
（工具跑在 sync worker 线程里，contextvar 未必传播）。因此用模块级
TTL 白名单：``build_context`` 把本轮用到的 ID 放进去，工具只认这些 ID。
即使模型编造出一个不存在的 ID，也读不到别的会话的文件。
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Any, Iterable

from core import attachment_runtime as rt
from core import doc_parse, mm_runtime
from dao import attachment_dao as dao
from services import file_store

logger = logging.getLogger("jac_s800.services.attachment")

__all__ = [
    "limits",
    "ingest",
    "ingest_bytes",
    "list_for_thread",
    "get_dto",
    "remove",
    "build_context",
    "recent_context",
    "read_slice",
    "activate",
    "active_ids",
    "purge_expired",
]

#: 本轮活跃附件：attachment_id → 过期 monotonic 时间
_ACTIVE: dict[str, float] = {}
_ACTIVE_TTL = 1800.0
_ACTIVE_LOCK = threading.RLock()

#: 惰性清理节流（每 10 分钟最多清一次，避免每次上传都扫目录）
_LAST_PURGE = 0.0
_PURGE_LOCK = threading.Lock()

_FORMAT_LABEL = {
    "text": "纯文本", "markdown": "Markdown", "csv": "CSV", "json": "JSON",
    "docx": "Word 文档", "xlsx": "Excel 工作簿", "pdf": "PDF 文档",
    "image": "图片",
}


def limits() -> dict[str, Any]:
    return rt.limits()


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
# DTO
# ============================================================
def _fmt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _summary_line(row: dict[str, Any]) -> str:
    text = str(row.get("summary") or row.get("mm_text") or "").strip()
    if not text:
        return str(row.get("error") or "")
    first = " ".join(text.splitlines()[0].split())
    return first[:160]


def _desc(row: dict[str, Any]) -> str:
    kind = str(row.get("kind") or "document")
    fmt = str(row.get("parse_format") or "").lower()
    if kind == "image":
        return "图片"
    label = _FORMAT_LABEL.get(fmt) or (fmt.upper() or "文档")
    bits = [label]
    if int(row.get("sheets") or 0):
        bits.append(f"{int(row['sheets'])} 张表")
    if int(row.get("pages") or 0):
        bits.append(f"{int(row['pages'])} 页")
    if int(row.get("rows") or 0) and not int(row.get("pages") or 0):
        bits.append(f"{int(row['rows'])} 行")
    return " · ".join(bits)


def _dto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "attachmentId": row.get("attachment_id") or "",
        "threadId": row.get("thread_id") or "",
        "name": row.get("filename") or "",
        "kind": row.get("kind") or "document",
        "mime": row.get("mime") or "",
        "bytes": int(row.get("bytes") or 0),
        "status": row.get("status") or "ready",
        "format": row.get("parse_format") or "",
        "pages": int(row.get("pages") or 0),
        "sheets": int(row.get("sheets") or 0),
        "rows": int(row.get("rows") or 0),
        "chars": int(row.get("chars") or 0),
        "summaryLine": _summary_line(row),
        # 用 attachment_id 而不是 /download?path=…：不泄露服务器路径，且同源 /api 可直接代理
        "previewUrl": (
            f"/api/v1/attachments/{row.get('attachment_id')}/content"
            if row.get("attachment_id") else ""
        ),
        "createdAt": _fmt(row.get("created_at")),
        "error": row.get("error") or None,
    }


# ============================================================
# 摘要构建
# ============================================================
def _md_cell(value: Any) -> str:
    text = str(value or "").replace("|", "\\|")
    return text or " "


def _table_block(table: dict[str, Any], *, max_rows: int, aid: str) -> list[str]:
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
            f'attachment_read(attachment_id="{aid}", selector="{name}", offset={max_rows}, limit=100) '
            "按解析后文本行继续读取）"
        )
    return lines


def _summary_for(row: dict[str, Any], parsed: dict[str, Any], cfg: dict[str, Any]) -> str:
    aid = str(row.get("attachment_id") or "")
    max_rows = int(cfg.get("inline_table_rows") or 20)
    lines: list[str] = []
    if not parsed.get("ok") and parsed.get("error"):
        # 解析失败也要在摘要首行说清楚，模型才知道「这份文件读不出来」
        lines.append(f"（解析失败：{parsed['error']}）")
    if parsed.get("warnings"):
        lines.extend(f"> 注意：{w}" for w in parsed["warnings"][:4])
        lines.append("")
    for table in (parsed.get("tables") or [])[: int(cfg.get("inline_sheets") or 3)]:
        lines.extend(_table_block(table, max_rows=max_rows, aid=aid))
        lines.append("")
    text = str(parsed.get("text") or "")
    tables = parsed.get("tables") or []
    if not tables and text:
        # 没有结构化表格（txt/md/pdf/docx 纯文本）：取开头若干行做骨架
        head = text.splitlines()[:40]
        lines.extend(head)
        if len(text.splitlines()) > 40:
            lines.append(
                f'（共 {parsed.get("chars") or len(text)} 字符；其余可用 '
                f'attachment_read(attachment_id="{aid}", offset=40, limit=100) 按解析后文本行读取）'
            )
    if not lines:
        lines.append("（无可提取的文本内容）")
    inline_chars = int(cfg.get("inline_chars") or 6000)
    summary = "\n".join(lines).strip()
    if len(summary) > inline_chars:
        summary = summary[:inline_chars].rstrip() + "\n（摘要已截断）"
    return summary


def _summary_for_image(row: dict[str, Any], mm: dict[str, Any], cfg: dict[str, Any]) -> str:
    if mm.get("ok"):
        return str(mm.get("text") or "").strip() or "（视觉模型返回空内容）"
    note = (
        "（图片未能解析：{err}。本轮只能依据文件名/大小等元信息参考，"
        "请勿根据图片内容下结论。）"
    ).format(err=mm.get("error") or "未知原因")
    return note


# ============================================================
# 上传
# ============================================================
def _parse_and_store(meta: dict[str, Any], *, question: str = "") -> dict[str, Any]:
    """解析 + 生成附件行。入参是数据库文件存储返回的元信息。"""
    cfg = limits()

    if meta["kind"] == "image":
        with file_store.temporary_file(meta["file_id"], purpose="attachment") as path:
            mm = mm_runtime.describe_image(
                path, question=question, ext=meta["ext"],
                timeout_s=float(cfg.get("mm_timeout_s") or 60),
            )
        parsed = {
            "ok": bool(mm.get("ok")), "format": "image", "text": "",
            "chars": 0, "pages": 0, "sheets": 0, "rows": 0, "tables": [],
            "warnings": [], "error": None if mm.get("ok") else mm.get("error"),
        }
        row = dict(meta)
        row.update(
            status="ready" if mm.get("ok") else "failed",
            parse_format="image",
            summary=_summary_for_image(row, mm, cfg),
            mm_text=str(mm.get("text") or "") or None,
            error=None if mm.get("ok") else str(mm.get("error") or "")[:500],
        )
        return row

    with file_store.temporary_file(meta["file_id"], purpose="attachment") as path:
        parsed = doc_parse.parse_file(path, meta["ext"], cfg)
    row = dict(meta)
    row.update(
        status="ready" if parsed.get("ok") else "failed",
        parse_format=str(parsed.get("format") or meta["ext"].lstrip(".")),
        pages=int(parsed.get("pages") or 0),
        sheets=int(parsed.get("sheets") or 0),
        rows=int(parsed.get("rows") or 0),
        chars=int(parsed.get("chars") or 0),
        summary=_summary_for(row, parsed, cfg),
        mm_text=None,
        error=(str(parsed.get("error") or "")[:500] or None),
    )
    return row


def _persist(row: dict[str, Any]) -> dict[str, Any]:
    """去重 → 落库 → 返回 dto。

    Raises:
        rt.AttachmentError: 归档库不可用。
    """
    try:
        existing = dao.find_by_sha(row["thread_id"], row["sha256"])
    except Exception as e:  # noqa: BLE001 - 库不可用属环境问题，给明确提示
        raise rt.AttachmentError(f"归档库不可用：{type(e).__name__}: {e}", code="store_unavailable") from e

    if existing:
        # 内容相同的文件已在同会话里解析过：删掉新文件并复用旧记录
        try:
            file_store.delete_file(row["file_id"])
        except Exception:
            pass
        dto = _dto(existing)
        dto["duplicated"] = True
        return dto

    try:
        dao.insert(row)
        saved = dao.get(row["attachment_id"])
    except Exception as e:  # noqa: BLE001
        try:
            file_store.delete_file(row["file_id"])
        except Exception:
            pass
        raise rt.AttachmentError(f"附件记录写入失败：{type(e).__name__}: {e}",
                                 code="store_unavailable") from e

    dto = _dto(saved or row)
    dto["duplicated"] = False
    activate([dto["attachmentId"]])
    return dto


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
        file_ids = dao.purge_older_than(days)
        out["rows"] = len(file_ids)
        for fid in file_ids:
            try:
                file_store.delete_file(fid)
                out["files"] += 1
            except Exception:
                continue
    except Exception as e:  # noqa: BLE001
        logger.warning("[attachment.purge] 清理失败 | %s: %s", type(e).__name__, e)
    if out["rows"] or out["files"]:
        logger.info(
            "[attachment.purge] 完成 | ttl_days=%s rows=%d files=%d",
            days, out["rows"], out["files"],
        )
    return out


def _log_ingest(dto: dict[str, Any], filename: str, size: int, thread_id: str) -> None:
    logger.info(
        "[attachment.ingest] 完成 | tid=%s filename=%s upload_bytes=%d "
        "attachment_id=%s kind=%s status=%s chars=%s pages=%s",
        thread_id, filename, size, dto.get("attachmentId"), dto.get("kind"),
        dto.get("status"), dto.get("chars"), dto.get("pages"),
    )


def ingest_bytes(thread_id: str, filename: str, data: bytes) -> dict[str, Any]:
    """同步入口（测试与脚本用）：一次给完整字节。"""
    logger.info(
        "[attachment.ingest] 开始（同步）| tid=%s filename=%s bytes=%d",
        thread_id, filename, len(data),
    )
    sink = file_store.BlobUploadSink("attachment", filename)
    try:
        sink.write(data)
        meta = sink.close()
        meta["attachment_id"] = rt.new_attachment_id()
        meta["thread_id"] = thread_id
    except Exception:
        sink.abort()
        logger.exception("[attachment.ingest] 存储失败 | tid=%s filename=%s", thread_id, filename)
        raise
    row = _parse_and_store(meta)
    dto = _persist(row)
    _maybe_purge()
    _log_ingest(dto, filename, len(data), thread_id)
    return dto


async def ingest(thread_id: str, filename: str, upload: Any) -> dict[str, Any]:
    """异步入口（路由用）：边读 ``UploadFile`` 边落盘，再在线程里解析。"""
    logger.info("[attachment.ingest] 开始 | tid=%s filename=%s", thread_id, filename)
    sink = file_store.BlobUploadSink("attachment", filename)
    try:
        while True:
            chunk = await upload.read(64 * 1024)
            if not chunk:
                break
            sink.write(chunk)
        meta = sink.close()
        meta["attachment_id"] = rt.new_attachment_id()
        meta["thread_id"] = thread_id
    except Exception:
        sink.abort()
        logger.exception("[attachment.ingest] 存储失败 | tid=%s filename=%s", thread_id, filename)
        raise

    row = await asyncio.to_thread(_parse_and_store, meta)
    dto = await asyncio.to_thread(_persist, row)
    _maybe_purge()
    _log_ingest(dto, filename, int(meta.get("bytes") or 0), thread_id)
    return dto


# ============================================================
# 查询 / 删除
# ============================================================
def list_for_thread(thread_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    return [_dto(r) for r in dao.list_by_thread(thread_id, limit=limit)]


def get_dto(attachment_id: str) -> dict[str, Any] | None:
    row = dao.get(attachment_id)
    return _dto(row) if row else None


def content_of(attachment_id: str) -> dict[str, Any]:
    """原文件的登记元信息与内容迭代器（只按 file_id 访问数据库）。"""
    row = dao.get(str(attachment_id or "").strip())
    if not row:
        raise rt.AttachmentError(f"附件不存在：{attachment_id}", code="not_found")
    fid = str(row.get("file_id") or "").strip()
    meta = file_store.get_file(fid, purpose="attachment")
    if not meta:
        raise rt.AttachmentError("附件文件不可用", code="not_found")
    return {
        "file_id": fid,
        "name": str(row.get("filename") or meta.get("filename") or "attachment"),
        "mime": str(meta.get("mime") or "application/octet-stream"),
        "bytes": int(meta.get("bytes") or 0),
        "kind": str(row.get("kind") or meta.get("kind") or "document"),
        "iter": file_store.iter_bytes(fid, purpose="attachment"),
    }


def remove(attachment_id: str) -> bool:
    """删除记录与文件；返回是否真的删掉了记录。"""
    row = dao.get(attachment_id)
    if not row:
        return False
    deleted = dao.delete(attachment_id) > 0
    if deleted:
        try:
            file_store.delete_file(row.get("file_id"))
        except Exception:
            pass
        with _ACTIVE_LOCK:
            _ACTIVE.pop(str(attachment_id), None)
    return deleted


# ============================================================
# 上下文拼装
# ============================================================
def _resolve_rows(thread_id: str, ids: Iterable[str]) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    missing: list[str] = []
    seen: set[str] = set()
    tid = str(thread_id or "").strip()
    for raw in ids or []:
        aid = str(raw or "").strip()
        if not aid or aid in seen:
            continue
        seen.add(aid)
        row = dao.get(aid)
        if not row or (tid and str(row.get("thread_id") or "") != tid):
            missing.append(aid)
            continue
        rows.append(row)
    return rows, missing


def build_context(
    thread_id: str,
    ids: Iterable[str],
    question: str = "",
) -> dict[str, Any]:
    """把附件解析结果拼成本轮 Prompt 的前缀。

    Returns:
        ``{"text": str, "events": [attachment_parse...], "items": [dto],
        "missing": [aid], "chars": int}``
    """
    cfg = limits()
    rows, missing = _resolve_rows(thread_id, ids)
    if not rows:
        # 全部无效（附件已删/不属于本会话）：仍要告诉模型「用户提到了附件」，
        # 否则它会把问题当成纯文本问答，答非所问。
        note = ""
        if missing:
            note = "（以下附件未找到或不属于本会话，已忽略：" + "、".join(missing) + "）"
        return {"text": note, "events": [], "items": [], "missing": missing, "chars": 0}

    total_limit = int(cfg.get("inline_total_chars") or 12000)
    blocks: list[str] = []
    events: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    used = 0

    for index, row in enumerate(rows, start=1):
        body = str(row.get("summary") or "").strip()
        if not body:
            body = ("（解析失败：%s）" % (row.get("error") or "未知原因"))
        header = (
            f"### 附件 {index}：{row.get('filename') or '未命名'}（{_desc(row)}"
            f"，attachment_id={row.get('attachment_id')}）"
        )
        block = header + "\n" + body
        remain = total_limit - used
        if remain <= 200:
            block = header + "\n（本轮附件总字数已达上限，本附件仅列元信息；"
            block += f'需要时可用 attachment_read(attachment_id="{row.get("attachment_id")}") 读取）'
        elif len(block) > remain:
            block = block[:remain].rstrip() + "\n（内容已按本轮字数上限截断）"
        used += len(block)
        blocks.append(block)

        dto = _dto(row)
        items.append(dto)
        events.append({
            "type": "attachment_parse",
            "attachment_id": dto["attachmentId"],
            "name": dto["name"],
            "kind": dto["kind"],
            "format": dto["format"],
            "status": dto["status"],
            "rows": dto["rows"],
            "chars": dto["chars"],
            "index": index,
            "message": (
                f"已解析 {dto['name']}（{_desc(row)}）"
                if dto["status"] == "ready"
                else f"{dto['name']} 解析失败：{dto['error'] or '未知原因'}"
            ),
        })

    activate([r.get("attachment_id") for r in rows])

    text = "\n\n".join(blocks)
    if missing:
        text += "\n\n（以下附件未找到或不属于本会话，已忽略：" + "、".join(missing) + "）"
    preamble = (
        "## 用户本轮上传的附件（已由后台解析，内容如下，请以这些内容为准）\n\n"
        "引用附件内容时请说明来自「附件 N」或文件名；附件里没有的信息不要臆测。"
    )
    return {
        "text": preamble + "\n\n" + text if text else preamble,
        "events": events,
        "items": items,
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
        rows = dao.list_recent(thread_id, hours=hours, limit=6)
    except Exception as e:  # noqa: BLE001 - 归档库不可用时静默降级
        logger.debug("[attachment.recent] 查询失败：%s", e)
        return ""
    picked = [r for r in rows if str(r.get("attachment_id") or "") not in skip]
    if not picked:
        return ""
    lines = ["## 本会话此前上传过的附件（摘要，用户本轮未重复上传）"]
    used = len(lines[0])
    for row in picked:
        line = f"- {row.get('filename')}（{_desc(row)}）：{_summary_line(row) or '（无摘要）'}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    if len(lines) == 1:
        return ""
    lines.append("如需完整内容，可用 attachment_read 按附件 ID 读取。")
    return "\n".join(lines)


# ============================================================
# 按需精读（attachment_read 工具的后端）
# ============================================================
def read_slice(
    attachment_id: str,
    *,
    selector: str = "",
    offset: int = 0,
    limit: int = 80,
) -> dict[str, Any]:
    """按行区间读取附件文本（仅限本轮活跃或同会话已解析的附件）。

    Returns:
        ``{"ok": bool, "text": str, "from": int, "to": int, "total": int,
        "name": str, "error": str|None}``
    """
    aid = str(attachment_id or "").strip()
    row = dao.get(aid) if aid else None
    if not row:
        return {"ok": False, "text": "", "from": 0, "to": 0, "total": 0,
                "name": "", "error": f"附件 {aid or '(空)'} 不存在"}
    if not _is_active(aid):
        return {"ok": False, "text": "", "from": 0, "to": 0, "total": 0,
                "name": row.get("filename") or "",
                "error": "该附件不在本轮上下文中，请让用户重新上传"}

    name = row.get("filename") or ""
    if str(row.get("kind")) == "image":
        text = str(row.get("mm_text") or row.get("summary") or "")
        return {"ok": bool(text), "text": text, "from": 0, "to": text.count("\n") + 1,
                "total": text.count("\n") + 1, "name": name,
                "error": None if text else "该图片没有可读取的文本描述"}

    try:
        with file_store.temporary_file(row.get("file_id"), purpose="attachment") as path:
            parsed = doc_parse.parse_file(path, str(row.get("ext") or ""), limits())
    except rt.AttachmentError as e:
        return {"ok": False, "text": "", "from": 0, "to": 0, "total": 0,
                "name": name, "error": e.reason}
    text = str(parsed.get("text") or "")
    if not text:
        return {"ok": False, "text": "", "from": 0, "to": 0, "total": 0, "name": name,
                "error": parsed.get("error") or "未提取到文本"}

    sel = str(selector or "").strip()
    if sel:
        marker = f"[{sel}]"
        idx = text.find(marker)
        if idx > 0:
            text = text[idx:]

    lines = text.splitlines()
    start = max(0, int(offset or 0))
    span = max(1, min(int(limit or 80), 400))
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
