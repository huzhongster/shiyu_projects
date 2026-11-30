#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MTBF / MTTR（平均无故障间隔 / 平均修复时间）。

口径（写死在脚本里，不允许临时改）：

* ``MTBF = (窗口时长 − 停机总时长) ÷ 停机次数``
* ``MTTR = 停机总时长 ÷ 停机次数``
* 只统计 ``--min-bucket`` 及更长的档位（默认 ``mid``，即 ≥5 min），
  因为推断层对 <1 min 的停没有分辨力，把它算进 MTBF 只会让指标虚高。

示例::

    python3 scripts/downtime_mtbf.py --fmt table
    python3 scripts/downtime_mtbf.py --min-bucket long --fmt json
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

HEADERS = ["指标", "数值", "单位", "口径", "数据源", "状态"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="MTBF / MTTR（推断值）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名")
    ap.add_argument("--source", choices=list(dt.SOURCES), help="数据源（缺省取配置）")
    ap.add_argument("--min-bucket", default="mid",
                    choices=[b["code"] for b in dt.DEFAULT_BUCKETS],
                    help="参与统计的最短档位（默认 mid = ≥5 min）")
    args = ap.parse_args(argv)

    data = dt.events(args.device, args.start, args.stop, source=args.source)
    m = dt.mtbf(data, min_bucket=args.min_bucket)
    rows = [
        ["MTBF", f"{m['mtbfHours']:.2f}" if m["mtbfHours"] else "—", "h",
         "（窗口 − 停机）÷ 停机次数", m["source"], kp.status_zh(kp.status("downtime.mtbf", with_components=False)["status"])],
        ["MTTR", f"{m['mttrMin']:.1f}" if m["mttrMin"] else "—", "min",
         "停机总时长 ÷ 停机次数", m["source"], kp.status_zh(kp.status("downtime.mttr", with_components=False)["status"])],
        ["停机次数", m["count"], "次", f"档位 ≥ {args.min_bucket}", m["source"], "—"],
        ["停机总时长", f"{m['downSec'] / 60:.1f}", "min", "同上", m["source"], "—"],
        ["窗口时长", f"{m['windowSec'] / 3600:.2f}", "h", "首个到最后一个有效读数的跨度", m["source"], "—"],
        ["可运行时长", f"{m['runSec'] / 3600:.2f}", "h", "窗口 − 停机总时长", m["source"], "—"],
    ]
    notes = [dt.prep_note(data["prepare"], data), m["reason"]]
    if m["source"] == dt.SOURCE_INFERRED:
        notes.append("⚠ 分子分母同源：漏报一次停机，MTBF 变长、MTTR 变短，两者会同时失真。"
                     "MTBF/MTTR 在拿到 equipment_status 之前只能是参考量。")
    notes.append("KPI downtime.mtbf / downtime.mttr 当前均为 blocked："
                 "缺第 59 项（状态流）与第 68 项（故障代码）。")
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"MTBF / MTTR · {data['device']}", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
