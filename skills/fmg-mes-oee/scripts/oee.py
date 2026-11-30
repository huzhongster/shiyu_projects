# -*- coding: utf-8 -*-
"""OEE / 节拍 / 产能分析。

口径来源：``skills/fmg-mes-oee/SKILL.md``

* 节拍只取 ``Pack_RouteProcessLifeCycle.StepLevel = 0`` 的工步，指标用 ``CycleSeconds``，
  不要用 ``EndTime - StartTime`` 重算；
* 瓶颈工站的有效节拍 = 平均节拍 / 并联工位数；
* ``Pack_EquipmentAlarmLog`` 当前真实库为 0 行；完整 OEE 以 ``services/oee_service.py``
  为准（报警表为空时用工序间隔推断 + 30 天 P5 理想节拍），本脚本只做离线节拍/
  状态估算；
* UPH 用首末包跨度估价时会低估（班中停机无法还原），结论要注明。
"""
import argparse
import os
import sys
from datetime import datetime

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

SKILL = "fmg-mes-oee"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("节拍为 0 或负数", "`ct` 出现 0 / 负值", "重要", "1) 该站节拍整体剔除，不计入瓶颈判断；2) 查时钟与状态表配对", "IT", "24 小时内"),
    ("P95 与均值背离", "`bottleneck` 中 P95 远高于均值", "重要", "以 P95 定瓶颈并据此排产，均值只用于趋势", "工艺", "24 小时内"),
    ("瓶颈不唯一（两站接近）", "`bottleneck` 前两名差距小于 3%", "提示", "记录并观察，按波动情况轮流优化，不要只盯一个站", "工艺", "记入周报"),
    ("状态时长溢出（单条超过 24 小时）", "`availability` 命中超长状态", "提示", "多为忘关状态导致的脏数据，清理后重算 OEE", "数据管理员", "记入周报"),
    ("UPH 与 CT 不匹配", "`uph` 结果与理论 3600/CT 偏差超过 10%", "提示", "核对口径是否含换型 / 停机，再判断是否需要改进", "工艺", "记入周报"),
]

SQL_CT = """
SELECT StationCode, StepKey, StepLevel, CycleSeconds, Result, AttemptNo, StartTime, EndTime
FROM Pack_RouteProcessLifeCycle
WHERE IsDeleted = 0
  AND StepLevel = 0
  AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01';
"""

SQL_UPH = """
SELECT BatteryPackCode, PackStatus, StartTime, EndTime, CurrentStationCode
FROM Pack_BatteryPackInfo
WHERE PackStatus = 1
  AND EndTime >= '2026-10-01' AND EndTime < '2026-12-01';
"""

SQL_STATUS = """
SELECT EquipmentCode, EquipmentStatus, OnlineMode, IsAuto, CreateTime
FROM Pack_EquipmentStatus
WHERE CreateTime >= '2026-10-01'
ORDER BY EquipmentCode, CreateTime;
"""


def _filter_leaf(rows):
    """只保留 StepLevel = 0（缺列时不滤）。"""
    try:
        col = K.column(rows, "StepLevel")
    except SystemExit:
        return rows
    return [r for r in rows if str(K.field(r, col, default="0")).strip() in {"0", "0.0", ""}]


def cmd_ct(args):
    rows = _filter_leaf(K.read_rows(args.csv))
    station_col = K.column(rows, "StationCode")
    cycle_col = K.column(rows, "CycleSeconds", "CycleSecond", "CT")
    groups = {}
    for row in rows:
        value = K.as_float(K.field(row, cycle_col))
        if value is None or value <= 0:
            continue
        groups.setdefault(str(K.field(row, station_col, default="(空)")).strip(), []).append(value)
    table = []
    for station, values in groups.items():
        if len(values) < args.min_n:
            continue
        stats = K.meslib().ct_stats(values)
        table.append([station, str(stats["n"]), K.fmt(stats["mean"], 1), K.fmt(stats["median"], 1),
                      K.fmt(stats["p95"], 1), K.fmt(stats["max"], 1)])
    table.sort(key=lambda r: -float(r[4]))
    print("# 工站节拍（按 P95 降序）")
    print()
    print(K.md(table, ["工站", "n", "均值(s)", "中位(s)", "P95(s)", "最大(s)"]) if table
          else f"没有工站的样本量达到 {args.min_n}。")
    print()
    print("> P95 才反映排队与卡顿；只看均值会被少数超长节拍摊平。")
    return 0


def cmd_bottleneck(args):
    rows = _filter_leaf(K.read_rows(args.csv))
    station_col = K.column(rows, "StationCode")
    cycle_col = K.column(rows, "CycleSeconds", "CycleSecond", "CT")
    groups = {}
    for row in rows:
        value = K.as_float(K.field(row, cycle_col))
        if value is None or value <= 0:
            continue
        groups.setdefault(str(K.field(row, station_col, default="(空)")).strip(), []).append(value)
    table = []
    for station, values in groups.items():
        stats = K.meslib().ct_stats(values)
        effective = stats["mean"] / max(args.parallel, 1)
        table.append([station, str(stats["n"]), K.fmt(stats["mean"], 1),
                      str(args.parallel), K.fmt(effective, 1)])
    table.sort(key=lambda r: -float(r[4]))
    print(f"# 瓶颈排行（每个工站按 {args.parallel} 台并联折算）")
    print()
    print(K.md(table, ["工站", "n", "平均节拍(s)", "并联数", "有效节拍(s)"]) if table else "（无数据）")
    if table:
        print()
        print(f"瓶颈工站：**{table[0][0]}**，有效节拍 {table[0][4]} 秒 → 理论 UPH ≈ "
              f"{3600 / float(table[0][4]):.1f}（未考虑可用率与良率）。")
    return 0


