# -*- coding: utf-8 -*-
"""把历史 ``usage_events`` 回填成 ``ai_efficiency_record``。

## 为什么需要

人效记账是在本次改造里才接进对话主链路的，**改造之前**的每一轮问答都有用量
账本却没有工时折算。不回填的话上线第一天页面是空的，看着像坏掉。

## 回填口径（保守）

历史行里没有用户原始提问，意图分不出来，所以：

* 有意填过 ``endpoint`` 的 → 按 ``by_endpoint`` 系数
* 其余全部 → ``default`` 系数（配置里的默认值）
* ``created_at`` 沿用原 ``ts``，**不改写历史时间**
* ``event_id = usage:<id>``，``INSERT OR IGNORE`` ⇒ 脚本可以反复跑

工时单价同样走 ``hourly_rate_for(intent=None, skill=None)`` → 默认单价。

## 用法

.. code-block:: bash

    python tools/backfill_ai_efficiency.py                 # 只预演，打印将要写入多少
    python tools/backfill_ai_efficiency.py --apply         # 真正写
    python tools/backfill_ai_efficiency.py --apply --rebuild   # 先清掉 usage:* 再重算
    python tools/backfill_ai_efficiency.py --days 0 --apply    # 全量

``--days 0`` = 不限时间。``--rebuild`` 只删 ``event_id LIKE 'usage:%'`` 的行，
**不会**碰其它来源（``report:`` / 手工修正的记录）。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 允许从任意目录执行
    sys.path.insert(0, str(ROOT))

from ai_efficiency import service  # noqa: E402
from core import sqlite_store  # noqa: E402

_CHUNK = 500


def _cutoff(days: int) -> str:
    if not days or days <= 0:
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))


def _rows(days: int) -> list[dict[str, Any]]:
    sql = (
        "SELECT id, ts, thread_id, request_id, endpoint, intent, elapsed_ms, ok"
        " FROM usage_events"
    )
    cutoff = _cutoff(days)
    params: list[Any] = []
    if cutoff:
        sql += " WHERE ts >= ?"
        params.append(cutoff)
    sql += " ORDER BY id"
    return sqlite_store.query(sql, params)


def _tag_legacy_request_ids(dry_run: bool) -> int:
    """老行补 ``request_id``，让审计页和溯源都能点进同一个 id 上。"""
    total = int(
        sqlite_store.scalar(
            "SELECT COUNT(*) FROM usage_events WHERE request_id IS NULL OR request_id = ''",
            default=0,
        )
        or 0
    )
    if total and not dry_run:
        sqlite_store.execute(
            "UPDATE usage_events SET request_id = 'legacy:' || id"
            " WHERE request_id IS NULL OR request_id = ''"
        )
    return total


def _rebuild(dry_run: bool) -> int:
    total = int(
        sqlite_store.scalar(
            "SELECT COUNT(*) FROM ai_efficiency_record WHERE event_id LIKE 'usage:%'", default=0
        )
        or 0
    )
    if total and not dry_run:
        sqlite_store.execute("DELETE FROM ai_efficiency_record WHERE event_id LIKE 'usage:%'")
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把历史 usage_events 回填成 AI 人效记录（幂等，默认只预演）"
    )
    parser.add_argument("--days", type=int, default=365, help="回填最近多少天，0 = 全部（默认 365）")
    parser.add_argument("--apply", action="store_true", help="真正写入（不加就是 dry-run）")
    parser.add_argument("--rebuild", action="store_true", help="先删除 event_id LIKE 'usage:%' 的记录")
    parser.add_argument("--verbose", action="store_true", help="逐条打印（数据量大时别开）")
    args = parser.parse_args(argv)

    dry_run = not args.apply
    sqlite_store.init_schema()

    rebuilt = _rebuild(dry_run) if args.rebuild else 0
    legacy = _tag_legacy_request_ids(dry_run)
    rows = _rows(args.days)

    written = skipped = 0
    hours = value = 0.0
    for index, row in enumerate(rows, start=1):
        event_id = f"usage:{int(row.get('id') or 0)}"
        if dry_run:
            preview = service.compute_savings(
                ai_elapsed_ms=int(row.get("elapsed_ms") or 0),
                intent=row.get("intent"),
                endpoint=str(row.get("endpoint") or ""),
            )
            if preview is None:
                skipped += 1
                continue
            written += 1
            hours += preview["saved_hours"]
            value += preview["saved_value"]
        else:
            new_id = service.save_record(
                event_id=event_id,
                source_type="conversation",
                ai_elapsed_ms=int(row.get("elapsed_ms") or 0),
                intent=row.get("intent"),
                endpoint=str(row.get("endpoint") or ""),
                thread_id=str(row.get("thread_id") or ""),
                request_id=str(row.get("request_id") or ""),
                status="ok" if int(row.get("ok") or 0) else "failed",
                created_at=str(row.get("ts") or "").replace("T", " ")[:19],
                metadata={"backfilled": True, "usage_id": int(row.get("id") or 0)},
            )
            if new_id:
                written += 1
                savings = service.compute_savings(
                    ai_elapsed_ms=int(row.get("elapsed_ms") or 0),
                    intent=row.get("intent"),
                    endpoint=str(row.get("endpoint") or ""),
                )
                if savings:
                    hours += savings["saved_hours"]
                    value += savings["saved_value"]
            else:
                skipped += 1
        if args.verbose or index % _CHUNK == 0:
            print(f"  ... 已处理 {index}/{len(rows)}", flush=True)

    mode = "预演（未写入）" if dry_run else "已写入"
    print(f"模式        : {mode}")
    print(f"候选行数    : {len(rows)}")
    print(f"可折算      : {written}")
    print(f"跳过        : {skipped}（耗时未达下限 / 技能被过滤 / 已存在）")
    print(f"补 request_id: {legacy}")
    if args.rebuild:
        print(f"清理旧记录  : {rebuilt}")
    print(f"折算工时合计: {hours:.4f} 小时")
    print(f"折算价值合计: ¥{value:.2f}")
    print(f"账本路径    : {sqlite_store.DB_PATH}")
    if dry_run:
        print("\n加 --apply 才会真正写入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
