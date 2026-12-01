#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/inspect_cli.py —— 例行化巡检的命令行入口。

界面上能做的事，这里都能做（运维夜里写 crontab 用，不用开浏览器）：

    python tools/inspect_cli.py overview                    # 一览：计划数/待处置/近 7 天产出
    python tools/inspect_cli.py plans                        # 5 个巡检计划 + 下次运行时间
    python tools/inspect_cli.py run --all                    # 全部计划跑一轮（写库）
    python tools/inspect_cli.py run --task INS-SPC-01 --dry-run
    python tools/inspect_cli.py runs --limit 10              # 最近的运行记录
    python tools/inspect_cli.py alarms --status 待处理 --limit 20
    python tools/inspect_cli.py ack ALM-XXXX --note "已知问题"
    python tools/inspect_cli.py mute ALM-XXXX --hours 8
    python tools/inspect_cli.py dispatch ALM-XXXX --dept 焊装车间 --person 张工
    python tools/inspect_cli.py close ALM-XXXX --note "参数已调回中心线"
    python tools/inspect_cli.py stats                        # 待处置/等级分布

所有子命令都支持 ``--json``，方便被别的脚本/CI 吃掉；退出码 0 成功、1 失败。

注意
----
* ``run`` 写库会新增 ``jac_inspect_run`` / ``jac_spc_violation`` / ``jac_alarm_event``
  行；``--dry-run`` 只算不写（但会打印将产生多少条）。
* ``ack/mute/dispatch/close`` 若单号只存在于报警中心的历史剧本（``ALM-S*`` /
  ``ALM-B*``），会先被 ``adopt_alarm`` 收养成实例再写，和历史行为一致。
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


def _load_env() -> None:
    """读项目根 ``.env``，不覆盖已有环境变量（规则同 tests/conftest.py）。"""
    env = ROOT / ".env"
    if not env.is_file():
        return
    for raw in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env()


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def emit(data: Any, *, as_json: bool, plain: str | None = None) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif plain is not None:
        print(plain)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _g(row: dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v)
    return default