def cmd_uph(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, "BatteryPackCode")
    end_col = K.column(rows, "EndTime", "FinishTime")
    stamps = [K.parse_dt(K.field(r, end_col)) for r in rows]
    stamps = sorted(s for s in stamps if s)
    print("# 下线 UPH（首末包跨度估价）")
    print()
    if len(stamps) < 2:
        print("有效时间戳不足 2 条，无法估算 UPH。")
        return 0
    span_hours = (stamps[-1] - stamps[0]).total_seconds() / 3600
    packs = len({str(K.field(r, code_col, default="")).strip() for r in rows})
    table = [
        ["下线包数", str(packs)],
        ["首包时间", stamps[0].strftime("%Y-%m-%d %H:%M:%S")],
        ["末包时间", stamps[-1].strftime("%Y-%m-%d %H:%M:%S")],
        ["跨度（小时）", K.fmt(span_hours, 2)],
        ["UPH", K.fmt(packs / span_hours, 1) if span_hours else "-"],
    ]
    print(K.md(table, ["指标", "值"]))
    print()
    print("> 跨度法把班中停机一起算成产能，结果偏低估；需要准确值要叠加可用率。")
    return 0


def cmd_availability(args):
    rows = K.read_rows(args.csv)
    eq_col = K.column(rows, "EquipmentCode")
    status_col = K.column(rows, "EquipmentStatus")
    time_col = K.column(rows, "CreateTime", "ModifyTime")
    groups = {}
    for row in rows:
        stamp = K.parse_dt(K.field(row, time_col))
        if not stamp:
            continue
        groups.setdefault(str(K.field(row, eq_col, default="(空)")).strip(), []).append(
            (stamp, str(K.field(row, status_col, default="(空)")).strip()))
    table = []
    for equipment, items in groups.items():
        items.sort(key=lambda x: x[0])
        durations = {}
        for index in range(len(items) - 1):
            span = (items[index + 1][0] - items[index][0]).total_seconds()
            if span < 0:
                continue
            durations[items[index][1]] = durations.get(items[index][1], 0) + span
        total = sum(durations.values())
        if not total:
            continue
        running = durations.get("1", 0)
        table.append([equipment, K.fmt(total / 3600, 2),
                      K.fmt(running / 3600, 2), K.pct(running, total),
                      str(len(items))])
    table.sort(key=lambda r: float(r[3].rstrip("%") or 0))
    print("# 设备可用率（状态变更时长法估算）")
    print()
    print(K.md(table, ["设备", "统计时长(h)", "运行时长(h)", "运行占比", "状态变更次数"]) if table
          else "（无可用数据）")
    print()
    print("> 这是估算值：只统计首末状态变更之间，且需要 `EquipmentStatus = 1` 确实代表运行。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "ct", "bottleneck"):
        K.sql_block("工步节拍取数", SQL_CT, ["`StepLevel = 0` 才是叶子工步，父工步会把子工步时长重复累加。"])
    if args.pack in ("all", "uph"):
        K.sql_block("下线包取数", SQL_UPH, ["`PackStatus = 1` 代表已完成。"])
    if args.pack in ("all", "availability"):
        K.sql_block("设备状态取数", SQL_STATUS, ["报警表当前 0 行；OEE 服务用工序间隔推断，本 SQL 仅用于状态变更估算。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="oee", description="OEE / 节拍 / 产能分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("ct", help="工站节拍分布（P95 排行）")
    p.add_argument("--csv", required=True)
    p.add_argument("--min-n", dest="min_n", type=int, default=10)
    p.set_defaults(func=cmd_ct)

    p = sub.add_parser("bottleneck", help="瓶颈工站排行（按并联数折算）")
    p.add_argument("--csv", required=True)
    p.add_argument("--parallel", type=int, default=1, help="并联工位数，默认 1")
    p.set_defaults(func=cmd_bottleneck)

    p = sub.add_parser("uph", help="下线 UPH（首末包跨度）")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_uph)

    p = sub.add_parser("availability", help="设备可用率（状态变更估算）")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_availability)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "用工步级事实表算工站节拍分布与瓶颈，用包主档估 UPH，用设备状态变更估可用率，"
            "并把产能缺口拆成可用率/性能/良率三段。",
            [
                ("ct --csv lifecycle.csv", "工站节拍 P95 排行", "离线"),
                ("bottleneck --csv lifecycle.csv --parallel 2", "瓶颈排行", "离线"),
                ("uph --csv packs.csv", "下线 UPH", "离线"),
                ("availability --csv status.csv", "可用率估算", "离线"),
                ("sql [--pack ct|uph|availability]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_RouteProcessLifeCycle", "Pack_StationCrossInfo",
                    "Pack_BatteryPackInfo", "Pack_EquipmentStatus", "Pack_StationParam"],
            notes=["报警表 Pack_EquipmentAlarmLog 当前 0 行；完整 OEE 由服务层用工序间隔推断 + 30 天 P5 节拍计算。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
