#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""停机结构：按时长分档 / 按班次 / 按小时（跨 08:00·20:00 的事件按重叠时长拆分）。

示例::

    python3 scripts/downtime_breakdown.py                 # 三张表一起出
    python3 scripts/downtime_breakdown.py --by bucket
    python3 scripts/downtime_breakdown.py --by shift --fmt csv
    python3 scripts/downtime_breakdown.py --by hour
    python3 scripts/downtime_breakdown.py --loss-tree     # 六大损失结构（cc-oee 复用）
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

BUCKET_HEADERS = ["分档", "事件数", "停机(s)", "停机(min)", "占比", "对应损失"]
SHIFT_HEADERS = ["班次", "事件数", "停机(s)", "停机(min)", "占比"]
HOUR_HEADERS = ["小时", "事件数", "停机(s)", "停机(min)"]
LOSS_HEADERS = ["损失#", "名称", "对应要素", "已量化", "已归因", "时长", "事件数", "说明"]


def _share(x: float, total: float):
    return (x / total) if total else None


def table_bucket(data) -> list:
    total = data["totals"]["seconds"]
    loss_name = {d["code"]: f"§{d['no']} {d['name']}" for d in dt.LOSS_DEFS}
    return [[b["label"], b["count"], f"{b['sec']:.0f}", f"{b['sec'] / 60:.1f}",
             cli.fmt_pct(_share(b["sec"], total)),
             loss_name.get(next((x.get("loss") for x in dt.buckets()
                                 if x["code"] == b["code"]), ""), "—")]
            for b in data["totals"]["byBucket"]]


def table_shift(data) -> list:
    total = data["totals"]["seconds"]
    return [[b["label"], b["count"], f"{b['sec']:.0f}", f"{b['sec'] / 60:.1f}",
             cli.fmt_pct(_share(b["sec"], total))]
            for b in data["totals"]["byShift"]]


def table_hour(data) -> list:
    """按**本地小时**（0–23）汇总，不是按 epoch 小时。"""
    from datetime import datetime
    buckets = {}
    for e in data["events"]:
        if not e["counted"]:
            continue
        h = datetime.fromtimestamp(e["startMs"] / 1000, dt.TZ).hour
        b = buckets.setdefault(h, {"count": 0, "sec": 0.0})
        b["count"] += 1
        b["sec"] += e["idleSec"]
    return [[f"{h:02d}:00", v["count"], f"{v['sec']:.0f}",
             f"{v['sec'] / 60:.1f}"] for h, v in sorted(buckets.items())]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="停机结构（分档 / 班次 / 小时 / 损失树）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名")
    ap.add_argument("--source", choices=list(dt.SOURCES), help="数据源（缺省取配置）")
    ap.add_argument("--by", choices=["bucket", "shift", "hour", "all"], default="all",
                    help="只出一张表")
    ap.add_argument("--loss-tree", action="store_true", help="改出六大损失结构表")
    ap.add_argument("--takt", type=float, metavar="SEC", help="理论节拍（仅影响折算，不影响分档）")
    args = ap.parse_args(argv)

    data = dt.events(args.device, args.start, args.stop, source=args.source)
    t = data["totals"]
    notes = [dt.prep_note(data["prepare"], data)]

    if args.loss_tree:
        lt = dt.loss_tree(data, takt=args.takt)
        rows = [[f"§{n['no']}", n["name"], n["element"],
                 "是" if n["quantified"] else "否",
                 "是" if n["attributed"] else "否",
                 n["text"], n["count"] if n["count"] is not None else "—",
                 n["reason"] or ""] for n in lt["nodes"]]
        notes.append(f"已量化 {len([n for n in lt['nodes'] if n['quantified']])} 项 / "
                     f"已归因 {lt['attributedCount']} 项（共 6 项）")
        notes.append(lt["caveat"])
        cli.emit(rows, LOSS_HEADERS, fmt=args.fmt, out=args.out,
                 title="六大损失结构", notes=notes)
        return 0

    cross = [e for e in data["events"]
             if len(e["shiftSplit"]) > 1 and e["counted"]]
    notes.append(f"合计 {t['count']} 次 / {t['seconds']:.0f} s / {t['text']}；"
                 f"跨班次事件 {len(cross)} 次（已按重叠时长比例拆分）")

    if args.by in ("bucket", "all"):
        cli.emit(table_bucket(data), BUCKET_HEADERS, fmt=args.fmt,
                 out=args.out, title="停机分档", notes=notes)
    if args.by in ("shift", "all"):
        cli.emit(table_shift(data), SHIFT_HEADERS, fmt=args.fmt,
                 out=args.out, title="按班次", notes=notes if args.by == "shift" else None)
    if args.by in ("hour", "all"):
        cli.emit(table_hour(data), HOUR_HEADERS, fmt=args.fmt,
                 out=args.out, title="按小时", notes=notes if args.by == "hour" else None)
    if data["source"] == dt.SOURCE_INFERRED and args.by in ("bucket", "all"):
        cli.note("数据源 inferred：分档边界是时长口径，不是原因口径")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
