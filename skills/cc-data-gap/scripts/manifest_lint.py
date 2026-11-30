#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集清单结构自检：``conf/cc_collection_manifest.json`` 有没有写坏。

清单是人工维护的 83 行数据，最容易出的错是"手滑"：序号跳号、状态和 map 打架、
paramCode 打错一个字母、分类写了不存在的字母。这些错不会让任何脚本崩，
但会让 KPI 就绪度静默地错——所以要有 CI 门禁。

示例::

    python3 scripts/manifest_lint.py            # 有问题时退出码 1
    python3 scripts/manifest_lint.py --fmt json # 机器可读
    python3 scripts/manifest_lint.py --strict   # 连"未使用字段"也当问题
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, _HERE)
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_cli as cli       # noqa: E402
import cc_kpi as kp        # noqa: E402
import cc_manifest as mf   # noqa: E402


def _unknown_kpis() -> list:
    """清单项里出现的、但 ``cc_kpi`` 没注册的引用（反之亦然）。"""
    problems = []
    for kid in kp.all_ids():
        for no in kp.requires_of(kid):
            if mf.get(no) is None:
                problems.append(f"KPI {kid} 依赖第 {no} 项，但清单里没有这一项")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="采集清单结构自检",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    cli.add_format_args(ap, default="table")
    ap.add_argument("--strict", action="store_true", help="WARN 级别也当失败")
    args = ap.parse_args(argv)

    problems = list(mf.validate())
    unknown = _unknown_kpis()
    problems += unknown
    stale = kp.stale_warning()
    if args.strict and stale:
        problems.append("（strict）" + stale)

    sm = mf.summary()
    rows = [[i + 1, p] for i, p in enumerate(problems)]
    notes = [
        f"清单：{sm['totals']['items']} 项 / {sm['totals']['categories']} 个大类",
        "状态分布：" + " · ".join(f"{mf.status_zh(k)} {v}"
                                  for k, v in sm["byStatus"].items() if v),
        f"KPI 注册表：{len(kp.all_ids())} 个",
    ]
    if not problems:
        notes.append("结论：结构干净 ✓")
    cli.emit(rows, ["#", "问题"], fmt=args.fmt, out=args.out,
             title="采集清单自检", notes=notes)

    if problems:
        cli.warn(f"发现 {len(problems)} 个问题")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
