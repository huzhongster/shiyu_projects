#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据质量总检（下游分析的**前置闸门**）。

用法
----
    python3 dq_report.py                      # 全量检查，人类可读
    python3 dq_report.py --fmt table
    python3 dq_report.py --fmt json           # 机器可消费
    python3 dq_report.py --strict             # WARN 也返回非 0
    python3 dq_report.py --only C02,C04       # 只跑指定项
    python3 dq_report.py --start 2026-08-01 --stop 2026-08-02

退出码
------
    0  PASS（可放心出结论）
    1  WARN（可出结论，但必须带上告警）
    2  FAIL（**禁止**给出任何业务结论）

判定全部来自 ``conf/cc_thresholds.json`` 的 ``data_quality`` 段。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_db as db                                              # noqa: E402
import cc_dict as cd                                            # noqa: E402
import _dq_checks as dqc                                        # noqa: E402
from cc_cli import add_format_args, add_window_args, emit, emit_object, warn  # noqa: E402

LEVEL_MARK = {
    dqc.PASS: "✅ PASS", dqc.WARN: "⚠️ WARN", dqc.FAIL: "❌ FAIL",
    dqc.INFO: "ℹ️ INFO", dqc.SKIP: "⏭️ SKIP",
}

GATE_TEXT = {
    dqc.PASS: "数据质量通过，下游分析可以直接出结论。",
    dqc.WARN: "数据质量存在告警：可以出结论，但每条结论必须带上对应的告警说明。",
    dqc.FAIL: "数据质量未通过：**禁止**给出业务结论，先修复数据链路或跳过相关点位。",
}


def to_rows(checks: List[dict]) -> List[List[object]]:
    return [[c["id"], c["name"], LEVEL_MARK.get(c["level"], c["level"]),
             c["observed"], c["expected"], c["hint"] or "—"] for c in checks]


HEADERS = ["编号", "检查项", "判定", "实测", "期望/判据", "说明"]


def _exit_code(level: str, strict: bool) -> int:
    if level == dqc.FAIL:
        return 2
    if level == dqc.WARN and strict:
        return 1
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="dq_report.py",
        description="长城压铸时序数据质量总检（下游分析的前置闸门）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_window_args(ap)
    add_format_args(ap)
    ap.add_argument("--only", default=None,
                    help="只跑指定检查项，逗号分隔（如 C02,C04）")
    ap.add_argument("--strict", action="store_true", help="WARN 也返回退出码 1")
    ap.add_argument("--save", action="store_true", help="另存 Markdown 报告到 tmp/skills_report/")
    args = ap.parse_args(argv)

    only = [x.strip() for x in args.only.split(",")] if args.only else None
    try:
        cl_ctx = db.client()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 无法建立 InfluxDB 连接：{exc}", file=sys.stderr)
        return 2

    with cl_ctx as c:
        checks = dqc.run(c, start=args.start, stop=args.stop, only=only)

    level = dqc.verdict(checks)
    st = cd.summary()

    if args.fmt == "json":
        emit_object({
            "verdict": level,
            "summary": dqc.summary_line(checks),
            "gate": GATE_TEXT[level],
            "line": st.get("line", {}).get("lineCode"),
            "pointCount": st.get("pointCount"),
            "checks": checks,
        }, fmt="json", out=args.out, title="数据质量总检")
        return _exit_code(level, args.strict)

    notes = [
        f"判定汇总：{dqc.summary_line(checks)}",
        f"闸门结论：{GATE_TEXT[level]}",
        "阈值来自 conf/cc_thresholds.json → data_quality",
    ]
    emit(to_rows(checks), HEADERS, fmt=args.fmt, out=args.out,
         title="长城压铸时序数据质量总检", notes=notes)

    if args.save and not args.out:
        try:
            from cc_report import stamp
            saved = cd.paths().report_dir / f"dq_report_{stamp()}.md"
            emit(to_rows(checks), HEADERS, fmt="md", out=str(saved),
                 title="长城压铸时序数据质量总检", notes=notes)
        except Exception as exc:  # noqa: BLE001
            warn(f"保存报告失败：{exc}")

    banner = {
        dqc.PASS: "总判定：通过 ✓",
        dqc.WARN: "总判定：通过（带告警）⚠️",
        dqc.FAIL: "总判定：未通过 ✗",
    }[level]
    print(f"\n{banner}\n{GATE_TEXT[level]}\n")

    return _exit_code(level, args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
