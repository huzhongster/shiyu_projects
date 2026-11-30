# -*- coding: utf-8 -*-
"""焊接过程参数与焊后几何检测配对分析。

口径来源：``skills/fmg-mes-welding/SKILL.md``

* 焊接过程参数在 ``Pack_Welding``，几何检测在 ``Pack_WeldingTest``，靠
  ``BatteryPackCode + StationCode + Position`` 且 ``|Δt| ≤ 300s`` 配对；
* `WeldSunken_Min` 偏大 → 功率偏高/速度偏慢/保护气不足；`WeldOffset_Max` 偏大 → 寻址/夹具/离焦补偿；
* `TermZDev` 与 `WeldOffset_Max` 同向 → 极柱寻址根因，优先级高于参数调整。
"""
import argparse
import os
import statistics
import sys

_d = os.path.dirname(os.path.abspath(__file__))
while True:
    _p = os.path.join(_d, "skills", "_shared")
    if os.path.isdir(_p):
        sys.path.insert(0, _p)
        break
    _parent = os.path.dirname(_d)
    if _parent == _d:
        break
    _d = _parent

import skillkit as K  # noqa: E402

SKILL = "fmg-mes-welding"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("焊接参数漂移", "`trend --csv --window` 均值/极差越界", "重要", "校准设备并复核漂移期内的焊点质量，必要时加做破坏性抽检", "工艺", "24 小时内"),
    ("未配对焊缝（有焊接无测试）", "`pair` 命中只出现在一侧的条码", "重要", "补测或补记录；未配对的焊点不能判定合格", "工艺", "24 小时内"),
    ("参数与缺陷无关联", "`defects` 分析不显著", "提示", "转查材料 / 工装 / 人员，不要强行归因到焊接参数", "工艺", "记入周报"),
    ("寻址偏移", "`address` 报焊点坐标与程序不符", "重要", "校正工装坐标并做首件确认，偏移会造成虚焊", "设备", "24 小时内"),
]

PARAMS = ("WeldOuterPower", "WeldInnerPower", "WeldDefocus", "WeldSpeed",
          "WeldPressure", "WeldShieldGasFlow")

SQL_WELD = """
SELECT BatteryPackCode, StationCode, Position, WeldType,
       WeldOuterPower, WeldInnerPower, WeldDefocus, WeldDefocusComp,
       WeldSpeed, WeldFreq, WeldAmp, WeldPressure, WeldShieldGasFlow,
       WeldNum, Result, CreateTime
FROM Pack_Welding
WHERE CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""

SQL_TEST = """
SELECT BatteryPackCode, StationCode, Position,
       WeldLength_Min, WeldWidth_Min, WeldSunken_Min, WeldBulge_Max,
       WeldOffset_Max, Result, CreateTime
FROM Pack_WeldingTest
WHERE CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""


def _pair(weld_rows, test_rows, window):
    from datetime import timedelta
    index = {}
    for row in test_rows:
        key = tuple(str(K.field(row, name, default="")).strip()
                    for name in ("BatteryPackCode", "StationCode", "Position"))
        stamp = K.parse_dt(K.field(row, "CreateTime", "TestTime"))
        if stamp:
            index.setdefault(key, []).append((stamp, row))
    pairs = []
    unpaired = 0
    for row in weld_rows:
        key = tuple(str(K.field(row, name, default="")).strip()
                    for name in ("BatteryPackCode", "StationCode", "Position"))
        stamp = K.parse_dt(K.field(row, "CreateTime", "StartTime"))
        candidates = index.get(key) or []
        best = None
        for test_stamp, test_row in candidates:
            if not stamp:
                best = (test_stamp, test_row)
                break
            delta = abs((test_stamp - stamp).total_seconds())
            if delta <= window and (best is None or delta < best[0]):
                best = (delta, test_row)
        if best is None:
            unpaired += 1
        else:
            pairs.append((row, best[1]))
    return pairs, unpaired


