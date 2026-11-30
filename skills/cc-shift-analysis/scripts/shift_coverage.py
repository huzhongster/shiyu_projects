#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""班次覆盖率体检：每个班次实例到底有多少可用数据。

为什么单独做一个脚本
--------------------
「A 班和 B 班有没有差别」这个问题在被问出来之前，先得回答「B 班到底有没有
数据」。2026-08-01 的实测答案是：``B@07-31 20:00`` 整段 8 小时全部落在采集
冻结前缀里，可用样本 **0**；``A@08-01 08:00`` 前 2 小时同样没数据。不做这一步
直接对比，就会拿「A 班中午 vs B 班深夜」当成「白班 vs 夜班」。

用法示例
--------
    python3 shift_coverage.py --fmt table
    python3 shift_coverage.py --param PW_V_CF --fmt table
    python3 shift_coverage.py --full-json

退出码：0 正常；2 参数错误/不变量 FAIL；3 取数失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _shift as sh             # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_cli as cli            # noqa: E402

HEADERS = ["班次实例", "班别", "窗口覆盖率", "分析窗口", "时长",
           "期望样本", "实际样本", "样本覆盖率", "首个样本", "末个样本", "断档"]


def _interval_sec(device: str, param: str, pairs) -> float:
    p = cd.get_point(device, param) or {}
    ms = ((p.get("stats") or {}).get("intervalP50Ms"))
    if isinstance(ms, (int, float)) and ms > 0:
        return float(ms) / 1000.0
    s = sh.stats_of(pairs)
    return float(s.get("intervalP50Sec") or 60.0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="班次覆盖率体检（每个实例有多少可用样本，只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="覆盖率不足的实例不参与 A/B 对比，理由会写在表里。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sh.cycle_param()} 的设备")
    ap.add_argument("--param", metavar="CODE",
                    help=f"检查哪个点位，默认 {sh.cycle_param()}")
    ap.add_argument("--guard", type=int, metavar="MIN",
                    help=f"班次边界前后排除的分钟数，默认 {sh.guard_min()}")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀（会让被冻结的时段「看起来有数据」）")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="冻结裁剪后的解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        sh.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    param = (args.param or sh.cycle_param()).upper()
    try:
        dev = sh.pick_device(args.device)
        device = dev["deviceId"]
        if not cd.get_point(device, param):
            cli.die(f"设备 {device} 上没有点位 {param}", 2)
        series, info = sh.load(device, args.start, args.stop, params=[param],
                              trim_freeze=not args.no_trim_freeze,
                              warmup=args.warmup)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                            # noqa: BLE001
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    pairs = series.get((device, param)) or []
    e0 = info.get("rawFirstMs")
    e1 = info.get("rawLastMs")
    if not e0 or not e1:
        cli.die(f"{device} 的 {param} 在窗口内没有任何读数", 3)

    insts = sh.instances(e0, e1, guard=args.guard)
    cap = sh.cap_of(pairs) if param == sh.cycle_param() else None
    rows_stats = sh.per_instance({(device, param): pairs}, insts, cycle_cap=cap)
    by_key = {r["instanceKey"]: r for r in rows_stats}

    gap_th = _interval_sec(device, param, pairs) * 3.0
    rows = []
    detail = []
    for i in insts:
        st = by_key.get(i["key"]) or {}
        win = max(0.0, (i["anaEndMs"] - i["anaStartMs"]) / 1000.0)
        interval = _interval_sec(device, param, pairs)
        expected = win / interval if interval else None
        n = st.get("n") or 0
        # 断档：分析窗口内间隔 > 3×名义间隔 的次数（按原始读数算）
        inside = sorted(ts for ts, _ in pairs
                        if i["anaStartMs"] <= ts < i["anaEndMs"])
        breaks = sum(1 for a, b in zip(inside, inside[1:])
                     if (b - a) / 1000.0 > gap_th)
        usable = (i["coverage"] >= sh.min_coverage()
                  and n >= sh.min_samples()
                  and (st.get("dataCoverage") or 0) >= 0.5)
        detail.append({"instance": i, "stats": st, "expected": expected,
                       "breaks": breaks, "usable": usable,
                       "intervalSec": interval})
        rows.append([
            i["key"], i["name"], cli.fmt_pct(i["coverage"], 0),
            f"{sh.tf(i['anaStartMs'])} → {sh.tf(i['anaEndMs'])}",
            sh.dur(win),
            f"{expected:.0f}" if expected else "—",
            n,
            cli.fmt_pct((n / expected) if expected else None, 0),
            sh.tf(st["firstMs"]) if st.get("firstMs") else "—",
            sh.tf(st["lastMs"]) if st.get("lastMs") else "—",
            breaks,
        ])

    if args.full_json:
        cli.emit_object({
            "device": device, "param": param,
            "prepare": info,
            "guardMin": args.guard if args.guard is not None else sh.guard_min(),
            "gate": {"minCoverage": sh.min_coverage(),
                     "minSamples": sh.min_samples()},
            "instances": [{**d["instance"], "stats": d["stats"],
                           "expected": d["expected"], "breaks": d["breaks"],
                           "usable": d["usable"],
                           "intervalSec": d["intervalSec"]}
                          for d in detail],
        })
        return 0

    usable_keys = [d["instance"]["key"] for d in detail if d["usable"]]
    dead = [d["instance"]["key"] for d in detail
            if not d["usable"] and (d["stats"].get("n") or 0) == 0]
    nominal = _interval_sec(device, param, pairs)
    actual = sh.stats_of(pairs).get("intervalP50Sec")
    notes = [
        "数据准备：" + sh.prep_note(info),
        f"点位：{device} / {param}；名义采样间隔 {cli.fmt_num(nominal, 3)} s，"
        f"实际中位间隔 {cli.fmt_num(actual, 3)} s，"
        f"断档判据 > {cli.fmt_num(gap_th, 3)} s。",
        "期望样本 = 分析窗口时长 / 名义间隔；分析窗口已排除班次边界前后 "
        f"{args.guard if args.guard is not None else sh.guard_min()} 分钟。"
        "「样本达成率」按名义间隔算，实际上报比名义更密时会超过 100%，"
        "那不代表多算，只代表名义间隔偏保守。",
        ("可用实例：" + "、".join(usable_keys)) if usable_keys
        else "没有任何实例达到可用标准（覆盖率与样本量）。",
        ("完全没有样本的实例：" + "、".join(dead)
         + ("——该实例整段落在采集冻结前缀内，不是设备停机。" if len(dead) == 1
            else "——这些实例整段落在采集冻结前缀内，不是设备停机。"))
        if dead else "所有实例都有样本。",
        f"可用判据：窗口覆盖率 ≥ {sh.min_coverage():.0%}、样本 ≥ "
        f"{sh.min_samples()}、实例内数据覆盖 ≥ 50%。",
    ]

    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"班次覆盖率体检（{device} / {param}）", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
