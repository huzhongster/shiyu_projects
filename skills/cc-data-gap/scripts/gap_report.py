#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""缺口总表：83 项采集清单里，哪些已经有了、哪些还缺、缺的会堵住哪个 KPI。

默认只列未就绪的项（``status != present``），因为 already-present 的项不是缺口。

示例::

    python3 scripts/gap_report.py                          # 全部缺口，按 P0→P2
    python3 scripts/gap_report.py --priority P0            # 只看首期必采
    python3 scripts/gap_report.py --category F --fmt csv   # OEE 那一类
    python3 scripts/gap_report.py --status absent          # 完全没影的
    python3 scripts/gap_report.py --all                    # 含已就绪项
    python3 scripts/gap_report.py --worst 10               # 按"能解锁多少 KPI"倒排
    python3 scripts/gap_report.py --out tmp/gap.md --fmt md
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

import _gap as gap           # noqa: E402
import cc_cli as cli         # noqa: E402
import cc_manifest as mf     # noqa: E402

HEADERS = ["序号", "分类", "清单项", "优先级", "状态", "就绪度",
           "证据（实测）", "会堵住哪些 KPI", "缺什么 / 怎么补"]


def _rows(rows) -> list:
    return [[
        r["no"], r["cat"], r["name"], r["pri"],
        mf.status_zh(r["status"]), r["severity"],
        gap.fmt_evidence(r["evidence"]),
        gap.fmt_blocks(r["blocks"]),
        f"{r['reason']}｜{r['action']}",
    ] for r in rows]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="数据缺口总表（采集清单 × 实测行数 × KPI 就绪度）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    cli.add_format_args(ap, default="table")
    ap.add_argument("--priority", choices=["P0", "P1", "P2"], help="按优先级过滤")
    ap.add_argument("--category", help="按清单大类过滤（A~J），如 F=生产/OEE")
    ap.add_argument("--status", choices=list(mf.STATUSES), help="按清单状态过滤")
    ap.add_argument("--all", action="store_true", help="包含已就绪的项")
    ap.add_argument("--worst", type=int, metavar="N",
                    help="只列最堵路的 N 项（按被阻塞 KPI 数倒排）")
    ap.add_argument("--verbose", "-v", action="store_true", help="额外打印接入方式")
    args = ap.parse_args(argv)

    problems = gap.lint()
    if problems:
        cli.warn(f"采集清单自检发现 {len(problems)} 个问题，先跑 manifest_lint.py 修结构：")
        for p in problems[:5]:
            cli.warn(f"  · {p}")

    if args.worst:
        rows = gap.worst_first(limit=args.worst)
        for r in rows:
            r.setdefault("severity", gap.SEVERITY_LABEL.get(r["readiness"], ""))
    else:
        rows = gap.gap_rows(priority=args.priority, category=args.category,
                            status=args.status, only_missing=not args.all)

    notes = []
    sm = mf.summary()
    bs = sm["byStatus"]
    notes.append(
        "清单共 {n} 项：已有真实数据 {p} · 可计算 {d} · 只有代理 {pa} · "
        "已预留 0 行 {r} · 完全没有 {a}".format(
            n=sm["totals"]["items"], p=bs.get("present", 0), d=bs.get("derived", 0),
            pa=bs.get("partial", 0), r=bs.get("reserved", 0), a=bs.get("absent", 0)))
    if not args.all and not args.worst:
        notes.append("默认隐藏 status=present 的项；要看全部加 --all")
    notes.append("「会堵住哪些 KPI」是唯一有决策价值的一列：补一项能解锁几个 KPI，一目了然")

    if args.verbose:
        for r in rows:
            notes.append(f"#{r['no']} {r['name']}：{r['action']}（单位 {r['unit']}）")

    cli.emit(_rows(rows), HEADERS, fmt=args.fmt, out=args.out,
             title="数据缺口总表", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
