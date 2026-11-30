#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六大损失结构：哪几项能算出量（quantified）、哪几项连量都算不出、为什么。

示例::

    python3 scripts/oee_loss_tree.py --fmt table
    python3 scripts/oee_loss_tree.py --takt 95 --fmt json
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

import _oee as oe      # noqa: E402
import cc_cli as cli   # noqa: E402

HEADERS = ["要素", "损失#", "名称", "已量化", "已归因", "时长", "事件数", "说明"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="六大损失结构（OEE 分解）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名")
    ap.add_argument("--source", choices=["inferred", "mes"], help="停机数据源")
    ap.add_argument("--takt", type=float, metavar="SEC", help="理论节拍")
    args = ap.parse_args(argv)

    r = oe.evaluate(args.device, args.start, args.stop, source=args.source)
    lt = r["lossTree"]
    rows = []
    for g in lt["groups"]:
        for n in g["nodes"]:
            rows.append([
                g["name"], f"§{n['no']}", n["name"],
                "是" if n["quantified"] else "否",
                "是" if n["attributed"] else "否",
                n["text"], n["count"] if n["count"] is not None else "—",
                n["reason"] or "",
            ])
        rows.append([g["name"], "小计", "", "", "", g["text"], "", ""])

    notes = [
        f"已量化 {lt['quantifiedCount']}/6 项，已归因 {lt['attributedCount']}/6 项",
        lt["caveat"],
        "损失树只覆盖可用率要素（§1/§2/§3）；性能与质量要素的四项损失（§4/§5/§6）"
        "连「量」都算不出，因为没有产量与合格数",
        "OEE 整值：" + r["oee"]["text"] + " —— " + r["oee"]["reason"],
    ]
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"六大损失结构 · {r['device'] or '（未连库）'}", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
