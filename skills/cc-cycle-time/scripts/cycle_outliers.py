#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""停机/长循环事件清单：哪一段、多长、折合停机多久、发生在哪个小时。

用法示例
--------
    python3 cycle_outliers.py --fmt table            # 事件明细
    python3 cycle_outliers.py --top 10               # 只看最长的 10 次
    python3 cycle_outliers.py --hourly               # 改成小时汇总视图
    python3 cycle_outliers.py --min-idle 5           # 只看停机 ≥5 min 的

为什么长读数要单列
------------------
``PW_T_CYC`` 是**时长寄存器**，不是节拍计数器。设备停 110 min 后它会一口气
吐出 ``6610.23``；把这个值当"一个慢循环"会同时毁掉中位数、cv 与 OEE 代理。
所以长读数一律切成事件，并且**同一读数被相邻多个样本重复上报时只算一次**
（实测 48 个长读数 = 23 次停机，直接求和多算一倍）。

退出码：0 正常；2 参数错误；3 连接失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _cycle as cy             # noqa: E402
import cc_cli as cli            # noqa: E402

EV_HEADERS = ["序号", "开始", "结束", "时长读数", "折合停机", "占中位数",
              "重复样本", "所在小时"]
HR_HEADERS = ["小时", "样本", "长读数", "中位数", "p95", "最大", "停机合计", "达标样本"]


def _ev_rows(ev, *, min_idle=0.0, top=None) -> list:
    items = [e for e in ev["events"] if e["idleSec"] >= min_idle]
    items.sort(key=lambda e: -e["idleSec"])
    if top:
        items = items[:top]
    rows = []
    for i, e in enumerate(items, 1):
        rows.append([
            i, e["start"], e["end"],
            cy.dur(e["value"]), e["idleText"],
            f"{e['ratioToMedian']:.2f}×" if e["ratioToMedian"] else "—",
            e["samples"],
            e["start"][6:11],
        ])
    return rows


def _hr_rows(rows_h, ev) -> list:
    idle_by_hour = {}
    for e in ev["events"]:
        h = e["start"][6:11]
        idle_by_hour[h] = idle_by_hour.get(h, 0.0) + e["idleSec"]
    out = []
    for r in rows_h:
        out.append([
            r["hour"], r["n"], r["nLong"],
            cli.fmt_num(r["median"], 4), cli.fmt_num(r["p95"], 4),
            cli.fmt_num(r["max"], 6),
            cy.dur(idle_by_hour.get(r["hour"], 0.0)),
            "是" if r["enough"] else "否",
        ])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="停机 / 长循环事件清单（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="长读数 = 停机期间时长寄存器继续累加，不是真的「慢循环」。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {cy.cycle_param()} 的设备")
    ap.add_argument("--cap-ratio", type=float, metavar="R",
                    help=f"长读数阈值 = 中位数 × R，默认 {cy.idle_cap_ratio()}")
    ap.add_argument("--max-gap", type=float, metavar="SEC",
                    help=f"相邻读数间隔超过此值不算同一段，默认 "
                         f"{cy.DEFAULT_MAX_GAP_SEC:.0f} s")
    ap.add_argument("--min-idle", type=float, default=0.0, metavar="SEC",
                    help="只列出折合停机 ≥ 该秒数的事件")
    ap.add_argument("--top", type=int, metavar="N", help="只输出最长的 N 次")
    ap.add_argument("--hourly", action="store_true", help="改输出小时汇总")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        cy.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    try:
        dev = cy.pick_device(args.device)
        device = dev["deviceId"]
        pairs, info = cy.load(device, args.start, args.stop,
                              trim_freeze=not args.no_trim_freeze,
                              warmup=args.warmup)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                       # noqa: BLE001
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    if not pairs:
        cli.die(f"{device} 的 {cy.cycle_param()} 在给定窗口内没有有效读数", 3)

    ev = cy.stop_events(pairs, ratio=args.cap_ratio,
                        max_gap_sec=args.max_gap or cy.DEFAULT_MAX_GAP_SEC)
    rows_h = cy.hourly(pairs, ratio=args.cap_ratio)

    notes = [
        "数据准备：" + cy.prep_note(info),
        f"长读数阈值：中位数 {cli.fmt_num(ev.get('median'), 4)} s × "
        f"{cli.fmt_num(args.cap_ratio or cy.idle_cap_ratio(), 3)} = "
        f"{cli.fmt_num(ev.get('cap'), 4)} s",
        "事件 = 连续相同读数合并后的一段；折合停机 = 读数 − 中位循环时间"
        "（读数里已含一个「本来也要花」的循环）。",
        cy.stop_note(ev) + "。",
        "注意：长读数只说明「这段时间没有正常节拍」，不能区分计划停机、换模、"
        "故障停机——那需要设备状态流或维修工单，本项目没有。",
    ]

    if args.full_json:
        cli.emit_object({"device": device, "param": cy.cycle_param(),
                         "stops": ev, "hourly": rows_h})
        return 0

    if args.hourly:
        cli.emit(_hr_rows(rows_h, ev), HR_HEADERS, fmt=args.fmt, out=args.out,
                 title="循环时间小时汇总", notes=notes)
        return 0

    rows = _ev_rows(ev, min_idle=args.min_idle, top=args.top)
    if not rows:
        notes.append("结论：窗口内没有超过阈值的长读数，未发现停机事件。")
    cli.emit(rows, EV_HEADERS, fmt=args.fmt, out=args.out,
             title="停机 / 长循环事件清单", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
