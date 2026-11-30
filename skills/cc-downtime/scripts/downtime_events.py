#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""停机事件清单（推断值，除非 ``--source mes`` 且状态流已就绪）。

示例::

    python3 scripts/downtime_events.py --fmt table
    python3 scripts/downtime_events.py --min-idle 300        # 只看 ≥5 min
    python3 scripts/downtime_events.py --source mes          # 请求 MES 源（不可用会自动回落）
    python3 scripts/downtime_events.py --source-status       # 只看两个数据源的状态
    python3 scripts/downtime_events.py --out tmp/downtime.md --fmt md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _downtime as dt     # noqa: E402
import cc_cli as cli       # noqa: E402
import cc_kpi as kp        # noqa: E402

HEADERS = ["序号", "开始", "结束", "读数(s)", "停机(s)", "分档", "倍数中位",
           "同期班次", "原因", "置信度", "数据源"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="停机事件清单（默认由循环时间推断）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名（默认自动选具备循环点位的设备）")
    ap.add_argument("--source", choices=list(dt.SOURCES),
                    help="数据源：inferred（推断）/ mes（状态流）；缺省取配置")
    ap.add_argument("--min-idle", type=float, metavar="SEC", default=0.0,
                    help="只显示停机时长 ≥ 该秒数的事件（默认 0 = 全部）")
    ap.add_argument("--max-gap", type=float, metavar="SEC",
                    help="连续相同读数的最大间隔，超过则视为两次独立读数")
    ap.add_argument("--no-trim-freeze", action="store_true", help="不裁采集冻结前缀")
    ap.add_argument("--source-status", action="store_true", help="只打印数据源状态")
    ap.add_argument("--full-json", action="store_true", help="输出完整结构（含 quality/prepare）")
    args = ap.parse_args(argv)

    if args.source_status:
        st = dt.source_status()
        rows = [[k, "可用" if v.get("available") else "不可用",
                 v.get("label"), v.get("confidence"), v.get("rows"),
                 v.get("reason") or v.get("caveat")] for k, v in st.items()]
        cli.emit(rows, ["源", "状态", "说明", "置信度", "行数", "备注 / 原因"],
                 fmt=args.fmt, out=args.out, title="停机数据源状态")
        return 0

    data = dt.events(args.device, args.start, args.stop, source=args.source,
                     max_gap=args.max_gap, trim_freeze=not args.no_trim_freeze)
    evs = [e for e in data["events"] if e["idleSec"] >= args.min_idle]
    if args.full_json:
        cli.emit_object({**data, "events": evs}, fmt="json", out=args.out,
                        title="停机事件（完整）")
        return 0

    rows = [[
        e["seq"], e["start"], e["end"], f"{e['readSec']:.2f}", e["idleText"],
        e["bucketLabel"], f"{e['ratioToMedian']:.2f}×" if e["ratioToMedian"] else "—",
        dt.shift_label(e["shift"]), e["reasonLabel"], e["confidence"], e["source"],
    ] for e in evs]

    t = data["totals"]
    notes = [dt.prep_note(data["prepare"], data)]
    notes.append(f"合计 {t['count']} 次，{t['seconds']:.0f} s（{t['text']}）；"
                 f"分档：" + "、".join(f"{b['label']} {b['count']} 次 {b['sec'] / 60:.0f} min"
                                      for b in t["byBucket"]))
    notes.append("停机时长 = 读数 − 中位循环时间 %.2f s；口径与 cc-cycle-time 完全一致"
                 % (data["medianCycleSec"] or 0))
    notes.append("⚠ 原因是空的：没有停机原因码（采集清单第 60 项），"
                 "所以「故障停机」只是时长档位，不是原因归类")
    st = kp.status("downtime.total", with_components=False)
    notes.append(f"KPI downtime.total：{kp.status_zh(st['status'])}，来源 {st['source']}")
    if data["source"] == dt.SOURCE_INFERRED:
        notes.append("⚠ 数据源为推断值（时序库无 equipment_status measurement），"
                     "置信度 low；禁止表述为「设备停机 N 分钟」的实测结论")
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"停机事件清单 · {data['device']}", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
