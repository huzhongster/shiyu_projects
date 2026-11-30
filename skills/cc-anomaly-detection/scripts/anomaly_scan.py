#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量扫描：对窗口内所有点位做多方法离群/突变检测。

用法示例
--------
    # 扫全库（默认窗口 = 数据真实首末时间，本库只有 2026-08-01 一天）
    python3 anomaly_scan.py

    # 只看压铸机
    python3 anomaly_scan.py --device SP-YZ-JQ0443 --fmt table

    # 只看有问题的，且要求两种方法一致
    python3 anomaly_scan.py --only-anomaly --min-hit 2

    # 指定窗口与方法
    python3 anomaly_scan.py --start "2026-08-01T08:00:00+08:00" \
        --stop "2026-08-01T20:00:00+08:00" --methods mad,change_point

输出约定
--------
* 判定四档：``ANOMALY`` 多方法一致报出 / ``WARN`` 仅一种方法命中 /
  ``OK`` 未报偏离 / ``SKIP`` 不满足统计前提（**不是正常**）。
* 汇总行永远同时给出「已分析条数」与「跳过条数」，避免把跳过读成无异常。

退出码：0 正常；1 传了 ``--strict`` 且存在 ANOMALY；2 参数错误；3 连接失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_cli as cli            # noqa: E402
import cc_db as db              # noqa: E402
import cc_prep                  # noqa: E402
from _anom import (             # noqa: E402
    ALL_METHODS, LEVEL_ANOMALY, LEVEL_OK, LEVEL_SKIP, LEVEL_WARN, MARK,
    default_methods, min_methods_hit, pick_methods, scan, verdict_line,
)

HEADERS = ["判定", "设备", "点位", "参数名", "样本", "命中方法",
           "偏离样本", "偏离率", "首个偏离时间", "命中明细", "说明"]


def _rows(results, only_anomaly: bool):
    order = {LEVEL_ANOMALY: 0, LEVEL_WARN: 1, LEVEL_OK: 2, LEVEL_SKIP: 3}
    rows = []
    for r in sorted(results, key=lambda x: (order.get(x["level"], 9),
                                            -(x.get("hitRatio") or 0),
                                            x["deviceId"], x["paramCode"])):
        lv = r["level"]
        if only_anomaly and lv not in (LEVEL_ANOMALY, LEVEL_WARN):
            continue
        ratio = r.get("hitRatio")
        hint = r.get("hint") or r.get("reason") or "—"
        if r.get("domainHint"):
            hint = f"{hint}；{r['domainHint']}"
        rows.append([
            f"{MARK[lv]} {lv}",
            r.get("deviceId") or "—",
            r.get("paramCode") or "—",
            cli.truncate(r.get("paramName") or "", 18),
            r.get("n") or r.get("rows") or 0,
            r.get("hitMethodCount") or 0,
            r.get("anomalySamples") or 0,
            cli.fmt_pct(ratio) if ratio is not None else "—",
            r.get("firstAnomalyTime") or "—",
            cli.truncate("，".join(r.get("hitMethods") or []) or "—", 34),
            cli.truncate(hint, 46),
        ])
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="多方法离群/突变扫描（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="判定 SKIP 表示不满足统计前提，**不等于正常**。")
    cli.add_window_args(ap)
    ap.add_argument("--device", action="append", metavar="ID",
                    help="设备号，可重复")
    ap.add_argument("--param", action="append", metavar="CODE",
                    help="点位参数码，可重复")
    ap.add_argument("--methods", metavar="LIST",
                    help=f"逗号分隔或 all；默认 {','.join(default_methods())}；"
                         f"可选 {','.join(ALL_METHODS)}")
    ap.add_argument("--min-hit", type=int, metavar="N",
                    help=f"判定异常所需命中的方法数，默认 {min_methods_hit()}")
    ap.add_argument("--only-anomaly", action="store_true",
                    help="只输出 ANOMALY / WARN")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构（含每种方法明细），忽略 --fmt")
    ap.add_argument("--strict", action="store_true",
                    help="存在 ANOMALY 时退出码 1（便于流水线拦断）")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        methods = pick_methods(args.methods)
    except ValueError as exc:
        cli.die(str(exc), 2)

    try:
        data = scan(devices=args.device, params=args.param,
                    start=args.start, stop=args.stop,
                    methods=methods, min_hit=args.min_hit)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                      # 连不上 / 认证失败
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    stats = data["stats"]
    w = data["window"]

    if args.full_json:
        cli.emit_object({"window": w, "methods": methods,
                         "minHit": args.min_hit or min_methods_hit(),
                         "stats": stats, "results": data["results"]})
        return 1 if (args.strict and stats["anomaly"]) else 0

    notes = [
        f"窗口：{w['start']} → {w['stop']}（UTC+8 展示）",
        f"方法：{'、'.join(methods)}；判定异常需命中 "
        f"{args.min_hit or min_methods_hit()} 种",
        f"统计：series {stats['series']} 条 / 已分析 {stats['analyzed']} 条 / "
        f"ANOMALY {stats['anomaly']} / WARN {stats['warn']} / "
        f"OK {stats['ok']} / SKIP {stats['skipped']}",
    ]
    if stats["skipReasons"]:
        notes.append("跳过原因：" + "，".join(
            f"{k} {v}" for k, v in sorted(stats["skipReasons"].items())))
    notes.append("数据准备：" + cc_prep.note(data.get("freeze") or {}))
    notes.append("结论：" + verdict_line(stats))
    notes.append("提醒：ANOMALY 只代表「统计上偏离自身分布」，压铸循环内参数本来"
                 "就随工序段变化，需结合工艺判断，不等于缺陷。")

    rows = _rows(data["results"], args.only_anomaly)
    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title="多方法离群扫描", notes=notes)

    if args.strict and stats["anomaly"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
