#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""停机影响折算：损失了多少"能出件的循环"。

``损失模次 = Σ停机秒数 ÷ 折算基准``。折算基准有两种：

* ``--takt`` 给了 → ``basis=takt``，得到的是**相对理论节拍的产量损失**；
* 没给 → ``basis=median_cycle``，得到的是**产能上限损失**
  （用实测中位循环时间折算，只能说明"这段时间本来最多能做多少件"）。

两者措辞不能混：前者是"少做了"，后者是"最多能多做"。真正的产量损失需要
产量计数（采集清单第 58 项），当前没有。

示例::

    python3 scripts/downtime_impact.py --fmt table
    python3 scripts/downtime_impact.py --takt 95 --fmt json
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

HEADERS = ["范围", "事件数", "停机(s)", "停机(min)", "折算基准(s)", "损失模次"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="停机影响折算（损失模次）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名")
    ap.add_argument("--source", choices=list(dt.SOURCES), help="数据源（缺省取配置）")
    ap.add_argument("--takt", type=float, metavar="SEC",
                    help="理论节拍（秒）；不给则用实测中位循环时间")
    args = ap.parse_args(argv)

    data = dt.events(args.device, args.start, args.stop, source=args.source)
    im = dt.impact(data, takt=args.takt)

    rows =[[b["label"], b["count"], f"{b['sec']:.0f}", f"{b['sec'] / 60:.1f}",
            f"{im['basisSec']:.2f}" if im["basisSec"] else "—",
            f"{b['lostCycles']:.0f}" if b["lostCycles"] is not None else "—"]
           for b in im["byBucket"]]
    total_lost = im["lostCycles"]
    rows.append(["合计", (data["totals"] or {}).get("count"),
                 f"{im['downSec']:.0f}", f"{im['downSec'] / 60:.1f}",
                 f"{im['basisSec']:.2f}" if im["basisSec"] else "—",
                 f"{total_lost:.0f}" if total_lost is not None else "—"])

    notes = [dt.prep_note(data["prepare"], data)]
    notes.append(f"折算基准：{im['basis']} = {im['basisSec']:.2f} s" if im["basisSec"]
                 else "折算基准缺失（无中位循环时间且未给 --takt）")
    notes.append(im["caveat"])
    if args.takt is None:
        notes.append("⚠ 未给 --takt：这里的「损失模次」是产能上限损失，"
                     "禁止表述成「少生产了 N 件」")
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"停机影响 · {data['device']}", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
