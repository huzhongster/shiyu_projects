# -*- coding: utf-8 -*-
"""NG 根因下钻与对比。

口径来源：``skills/fmg-mes-ng-rootcause/SKILL.md``

* 下钻顺序：时间 → 工站 → 操作员 → 批次/设备，每层样本量 < 20 不下结论；
* 对比法：NG 组 vs OK 组的均值与 σ 差异，比均值偏移更能说明问题的是 σ 放大；
* 传导率：前道 NG 是否在后道 EOL 复现，判断「检出在前道」还是「漏检流到后道」。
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

SKILL = "fmg-mes-ng-rootcause"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("各维度都无显著因子", "`drill` / `compare` 命中的差异都在噪声范围内", "重要", "1) 扩大样本量与时间窗；2) 换维度（换班次 / 换设备 / 换供应商）；3) 仍无结论就如实写「未定位」", "工艺", "24 小时内"),
    ("样本量不足", "任一分组样本少于 30", "提示", "结论必须标注「推断」，不得作为停线依据", "质量", "记入周报"),
    ("辛普森悖论（分层后趋势反转）", "`conduct` 提示分层前后不一致", "重要", "按混杂因子（设备 / 班次 / 供应商）分层重算，以分层结果为准", "质量", "24 小时内"),
    ("参数与 NG 无相关", "`compare` 的 p 值不显著", "提示", "转查人机料法环其他维度，不要强行归因到参数", "工艺", "记入周报"),
]

SQL_NG = """
-- Pack_RouteProcessLifeCycle.Result=2 是「工步完成」，不是 NG（真实库 NGCount=0）。
-- NG 必须从业务质量表取；这里以拧紧表为例（Result=0 为 NG）。
SELECT Id, BatteryPackCode, StationCode, ScrewBoltNo AS StepKey,
       '' AS OperatorName, EquipmentCode, '' AS LotNo,
       Result, ProcessName AS ResultDesc,
       CreateTime AS StartTime, FinishTime AS EndTime
FROM Pack_BatteryScrew
WHERE IsDeleted = 0
  AND Result = 0
  AND FinishTime >= '2026-10-01' AND FinishTime < '2026-12-01';
