#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OEE 三要素就绪度报告。**永远不输出 OEE 整值**，除非门禁放行（当前恒不放行）。

示例::

    python3 scripts/oee_report.py --fmt table
    python3 scripts/oee_report.py --fmt json --out tmp/oee.json
    python3 scripts/oee_report.py --no-proxy          # 不连库，只看元数据就绪度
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

HEADERS = ["要素", "就绪度", "来源", "实测值", "代理值", "缺什么", "怎么解锁"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="OEE 三要素就绪度（不输出整值）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--device", help="设备 deviceId 或别名")
    ap.add_argument("--source", choices=["inferred", "mes"], help="停机数据源")
    ap.add_argument("--no-proxy", action="store_true", help="不连库，只读元数据就绪度")
    ap.add_argument("--takt", type=float, metavar="SEC", help="理论节拍（用于损失折算）")
    ap.add_argument("--full-json", action="store_true", help="输出完整结构（含损失树与停机明细）")
    args = ap.parse_args(argv)

    r = oe.evaluate(args.device, args.start, args.stop, source=args.source,
                    with_proxy=not args.no_proxy)
    if args.full_json:
        cli.emit_object(r, fmt="json", out=args.out, title="OEE 评估（完整）")
        return 0

    rows = []
    for e in r["elements"]:
        rows.append([
            e["name"], e["statusText"], e["sourceText"],
            cli.fmt_pct(e["value"]) if e["value"] is not None else "—",
            cli.fmt_pct(e["proxyValue"]) if e["proxyValue"] is not None else "—",
            cli.truncate(e["missing"][0], 52) if e["missing"] else "—",
            cli.truncate(e["unlock"][0], 52) if e["unlock"] else "—",
        ])
    o = r["oee"]
    rows.append(["OEE 整值", "禁止输出" if not o["allowed"] else "允许",
                 "—", o["text"], "—", cli.truncate(o["reason"], 52),
                 "三要素全部 ready 且来源为实测"])

    notes = []
    notes.append(f"三要素：就绪 {o['elementsReady']}/{o['elementsTotal']}，"
                 f"其中实测来源 {o['elementsMeasured']}/{o['elementsTotal']}")
    if r["availability"]:
        a = r["availability"]
        notes.append(f"可用率代理：{a['expr']} = {a['value'] * 100:.2f} %"
                     f"（置信度 {a['confidence']}；{a['note']}）")
    notes.append("整值门禁：" + ("放行" if o["allowed"] else "禁止") + " —— " + o["reason"])
    notes.append("⚠ 本报告不提供任何 OEE 百分比。缺产量与质量数据时，"
                 "任何 OEE 数字都是编造的，不是估算。")
    if r["staleWarning"]:
        notes.append("⚠ " + r["staleWarning"])
    notes.append("缺口清单：python3 scripts/oee_unlock.py")
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"OEE 三要素就绪度 · {r['device'] or '（未连库）'}", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
