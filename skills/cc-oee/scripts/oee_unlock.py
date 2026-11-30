#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OEE 解锁路径：要到什么数据、按什么顺序补、补完哪一项能解锁什么。

示例::

    python3 scripts/oee_unlock.py --fmt table
    python3 scripts/oee_unlock.py --gaps            # 附带 83 项清单里堵住 OEE 的缺口项
    python3 scripts/oee_unlock.py --fmt json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-data-gap" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _oee as oe      # noqa: E402
import cc_cli as cli   # noqa: E402

ELEM_HEADERS = ["要素", "就绪度", "来源", "缺什么", "怎么解锁"]
GAP_HEADERS = ["序号", "清单项", "优先级", "状态", "会堵住哪些 KPI", "怎么补"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="OEE 解锁路径",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    ap.add_argument("--gaps", action="store_true", help="附带采集清单里堵住 OEE 的缺口项")
    args = ap.parse_args(argv)

    plan = oe.unlock_plan()
    rows = [[e["name"], cli.cell(e["status"]), cli.cell(e["source"]),
             (e["missing"][0] if e["missing"] else "—"),
             (e["unlock"][0] if e["unlock"] else "—")] for e in plan["elements"]]

    notes = [
        "整值门禁：" + ("放行" if plan["oeeAllowed"] else "禁止") + " —— " + plan["reason"],
        plan["orderNote"],
        "补数据的顺序建议：① 产量计数（清单第 58 项 → 解锁性能率）"
        "② 合格/废品数（第 54/58 项 → 解锁合格率）"
        "③ 设备状态流（第 59 项 → 可用率从推断变实测）",
    ]

    cli.emit(rows, ELEM_HEADERS, fmt=args.fmt,
             out=None if args.gaps else args.out,
             title="OEE 三要素解锁路径", notes=notes)

    if args.gaps:
        try:
            import _gap as gap   # 只有真要列缺口时才依赖 cc-data-gap
        except Exception as exc:      # noqa: BLE001
            cli.warn(f"未加载 cc-data-gap（{type(exc).__name__}: {exc}），跳过缺口明细")
            return 0
        info = gap.gaps_for_kpi("oee")
        grows = [[g["no"], f"{g['cat']}-{g['name']}", g["pri"],
                  g["status"], cli.truncate(gap.fmt_blocks(g["blocks"]), 46),
                  g["action"]] for g in info["requirements"]]
        cli.emit(grows, GAP_HEADERS, fmt=args.fmt, out=args.out,
                 title="堵住 OEE 的采集缺口（按优先级）",
                 notes=[f"共 {len(grows)} 项硬依赖；解锁项：{len(info['unlock'])} 条"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
