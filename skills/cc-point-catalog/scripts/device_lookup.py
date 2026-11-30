#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查设备档案：基本信息 + 点位族分布 + 产线拓扑位置（完全离线）。

用法
----
    python3 device_lookup.py                      # 列出全部设备
    python3 device_lookup.py --device SP-YZ-JQ0443
    python3 device_lookup.py --device 压铸机        # 中文名/工位号都行
    python3 device_lookup.py --topology           # 只看产线拓扑
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_dict as cd                                              # noqa: E402
from cc_cli import (add_format_args, cell, die, emit, emit_object,  # noqa: E402
                    fmt_pct, note)


def family_of(param_code: str) -> str:
    """PW_T_CYC → PW；RE_S_I_A → RE；A_AXIS_LOAD → A；D0004144 → D（数字族单独归 OTHER）。"""
    pre = str(param_code or "").split("_")[0]
    if pre and pre.isalpha() and 1 <= len(pre) <= 3:
        return pre
    if pre and pre[0].isalpha():
        return pre[0]
    return "OTHER"


def topology() -> List[List[Any]]:
    """按工位号排序输出产线拓扑。"""
    devs = sorted(cd.all_devices(), key=lambda d: str(d.get("workstationCode") or "ZZZ"))
    rows = []
    for d in devs:
        rows.append([
            d.get("workstationCode"),
            d.get("deviceId"),
            d.get("deviceName"),
            d.get("deviceKindName"),
            d.get("vendor"),
            d.get("pointCount"),
            d.get("rowCount"),
            fmt_pct(d.get("rowShare")),
        ])
    return rows


TOPOLOGY_HEADERS = ["工位", "deviceId", "设备名", "类型", "厂商",
                    "点位数", "CSV行数", "行数占比"]


def device_profile(d: Dict[str, Any]) -> Dict[str, Any]:
    dev_id = d["deviceId"]
    pts = cd.points_of_device(dev_id)
    fam = Counter(family_of(p.get("paramCode")) for p in pts)
    modes = Counter(p.get("valueMode") for p in pts)
    usable = [p for p in pts if not cd.guard(p)["skip"]]
    skipped = [p for p in pts if cd.guard(p)["skip"]]
    return {
        "identity": {
            "deviceId": dev_id,
            "deviceName": d.get("deviceName"),
            "deviceKind": f"{d.get('deviceKind')} / {d.get('deviceKindName')}",
            "vendor": d.get("vendor"),
            "workstationCode": d.get("workstationCode"),
            "lineCode": d.get("lineCode"),
            "workshop": d.get("workshop"),
            "tsdbSeries": d.get("tsdbSeries"),
        },
        "dataVolume": {
            "pointCount": d.get("pointCount"),
            "csvRowCount": d.get("rowCount"),
            "rowShare": fmt_pct(d.get("rowShare")),
            "paramCodesInDict": len(pts),
        },
        "families": " / ".join(f"{k}×{v}" for k, v in fam.most_common()),
        "valueModes": " / ".join(f"{k}×{v}" for k, v in modes.most_common()),
        "usable": {
            "count": len(usable),
            "points": [p["paramCode"] for p in usable],
        },
        "skipped": {
            "count": len(skipped),
            "detail": {p["paramCode"]: cd.guard(p)["code"] for p in skipped},
        },
        "storage": {
            "bucket": (d.get("influxdb") or {}).get("bucket"),
            "measurement": (d.get("influxdb") or {}).get("measurement"),
            "seriesFilter": (d.get("influxdb") or {}).get("seriesFilter"),
            "fluxQuery": (d.get("influxdb") or {}).get("fluxQuery"),
        },
        "mqtt": d.get("mqtt") or {},
        "note": d.get("note"),
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="device_lookup.py",
        description="查设备档案与产线拓扑（离线，只读 dict/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--device", metavar="ID", help="deviceId / 中文名 / 工位号")
    ap.add_argument("--topology", action="store_true", help="输出产线拓扑（按工位排序）")
    add_format_args(ap)
    args = ap.parse_args(argv)

    line = cd.line_info()

    if args.topology or not args.device:
        if args.device is None and not args.topology:
            note("未给 --device，默认列出全部设备（等同 --topology）；"
                 "传 --device <ID> 可看单台详情")
        shifts = cd.shift_windows()
        notes = [f"产线：{line.get('lineName')}（{line.get('lineCode')}）"
                 f"，时区 {line.get('timezone')}"]
        if shifts:
            notes.append("班次：" + "；".join(
                f"{k} {v.get('start')}–{v.get('end')} {v.get('name')}"
                for k, v in shifts.items() if isinstance(v, dict)))
        emit(topology(), TOPOLOGY_HEADERS, fmt=args.fmt, out=args.out,
             title=f"产线拓扑（{len(cd.all_devices())} 台设备）", notes=notes)
        return 0

    d = cd.resolve_device(args.device)
    if d is None:
        die(f"找不到设备「{args.device}」。可用 deviceId："
            + ", ".join(x["deviceId"] for x in cd.all_devices()))

    prof = device_profile(d)

    if args.fmt == "json":
        emit_object(prof, fmt="json", out=args.out)
        return 0

    rows: List[List[Any]] = []

    def add(sec: str, k: str, v: Any) -> None:
        rows.append([sec, k, v])

    for k, v in prof["identity"].items():
        add("身份", k, v)
    for k, v in prof["dataVolume"].items():
        add("数据量", k, v)
    add("点位", "点位族分布", prof["families"])
    add("点位", "采样模式分布", prof["valueModes"])
    add("点位", f"可统计点位（{prof['usable']['count']}）", prof["usable"]["points"])
    add("点位", f"需跳过点位（{prof['skipped']['count']}）",
        "; ".join(f"{k}={v}" for k, v in prof["skipped"]["detail"].items()))
    for k, v in prof["storage"].items():
        add("存储", k, v)
    if prof["mqtt"]:
        for k, v in prof["mqtt"].items():
            add("MQTT", k, v)
    if prof["note"]:
        add("备注", "note", prof["note"])

    notes = [
        f"产线：{line.get('lineCode')} / {line.get('lineName')}",
        "「需跳过」= 恒定/无效/开关量，不得用于波动类结论",
    ]
    emit(rows, ["分区", "字段", "值"], fmt=args.fmt, out=args.out,
         title=f"{prof['identity']['deviceId']} — {prof['identity']['deviceName']}",
         notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
