# -*- coding: utf-8 -*-
"""工艺路线与参数配置检查。

口径来源：``skills/fmg-mes-route-config/SKILL.md``

* 工艺参数有「工序级」和「工站级」两套上下限，两套不一致时实际生效的是工站级；
* `Min > Max`、`Lower > Upper` 是最常见的配置错误，会让所有值都判 NG；
* `TightenPosition` 的数量必须 ≥ `ScrewBoltNo`，否则有螺栓没有扭矩判定依据；
* 参数「配了但从来没被采集」= `Module_ProcessDataCollection` 里没有该 `ParamCode`。
"""
import argparse
import os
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

SKILL = "fmg-mes-route-config"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("限值倒挂（LSL > USL）", "`limits` 报倒挂", "阻断", "该站判定全错：立即修正限值并重算已过站批次", "工艺", "立即"),
    ("点位数少于螺栓数", "`positions` 点位数 < 工艺要求", "重要", "补点位配置，未补前该站不得放行（会漏锁）", "工艺", "24 小时内"),
    ("NG 出站不存在", "`ng-out` 指向的工站不在路线里", "重要", "补路线或改出口，NG 包会卡在系统里", "工艺", "24 小时内"),
    ("路线版本漂移", "`drift` 显示产线实际版本 ≠ 字典", "提示", "同步版本号；跨版本追溯结论要标注「推断」", "数据管理员", "记入周报"),
    ("参数从未采集", "`coverage` 某点位无任何数据", "重要", "查采集配置与设备接口，无数据不得声称「已控制」", "设备 + IT", "24 小时内"),
]

SQL_LIMITS = """
SELECT ID AS Id, RouteID AS RouteCode, ProcessCode, Location AS StationCode,
       ParamterMapCode AS ParamCode,
       LowerControlLimit AS LowerLimit, UpperControlLimit AS UpperLimit,
       LowerControlLimit AS ProcessLowerLimit, UpperControlLimit AS ProcessUpperLimit,
       CASE WHEN IsDeleted = 0 THEN 1 ELSE 0 END AS IsEnabled
FROM Pack_RouteProcessParameter
WHERE IsDeleted = 0;
"""

SQL_POSITION = """
SELECT ID AS Id, RouteID AS RouteCode, RouteProcessID AS StationCode,
       Sort AS ScrewBoltNo, Program AS TightenPosition,
       CASE WHEN IsDeleted = 0 THEN 1 ELSE 0 END AS IsEnabled
FROM Pack_RouteProcessTightenPosition
WHERE IsDeleted = 0;
"""


def cmd_limits(args):
    rows = K.read_rows(args.csv)
    param_col = None
    for name in ("ParamCode", "ParamterMapCode", "ParameterCode"):
        try:
            param_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    low_col = K.column(rows, "LowerLimit", "LCL", "Min")
    high_col = K.column(rows, "UpperLimit", "UCL", "Max")
    issues = []
    for row in rows:
        low = K.as_float(K.field(row, low_col))
        high = K.as_float(K.field(row, high_col))
        param = str(K.field(row, param_col, default="(未知参数)")) if param_col else "(未知参数)"
        station = str(K.field(row, "StationCode", default="-"))
        if low is None or high is None:
            if (low is None) != (high is None):
                issues.append([param, station, "单边限值缺失",
                               f"下限={K.field(row, low_col)} 上限={K.field(row, high_col)}"])
            continue
        if low > high:
            issues.append([param, station, "下限 > 上限", f"{low} > {high}"])
        elif low == high:
            issues.append([param, station, "上下限相同", f"{low} = {high}"])
        process_low = K.as_float(K.field(row, "ProcessLowerLimit", "ProcessLCL"))
        process_high = K.as_float(K.field(row, "ProcessUpperLimit", "ProcessUCL"))
        if process_low is not None and process_high is not None:
            if process_low > process_high:
                issues.append([param, station, "工序级下限 > 上限", f"{process_low} > {process_high}"])
            elif abs(process_low - low) > 1e-9 or abs(process_high - high) > 1e-9:
                issues.append([param, station, "工序级与工站级不一致",
                               f"工序[{process_low},{process_high}] vs 工站[{low},{high}]"])
    print(f"# 工艺参数上下限检查（{len(rows)} 条配置）")
    print()
    print(K.md(issues[:30], ["参数", "工站", "问题", "详情"]) if issues
          else "所有参数上下限配置自洽。")
    print()
    print("> 两套限值不一致时**以工站级为准**，改错层级就白改了。")
    return 0


