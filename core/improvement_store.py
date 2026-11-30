# -*- coding: utf-8 -*-
"""改善建议账本 —— 建议的**状态**存在哪、怎么改、改了留痕。

## 为什么要落盘，而不是每次现算

建议内容由 :mod:`services.advice_engine` 按数据现算（换了窗口就是另一批建议），
但「这条建议谁认领了、现在做到哪一步、为什么不采纳」是**人的决定**，必须持久化，
否则刷新页面就全丢。所以这里只存**状态**，内容不入账本：

``{id: {status, owner, note, updated_at, updated_by, history_count}}``

## 三个必须做对的细节（与 ``services/spec_store.py`` 同一套规矩）

1. **写要加锁**：``fcntl.flock`` 排他锁，避免两个请求同时读-改-写丢掉一边。
2. **写要原子**：先写 ``.tmp`` 再 ``os.replace`` —— 中途被杀不会留下半截 JSON。
3. **每次变更都追加历史**：``conf/improvement_advices_history.jsonl`` 只追加不改写，
   每条含 before/after，复盘时能回答「这条建议什么时候被谁改成 rejected」。

## 状态机

``new`` → ``accepted`` → ``doing`` → ``done``；``new``/``accepted``/``doing`` 可以
``rejected``；``rejected`` 可以回到 ``accepted``（改主意了）。``done`` 是终态，
要重开就回到 ``doing``。非法跳转直接 ``ApiError(BAD_PARAM)``，不做静默纠正。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core import paths
from core.api_errors import ApiError, ErrorCode

try:  # POSIX 才有；没有就退化成不加锁（Windows 开发机）
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

__all__ = [
    "STORE_PATH",
    "HISTORY_PATH",
    "MAX_HISTORY",
    "STATUSES",
    "STATUS_TEXT",
    "TRANSITIONS",
    "load",
    "revision",
    "get",
    "status_of",
    "list_states",
    "set_status",
    "history",
    "summary",
    "reset",
]

STORE_PATH = paths.CONF_DIR / "improvement_advices.json"
HISTORY_PATH = paths.CONF_DIR / "improvement_advices_history.jsonl"
LOCK_PATH = paths.CONF_DIR / "improvement_advices.lock"

#: 历史文件读尾部多少行（只追加，文件会长）。
MAX_HISTORY = 5000

STATUSES: tuple[str, ...] = ("new", "accepted", "doing", "done", "rejected")

STATUS_TEXT: dict[str, str] = {
    "new": "待处理",
    "accepted": "已采纳",
    "doing": "进行中",
    "done": "已完成",
    "rejected": "不采纳",
}

#: 合法状态跳转。当前状态 → 允许的下一状态集合。
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "new": ("accepted", "doing", "rejected"),
    "accepted": ("doing", "rejected"),
    "doing": ("done", "rejected"),
    "done": ("doing",),
    "rejected": ("accepted",),
}

_EMPTY: dict[str, Any] = {"revision": 0, "updated_at": "", "items": {}}


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def _locked() -> Iterator[None]:
    """对锁文件加排他锁（进程内 + 跨进程）。"""
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK_PATH, "a+", encoding="utf-8")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:  # pragma: no cover
                pass
        handle.close()


def load() -> dict[str, Any]:
    """读整份账本。文件缺失/损坏时返回空账本（空账本是一次合法状态）。"""
    try:
        raw = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(_EMPTY))
    if not isinstance(raw, dict):
        return json.loads(json.dumps(_EMPTY))
    data = json.loads(json.dumps(_EMPTY))
    data.update(
        {
            "revision": int(raw.get("revision") or 0),
            "updated_at": raw.get("updated_at") or "",
            "items": raw.get("items") if isinstance(raw.get("items"), dict) else {},
        }
    )
    return data


def revision() -> int:
    return int(load().get("revision") or 0)


def _write(data: dict[str, Any]) -> None:
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STORE_PATH)


def _append_history(record: dict[str, Any]) -> None:
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with open(HISTORY_PATH, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def get(advice_id: str) -> dict[str, Any] | None:
    item = load()["items"].get(str(advice_id))
    return dict(item) if item else None


def status_of(advice_id: str) -> str:
    item = get(advice_id)
    return str(item.get("status") or "new") if item else "new"


def list_states() -> dict[str, dict[str, Any]]:
    """全部账本条目，按 id 索引。引擎批量合并状态时用这个，避免 N 次读盘。"""
    return {str(k): dict(v) for k, v in load()["items"].items()}


def _validate(status: str) -> str:
    want = str(status or "").strip().lower()
    if want not in STATUSES:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的状态：{status}",
            hint="可选 " + " / ".join(STATUSES),
        )
    return want


def _apply_transition(
    data: dict[str, Any],
    key: str,
    want: str,
    *,
    actor: str = "",
    note: str = "",
    title: str = "",
    owner: str = "",
    allow_field_only: bool = False,
) -> dict[str, Any]:
    """在内存里把一次流转应用到 ``data``：**纯内存，不碰磁盘、不碰锁**。

    ``set_status`` 与 ``review`` 的差别只有一处 —— 状态没变时，
    ``review`` 允许「只改结论 / 责任人」也落盘（``allow_field_only=True``），
    ``set_status`` 则把同状态视为幂等空操作。把这段判定抽成纯函数，
    是为了让两个入口共用**一次**加锁 + 一次写盘：
    ``flock`` 对不同 fd 不可重入，以前 ``review`` 先调 ``set_status`` 再自己开一次
    ``_locked()``，两次临界区之间留了一个读-改-写窗口，并发下会丢更新。

    返回 ``{"changed", "record", "history", "revision", "before"}``；
    ``changed`` 为 False 时 ``data`` 未被修改，调用方**不要**写盘。
    ``history`` 只在状态真的变了时非 None。
    """
    items = data["items"]
    current = dict(items.get(key) or {})
    before = str(current.get("status") or "new")

    note_text = str(note or "")
    title_text = str(title or "")
    owner_text = str(owner or "")

    status_changed = before != want
    if status_changed:
        allowed = TRANSITIONS.get(before, ())
        if want not in allowed:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"不允许从 {before}（{STATUS_TEXT.get(before, before)}）跳到 "
                f"{want}（{STATUS_TEXT.get(want, want)}）",
                hint="允许的下一状态：" + (" / ".join(allowed) or "无（终态）"),
            )

    field_changed = (
        (bool(note_text) and note_text != str(current.get("note") or ""))
        or (bool(owner_text) and owner_text != str(current.get("owner") or ""))
        or (bool(title_text) and title_text != str(current.get("title") or ""))
    )
    if not status_changed and not (allow_field_only and field_changed):
        # 幂等：什么都没变就不写盘、不记历史
        return {
            "changed": False,
            "record": current,
            "history": None,
            "revision": int(data.get("revision") or 0),
            "before": before,
        }

    stamp = _now()
    record = {
        "id": key,
        # 传了就用传的，没传就保留原值 —— 两个入口统一这一条规则。
        "title": title_text or str(current.get("title") or ""),
        "status": want,
        "statusText": STATUS_TEXT.get(want, want),
        "owner": owner_text or str(current.get("owner") or ""),
        "note": note_text or str(current.get("note") or ""),
        "updated_at": stamp,
        "updated_by": str(actor or ""),
        "history_count": int(current.get("history_count") or 0) + (1 if status_changed else 0),
    }
    items[key] = record
    data["revision"] = int(data.get("revision") or 0) + 1
    data["updated_at"] = stamp

    history = None
    if status_changed:
        history = {
            "at": stamp,
            "by": str(actor or ""),
            "id": key,
            "title": record["title"],
            "before": {"status": before, "note": str(current.get("note") or "")},
            "after": {"status": want, "note": record["note"]},
            "revision": data["revision"],
        }
    return {
        "changed": True,
        "record": record,
        "history": history,
        "revision": data["revision"],
        "before": before,
    }


def set_status(
    advice_id: str,
    status: str,
    *,
    actor: str = "",
    note: str = "",
    title: str = "",
) -> dict[str, Any]:
    """改状态并追加历史。非法跳转抛 ``BAD_PARAM``，不做静默纠正。"""
    key = str(advice_id or "").strip()
    if not key:
        raise ApiError(ErrorCode.BAD_PARAM, "缺少建议 id")
    want = _validate(status)
    with _locked():
        data = load()
        out = _apply_transition(data, key, want, actor=actor, note=note, title=title)
        if out["changed"]:
            _write(data)
            _append_history(out["history"])
        return {
            "id": key,
            "status": want,
            "statusText": STATUS_TEXT.get(want, want),
            "changed": out["changed"],
            "revision": out["revision"],
        }


def review(
    advice_id: str,
    *,
    status: str,
    note: str = "",
    owner: str = "",
    actor: str = "",
    title: str = "",
) -> dict[str, Any]:
    """评审：可以同时改状态、写结论、指定责任人。返回合并后的完整记录。

    与 :func:`set_status` 的差别：状态没变时，``note`` / ``owner`` / ``title``
    仍会落盘（改了结论但状态不变是常见情况），且总是返回写盘后的整条记录，
    方便前端直接回填。

    **一次加锁、一次写盘**：状态与字段在同一临界区内合并，
    不会出现「状态改了但备注没跟上」的中间态。
    """
    key = str(advice_id or "").strip()
    if not key:
        raise ApiError(ErrorCode.BAD_PARAM, "缺少建议 id")
    want = _validate(status)
    with _locked():
        data = load()
        out = _apply_transition(
            data,
            key,
            want,
            actor=actor,
            note=note,
            title=title,
            owner=owner,
            allow_field_only=True,
        )
        if out["changed"]:
            _write(data)
            if out["history"]:
                _append_history(out["history"])
        item = out["record"]
        return {
            "id": key,
            "title": str(item.get("title") or ""),
            "status": want,
            "statusText": STATUS_TEXT.get(want, want),
            "owner": str(item.get("owner") or ""),
            "note": str(item.get("note") or ""),
            "updatedAt": str(item.get("updated_at") or ""),
            "changed": out["changed"],
            "revision": out["revision"],
        }


def history(advice_id: str = "", limit: int = 200) -> dict[str, Any]:
    """读历史（尾部若干行）。``advice_id`` 为空则返回全部。"""
    size = max(1, min(int(limit or 200), MAX_HISTORY))
    rows: list[dict[str, Any]] = []
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if advice_id and str(item.get("id")) != str(advice_id):
                    continue
                rows.append(item)
    except OSError:
        return {"items": [], "total": 0}
    rows = rows[-size:]
    return {"items": rows, "total": len(rows)}


def summary() -> dict[str, Any]:
    data = load()
    counts = {key: 0 for key in STATUSES}
    for item in data["items"].values():
        status = str(item.get("status") or "new")
        counts[status] = counts.get(status, 0) + 1
    return {
        "revision": data.get("revision", 0),
        "updatedAt": data.get("updated_at", ""),
        "tracked": len(data["items"]),
        "counts": counts,
        "countsText": {STATUS_TEXT.get(k, k): v for k, v in counts.items()},
        "path": str(STORE_PATH),
    }


def reset(advice_id: str = "", *, actor: str = "") -> dict[str, Any]:
    """清掉条目（``advice_id`` 为空则清空全部）。只给测试与运维用。"""
    with _locked():
        data = load()
        if advice_id:
            data["items"].pop(str(advice_id), None)
        else:
            data["items"] = {}
        data["revision"] = int(data.get("revision") or 0) + 1
        data["updated_at"] = _now()
        _write(data)
        _append_history(
            {
                "at": data["updated_at"],
                "by": str(actor or ""),
                "id": str(advice_id or "*"),
                "title": "",
                "before": {"status": "-"},
                "after": {"status": "-"},
                "revision": data["revision"],
                "action": "reset",
            }
        )
    return {"revision": data["revision"], "tracked": len(data["items"])}
