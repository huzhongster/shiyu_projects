#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OEE 就绪度体检：三要素各自卡在哪、现在能算到哪一步。

与 ``cc-oee`` 的分工
--------------------
本脚本是「体检」：只回答三要素的 ``ready / partial / blocked`` 与「缺什么」，
不输出整值、不算六大损失、不排补齐优先级。
要出完整报告（就绪度 + 六大损失 + 解锁路径 + 代理值）请用
``skills/cc-oee/scripts/oee_report.py``；要停机明细与 MTBF 用
``skills/cc-downtime/*``；要缺口矩阵用 ``skills/cc-data-gap/*``。
三者的停机口径都来自 ``_cycle.stop_events()``，因此不会出现两个答案。

用法示例
--------
    python3 oee_readiness.py --fmt table
    python3 oee_readiness.py --device SP-YZ-JQ0443 --proxy   # 附带可用率推断值
    python3 oee_readiness.py --full-json

为什么要有这个脚本
------------------
甲方问"能不能出 OEE"时，最糟的回答是给一个编出来的百分数。本脚本把三要素拆开
逐项判定 ``ready / partial / blocked``，列出「已有」「缺什么」，并把能算的部分
（可用率推断值、循环时间分布）当场算出来，缺的部分明确写到最小数据集。

最小数据集（补齐顺序）
----------------------
1. ``takt_time_s``（MES 工艺主数据，一个数）→ 解锁 Performance 与节拍达成率；
2. ``equipment_status``（开机/待机/故障/换模状态流）→ 解锁真实 Availability，
   并把停机事件从"推断"变成"归因"；
3. ``equipment_alarm`` + NG 计数 → 解锁 Quality 与故障归因。

退出码：0 正常；1 传了 ``--strict`` 且存在 blocked 要素；2 参数错误；3 连接失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _cycle as cy             # noqa: E402
import cc_cli as cli            # noqa: E402

MARK = {"ready": "✅", "partial": "🟡", "blocked": "⛔", "unknown": "❔"}
HEADERS = ["要素", "来源", "状态", "已有", "缺什么", "现在能给什么"]

_PROVIDES = {
    "availability": "可用率推断值（循环读数 > 0 反推，会高估）",
    "performance": "循环时间分布 / 稳定性 / 漂移（无节拍达成率）",
    "quality": "无（一条不良数据都没有）",
}


def _rows(rows, apx) -> list:
    out = []
    for r in rows:
        out.append([
            r["name"],
            r["source"] or "—",
            f"{MARK.get(r['state'], '❔')} {r['state']}",
            cli.truncate(r["have"], 40),
            cli.truncate(r["missing"], 52),
            _PROVIDES.get(r["element"], "—"),
        ])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="OEE 三要素就绪度体检（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="本节目的红线：没有 takt_time_s 就绝不输出 OEE 整值。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {cy.cycle_param()} 的设备")
    ap.add_argument("--proxy", action="store_true",
                    help="顺带算出可用率推断值（需要取数）")
    ap.add_argument("--cap-ratio", type=float, metavar="R",
                    help=f"长读数阈值 = 中位数 × R，默认 {cy.idle_cap_ratio()}")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    ap.add_argument("--strict", action="store_true",
                    help="存在 blocked 要素时退出码 1")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        cy.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    rows = cy.oee_readiness()
    blockers = cy.oee_blockers()

    apx = {}
    dev = None
    if args.proxy:
        try:
            dev = cy.pick_device(args.device)
            pairs, info = cy.load(dev["deviceId"], args.start, args.stop,
                                  trim_freeze=not args.no_trim_freeze,
                                  warmup=args.warmup)
        except RuntimeError as exc:
            cli.die(str(exc), 3)
        except Exception as exc:                   # noqa: BLE001
            cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)
        if pairs:
            ev = cy.stop_events(pairs, ratio=args.cap_ratio)
            apx = cy.availability_proxy(pairs, stops=ev, ratio=args.cap_ratio)
            apx["prepare"] = cy.prep_note(info)
            apx["stopNote"] = cy.stop_note(ev)

    blocked = [r for r in rows if r["state"] == "blocked"]

    if args.full_json:
        cli.emit_object({"elements": rows, "blockers": blockers,
                         "taktTimeSec": cy.takt_time_s(),
                         "availabilityProxy": apx})
        return 1 if (args.strict and blocked) else 0

    notes = [
        "结论：**不能输出 OEE 整值**。"
        f"三要素里 {sum(1 for r in rows if r['state'] == 'ready')} 项就绪 / "
        f"{sum(1 for r in rows if r['state'] == 'partial')} 项部分 / "
        f"{len(blocked)} 项受阻。",
    ]
    for b in blockers:
        notes.append("受阻原因：" + b)
    if apx.get("ok"):
        notes.append(
            f"可用率推断值：{cli.fmt_pct(apx['availability'])}"
            f"（窗口 {cy.dur(apx['windowsSec'])}，停机估算 "
            f"{cy.dur(apx['stopSec'])}）——{apx['label']}，不可当真实可用率引用。")
        if apx.get("prepare"):
            notes.append("数据准备：" + apx["prepare"])
        if apx.get("stopNote"):
            notes.append(apx["stopNote"] + "。")
    else:
        notes.append("加 --proxy 可顺带算出可用率推断值（需要取数）。")
    notes.append("补齐顺序：① takt_time_s（一个数，解锁 Performance）→ "
                 "② equipment_status 状态流（解锁真实 Availability）→ "
                 "③ NG 计数 + 报警码（解锁 Quality 与故障归因）。")
    notes.append("反过来说，现在能做的是「循环时间的分布 / 稳定性 / 漂移 / 停机估算」，"
                 "这些是自参照分析，不需要任何外部基准。")

    cli.emit(_rows(rows, apx), HEADERS, fmt=args.fmt, out=args.out,
             title="OEE 就绪度体检", notes=notes)

    if args.strict and blocked:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