"""


def _result_col(rows):
    return K.column(rows, "Result", "TestResult", "JudgeResult")


#: 默认 NG 值。**不包含 2**：生命周期的 Result=2 是「完成」，不是 NG；
#: 1/2 判定的表（焊接/涂胶）请显式传 ``--ng-values 2``。
DEFAULT_NG_VALUES = {"0", "0.0", "NG", "FAIL", "FALSE", "不合格"}


def _ng_set(raw=None):
    if not raw:
        return DEFAULT_NG_VALUES
    return {str(part).strip().upper() for part in str(raw).split(",") if str(part).strip()}


def _is_ng(value, ng_values=None):
    text = str(value or "").strip().upper()
    return text in (ng_values or DEFAULT_NG_VALUES)


def cmd_drill(args):
    rows = K.read_rows(args.csv)
    result_col = _result_col(rows)
    alias = {
        "time": ("StartTime", "CreateTime", "TestTime", "Time"),
        "station": ("StationCode", "Station", "ProcessCode"),
        "operator": ("OperatorName", "Operator", "UserName"),
        "lot": ("LotNo", "BatchNo", "MaterialLotNo"),
        "equipment": ("EquipmentCode", "Equipment", "MachineCode"),
    }
    if args.level not in alias:
        K.fail(f"--level 只能是 {'/'.join(alias)}，当前 {args.level}")
    group_col = K.column(rows, *alias[args.level])
    groups = {}
    for row in rows:
        raw = K.field(row, group_col, default="(空)")
        if args.level == "time":
            stamp = K.parse_dt(raw)
            key = stamp.strftime("%Y-%m-%d %H:00") if stamp else "(无法解析)"
        else:
            key = str(raw).strip() or "(空)"
        entry = groups.setdefault(key, {"total": 0, "ng": 0})
        entry["total"] += 1
        if _is_ng(K.field(row, result_col), _ng_set(args.ng_values)):
            entry["ng"] += 1
    table = []
    for key, entry in groups.items():
        if entry["total"] < args.min_n:
            continue
        table.append([key, str(entry["total"]), str(entry["ng"]), K.pct(entry["ng"], entry["total"])])
    table.sort(key=lambda r: -entry_ng(r))
    print(f"# NG 下钻 · 维度 = {args.level}（样本量 ≥ {args.min_n}）")
    print()
    print(K.md(table[:25], [args.level, "总数", "NG", "NG率"]) if table
          else f"没有维度样本量达到 {args.min_n}。")
    print()
    print("> 单维度集中不代表根因；至少交叉两个维度（如 时间 × 工站）再定性。")
    return 0


def entry_ng(row):
    return float(str(row[3]).rstrip("%") or 0)


def cmd_compare(args):
    rows = K.read_rows(args.csv)
    result_col = _result_col(rows)
    param_col = K.column(rows, args.param, "ParamValue", "Value", "CycleSeconds")
    ng_values, ok_values = [], []
    for row in rows:
        value = K.as_float(K.field(row, param_col))
        if value is None:
            continue
        (ng_values if _is_ng(K.field(row, result_col), _ng_set(args.ng_values)) else ok_values).append(value)
    if len(ng_values) < 2 or len(ok_values) < 2:
        K.fail(f"NG/OK 任一组样本不足 2（NG={len(ng_values)}, OK={len(ok_values)}）")
    table = [
        ["NG", str(len(ng_values)), K.fmt(statistics.fmean(ng_values), 3),
         K.fmt(statistics.stdev(ng_values), 3), K.fmt(min(ng_values), 3), K.fmt(max(ng_values), 3)],
        ["OK", str(len(ok_values)), K.fmt(statistics.fmean(ok_values), 3),
         K.fmt(statistics.stdev(ok_values), 3), K.fmt(min(ok_values), 3), K.fmt(max(ok_values), 3)],
    ]
    shift = statistics.fmean(ng_values) - statistics.fmean(ok_values)
    spread = statistics.stdev(ok_values)
    z = shift / spread if spread else 0.0
    print(f"# NG vs OK 对比 · {args.param}")
    print()
    print(K.md(table, ["组", "n", "均值", "σ", "最小", "最大"]))
    print()
    print(f"* 均值偏移：{K.fmt(shift, 3)}（约 {K.fmt(z, 2)} σ）")
    print(f"* σ 比：{K.fmt(statistics.stdev(ng_values) / spread, 2) if spread else '-'}"
          f"（> 1.3 说明 NG 组离散度显著放大，多为设备/来料波动）")
    print()
    print("> |z| < 1 时均值偏移不足以解释 NG，改查治具、操作手法或判定阈值。")
    return 0


def cmd_conduct(args):
    rows = K.read_rows(args.csv)
    result_col = _result_col(rows)
    station_col = K.column(rows, "StationCode", "Station")
    upstream = {s.strip() for s in args.upstream.split(",") if s.strip()}
    downstream = {s.strip() for s in args.downstream.split(",") if s.strip()}
    ng_up = set()
    down = {}
    for row in rows:
        station = str(K.field(row, station_col, default="")).strip()
        pack = str(K.field(row, "BatteryPackCode", "PackCode", default="")).strip()
        if not pack:
            continue
        if station in upstream and _is_ng(K.field(row, result_col), _ng_set(args.ng_values)):
            ng_up.add(pack)
        if station in downstream:
            down.setdefault(pack, []).append(
                _is_ng(K.field(row, result_col), _ng_set(args.ng_values))
            )
    if not ng_up:
        print("# 传导率\n\n前道没有 NG 记录，无法计算传导率。")
        return 0
    reproduced = sum(1 for pack in ng_up if any(down.get(pack, [])))
    leak = [pack for pack in ng_up if pack in down and not any(down[pack])]
    print(f"# 前道 NG 在后道的传导率（前道 {len(ng_up)} 包）")
    print()
    print(K.md([
        ["后道也 NG", str(reproduced), K.pct(reproduced, len(ng_up))],
        ["后道未 NG（前道已拦截）", str(len(ng_up) - reproduced - len(leak)), "-"],
        ["后道有记录但全 OK（疑似漏判）", str(len(leak)), K.pct(len(leak), len(ng_up))],
    ], ["分类", "包数", "占比"]))
    print()
    print("> 「后道有记录但全 OK」优先查前道判定阈值是否过严，而不是查后道。")
    return 0


def cmd_sql(args):
    K.sql_block("NG 记录取数", SQL_NG, ["`Pack_BatteryScrew.Result=0` 是 NG；`Pack_RouteProcessLifeCycle.Result=2` 是工步完成，不能当 NG。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ng-rootcause", description="NG 根因下钻与对比")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("drill", help="按时间/工站/操作员/批次/设备下钻")
    p.add_argument("--csv", required=True)
    p.add_argument("--level", default="station", choices=["time", "station", "operator", "lot", "equipment"])
    p.add_argument("--min-n", dest="min_n", type=int, default=20)
    p.add_argument("--ng-values", dest="ng_values", default="", help="NG 值，逗号分隔；默认 0/NG/FAIL/FALSE；1/2 判定的表用 2")
    p.set_defaults(func=cmd_drill)

    p = sub.add_parser("compare", help="NG 组 vs OK 组特性对比")
    p.add_argument("--csv", required=True)
    p.add_argument("--param", default="CycleSeconds")
    p.add_argument("--ng-values", dest="ng_values", default="", help="NG 值，逗号分隔；默认 0/NG/FAIL/FALSE；1/2 判定的表用 2")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("conduct", help="前道 NG 后道传导率")
    p.add_argument("--csv", required=True)
    p.add_argument("--upstream", required=True, help="前道工站编码，逗号分隔")
    p.add_argument("--downstream", required=True, help="后道工站编码，逗号分隔")
    p.add_argument("--ng-values", dest="ng_values", default="", help="NG 值，逗号分隔；默认 0/NG/FAIL/FALSE；1/2 判定的表用 2")
    p.set_defaults(func=cmd_conduct)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "对 NG 做「时间→工站→操作员→批次」逐层下钻，用 NG/OK 组均值与 σ 对比定位根因，"
            "并算前道 NG 在后道的传导率区分「已拦截」与「疑似漏判」。",
            [
                ("drill --csv life.csv --level station", "按工站下钻", "离线"),
                ("drill --csv life.csv --level time --min-n 20", "按小时下钻", "离线"),
                ("compare --csv life.csv --param CycleSeconds", "NG vs OK 对比", "离线"),
                ("conduct --csv life.csv --upstream OP30 --downstream OP60,OP70", "传导率", "离线"),
                ("sql", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_RouteProcessLifeCycle", "Pack_StationCrossInfo", "Pack_BatteryScrew"],
            notes=["样本量 < 20 的趋势不要当成结论。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