def cmd_positions(args):
    rows = K.read_rows(args.csv)
    station_col = None
    for name in ("StationCode", "Station"):
        try:
            station_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    bolt_col = None
    for name in ("ScrewBoltNo", "BoltNo", "ExpectedBolts"):
        try:
            bolt_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    pos_col = None
    for name in ("TightenPosition", "Position", "TightenPos"):
        try:
            pos_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not bolt_col or not pos_col:
        K.fail("CSV 需要 ScrewBoltNo 与 TightenPosition 列")
    groups = {}
    for row in rows:
        key = str(K.field(row, station_col, default="(全部)")) if station_col else "(全部)"
        entry = groups.setdefault(key, {"expected": 0, "positions": set()})
        expected = K.as_int(K.field(row, bolt_col))
        if expected:
            entry["expected"] = max(entry["expected"], expected)
        position = str(K.field(row, pos_col, default="")).strip()
        if position:
            entry["positions"].add(position)
    table = []
    issues = []
    for station, entry in groups.items():
        actual = len(entry["positions"])
        table.append([station, str(entry["expected"]), str(actual),
                      "齐" if actual >= entry["expected"] else "不足"])
        if entry["expected"] and actual < entry["expected"]:
            issues.append([station, f"期望 {entry['expected']} 个，实际配置 {actual} 个",
                           f"缺少 {entry['expected'] - actual} 个位置"])
    print("# 螺栓位置配置")
    print()
    print(K.md(table, ["工站", "ScrewBoltNo", "已配位置数", "判定"]) if table else "（无数据）")
    print()
    print(K.md(issues, ["工站", "问题", "影响"]) if issues
          else "每个工站的扭矩位置数都满足螺栓数要求。")
    print()
    print("> 位置数不足时，多出来的螺栓没有判定依据，会一直是「未采集」。")
    return 0


def cmd_drift(args):
    rows = K.read_rows(args.csv)
    version_col = None
    for name in ("RouteVersion", "Version", "RouteVer"):
        try:
            version_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not version_col:
        K.fail("CSV 缺少 RouteVersion 列")
    pack_col = None
    for name in ("BatteryPackCode", "PackCode", "SN"):
        try:
            pack_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    route_col = None
    for name in ("RouteCode", "Route"):
        try:
            route_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    groups = {}
    for row in rows:
        version = str(K.field(row, version_col, default="")).strip()
        route = str(K.field(row, route_col, default="(全部)")) if route_col else "(全部)"
        groups.setdefault(version, {"count": 0, "routes": set(), "packs": set()})
        groups[version]["count"] += 1
        groups[version]["routes"].add(route)
        if pack_col:
            pack = str(K.field(row, pack_col, default="")).strip()
            if pack:
                groups[version]["packs"].add(pack)
    table = [[version, ", ".join(sorted(e["routes"])), str(len(e["packs"])), str(e["count"])]
             for version, e in groups.items()]
    table.sort(key=lambda r: r[0])
    print("# 路线版本漂移（同一批数据里出现多个版本 = 有电池包在用旧版路线）")
    print()
    print(K.md(table, ["版本", "路线", "电池包数", "记录数"]) if table else "（无数据）")
    print()
    if len(groups) > 1:
        print("**存在版本漂移**：慢工站没升级路线，或升级时只对新开工的包生效。")
        print("排查：按 `PackStatus` 分组看旧版本是否集中在已下线包（属正常）。")
    else:
        print("所有记录版本一致。")
    return 0


