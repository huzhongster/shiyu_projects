#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""失控点贡献分解：T² 超限时到底是哪几个参数在推（MYT 分解）。

MYT 分解把 ``T² = (x−x̄)ᵀ Σ⁻¹ (x−x̄)`` 拆成 ``Σ_j (x_j−x̄_j)·(Σ⁻¹(x−x̄))_j``，
每一项就是第 j 个参数的贡献。**这是相关性贡献，不是因果贡献**：两个高度相关
的参数会互相分摊，所以它只能回答「哪几个参数一起偏了」，不能回答「是谁坏的」。

示例::

    python3 scripts/mv_contrib.py --group SP-YZ-JQ0443 --fmt table
    python3 scripts/mv_contrib.py --fmt json --top 8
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

HEADERS = ["排名", "参数", "平均贡献占比", "出控次数", "平均标准化偏差", "主要方向"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="多变量失控点贡献分解（MYT）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--group", metavar="NAME", help="变量组名或 deviceId")
    ap.add_argument("--top", type=int, metavar="N", help="只显示前 N 个参数")
    args = ap.parse_args(argv)

    try:
        d = _mv.contrib_detail(args.group, args.start, args.stop, top=args.top)
    except (KeyError, ValueError) as exc:
        cli.die(str(exc))

    if not d["outCount"]:
        cli.emit([], HEADERS, fmt=args.fmt, out=args.out,
                 title="多变量失控点贡献分解",
                 notes=[f"变量组 {d['group']}（{d['device']}）在 {d['n']} 个对齐观测内"
                        f"没有任何一点 T² 超过 UCL={d['ucl']:.3f}",
                        "不是「没有异常」，而是「没有超出这条参考线的异常」——"
                        "组内自相关很强，UCL 只是参考线"])
        return 0

    rows = []
    for i, it in enumerate(d["items"], 1):
        share = "—" if it["meanShare"] is None else f"{it['meanShare'] * 100:.1f} %"
        z = "—" if it["meanZ"] is None else f"{it['meanZ']:+.2f} σ"
        direction = it["direction"] + ("（方向不固定）" if it.get("mixed") else "")
        rows.append([i, it["param"], share, it["count"], z, direction])

    label = d.get("label") or d["group"]
    title_dev = d["group"] if label == d["group"] else f"{d['group']}（{label}）"
    notes = [
        f"变量组 {title_dev}：p = {d['p']}，n = {d['n']}，"
        f"训练 {d['nTrain']} 行，UCL = {d['ucl']:.3f}（α = {_mv.ucl_alpha()}）",
        f"失控点 {d['outCount']} / {d['n']}（{d['outRate'] * 100:.1f} %）；"
        "下表是这些点上各参数贡献占比的平均值",
        d["caveat"],
        f"置信度：{d['confidence']}",
    ]
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title="多变量失控点贡献分解", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