def _table(head: list[str], rows: list[list[str]]) -> str:
    """极简等宽表（CJK 按双宽对齐）。"""
    def w(s: str) -> int:
        return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)

    widths = [w(h) for h in head]
    for r in rows:
        for i, cell in enumerate(r[: len(head)]):
            widths[i] = max(widths[i], w(cell))

    def pad(s: str, width: int) -> str:
        return s + " " * (width - w(s))

    out = ["  ".join(pad(h, widths[i]) for i, h in enumerate(head))]
    out.append("  ".join("-" * widths[i] for i in range(len(head))))
    for r in rows:
        out.append("  ".join(pad(c, widths[i]) for i, c in enumerate(r[: len(head)])))
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def cmd_overview(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    data = inspect_service.overview()
    if args.json:
        emit(data, as_json=True)
        return 0
    kpi = data
    head = (
        f"启用计划 {_g(kpi, 'taskEnabled', 'taskTotal', default='-')}"
        f" · 近 24h 运行 {_g(kpi, 'runs24h', default='-')}"
        f"（失败 {_g(kpi, 'failed24h', default='0')}）"
        f" · 近 24h 命中 {_g(kpi, 'hits24h', default='-')}"
        f"（新增 {_g(kpi, 'newHits24h', default='0')}）"
        f" · 待处置 {_g(kpi, 'pending', default='-')}"
    )
    lines = [head]
    nxt = data.get("nextRun") or {}
    if nxt:
        lines.append(
            f"下次运行 {nxt.get('at') or '-'} · {nxt.get('taskId') or ''} {nxt.get('name') or ''}"
        )
    trend = data.get("trend") or []
    if trend:
        lines.append("")
        lines.append(
            _table(
                ["日期", "运行", "命中", "新增"],
                [
                    [
                        _g(d, "date"),
                        _g(d, "runs", default="0"),
                        _g(d, "hits", default="0"),
                        _g(d, "newHits", "new", default="0"),
                    ]
                    for d in trend
                ],
            )
        )
    emit(data, as_json=False, plain="\n".join(lines))
    return 0


def cmd_plans(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    rows = inspect_service.list_tasks()
    if args.json:
        emit(rows, as_json=True)
        return 0
    emit(
        rows,
        as_json=False,
        plain=_table(
            ["计划", "名称", "类型", "周期", "启用", "下次运行", "上次状态"],
            [
                [
                    _g(r, "taskId", "task_id"),
                    _g(r, "name"),
                    _g(r, "kind"),
                    _g(r, "cron"),
                    "是" if r.get("enabled") else "否",
                    _g(r, "nextRunAt", "next_run_at", default="-"),
                    _g(r, "lastStatus", "last_status", default="-"),
                ]
                for r in rows
            ],
        ),
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    write = not args.dry_run
    if args.all or not args.task:
        results = inspect_service.run_all(trigger_mode="manual", write=write)
    else:
        results = [inspect_service.run_task(args.task, trigger_mode="manual", write=write)]

    if args.json:
        emit(results, as_json=True)
        return 0
    emit(
        results,
        as_json=False,
        plain=_table(
            ["计划", "状态", "扫描", "命中", "新增", "耗时ms", "run_id"],
            [
                [
                    _g(r, "taskId", "task_id"),
                    _g(r, "status", default="-"),
                    _g(r, "scanned", default="0"),
                    _g(r, "hits", default="0"),
                    _g(r, "newHits", "new", default="0"),
                    _g(r, "durationMs", "duration_ms", default="0"),
                    _g(r, "runId", "run_id", default="-"),
                ]
                for r in results
            ],
        )
        + ("\n（--dry-run：未写库）" if not write else ""),
    )
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    rows, total = inspect_service.list_runs(
        task_id=args.task, kind=args.kind, status=args.status,
        page=1, page_size=args.limit,
    )
    if args.json:
        emit({"total": total, "items": rows}, as_json=True)
        return 0
    emit(
        {"total": total},
        as_json=False,
        plain=f"共 {total} 条，显示最近 {len(rows)} 条\n"
        + _table(
            ["开始", "计划", "类型", "状态", "命中", "新增", "触发"],
            [
                [
                    _g(r, "startedAt", "started_at", default="-"),
                    _g(r, "taskId", "task_id"),
                    _g(r, "kind"),
                    _g(r, "status"),
                    _g(r, "hits", default="0"),
                    _g(r, "newHits", "new", default="0"),
                    _g(r, "triggerMode", "trigger_mode", default="-"),
                ]
                for r in rows
            ],
        ),
    )
    return 0


def cmd_alarms(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    rows, total = inspect_service.list_alarms(
        kind=args.kind, level=args.level, status=args.status,
        subject=args.subject, keyword=args.keyword,
        page=1, page_size=args.limit,
    )
    if args.json:
        emit({"total": total, "items": rows}, as_json=True)
        return 0
    emit(
        {"total": total},
        as_json=False,
        plain=f"共 {total} 条，显示 {len(rows)} 条\n"
        + _table(
            ["报警", "等级", "状态", "对象", "指标", "最近一次", "工单"],
            [
                [
                    _g(r, "id", "alarmId"),
                    _g(r, "level"),
                    _g(r, "status"),
                    _g(r, "subject", default="-"),
                    _g(r, "metric", default="-"),
                    _g(r, "time", "lastSeen", "lastSeenAt", default="-"),
                    _g(r, "rw", "rwNo", "rw_no", default="-"),
                ]
                for r in rows
            ],
        ),
    )
    return 0


def _adopt_if_missing(alarm_id: str, operator: str) -> None:
    """历史剧本单号不在实例表里 → 先收养，否则确认/派单无处可写。"""
    from services import alarm as alarm_service
    from services import inspect as inspect_service

    if inspect_service.get_alarm(alarm_id) is None:
        inspect_service.adopt_alarm(alarm_service.detail(alarm_id), operator=operator)


def cmd_ack(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    _adopt_if_missing(args.alarm_id, args.operator)
    data = inspect_service.ack_alarm(args.alarm_id, operator=args.operator, note=args.note)
    if args.json:
        emit(data, as_json=True)
    else:
        emit(data, as_json=False, plain=f"已确认 {args.alarm_id}")
    return 0


def cmd_mute(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    _adopt_if_missing(args.alarm_id, args.operator)
    data = inspect_service.mute_alarm(
        args.alarm_id, operator=args.operator, minutes=args.hours * 60, note=args.note,
    )
    if args.json:
        emit(data, as_json=True)
    else:
        emit(data, as_json=False, plain=f"已静默 {args.alarm_id} {args.hours} 小时")
    return 0


def cmd_dispatch(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    _adopt_if_missing(args.alarm_id, args.operator)
    data = inspect_service.dispatch_alarm(
        args.alarm_id, operator=args.operator, dept=args.dept, person=args.person,
        measure=args.measure, plan_finish=args.plan_finish,
    )
    rw = _g(data, "rw", "rwNo", "rw_no", default="-")
    if args.json:
        emit(data, as_json=True)
    else:
        emit(data, as_json=False, plain=f"已派单 {args.alarm_id} → 整改工单 {rw}")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    _adopt_if_missing(args.alarm_id, args.operator)
    data = inspect_service.close_alarm(args.alarm_id, operator=args.operator, note=args.note)
    if args.json:
        emit(data, as_json=True)
    else:
        emit(data, as_json=False, plain=f"已闭环 {args.alarm_id}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    from services import inspect as inspect_service

    data = inspect_service.alarm_stats()
    if args.json:
        emit(data, as_json=True)
        return 0
    lines = []
    for key in ("byLevel", "byStatus", "byKind"):
        block = data.get(key) or {}
        if isinstance(block, dict) and block:
            lines.append(f"{key}: " + " · ".join(f"{k} {v}" for k, v in block.items()))
    lines.append(f"total: {data.get('total', '-')}")
    emit(data, as_json=False, plain="\n".join(lines))
    return 0


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="inspect_cli", description="例行化巡检命令行（读服务层，不经过 HTTP）",
    )
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("overview", help="巡检一览（KPI + 近 7 天趋势）")
    sub.add_parser("plans", help="巡检计划列表")
    sub.add_parser("stats", help="报警统计（等级/状态/类型分布）")

    p = sub.add_parser("run", help="跑一轮巡检")
    p.add_argument("--task", help="只跑这个计划，如 INS-SPC-01")
    p.add_argument("--all", action="store_true", help="跑全部启用计划（默认行为）")
    p.add_argument("--dry-run", action="store_true", help="只算不写库")

    p = sub.add_parser("runs", help="运行记录")
    p.add_argument("--task", help="按计划过滤")
    p.add_argument("--kind", help="按类型过滤：spc / equipment / cpk / rectify / supplier")
    p.add_argument("--status", help="按状态过滤：成功 / 失败 / 跳过")
    p.add_argument("--limit", type=int, default=10)

    p = sub.add_parser("alarms", help="报警实例列表")
    p.add_argument("--kind")
    p.add_argument("--level")
    p.add_argument("--status")
    p.add_argument("--subject")
    p.add_argument("--keyword")
    p.add_argument("--limit", type=int, default=20)

    for name, helptext in (
        ("ack", "确认报警"),
        ("mute", "静默报警"),
        ("dispatch", "报警派单（生成整改工单）"),
        ("close", "闭环报警"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("alarm_id", help="报警编号")
        p.add_argument("--operator", default="命令行", help="操作人")
        if name in ("ack", "mute", "close"):
            p.add_argument("--note", default="", help="说明")
        if name == "mute":
            p.add_argument("--hours", type=int, default=1, help="静默小时数")
        if name == "dispatch":
            p.add_argument("--dept", default="质量部")
            p.add_argument("--person", default="")
            p.add_argument("--measure", default="")
            p.add_argument("--plan-finish", dest="plan_finish", default=None,
                           help="计划完成时间 YYYY-MM-DD")
    return ap


HANDLERS = {
    "overview": cmd_overview,
    "plans": cmd_plans,
    "run": cmd_run,
    "runs": cmd_runs,
    "alarms": cmd_alarms,
    "ack": cmd_ack,
    "mute": cmd_mute,
    "dispatch": cmd_dispatch,
    "close": cmd_close,
    "stats": cmd_stats,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return HANDLERS[args.cmd](args)
    except Exception as exc:  # noqa: BLE001 - CLI 顶层：转成可读错误 + 退出码
        from core.api_errors import ApiError

        if isinstance(exc, ApiError):
            print(f"失败：{exc.code} {exc.message}", file=sys.stderr)
            if getattr(exc, "hint", None):
                print(f"  提示：{exc.hint}", file=sys.stderr)
            return 1
        print(f"失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
