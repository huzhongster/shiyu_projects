# -*- coding: utf-8 -*-
"""会话服务 —— 比 ``/chat/sessions`` 更完整的历史视图（列表 / 明细 / 导出 / 删除）。

## 与 ``/chat/sessions`` 的关系

``/chat/sessions`` 是早期的极简版（只有 thread_id / 记录数 / 字节数），前端已在用，
不动它。本模块在**同一份 JSONL 落盘**上再包一层：

* 会话标题取自**第一条用户消息**（用户真正想看的是「我问了什么」，不是 UUID）
* 最后一条消息预览、轮数、附件数
* 删除与导出（``/chat/sessions`` 只读）

## 不引入新存储

历史仍然是 ``conversation_history/<thread_id>.jsonl``（``core/app_lifecycle.py``
写的）。这里只读它、必要时 ``unlink``。**不要**给会话再建一份 sqlite —— 两份
真源一定会分叉。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from core import app_lifecycle, attachment_store, paths
from core.api_errors import ApiError, ErrorCode

__all__ = [
    "TITLE_CHARS",
    "list_threads",
    "get_thread",
    "trace_of",
    "export_markdown",
    "delete_thread",
    "delete_many",
    "rename_thread",
    "thread_stats",
    "attach_text",
]

#: ``get_thread`` 的 extras 里**必须剔除**的键。
#:
#: ``trace`` 是每轮的执行轨迹（上限 200 行），随消息一起回传会让明细接口
#: 体积翻几倍 —— 而前端打开历史时只需要正文。轨迹走
#: ``GET /api/v1/conversations/{id}/trace`` 单独取。
_EXTRAS_SKIP = {"ts", "role", "content", "failed", "thread_id", "trace"}

#: 标题最多取多少字（再长列表里会折行）。
TITLE_CHARS = 40

#: 列表里最后一条消息的预览长度。
PREVIEW_CHARS = 80

#: 用户手动改的名字存这里。**不能写进 jsonl** —— 那是逐条追加的消息流，
#: 插一条 ``role=title`` 会让历史回放和用量统计都多出一条假消息。
TITLES_PATH = paths.CONVERSATION_DIR / ".titles.json"


# ── 标题 sidecar ──────────────────────────────────────────────────────
def _load_titles() -> dict[str, str]:
    try:
        raw = json.loads(TITLES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _save_titles(titles: dict[str, str]) -> None:
    """原子替换：先写 ``.tmp`` 再 ``os.replace``。

    直接覆盖原文件时，进程恰好在写一半被杀会留下半截 JSON ——
    下次启动整个标题表就丢了。
    """
    TITLES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TITLES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(titles, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, TITLES_PATH)



def _records(thread_id: str, limit: int = 500) -> list[dict[str, Any]]:
    return app_lifecycle.read_session(thread_id, limit=limit)


def _preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _first_line(text: str, limit: int = TITLE_CHARS) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def thread_stats(thread_id: str) -> dict[str, Any]:
    """单个会话的统计（轮数/消息数/附件数/时间范围）。"""
    records = _records(thread_id)
    user_turns = [r for r in records if r.get("role") == "user"]
    answers = [r for r in records if r.get("role") == "assistant"]
    files = attachment_store.list_files(thread_id)
    return {
        "thread_id": thread_id,
        "turns": len(user_turns),
        "messages": len(records),
        "answers": len(answers),
        "failed_answers": sum(1 for r in answers if r.get("failed")),
        "attachments": len(files),
        "attachment_bytes": sum(int(f.get("bytes") or 0) for f in files),
        "created_at": records[0].get("ts") if records else "",
        "updated_at": records[-1].get("ts") if records else "",
    }


def list_threads(*, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """会话列表（最近更新在前），带标题与预览。"""
    directory = paths.CONVERSATION_DIR
    if not directory.is_dir():
        return {"items": [], "total": 0, "limit": limit, "offset": offset}
    files = sorted(directory.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    total = len(files)
    page = files[offset : offset + limit]
    titles = _load_titles()

    items: list[dict[str, Any]] = []
    for path in page:
        thread_id = path.stem
        records = _records(thread_id, limit=200)
        first_user = next((r for r in records if r.get("role") == "user"), {})
        last = records[-1] if records else {}
        stat = path.stat()
        custom = titles.get(thread_id, "")
        items.append(
            {
                "thread_id": thread_id,
                "title": custom or _first_line(first_user.get("content", "")) or thread_id,
                "title_source": "user" if custom else "auto",
                "preview": _preview(last.get("content", "")),
                "last_role": last.get("role", ""),
                "turns": sum(1 for r in records if r.get("role") == "user"),
                "messages": len(records),
                "bytes": stat.st_size,
                "attachments": len(attachment_store.list_files(thread_id)),
                "updated_at": last.get("ts")
                or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
            }
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_thread(thread_id: str, *, limit: int = 200, offset: int = 0) -> dict[str, Any]:
    """会话消息（按时间正序）。分页从**最新**往回切，方便前端「加载更早」。"""
    records = _records(thread_id, limit=10_000)
    if not records:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"会话不存在或没有记录：{thread_id}",
            hint="GET /api/v1/conversations 可列出全部会话",
        )
    window = records[offset : offset + limit]
    messages = [
        {
            "ts": record.get("ts", ""),
            "role": record.get("role", ""),
            "content": record.get("content", ""),
            "failed": bool(record.get("failed")),
            "extras": {
                key: value
                for key, value in record.items()
                if key not in _EXTRAS_SKIP
            },
        }
        for record in window
    ]
    stats = thread_stats(thread_id)
    # 统计里也有一个 ``messages``（总条数）。**先展开统计再盖掉它**，
    # 否则前端拿到的是数字，历史消息整段消失（曾真出过这个 bug）。
    return {
        **{key: value for key, value in stats.items() if key != "thread_id"},
        "thread_id": thread_id,
        "messages": messages,
        "count": len(messages),
        "total": len(records),
        "limit": limit,
        "offset": offset,
    }


def trace_of(thread_id: str, *, limit: int = 50) -> dict[str, Any]:
    """该会话每一轮的「执行过程」轨迹（最新的 ``limit`` 轮，时间正序）。

    ``trace`` 是在 ``routes/chat_routes.py::events()`` 收尾时随 assistant 记录
    一起写进 jsonl 的（``core.chat_trace.TraceRecorder.snapshot()``）。老会话
    没有这个字段 —— 那时候还没记，跳过即可，不要伪造。

    返回的 ``turns`` 只含**有轨迹的答复**，因此条数可能少于会话里的轮数；
    ``question`` 取自紧邻的上一条用户消息，方便前端把轨迹挂到对应气泡上。
    """
    records = _records(thread_id, limit=10_000)
    if not records:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"会话不存在或没有记录：{thread_id}",
            hint="GET /api/v1/conversations 可列出全部会话",
        )
    turns: list[dict[str, Any]] = []
    question = ""
    for record in records:
        role = record.get("role")
        if role == "user":
            question = _first_line(record.get("content", ""))
            continue
        trace = record.get("trace")
        if role != "assistant" or not isinstance(trace, dict):
            continue
        turns.append(
            {
                "ts": record.get("ts", ""),
                "question": question,
                "failed": bool(record.get("failed")),
                "ok": bool(trace.get("ok", True)),
                "version": trace.get("version"),
                "model": trace.get("model", ""),
                "elapsed_ms": trace.get("elapsed_ms"),
                "chars": int(trace.get("chars") or 0),
                "usage": trace.get("usage") or {},
                "error": trace.get("error"),
                "heartbeats": int(trace.get("heartbeats") or 0),
                "truncated": bool(trace.get("truncated")),
                "steps": trace.get("steps") or [],
            }
        )
    if limit > 0 and len(turns) > limit:
        turns = turns[-limit:]
    return {"thread_id": thread_id, "count": len(turns), "turns": turns}


def attach_text(thread_id: str) -> str:
    """把该会话的附件摘要拼成一段可注入对话的上下文。"""
    files = attachment_store.list_files(thread_id)
    if not files:
        return ""
    lines = [f"## 本会话已上传的附件（{len(files)} 个）"]
    for item in files:
        lines.append(
            f"- {item['name']}（{item.get('kind') or item.get('ext')}，"
            f"{item['bytes']} 字节，{item.get('created_at', '')}）"
        )
    return "\n".join(lines)


def export_markdown(thread_id: str) -> dict[str, Any]:
    """会话导出为 Markdown（复制给别人 / 归档用），不落盘，直接回文本。"""
    records = _records(thread_id, limit=10_000)
    if not records:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"会话不存在：{thread_id}",
            hint="GET /api/v1/conversations 可列出全部会话",
        )
    stats = thread_stats(thread_id)
    lines = [
        f"# 会话 {thread_id}",
        "",
        f"- 开始：{stats['created_at'] or '（无）'}",
        f"- 最近：{stats['updated_at'] or '（无）'}",
        f"- 轮数：{stats['turns']}　消息数：{stats['messages']}　附件：{stats['attachments']}",
        "",
        "---",
        "",
    ]
    for record in records:
        role = record.get("role", "")
        label = {"user": "🙋 用户", "assistant": "🤖 助手"}.get(role, f"· {role}")
        suffix = "（本轮失败）" if record.get("failed") else ""
        lines.append(f"### {label} · {record.get('ts', '')}{suffix}")
        lines.append("")
        lines.append(str(record.get("content") or "").strip())
        lines.append("")
    markdown = "\n".join(lines)
    return {
        "thread_id": thread_id,
        "markdown": markdown,
        "chars": len(markdown),
        "filename": f"conversation-{thread_id}.md",
        "stats": stats,
    }


def delete_thread(thread_id: str) -> dict[str, Any]:
    """删掉会话历史 jsonl（附件不删 —— 那是另一件事，走 ``/portal`` 接口）。"""
    path = app_lifecycle.session_path(thread_id)
    if not Path(path).is_file():
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"会话不存在：{thread_id}",
            hint="GET /api/v1/conversations 可列出全部会话",
        )
    size = Path(path).stat().st_size
    Path(path).unlink()
    titles = _load_titles()
    if titles.pop(thread_id, None) is not None:
        _save_titles(titles)
    return {
        "thread_id": thread_id,
        "freed_bytes": size,
        "deleted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "attachments_kept": len(attachment_store.list_files(thread_id)),
    }


def delete_many(thread_ids: list[str]) -> dict[str, Any]:
    """批量删除。**单个失败不掩整单** —— 前端要能说「删了 8 个，这 2 个不存在」。"""
    done: list[str] = []
    failed: list[dict[str, Any]] = []
    for thread_id in list(dict.fromkeys(thread_ids)):
        try:
            delete_thread(thread_id)
            done.append(thread_id)
        except ApiError as exc:
            failed.append({"thread_id": thread_id, "code": exc.code, "message": exc.message})
    return {"deleted": done, "failed": failed, "count": len(done)}


def rename_thread(thread_id: str, title: str) -> dict[str, Any]:
    """改会话标题（空标题 = 恢复自动取首句）。"""
    if not Path(app_lifecycle.session_path(thread_id)).is_file():
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"会话不存在：{thread_id}",
            hint="GET /api/v1/conversations 可列出全部会话",
        )
    cleaned = " ".join(str(title or "").split())
    if len(cleaned) > 80:
        raise ApiError(ErrorCode.BAD_PARAM, "标题最长 80 字", hint="截短后再提交")
    titles = _load_titles()
    if cleaned:
        titles[thread_id] = cleaned
    else:
        titles.pop(thread_id, None)
    _save_titles(titles)
    return {
        "thread_id": thread_id,
        "title": cleaned or None,
        "title_source": "user" if cleaned else "auto",
        "titles_file": str(TITLES_PATH),
    }


def _dump(obj: Any) -> str:  # pragma: no cover - 调试辅助
    return json.dumps(obj, ensure_ascii=False, default=str)