def cmd_trend(args):
    rows = K.read_rows(args.csv)
    stamp_col = K.column(rows, "CreateTime", "StartTime")
    window = args.window * 3600
    result_col = None
    try:
        result_col = K.column(rows, "Result")
    except SystemExit:
        result_col = None
    buckets = {}
    for row in rows:
        stamp = K.parse_dt(K.field(row, stamp_col))
        if not stamp:
            continue
        key = int(stamp.timestamp() // window)
        bucket = buckets.setdefault(key, {"start": stamp, "rows": []})
        if stamp < bucket["start"]:
            bucket["start"] = stamp
        bucket["rows"].append(row)
    table = []
    for key in sorted(buckets):
        bucket = buckets[key]
        items = bucket["rows"]
        values = K.nums(items, "WeldOuterPower")
        gas = K.nums(items, "WeldShieldGasFlow")
        speed = K.nums(items, "WeldSpeed")
        ng = 0
        if result_col:
            ng = sum(1 for item in items if str(K.field(item, result_col, default="")).strip() == "2")
        table.append([
            bucket["start"].strftime("%m-%d %H:%M"),
            str(len(items)),
            K.fmt(statistics.fmean(values)) if values else "-",
            K.fmt(statistics.stdev(values)) if len(values) > 1 else "-",
            K.fmt(statistics.fmean(gas)) if gas else "-",
            K.fmt(statistics.fmean(speed)) if speed else "-",
            str(ng),
        ])
    print(f"# 焊接参数趋势（每 {args.window} 小时一档）")
    print()
    print(K.md(table, ["时段", "条数", "外功率均值", "外功率σ", "保护气均值", "焊速均值", "NG"]))
    print()
    print("> 参数均值与 σ 同步抬升的时间窗，重点看该窗内的换型/换程序/换气记录。")
    return 0


def cmd_pair(args):
    weld_rows = K.read_rows(args.weld_csv)
    test_rows = K.read_rows(args.test_csv)
    pairs, unpaired = _pair(weld_rows, test_rows, args.window)
    total = len(weld_rows)
    print("# 焊接参数 ↔ 几何检测 配对")
    print()
    print(K.md([
        ["焊接记录", str(total)],
        ["几何检测记录", str(len(test_rows))],
        ["成功配对", str(len(pairs))],
        ["未配对", f"{unpaired}（{K.pct(unpaired, total)}）"],
        ["配对窗口", f"{args.window} 秒"],
    ], ["指标", "值"]))
    if pairs and args.show:
        table = []
        for weld, test in pairs[:20]:
            table.append([
                str(K.field(weld, "BatteryPackCode", default="-")),
                str(K.field(weld, "Position", default="-")),
                K.fmt(K.as_float(K.field(weld, "WeldOuterPower"))),
                K.fmt(K.as_float(K.field(weld, "WeldShieldGasFlow"))),
                K.fmt(K.as_float(K.field(test, "WeldSunken_Min")), 3),
                K.fmt(K.as_float(K.field(test, "WeldOffset_Max")), 3),
            ])
        print()
        print(K.md(table, ["电池包", "位置", "外功率", "保护气", "凹陷", "偏移"]))
    print()
    print("> 未配对比例过高说明两侧时间戳口径不一致或窗口设置不合理（过大掩盖、过小漏配）。")
    return 0


def cmd_defects(args):
    weld_rows = K.read_rows(args.weld_csv)
    test_rows = K.read_rows(args.test_csv)
    pairs, unpaired = _pair(weld_rows, test_rows, args.window)
    if not pairs:
        print("没有配对成功的数据，先跑 `pair` 看配对率。")
        return 0
    table = []
    for param in PARAMS:
        ng_values, ok_values = [], []
        for weld, test in pairs:
            value = K.as_float(K.field(weld, param))
            if value is None:
                continue
            if str(K.field(test, "Result", default="")).strip() == "2":
                ng_values.append(value)
            else:
                ok_values.append(value)
        if not ng_values or not ok_values:
            continue
        diff = statistics.fmean(ng_values) - statistics.fmean(ok_values)
        table.append([param, str(len(ng_values)), K.fmt(statistics.fmean(ng_values), 3),
                      str(len(ok_values)), K.fmt(statistics.fmean(ok_values), 3),
                      K.fmt(diff, 3),
                      "NG 偏高" if diff > 0 else "NG 偏低"])
    print("# 缺陷 vs 正常：参数均值对照")
    print()
    print(K.md(table, ["参数", "NG n", "NG 均值", "OK n", "OK 均值", "差值", "方向"]) if table
          else "配对数不足，无法对照。")
    print()
    print("## 缺陷映射提示")
    print()
    print("| 几何缺陷 | 常见参数方向 |")
    print("|---|---|")
    print("| `WeldSunken_Min` 偏大 | 功率偏高、速度偏慢、保护气不足 |")
    print("| `WeldBulge_Max` 偏大 | 功率/压力偏高、频率不匹配 |")
    print("| `WeldOffset_Max` 偏大 | `TermZDev`/夹具/`WeldDefocusComp` |")
    print("| `WeldWidth_Min` 偏小 | 功率偏低、速度偏快、离焦 |")
    print("| `WeldLength_Min` 偏小 | `WeldNum`/焊接路径 |")
    print()
    print(f"> 本次配对 {len(pairs)} 对，未配对 {unpaired} 条。")
    return 0


def cmd_address(args):
    addr_rows = K.read_rows(args.addr_csv)
    test_rows = K.read_rows(args.test_csv)
    dev = {}
    for row in addr_rows:
        pack = str(K.field(row, "BatteryPackCode", default="")).strip()
        value = K.as_float(K.field(row, "TermZDev"))
        if pack and value is not None:
            dev[pack] = value
    offset = {}
    for row in test_rows:
        pack = str(K.field(row, "BatteryPackCode", default="")).strip()
        value = K.as_float(K.field(row, "WeldOffset_Max"))
        if pack and value is not None:
            offset[pack] = max(offset.get(pack, value), value)
    common = sorted(set(dev) & set(offset))
    if len(common) < 3:
        print(f"共同电池包只有 {len(common)} 个，样本不足以判断同向性。")
        return 0
    median_dev = statistics.median([dev[p] for p in common])
    median_offset = statistics.median([offset[p] for p in common])
    both_high = sum(1 for p in common if dev[p] > median_dev and offset[p] > median_offset)
    both_low = sum(1 for p in common if dev[p] <= median_dev and offset[p] <= median_offset)
    same = both_high + both_low
    print("# 极柱寻址 vs 焊接偏移 同向性")
    print()
    print(K.md([
        ["共同电池包", str(len(common))],
        ["TermZDev 中位", K.fmt(median_dev, 4)],
        ["WeldOffset_Max 中位", K.fmt(median_offset, 4)],
        ["同向包数", f"{same}（{K.pct(same, len(common))}）"],
    ], ["指标", "值"]))
    print()
    if same / len(common) >= 0.7:
        print("结论：**同向显著** → 优先查极柱寻址（`Pack_PoleAddressing`），而不是调焊接参数。")
    else:
        print("结论：同向性不明显 → 寻址不是主因，回到参数/夹具方向排查。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "weld"):
        K.sql_block("焊接过程参数", SQL_WELD)
    if args.pack in ("all", "test"):
        K.sql_block("焊接几何检测", SQL_TEST, ["与过程参数按包+工位+位置且 |Δt| ≤ 300s 配对。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="welding", description="焊接参数与几何检测配对分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("trend", help="按时间窗看参数趋势与 NG")
    p.add_argument("--csv", required=True)
    p.add_argument("--window", type=float, default=2, help="时间窗小时数，默认 2")
    p.set_defaults(func=cmd_trend)

    p = sub.add_parser("pair", help="过程参数与几何检测配对率")
    p.add_argument("--weld-csv", dest="weld_csv", required=True)
    p.add_argument("--test-csv", dest="test_csv", required=True)
    p.add_argument("--window", type=int, default=300, help="配对时间窗（秒），默认 300")
    p.add_argument("--show", action="store_true", help="附前 20 对明细")
    p.set_defaults(func=cmd_pair)

    p = sub.add_parser("defects", help="NG 组 vs OK 组参数均值对照")
    p.add_argument("--weld-csv", dest="weld_csv", required=True)
    p.add_argument("--test-csv", dest="test_csv", required=True)
    p.add_argument("--window", type=int, default=300)
    p.set_defaults(func=cmd_defects)

    p = sub.add_parser("address", help="极柱寻址与焊接偏移的同向性")
    p.add_argument("--addr-csv", dest="addr_csv", required=True)
    p.add_argument("--test-csv", dest="test_csv", required=True)
    p.set_defaults(func=cmd_address)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "把 `Pack_Welding` 的过程参数与 `Pack_WeldingTest` 的几何检测配对，"
            "定位缺陷对应的参数漂移，并前置判断极柱寻址/清洗是否才是根因。",
            [
                ("trend --csv welding.csv --window 2", "参数趋势与 NG 叠加", "离线"),
                ("pair --weld-csv w.csv --test-csv t.csv [--window 300]", "配对率", "离线"),
                ("defects --weld-csv w.csv --test-csv t.csv", "NG vs OK 参数均值对照", "离线"),
                ("address --addr-csv a.csv --test-csv t.csv", "寻址同向性", "离线"),
                ("sql [--pack weld|test]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_Welding", "Pack_WeldingTest", "Pack_PoleAddressing", "Pack_PoleCleaning"],
            notes=["两张表注释都叫「焊接数据」，靠 `Clean*` 列区分清洗表。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
