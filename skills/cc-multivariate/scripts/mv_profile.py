#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多变量联合失控画像：Hotelling T² + 收缩协方差 + 卡方 UCL。

回答的是单点位 SPC 回答不了的问题：**每个参数都在自己的控制限内，组合起来还正常吗？**
压铸的压射速度、切换点、增压压力彼此强相关，只看单变量会系统性漏报。

示例::

    python3 scripts/mv_profile.py --list
    python3 scripts/mv_profile.py --group SP-YZ-JQ0443 --fmt table
    python3 scripts/mv_profile.py --group SP-YZ-JQ0648 --start 2026-08-01T00:00:00+08:00 \\
        --stop 2026-08-02T00:00:00+08:00 --fmt json
    python3 scripts/mv_profile.py --selftest          # 校验对齐规则与 cc-rca 完全一致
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
import cc_stats as st   # noqa: E402

HEADERS = ["项目", "值", "说明"]


def _list_groups() -> int:
    gs = _mv.groups()
    rows = []
    for name, g in gs.items():
        rows.append([name, g.get("label") or "", g["device"], len(g["params"]),
                     "配置声明" if g["declared"] else "自动组",
                     ", ".join(g["params"][:6]) + (" …" if len(g["params"]) > 6 else "")])
    cli.emit(rows, ["变量组", "名称", "设备", "参数数", "来源", "参数（前 6 个）"],
             fmt="table", title="可用变量组",
             notes=["自动组只收录通过 cc_dict.guard() 的可统计点位",
                    "结论置信度恒为 low：组内自相关 0.611–0.979，T² 的独立同分布假设不成立"])
    return 0


def _selftest() -> int:
    """逐值比对 ``_mv._nearest_idx`` 与 ``cc_rca.align_nn`` —— 必须完全一致。"""
    g = _mv.resolve_group(None)
    dev = g["device"]
    cols = g["params"][:2]
    series = _mv._rca.load_many([(dev, cols[0]), (dev, cols[1])], None, None)
    xs = series[(dev, cols[0])]
    ys = series[(dev, cols[1])]
    tol = _mv.align_tol_sec()
    ok = _mv._selftest_align(xs, ys, tol)
    bt = [t for t, _ in sorted(ys, key=lambda kv: kv[0])]
    n_hit = sum(1 for t, _ in xs if _mv._nearest_idx(bt, t, int(tol * 1000)) is not None)
    rows = [
        ["变量组", g["name"], g.get("label") or dev],
        ["锚点参数", cols[0], f"{len(xs)} 行"],
        ["对端参数", cols[1], f"{len(ys)} 行"],
        ["对齐容差", f"{tol:.0f} s", "multivariate.align_tol_sec"],
        ["命中点数", str(n_hit), f"锚点 {len(xs)} 行中落在容差内的行数"],
        ["逐值比对", "一致" if ok else "**不一致**", "比对对象：cc_rca.align_nn"],
    ]
    cli.emit(rows, HEADERS, fmt="table", title="对齐规则自测",
             notes=["本模块保留时间戳以便后续做时序分析，cc_rca.align_nn 只返回数值；"
                    "两者的选择规则（左右各一 + 自身，取最近，超出 tol 丢弃）必须逐值相同"])
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="多变量联合失控画像（Hotelling T²）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    cli.add_format_args(ap, default="table")
    cli.add_window_args(ap)
    ap.add_argument("--group", metavar="NAME", help="变量组名或 deviceId（默认取参数最多的组）")
    ap.add_argument("--list", action="store_true", help="只列出可用变量组")
    ap.add_argument("--selftest", action="store_true", help="校验对齐规则与 cc-rca 一致")
    ap.add_argument("--top", type=int, metavar="N", help="最差点贡献展示个数")
    ap.add_argument("--no-trim", action="store_true", help="不裁冻结前缀")
    args = ap.parse_args(argv)

    if args.list:
        return _list_groups()
    if args.selftest:
        return _selftest()

    try:
        p = _mv.profile(args.group, args.start, args.stop, trim_freeze=not args.no_trim)
    except (KeyError, ValueError) as exc:
        cli.die(str(exc))

    n = args.top or _mv.contrib_top_n()
    rows = [
        ["变量组", f"{p['group']}（{p.get('label') or p['device']}）", f"p = {p['p']} 个参数"],
        ["对齐", f"{p['align']['anchorRows']} → {p['n']} 行",
         f"锚点 {p['anchor']}，容差 ±{p['align']['tolSec']:.0f} s，不插值"],
        ["训练/监控", f"{p['nTrain']} / {p['n'] - p['nTrain']} 行",
         f"train_frac 取 {_mv.train_frac()}"],
        ["收缩系数 λ", f"{p['lambda']:.2f}", "Σ(λ) = (1−λ)Σ + λ·diag(Σ)：对角不动，只压缩非对角项"],
        ["UCL", f"{p['ucl']:.3f}", f"χ²({p['p']}, α={p['alpha']}) 的 Wilson–Hilferty 近似"],
        ["失控点", f"{p['outCount']} / {p['n']}（{p['outRate'] * 100:.1f} %）",
         "T² > UCL 记为失控"],
        ["T² 峰值", f"{p['maxT2']:.2f}", f"出现在 {p['maxAt']}"],
    ]
    for c in p["topContrib"]:
        z = "—" if c["z"] is None else f"{c['z']:+.2f}σ"
        rows.append(["峰值点贡献", f"{c['param']} {c['share'] * 100:.1f} %",
                     f"{c['direction']}，{z}"])

    notes = [
        p["note"],
        "贡献占比可以超过 100 %：其余参数对 T² 的贡献可能为负（相互抵消），这是 MYT 分解的正常现象",
        p["caveat"],
        f"置信度：{p['confidence']}",
    ]
    if p["dropped"]:
        notes.append("被剔除的参数（对齐或拟合前）：" + "；".join(
            f"{d['param']}（{d['reason']}）" for d in p["dropped"]))
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title="多变量联合失控画像", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
