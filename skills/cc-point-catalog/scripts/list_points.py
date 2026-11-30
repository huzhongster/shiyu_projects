#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按多维条件筛选点位清单（完全离线，只读 dict/）。

典型用法
--------
    # 某设备的全部点位
    python3 list_points.py --device SP-YZ-JQ0443

    # 能做波动统计的点位（排除恒定/无效）
    python3 list_points.py --usable-only

    # 不能做统计的点位 + 原因
    python3 list_points.py --skip-only

    # 按物理量/语义筛（找所有压力点、所有累计量）
    python3 list_points.py --physical-quantity pressure
    python3 list_points.py --semantics cumulative

    # 关键词（paramCode / 属性名 / 含义 / 设备名）
    python3 list_points.py --search 压力

    # 全局一览（每设备该有多少点）
    python3 list_points.py --by-device
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_dict as cd                                              # noqa: E402
from cc_cli import (add_format_args, die, emit, fmt_num,          # noqa: E402
                    fmt_pct, note)

HEADERS = ["deviceId", "paramCode", "属性名(推测)", "dataType", "valueMode",
           "样本数", "去重", "min / mean / max", "单位", "可用性"]


def unit_label(p: Dict[str, Any]) -> str:
    u = cd.effective_unit(p)
    if u["confirmed"]:
        return str(u["value"])
    if u["candidate"]:
        return f"?{u['candidate']}"
    return "—"


def usability_label(p: Dict[str, Any]) -> str:
    g = cd.guard(p)
    return "OK" if not g["skip"] else f"SKIP({g['code']})"


def row_of(p: Dict[str, Any]) -> List[Any]:
    st = p.get("stats") or {}
    rng = " / ".join(fmt_num(st.get(k), 4) for k in ("min", "mean", "max"))
    return [
        p.get("deviceId"),
        p.get("paramCode"),
        p.get("propertyName"),
        p.get("dataType"),
        p.get("valueMode"),
        st.get("count"),
        st.get("distinct"),
        rng,
        unit_label(p),
        usability_label(p),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="list_points.py",
        description="按多维条件筛选点位清单（离线，只读 dict/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--device", metavar="ID", help="设备 deviceId / 中文名 / 工位号")
    ap.add_argument("--param", metavar="CODE", help="精确 paramCode")
    ap.add_argument("--search", metavar="KW", help="关键词（paramCode/属性名/含义/设备名）")
    ap.add_argument("--physical-quantity", metavar="Q",
                    help="物理量：pressure/velocity/duration/length/temperature/force …")
    ap.add_argument("--data-type", metavar="T", help="ANALOG / SWITCH")
    ap.add_argument("--value-mode", metavar="M",
                    help="periodic_3s / event_driven / constant_measurement / all_invalid …")
    ap.add_argument("--semantics", metavar="S", help="instant / setpoint / state / cumulative")
    ap.add_argument("--category", metavar="C", help="点位族前缀：PW/AT/RE/VI/FK/E/A …")
    ap.add_argument("--min-rows", type=int, default=0, help="最小样本数")
    ap.add_argument("--usable-only", action="store_true", help="只保留能进统计的点位")
    ap.add_argument("--skip-only", action="store_true", help="只保留需要跳过的点位")
    ap.add_argument("--by-device", action="store_true", help="改为按设备汇总")
    add_format_args(ap)
    args = ap.parse_args(argv)

    if args.usable_only and args.skip_only:
        die("--usable-only 与 --skip-only 互斥")

    device_id = None
    if args.device:
        d = cd.resolve_device(args.device)
        if d is None:
            die(f"找不到设备「{args.device}」。用 device_lookup.py 查看可用设备")
        device_id = d["deviceId"]

    pts = cd.find_points(
        keyword=args.search,
        device_id=device_id,
        param_code=args.param,
        physical_quantity=args.physical_quantity,
        data_type=args.data_type,
        value_mode=args.value_mode,
        semantics=args.semantics,
        category=args.category,
        min_rows=args.min_rows,
        usable_only=args.usable_only,
    )
    if args.skip_only:
        pts = [p for p in pts if cd.guard(p)["skip"]]

    if not pts:
        note("没有符合条件的点位")
        return 1

    notes = [
        "单位列：`值` 已确认 / `?值` 仅为候选（未确认，不得当单位用） / `—` 无候选",
        "可用性列：OK 可进统计；SKIP(code) 必须跳过，且**不得**据此宣称「无异常」",
    ]

    if args.by_device:
        rows = []
        for d in cd.all_devices():
            dp = [p for p in pts if p.get("deviceId") == d["deviceId"]]
            if not dp:
                continue
            usable = [p for p in dp if not cd.guard(p)["skip"]]
            rows.append([
                d["deviceId"], d.get("deviceName"), d.get("deviceKindName"),
                d.get("workstationCode"),
                len(dp), len(usable), len(dp) - len(usable),
                fmt_pct(len(dp) / len(pts)),
                (d.get("rowCount")),
            ])
        emit(rows, ["deviceId", "设备名", "类型", "工位", "点位数",
                    "可统计", "需跳过", "占筛选结果", "CSV行数"],
             fmt=args.fmt, out=args.out,
             title=f"按设备汇总（共 {len(pts)} 个点位）", notes=notes)
        return 0

    rows = [row_of(p) for p in sorted(pts, key=lambda x: (x.get("deviceId") or "",
                                                          x.get("paramCode") or ""))]
    usable_n = sum(1 for p in pts if not cd.guard(p)["skip"])
    notes.append(f"合计 {len(pts)} 个点位：可统计 {usable_n}，需跳过 {len(pts) - usable_n}")
    emit(rows, HEADERS, fmt=args.fmt, out=args.out,
         title=f"点位清单（{len(pts)} 项）", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
