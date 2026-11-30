# -*- coding: utf-8 -*-
"""能力快照账本 —— 每次算完 Cpk 存一行，趋势图读它而不是重算历史。

## 为什么存快照

重算历史 Cpk 需要重新拉全量样本，一个月的趋势图要查几十万行、几十秒。
存快照之后趋势图是一次 ``WHERE table_name=? AND column_name=? ORDER BY id``。

代价是**快照会过期**：限值改了以后旧快照用的是旧限值。所以每行都带
``lsl/usl/target`` 与 ``note``（写清来源限值与 ``spec_limits.json`` 的 revision），
趋势接口会标出「这条快照的限值与当前限值不一致」—— 不能让用户拿两种口径的
Cpk 画一条线。
"""
from __future__ import annotations

import time
from typing import Any

from core import sqlite_store

__all__ = [
    "FIELDS",
    "save",
    "recent",
    "series",
    "latest_by_key",
    "count",
    "purge",
]

#: 可写入的字段（白名单 —— 绝不把调用方的 dict 直接拼进 SQL）。
FIELDS: tuple[str, ...] = (
    "ts",
    "table_name",
    "column_name",
    "group_key",
    "n",
    "mean",
    "stdev",
    "minimum",
    "maximum",
    "lsl",
    "usl",
    "target",
    "cp",
    "cpk",
    "pp",
    "ppk",
    "ooc",
    "ooc_ppm",
    "window_start",
    "window_end",
    "status",
    "note",
)


def _row(payload: dict[str, Any]) -> dict[str, Any]:
    row = {name: payload.get(name) for name in FIELDS}
    row["ts"] = row["ts"] or time.strftime("%Y-%m-%dT%H:%M:%S")
    row["table_name"] = str(row["table_name"] or "")
    row["column_name"] = str(row["column_name"] or "")
    row["group_key"] = str(row["group_key"] or "")
    row["status"] = str(row["status"] or "ok")
    row["n"] = int(row["n"] or 0)
    return row


def save(payload: dict[str, Any]) -> int:
    """写一条快照，返回 id。"""
    row = _row(payload)
    placeholders = ", ".join("?" for _ in FIELDS)
    sql = f"INSERT INTO capability_snapshots ({', '.join(FIELDS)}) VALUES ({placeholders})"
    return sqlite_store.execute(sql, [row[name] for name in FIELDS])


def recent(*, limit: int = 50) -> list[dict[str, Any]]:
    return sqlite_store.query(
        "SELECT * FROM capability_snapshots ORDER BY id DESC LIMIT ?", [limit]
    )


def series(*, table: str, column: str, limit: int = 200) -> list[dict[str, Any]]:
    """某列的快照序列（时间正序，画趋势图用）。"""
    rows = sqlite_store.query(
        "SELECT * FROM capability_snapshots WHERE table_name = ? AND column_name = ? "
        "ORDER BY id DESC LIMIT ?",
        [table, column, limit],
    )
    return list(reversed(rows))


def latest_by_key(*, limit: int = 100) -> list[dict[str, Any]]:
    """每个 (表, 列) 只取最新一条 —— 看板「当前能力」用它。"""
    return sqlite_store.query(
        "SELECT * FROM ("
        "  SELECT *, ROW_NUMBER() OVER ("
        "    PARTITION BY table_name, column_name ORDER BY id DESC"
        "  ) AS rn FROM capability_snapshots"
        ") WHERE rn = 1 ORDER BY cpk ASC LIMIT ?",
        [limit],
    )


def count() -> int:
    return int(sqlite_store.scalar("SELECT COUNT(*) FROM capability_snapshots", default=0))


def purge(*, days: int = 180, dry_run: bool = True) -> dict[str, Any]:
    """清理老快照（默认只看不删）。"""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    old = int(
        sqlite_store.scalar(
            "SELECT COUNT(*) FROM capability_snapshots WHERE ts < ?", [cutoff], default=0
        )
    )
    removed = 0
    if not dry_run:
        sqlite_store.execute("DELETE FROM capability_snapshots WHERE ts < ?", [cutoff])
        removed = old
    return {
        "keep_days": days,
        "cutoff": cutoff,
        "dry_run": bool(dry_run),
        "candidates": old,
        "deleted": removed,
    }
