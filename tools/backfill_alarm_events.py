#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/backfill_alarm_events.py —— 把报警中心的历史报警回填成可闭环的实例。

为什么需要回填
--------------
``jac_alarm_event`` 是巡检改造**之后**才有的表。改造前报警中心的两类行
（``ALM-S1..S5`` 剧本 / ``ALM-B001..B030`` 事件）是 ``poc_ground_truth`` +
``mes_spc_event`` 推导出来的只读展示，从未落库。所以：

* 打开报警中心 → 点「确认」→ 后端找不到实例行 → 404 / 写空气；
* ``/inspect/stats`` 的 ``pending`` 也不含这些历史报警；
* 想统一处置（派单、闭环）就没有抓手。

本工具把这些单号**收养**进 ``jac_alarm_event``（``services.inspect.adopt_alarm``），
之后 ``/alarm/{id}/ack|dispatch``、``/inspect/alarms`` 都能正常工作。

幂等性
------
按 ``alarm_id`` 判重，已存在的实例直接跳过 —— 反复执行不会产生第二行，
也不会覆盖已经处置过的状态（``status`` / ``ack_by`` / ``rw_no`` 全部保留）。

用法
----
    python tools/backfill_alarm_events.py                # 回填全部缺失的历史报警
    python tools/backfill_alarm_events.py --dry-run      # 只看要建几条，不写库
    python tools/backfill_alarm_events.py --ids ALM-S1,ALM-B007
    python tools/backfill_alarm_events.py --pool mes --limit 10
    python tools/backfill_alarm_events.py --json         # 机器可读输出

退出码
------
    0  成功（含"无需回填"）
    1  归档库不可用 / 写失败
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _env_from_argv(argv: list[str]) -> str | None:
    """预扫描 ``--env X`` / ``--env=X``（dotenv 必须早于服务层导入）。"""
    for i, arg in enumerate(argv):
        if arg in ("--env", "-e") and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--env="):
            return arg.split("=", 1)[1].strip() or None
    return None


def _load_env() -> None:
    """按「shell > ``.env.{env}`` > ``.env``」加载环境变量。

    与 ``server.py`` / ``tools/preflight.py`` 同源：prod 的库口令只在
    ``.env.prod`` 里，只读 ``.env`` 会在生产上拼出测试库/占位符配置。
    """
    try:
        from core import config_env  # noqa: PLC0415 - ROOT 已在文件头入 sys.path
        config_env.bootstrap_environment(_ENV_FROM_ARGV)
    except ValueError:
        raise  # 环境名拼错要报错，绝不静默回退
    except Exception:  # noqa: BLE001 - core 不可用时退回只读 .env
        _load_env_file(ROOT / ".env")


def _load_env_file(path: Path) -> None:
    """兜底：读单个 dotenv 文件（不覆盖已存在的环境变量）。

    不用 ``python-dotenv``：它是可选依赖，装了没装都得能跑；
    解析规则与 ``tests/conftest.py`` 保持一致。
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_ENV_FROM_ARGV = _env_from_argv(sys.argv[1:])
_load_env()


def _collect(ids: list[str] | None, pool: str, limit: int | None) -> list[dict[str, Any]]:
    """待回填的报警（报警中心推导行）。"""
    from services import alarm as alarm_service

    items, _ = alarm_service.listing(
        pool=pool,
        days=0,  # 0 = 不按时间截断，历史报警一条不漏
        page=1,
        page_size=min(500, limit or 500),
    )
    if ids:
        wanted = {i.strip().upper() for i in ids if i.strip()}
        # ids 指定的单号可能不在第一页，直接按 id 精确查
        picked: list[dict[str, Any]] = []
        for key in wanted:
            try:
                picked.append(alarm_service.detail(key))
            except Exception:  # noqa: BLE001 - 未知单号跳过并告知
                print(f"  跳过 {key}：报警中心里没有这个单号", file=sys.stderr)
        return picked
    return items[: limit or len(items)]


def run(ids: list[str] | None, pool: str, limit: int | None, dry_run: bool) -> dict[str, Any]:
    from dao import base as dao_base
    from services import inspect as inspect_service

    rows = _collect(ids, pool, limit)
    existing = {
        str(r.get("alarm_id"))
        for r in dao_base.query(
            "SELECT alarm_id FROM jac_alarm_event", limit=1000,
        )
    }
    created: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    for alarm in rows:
        alarm_id = str(alarm.get("id") or alarm.get("alarmId") or "")
        if not alarm_id:
            continue
        if alarm_id in existing:
            skipped.append(alarm_id)
            continue
        if dry_run:
            created.append(alarm_id)
            continue
        try:
            inspect_service.adopt_alarm(alarm, operator="回填脚本")
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响其余
            failed.append({"alarmId": alarm_id, "error": f"{type(exc).__name__}: {exc}"})
            continue
        existing.add(alarm_id)
        created.append(alarm_id)
    return {
        "scanned": len(rows),
        "created": len(created),
        "skipped": len(skipped),
        "failed": len(failed),
        "dryRun": bool(dry_run),
        "pool": pool,
        "createdIds": created,
        "failedRows": failed,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把报警中心历史报警回填成告警实例")
    ap.add_argument("--ids", default="", help="逗号分隔的报警单号，缺省=整池")
    ap.add_argument(
        "--pool", default="mes", choices=("mes", "inspect", "all"),
        help="回填哪个池（默认 mes：只有 mes 池是推导出来的只读行）",
    )
    ap.add_argument("--limit", type=int, default=None, help="最多处理多少条")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--env", "-e", default=_ENV_FROM_ARGV,
                    help="运行环境 test / prod（默认取 JAC_ENV；决定读 .env.{env}）")
    args = ap.parse_args(argv)

    ids = [i for i in args.ids.split(",")] if args.ids else None
    try:
        result = run(ids, args.pool, args.limit, args.dry_run)
    except Exception as exc:  # noqa: BLE001 - 库不可用时给出可读原因
        print(f"回填失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("  排查：确认 .env 的 JAC_DB_* 可用、jac_agent 库已建表", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    verb = "将新建" if result["dryRun"] else "已新建"
    print(
        f"扫描 {result['scanned']} 条（pool={result['pool']}）"
        f" · {verb} {result['created']} · 已存在跳过 {result['skipped']}"
        f" · 失败 {result['failed']}"
    )
    if result["createdIds"]:
        head = "、".join(result["createdIds"][:10])
        more = "" if len(result["createdIds"]) <= 10 else f" …等 {len(result['createdIds'])} 条"
        print(f"  {head}{more}")
    for bad in result["failedRows"][:5]:
        print(f"  ✗ {bad['alarmId']}: {bad['error']}", file=sys.stderr)
    if result["dryRun"]:
        print("  （--dry-run：未写库）")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
