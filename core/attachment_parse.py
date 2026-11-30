# -*- coding: utf-8 -*-
"""core.attachment_parse —— 问答附件的业务编排（落盘 → 解析 → 内联 → 按需精读）。

## 一轮问答里附件走过的路

    AskInput.vue ──POST /api/chat/upload(multipart)──► finalize_upload()
                                                        ├─ 每文件写盘 + sha256（路由负责流式落盘）
                                                        ├─ doc_parse 或 mm_runtime 解析
                                                        └─ attachment_repo 落记录 → dto

    AskQaBox ──POST /chat/stream {attachments:[file_id]}──► build_context()
                                                        ├─ 取解析摘要拼成 markdown 段落
                                                        ├─ 注册「本轮活跃」白名单（供工具读）
                                                        └─ 交给 routes.chat_routes 塞进 HumanMessage

## 为什么摘要落库、全文按需重解析

摘要要跟着会话历史走（重开会话还能看到当时的附件结论），而全文只在
``attachment_read`` 工具调用时才需要。把 40 万字符的全文塞进 MySQL 是浪费，
重新解析一次 xlsx 只要几十毫秒 —— 所以库里只存摘要，全文按需重算并做进程内缓存。

## 「本轮活跃」白名单

``attachment_read`` 是给 Agent 用的工具，无法可靠拿到 HTTP 请求上下文
（工具跑在 sync worker 线程里，contextvar 未必传播）。因此用模块级 TTL 白名单：
``build_context`` 把本轮用到的 ID 放进去，工具只认这些 ID。即使模型编造出一个
不存在的 ID，也读不到别的会话的文件。
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core import attachment_repo as repo
from core import attachments as att
from core import doc_parse, mm_runtime
from core.paths import PROJECT_ROOT

logger = logging.getLogger("changcheng_agent.attachment")

__all__ = [
    "limits", "finalize_upload", "ingest_bytes", "build_context", "recent_context",
    "read_slice", "activate", "active_ids", "purge_expired", "to_dto",
]

#: 本轮活跃附件：file_id → 过期 monotonic 时间
_ACTIVE: Dict[str, float] = {}
_ACTIVE_TTL = 1800.0
_ACTIVE_LOCK = threading.RLock()

#: 全文解析缓存：key = "{file_id}:{mtime_ns}:{size}" → (expire, parsed)
_TEXT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TEXT_CACHE_MAX = 32
_TEXT_CACHE_TTL = 900.0
_TEXT_LOCK = threading.RLock()

#: 惰性清理节流（每 10 分钟最多清一次，避免每次上传都扫一遍）
_LAST_PURGE = 0.0
_PURGE_LOCK = threading.Lock()

_FORMAT_LABEL = {
    "text": "纯文本", "markdown": "Markdown", "csv": "CSV", "json": "JSON",
    "html": "HTML", "docx": "Word 文档", "xlsx": "Excel 工作簿",
    "pdf": "PDF 文档", "image": "图片",
}


def limits() -> Dict[str, Any]:
    return att.limits()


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


def active_ids() -> List[str]:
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
def to_dto(row: Optional[Dict[str, Any]], *, preview_base: str = "") -> Optional[Dict[str, Any]]:
    """行 → 对外 DTO（``previewUrl`` 默认走同源 ``/download`` 代理）。"""
    dto = repo.to_dto(row, preview_base=preview_base)
    return dto


def _summary_line(row: Dict[str, Any]) -> str:
    text = str(row.get("summary") or "").strip()
    if not text:
        return str(row.get("parse_error") or "")
    first = " ".join(text.splitlines()[0].split())
    return first[:160]


def _desc(row: Dict[str, Any]) -> str:
    kind = str(row.get("kind") or "document")
    fmt = str(row.get("parse_format") or "").lower()
    if kind == "image":
        head = "图片"
    else:
        head = _FORMAT_LABEL.get(fmt) or (fmt.upper() or "文档")
    bits = [head]
    if int(row.get("sheets") or 0):
        bits.append(f"{int(row['sheets'])} 张表")
    if int(row.get("pages") or 0):
        bits.append(f"{int(row['pages'])} 页")
    if int(row.get("row_count") or 0) and not int(row.get("pages") or 0):
        bits.append(f"{int(row['row_count'])} 行")
    return " · ".join(bits)


# ============================================================
# 摘要构建
# ============================================================
def _md_cell(value: Any) -> str:
    text = str(value or "").replace("|", "\\|")
    return text or " "


def _table_block(table: Dict[str, Any], *, max_rows: int, fid: str) -> List[str]:
    lines: List[str] = []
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
            f"offset=0, limit=100) 从该表开头按文本行读取；offset 是文本行号，"
            f"按返回的 to_line 续读。）"
        )
    return lines


def _summary_for(row: Dict[str, Any], parsed: Dict[str, Any], cfg: Dict[str, Any],
                 *, image_block: str = "") -> str:
    fid = str(row.get("file_id") or "")
    max_rows = int(cfg.get("inline_table_rows") or 20)
    lines: List[str] = []
    if not parsed.get("ok") and parsed.get("error"):
        # 解析失败也要在摘要首行说清楚，模型才知道「这份文件读不出来」
        lines.append(f"（解析失败：{parsed['error']}）")
    if parsed.get("warnings"):
        lines.extend(f"> 注意：{w}" for w in parsed["warnings"][:4])
        lines.append("")
    for table in (parsed.get("tables") or [])[: int(cfg.get("inline_sheets") or 3)]:
        lines.extend(_table_block(table, max_rows=max_rows, fid=fid))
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
                f'attachment_read(attachment_id="{fid}", offset=0, limit=120) '
                f"按文本行读取；offset 是文本行号，按返回的 to_line 续读。）"
            )
    if not lines:
        lines.append("（无可提取的文本内容）")
    inline_chars = int(cfg.get("inline_chars") or 6000)
    summary = "\n".join(lines).strip()
    if image_block:
        # 图片说明和正文共享 inline_chars 预算：优先保留正文骨架，
        # 但至少给图片留一段最小空间，避免正文很长时图片说明被整段截掉。
        section = "### 文档内图片\n\n" + image_block
        budget = inline_chars - len(section) - 2
        if budget < 400:
            # 图片段落本身太长：先裁图片块，保证不挤掉全部正文
            section = section[: max(400, inline_chars // 2)].rstrip() + "\n（图片说明已截断）"
            budget = inline_chars - len(section) - 2
        if len(summary) > max(200, budget):
            summary = summary[: max(200, budget)].rstrip() + "\n（正文摘要已截断）"
        summary = summary + "\n\n" + section
    if len(summary) > inline_chars:
        summary = summary[:inline_chars].rstrip() + "\n（摘要已截断）"
    return summary


def _summary_for_image(mm: Dict[str, Any]) -> str:
    if mm.get("ok"):
        return str(mm.get("text") or "").strip() or "（视觉模型返回空内容）"
    return (
        "（图片未能解析：{err}。本轮只能依据文件名/大小等元信息参考，"
        "请勿根据图片内容下结论。）"
    ).format(err=mm.get("error") or "未知原因")


def _describe_doc_images(parsed: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """把 docx 内嵌图片逐张送视觉模型，拼成 markdown 片段。

    视觉能力关闭/失败时**不拖垮文档本身**：每张图降级为一句「未能解析：原因」，
    文档的正文与表格照常可用。
    """
    images = parsed.get("images") or []
    if not images:
        return ""
    max_chars = int(cfg.get("doc_image_chars") or 500)
    timeout_s = float(cfg.get("mm_timeout_s") or 60)
    blocks: List[str] = []
    for idx, img in enumerate(images, start=1):
        name = str(img.get("name") or f"图片{idx}")
        data = img.get("data") or b""
        if not data:
            blocks.append(f"**图片{idx}（{name}）**\n（未取到图片字节，无法解析）")
            continue
        mm = mm_runtime.describe_image_bytes(
            data,
            mime=str(img.get("mime") or "image/png"),
            timeout_s=timeout_s,
            label=name,
        )
        text = str(mm.get("text") or "").strip()
        if not mm.get("ok") or not text:
            err = str(mm.get("error") or "未知原因")
            blocks.append(f"**图片{idx}（{name}）**\n（未能解析：{err}）")
            continue
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "…"
        blocks.append(f"**图片{idx}（{name}）**\n{text}")
    return "\n\n".join(blocks)


# ============================================================
# 解析
# ============================================================
def parse_row(row: Dict[str, Any], *, question: str = "") -> Dict[str, Any]:
    """解析一个已落盘的附件行，返回**只含解析列**的补丁（供 ``repo.update_parse``）。

    永不抛异常：解析失败体现在 ``parse_status='failed'`` + ``parse_error``。
    """
    cfg = limits()
    kind = str(row.get("kind") or "document")
    ext = str(row.get("ext") or "")
    now = datetime.now()
    try:
        path = att.path_of(row)
    except (ValueError, TypeError) as exc:
        return {"parse_status": "failed", "parse_format": kind,
                "parse_error": str(exc)[:500], "parsed_at": now}

    if kind == "image":
        mm = mm_runtime.describe_image(
            path, question=question, ext=ext,
            timeout_s=float(cfg.get("mm_timeout_s") or 60),
        )
        return {
            "parse_status": "ready" if mm.get("ok") else "failed",
            "parse_format": "image",
            "summary": _summary_for_image(mm),
            "parse_error": None if mm.get("ok") else str(mm.get("error") or "")[:500],
            "parsed_at": now,
        }

    parsed = doc_parse.parse_file(path, ext, cfg, include_images=True)
    image_block = _describe_doc_images(parsed, cfg)
    return {
        "parse_status": "ready" if parsed.get("ok") else "failed",
        "parse_format": str(parsed.get("format") or ext.lstrip(".") or "text"),
        "pages": int(parsed.get("pages") or 0),
        "sheets": int(parsed.get("sheets") or 0),
        "row_count": int(parsed.get("rows") or 0),
        "chars": int(parsed.get("chars") or 0),
        "summary": _summary_for(row, parsed, cfg, image_block=image_block),
        "parse_error": (str(parsed.get("error") or "")[:500] or None),
        "parsed_at": now,
    }


def finalize_upload(
    *,
    file_id: str,
    name: str,
    ext: str,
    dest: Any,
    size: int,
    sha256: str = "",
    thread_id: Optional[str] = None,
    question: str = "",
) -> Dict[str, Any]:
    """把一个**已经写盘**的附件登记并入队解析，返回 DTO。

    路由层负责把 HTTP 流按块写到 ``dest``（异步），这里只管「校验限额 →
    解析 → 落表」。解析是 CPU/IO 阻塞操作，异步调用方应放到线程里执行。

    Raises:
        ValueError: 后缀不在白名单（路由应已校验，这里兜底）。
        att.UploadTooLarge: 超过该类文件的大小上限。
        att.StoreUnavailable: 归档库不可用。
    """
    kind = att.kind_of(ext)
    limit = att.max_bytes(kind)
    if size > limit:
        raise att.UploadTooLarge(name)

    row = att.build_meta(file_id, name, ext, size, dest, sha256=sha256)
    row["thread_id"] = thread_id
    patch = parse_row(dict(row), question=question)
    row.update(patch)

    # 同会话同内容去重：内容一样的文件不重复解析、不重复入库
    existing = None
    if thread_id and sha256:
        try:
            existing = repo.find_by_sha(thread_id, sha256)
        except Exception as exc:  # noqa: BLE001
            logger.warning("附件去重查询失败 | file_id=%s error=%s", file_id, exc)
    if existing and str(existing.get("file_id")) != file_id:
        try:
            att.path_of(row).unlink(missing_ok=True)
        except (ValueError, OSError):
            pass
        dto = to_dto(existing) or {}
        dto["duplicated"] = True
        return dto

    try:
        repo.insert(row)
        saved = repo.get(file_id) or row
    except Exception as exc:  # noqa: BLE001
        try:
            att.path_of(row).unlink(missing_ok=True)
        except (ValueError, OSError):
            pass
        raise att.StoreUnavailable(
            f"附件记录写入失败：{type(exc).__name__}: {exc}"
        ) from exc

    dto = to_dto(saved) or {}
    dto["duplicated"] = False
    activate([file_id])
    return dto


async def ingest(thread_id: Optional[str], filename: str, upload: Any,
                 *, question: str = "") -> Dict[str, Any]:
    """异步入口（路由用）：边读 ``UploadFile`` 边落盘，再在线程里解析。"""
    safe_name, ext = att.validate_name(filename)
    kind = att.kind_of(ext)
    limit = att.max_bytes(kind)
    att.ensure_dirs()
    file_id = att.new_file_id()
    dest = att.staged_path(file_id, safe_name)

    import hashlib

    size = 0
    digest = hashlib.sha256()
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await upload.read(64 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise att.UploadTooLarge(safe_name)
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise ValueError("文件为空")
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    dto = await asyncio.to_thread(
        finalize_upload,
        file_id=file_id, name=safe_name, ext=ext, dest=dest, size=size,
        sha256=digest.hexdigest(), thread_id=thread_id, question=question,
    )
    _maybe_purge()
    return dto


def ingest_bytes(thread_id: Optional[str], filename: str, data: bytes,
                 *, question: str = "") -> Dict[str, Any]:
    """同步入口（测试与脚本用）：一次给完整字节。"""
    safe_name, ext = att.validate_name(filename)
    kind = att.kind_of(ext)
    limit = att.max_bytes(kind)
    if len(data) > limit:
        raise att.UploadTooLarge(safe_name)
    if not data:
        raise ValueError("文件为空")

    import hashlib

    att.ensure_dirs()
    file_id = att.new_file_id()
    dest = att.staged_path(file_id, safe_name)
    dest.write_bytes(data)

    dto = finalize_upload(
        file_id=file_id, name=safe_name, ext=ext, dest=dest, size=len(data),
        sha256=hashlib.sha256(data).hexdigest(), thread_id=thread_id,
        question=question,
    )
    _maybe_purge()
    return dto


# ============================================================
# 清理
# ============================================================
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


def purge_expired() -> Dict[str, int]:
    """清理超过 TTL 的记录与文件（best-effort，永不抛异常）。"""
    days = float(limits().get("ttl_days") or 7)
    out = {"rows": 0, "files": 0}
    try:
        paths = repo.purge_older_than(days)
        out["rows"] = len(paths)
        for rel in paths:
            try:
                target = PROJECT_ROOT / rel
                target.unlink(missing_ok=True)
                out["files"] += 1
            except OSError:
                continue
    except Exception as exc:  # noqa: BLE001
        logger.warning("[attachment.purge] 清理失败 | %s: %s", type(exc).__name__, exc)
    return out


# ============================================================
# 上下文拼装
# ============================================================
def _resolve_rows(thread_id: str, ids: Iterable[str]) -> Tuple[List[Dict[str, Any]], List[str]]:
    rows: List[Dict[str, Any]] = []
    missing: List[str] = []
    seen: set[str] = set()
    tid = str(thread_id or "").strip()
    for raw in ids or []:
        aid = str(raw or "").strip()
        if not aid or aid in seen:
            continue
        seen.add(aid)
        try:
            row = repo.get(aid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[attachment.ctx] 查询失败 | id=%s error=%s", aid, exc)
            missing.append(aid)
            continue
        if not row or (tid and str(row.get("thread_id") or "") not in ("", tid)):
            missing.append(aid)
            continue
        rows.append(row)
    return rows, missing


def build_context(
    thread_id: str,
    ids: Iterable[str],
    question: str = "",
) -> Dict[str, Any]:
    """把附件解析结果拼成本轮 Prompt 的前缀。

    Returns:
        ``{"text": str, "events": [attachment_parse...], "items": [dto],
        "missing": [id], "chars": int}``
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

    # 解析失败的附件在发送时重试一次（上传时视觉调用超时是常见偶发问题）
    for row in rows:
        if row.get("parse_status") == "failed" and row.get("summary"):
            continue
        if row.get("parse_status") is None:
            try:
                patch = parse_row(row, question=question)
                repo.update_parse(str(row.get("file_id")), patch)
                row.update(patch)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[attachment.ctx] 补解析失败 | id=%s error=%s",
                               row.get("file_id"), exc)

    total_limit = int(cfg.get("inline_total_chars") or 12000)
    blocks: List[str] = []
    events: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    used = 0

    for index, row in enumerate(rows, start=1):
        fid = str(row.get("file_id") or "")
        body = str(row.get("summary") or "").strip()
        if not body:
            body = "（解析失败：%s）" % (row.get("parse_error") or "未知原因")
        header = (
            f"### 附件 {index}：{row.get('name') or '未命名'}（{_desc(row)}"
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

        dto = to_dto(row) or {}
        items.append(dto)
        ok = str(row.get("parse_status")) == "ready"
        events.append({
            "type": "attachment_parse",
            "file_id": fid,
            "attachment_id": fid,
            "name": dto.get("name") or "",
            "kind": dto.get("kind") or "document",
            "format": dto.get("format") or "",
            "status": dto.get("status") or "",
            "parse_status": row.get("parse_status"),
            "rows": dto.get("rows") or 0,
            "chars": dto.get("chars") or 0,
            "index": index,
            "message": (
                f"已解析 {dto.get('name')}（{_desc(row)}）" if ok
                else f"{dto.get('name')} 解析失败：{row.get('parse_error') or '未知原因'}"
            ),
        })

    activate([r.get("file_id") for r in rows])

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
        rows = repo.list_recent(thread_id, hours=hours, limit=6)
    except Exception as exc:  # noqa: BLE001 - 归档库不可用时静默降级
        logger.debug("[attachment.recent] 查询失败：%s", exc)
        return ""
    picked = [r for r in rows if str(r.get("file_id") or "") not in skip]
    if not picked:
        return ""
    lines = ["## 本会话此前上传过的附件（摘要，用户本轮未重复上传）"]
    used = len(lines[0])
    for row in picked:
        line = f"- {row.get('name')}（{_desc(row)}）：{_summary_line(row) or '（无摘要）'}"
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
def _full_text(row: Dict[str, Any]) -> Dict[str, Any]:
    """取（并缓存）附件全文解析结果。缓存键含 mtime/size，文件被替换会自动失效。"""
    fid = str(row.get("file_id") or "")
    try:
        path = att.path_of(row)
        stat = path.stat()
    except (ValueError, OSError) as exc:
        return {"ok": False, "text": "", "error": f"附件文件不可读：{exc}"}

    key = f"{fid}:{stat.st_mtime_ns}:{stat.st_size}"
    now = time.monotonic()
    with _TEXT_LOCK:
        hit = _TEXT_CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]

    parsed = doc_parse.parse_file(path, str(row.get("ext") or ""), limits(), full=True)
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
) -> Dict[str, Any]:
    """按行区间读取附件文本（仅限本轮活跃的附件）。

    Excel/Word 通过 ``_full_text(full=True)`` 读取完整表格，不受内联摘要 20 行限制；
    ``selector`` 用于选择 sheet/表格，``offset`` 是文本行号（不是数据行号）。
    单次文本超过 40k 字符会截断，调用方应按 ``to`` 续读。

    Returns:
        ``{"ok": bool, "text": str, "from": int, "to": int, "total": int,
        "name": str, "truncated": bool, "error": str|None}``
    """
    aid = str(attachment_id or "").strip()
    empty = {"ok": False, "text": "", "from": 0, "to": 0, "total": 0, "name": "",
             "truncated": False}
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

    if str(row.get("kind")) == "image":
        text = str(row.get("summary") or "")
        total = text.count("\n") + 1 if text else 0
        return {"ok": bool(text), "text": text, "from": 0, "to": total,
                "total": total, "name": name,
                "error": None if text else "该图片没有可读取的文本描述"}

    try:
        path = att.path_of(row)
    except ValueError as exc:
        return {**empty, "name": name, "error": str(exc)}

    parsed = _full_text(row)
    text = str(parsed.get("text") or "")
    if not text:
        return {**empty, "name": name,
                "error": parsed.get("error") or "未提取到文本"}

    sel = str(selector or "").strip()
    if sel:
        # 表格选择器：[{sheet 名}] 由 doc_parse 写在每张表的首行。
        # 命中选择器后只读到下一个 "[" 标记之前，避免 total_lines 跨到下一张表。
        marker = f"[{sel}]"
        idx = text.find(marker)
        if idx >= 0:
            text = text[idx:]
            next_marker = text.find("\n[", 1)
            if next_marker > 0:
                text = text[:next_marker]
        elif str(row.get("parse_format") or "").lower() in {"xlsx", "docx", "html"}:
            return {**empty, "name": name,
                    "error": f"未找到表/sheet：{sel}（可用表名见附件摘要或先不带 selector 读取）"}
        # 纯文本/CSV/PDF 没有 [表名] 标记：忽略 selector，按整篇文本读取

    lines = text.splitlines()
    start = max(0, int(offset or 0))
    span = max(1, min(int(limit or 100), 400))
    end = min(len(lines), start + span)
    out_text = "\n".join(lines[start:end])
    truncated = False
    # attachment_read 的 JSON 契约上限是 60k 字符；这里先按 40k 截断，
    # 避免 _dumps() 硬截断后产生不可解析的 JSON。
    if len(out_text) > 40_000:
        out_text = out_text[:40_000]
        cut = out_text.rfind("\n")
        if cut > 0:
            out_text = out_text[:cut]
        end = start + (out_text.count("\n") + 1 if out_text else 0)
        truncated = True
    return {
        "ok": True,
        "text": out_text,
        "from": start,
        "to": end,
        "total": len(lines),
        "name": name,
        "truncated": truncated,
        "error": None,
    }