def cmd_ng_out(args):
    rows = K.read_rows(args.csv)
    station_col = None
    for name in ("StationCode", "Station"):
        try:
            station_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not station_col:
        K.fail("CSV 缺少 StationCode 列")
    ng_out = None
    ok_out = None
    for name in ("NgOutStation", "NGOutStation"):
        try:
            ng_out = K.column(rows, name)
            break
        except SystemExit:
            continue
    for name in ("OkOutStation", "OKOutStation"):
        try:
            ok_out = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not ng_out and not ok_out:
        K.fail("CSV 需要 NgOutStation 或 OkOutStation 列")
    stations = {str(K.field(row, station_col, default="")).strip() for row in rows}
    issues = []
    for row in rows:
        station = str(K.field(row, station_col, default="")).strip()
        for label, col in (("NG 出口", ng_out), ("OK 出口", ok_out)):
            if not col:
                continue
            target = str(K.field(row, col, default="")).strip()
            if target and target not in stations:
                issues.append([station, label, target, "出口工站不存在"])
            elif target and target == station:
                issues.append([station, label, target, "出口指向自己（会死循环）"])
    print(f"# NG/OK 出口工站检查（{len(stations)} 个工站）")
    print()
    print(K.md(issues[:30], ["工站", "出口类型", "目标", "问题"]) if issues
          else "所有出口工站都存在且不指向自身。")
    print()
    print("> 出口指向不存在的工站时，NG 包会卡在原地，`Status` 一直是进行中。")
    return 0


def cmd_coverage(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, "ParamCode", "ParamterMapCode", "ParameterCode")
    config = {}
    for row in rows:
        key = str(K.field(row, code_col, default="")).strip()
        entry = config.setdefault(key, {"enabled": 0, "total": 0})
        entry["total"] += 1
        if str(K.field(row, "IsEnabled", default="1")).strip() in {"1", "1.0", "true", "True"}:
            entry["enabled"] += 1
    collected = set()
    if args.data_csv:
        data = K.read_rows(args.data_csv)
        data_code = K.column(data, "ParamCode", "ParamterMapCode", "ParameterCode")
        collected = {str(K.field(row, data_code, default="")).strip() for row in data}
    table = []
    for param, entry in config.items():
        has_data = param in collected if args.data_csv else None
        table.append([param, str(entry["total"]), str(entry["enabled"]),
                      "-" if has_data is None else ("有" if has_data else "无")])
    print(f"# 参数采集覆盖率（{len(config)} 个参数）")
    print()
    print(K.md(table[:40], ["参数", "配置条数", "启用条数", "有采集数据"]) if table else "（无配置）")
    print()
    if args.data_csv:
        missing = [param for param in config if param not in collected]
        if missing:
            print(f"**配了但从未采集**：{', '.join(missing[:20])}")
            print()
            print("> 这些参数要么设备不支持、要么采集脚本漏了字段，配置形同虚设。")
        else:
            print("所有已配置参数都有采集数据。")
    else:
        print("> 加 `--data-csv` 才能判断「配了但没采集」。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "limits"):
        K.sql_block("参数上下限配置", SQL_LIMITS)
    if args.pack in ("all", "position"):
        K.sql_block("扭矩位置配置", SQL_POSITION)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="route-config", description="工艺路线与参数配置检查")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("limits", help="上下限自洽性")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_limits)

    p = sub.add_parser("positions", help="扭矩位置数 vs 螺栓数")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_positions)

    p = sub.add_parser("drift", help="路线版本漂移")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_drift)

    p = sub.add_parser("ng-out", help="NG/OK 出口工站有效性")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_ng_out)

    p = sub.add_parser("coverage", help="参数采集覆盖率")
    p.add_argument("--csv", required=True, help="参数配置 CSV")
    p.add_argument("--data-csv", dest="data_csv", default=None, help="实际采集数据 CSV")
    p.set_defaults(func=cmd_coverage)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "检查工艺路线配置：参数上下限自洽性、工序级与工站级一致性、扭矩位置数与螺栓数、"
            "路线版本漂移、NG/OK 出口有效性、参数采集覆盖率。",
            [
                ("limits --csv paramconfig.csv", "上下限自洽性", "离线"),
                ("positions --csv position.csv", "扭矩位置数", "离线"),
                ("drift --csv life.csv", "路线版本漂移", "离线"),
                ("ng-out --csv station.csv", "NG/OK 出口有效性", "离线"),
                ("coverage --csv paramconfig.csv --data-csv params.csv", "采集覆盖率", "离线"),
                ("sql [--pack limits|position]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_ProcessParamConfig", "Pack_TightenPositionConfig",
                    "Pack_StationConfig", "Module_ProcessDataCollection"],
            notes=["两套限值不一致时以工站级为准。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
