#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组内两两相关：解释「为什么多变量结论会和单变量 SPC 不一样」。

先按最近邻对齐再算 Pearson，这一点很关键——两条不同采样率的序列各自独立算
相关，和被对齐到同一时间轴再算相关，结果会不一样，而后者才是 T² 里真正用到的
那个协方差。

示例::

    python3 scripts/mv_correlate.py --group SP-YZ-JQ0443 --min-abs 0.6 --fmt table
    python3 scripts/mv_correlate.py --fmt json --min-abs 0.8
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

import _mv              # noqa: E402
import cc_cli as cli    # noqa: E402

HEADERS = ["参数 A", "参数 B", "Pearson r", "|r|", "判定"]


def _grade(absr) -> str:
    if absr is None:
        return "—"
    if absr >= 0.9:
        return "极强"
    if absr >= 0.7:
        return "强"
    if absr >= 0.5:
        return "中等"
    if absr >= 0.3:
        return "弱"
    return "几乎无关"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="多变量组内两两相关",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--group", metavar="NAME", help="变量组名或 deviceId")
    ap.add_argument("--min-abs", type=float, default=0.5, metavar="R",
                    help="只显示 |r| ≥ R 的对（默认 0.5）")
    ap.add_argument("--all", action="store_true", help="显示全部参数对（忽略 --min-abs）")
    args = ap.parse_args(argv)

    try:
        d = _mv.correlate(args.group, args.start, args.stop, min_abs=args.min_abs)
    except (KeyError, ValueError) as exc:
        cli.die(str(exc))

    pairs = d["pairs"] if args.all else d["strong"]
    rows = []
    for p in pairs:
        r = p["r"]
        rows.append([p["a"], p["b"],
                     "—" if r is None else f"{r:+.4f}",
                     "—" if p["abs"] is None else f"{p['abs']:.4f}",
                     _grade(p["abs"])])

    notes = [
        d["note"] + "（对齐之后才算，与两条序列各自独立算的结果不同）",
        f"最弱的 |r| = {min((p['abs'] or 0.0) for p in d['pairs']):.4f}，"
        f"最强的 |r| = {max((p['abs'] or 0.0) for p in d['pairs']):.4f}"
        if d["pairs"] else "无参数对",
        "本表用对齐后的**全部**参数（含拟合阶段会被共线剔除的那一个），"
        "正是为了让人看清「它为什么被剔除」",
        d["caveat"],
        f"置信度：{d['confidence']}",
    ]
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"组内两两相关（{d['group']}，n = {d['n']} 行，p = {d['p']}）",
             notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
