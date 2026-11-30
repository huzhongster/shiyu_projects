# -*- coding: utf-8 -*-
"""涂胶工艺数据分析（速度/压力/胶量/几何/缺陷）。

口径来源：``skills/fmg-mes-gluing/SKILL.md``

* ``Pack_GlueData`` **不带限值列**，超差判定必须 join ``Pack_RouteProcessParameter``；
* 三个结果列（`GluingPathResult` 路径 / `GelRuptureResult` 断胶 / `Result` 总判定）可能不一致；
* 涂胶时长骤降 = 路径被跳过；边距一正一负且绝对值接近 = 整体偏移。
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

SKILL = "fmg-mes-gluing"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("三个结果列互相冲突", "`analyze` 中 Result=OK 但 NG 标记非空", "阻断", "1) 按严格者为准判该包不合格；2) 隔离批次；3) 查判定逻辑写入顺序", "工艺", "立即"),
    ("涂胶时长异常（路径被跳过）", "`duration --min` 命中下限以下记录", "阻断", "该包返工或降级；核对程序路径点，补齐漏涂位置", "工艺 + 设备", "立即"),
    ("边距 / 胶宽偏移超差", "`margin --csv` 超限值", "重要", "调整点胶参数并做首件确认，确认后批量放行", "工艺", "24 小时内"),
    ("限值与工艺配置不符", "`limits` 输出与现行工艺卡不一致", "重要", "以工艺卡为准更新字典，并在下次评审时双向核对", "工艺 + 数据管理员", "24 小时内"),
    ("胶重 / 胶宽整列缺失", "`analyze` 该列全为空", "提示", "按「数据缺失」处理：查采集点，禁止当成 0 参与均值", "数据管理员", "记入周报"),
]

SQL_GLUE = """
SELECT BatteryPackCode, GlueStartTime, GlueEndTime,
       TemperatureControl, GelPortTemperature, ProgramCode, ProcessCode, Position,
       GlueSpeedA, GlueSpeedB, GlueSpeed, GlueSpeedU, GlueSpeedL,
       GluePressureA, GluePressureB, GlueAmountA, GlueAmountB, GlueVolume, GlueRatio,
       GlueWidth, LeftMargin, RightMargin, GlueSpacing,
       GluingPathResult, GelRuptureResult, Result
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND GlueStartTime < '2026-12-01'
ORDER BY GlueStartTime;
"""

SQL_LIMITS = """
-- 涂胶限值（Pack_GlueData 本身没有上下限）
SELECT p.ProcessCode, p.ParamterMapCode, p.UpperControlLimit, p.LowerControlLimit, p.UOMCode
FROM Pack_RouteProcessParameter p
WHERE p.ProcessCode = 'GLUE';   -- 按现场实际工序编码调整
"""


def cmd_analyze(args):
    rows = K.read_rows(args.csv)
    col = K.column(rows, args.col)
    values = K.nums(rows, col)
    if len(values) < 2:
        K.fail(f"列 {col} 的数值不足 2 条，无法做能力分析")
    res = K.meslib().cpk(values, lsl=args.lsl, usl=args.usl, target=args.target)
    print(f"# 涂胶参数分布 · {args.col}")
    print()
    table = [
        ["n", res["n"]],
        ["均值", K.fmt(res["mean"], 4)],
        ["σ", K.fmt(res["stdev"], 4)],
        ["最小 / 最大", f"{K.fmt(res['min'], 4)} / {K.fmt(res['max'], 4)}"],
        ["P95", K.fmt(sorted(values)[min(int(0.95 * len(values)), len(values) - 1)], 4)],
    ]
    if "cpk" in res:
        table += [
            ["Cp / Cpk", f"{K.fmt(res['cp'], 3)} / {K.fmt(res['cpk'], 3)}"],
            ["Pp / Ppk", f"{K.fmt(res['pp'], 3)} / {K.fmt(res['ppk'], 3)}"],
            ["超差", f"{res['ooc']} / {res['n']}（{res['ooc_ppm']:.0f} ppm）"],
        ]
    print(K.md(table, ["指标", "值"]))
    print()
    print("```")
    print(K.meslib().histogram(values, bins=12, lsl=args.lsl, usl=args.usl))
    print("```")
    if args.lsl is None or args.usl is None:
        print()
        print("> 未同时给 `--lsl/--usl`，无法判定超差。限值请从 `limits --csv` 取。")
    return 0


def cmd_defects(args):
    rows = K.read_rows(args.csv)
    ng = str(args.ng)
    path_col = K.column(rows, "GluingPathResult", "PathResult")
    rupture_col = K.column(rows, "GelRuptureResult", "RuptureResult")
    total_col = K.column(rows, "Result", "TotalResult")
    counters = {"路径 NG": [0, 0], "断胶 NG": [0, 0], "总判 NG": [0, 0], "分项 NG 但总判 OK": [0, 0]}
    examples = []
    for row in rows:
        path_ng = str(K.field(row, path_col, default="")).strip() == ng
        rupture_ng = str(K.field(row, rupture_col, default="")).strip() == ng
        total_ng = str(K.field(row, total_col, default="")).strip() == ng
        counters["路径 NG"][0] += path_ng
        counters["路径 NG"][1] += 1
        counters["断胶 NG"][0] += rupture_ng
        counters["断胶 NG"][1] += 1
        counters["总判 NG"][0] += total_ng
        counters["总判 NG"][1] += 1
        counters["分项 NG 但总判 OK"][1] += 1
        if (path_ng or rupture_ng) and not total_ng:
            counters["分项 NG 但总判 OK"][0] += 1
            if len(examples) < 5:
                examples.append([str(K.field(row, "BatteryPackCode", default="-")),
                                 str(K.field(row, path_col, default="")),
                                 str(K.field(row, rupture_col, default="")),
                                 str(K.field(row, total_col, default=""))])
    print(f"# 涂胶缺陷统计（NG 取值 = {ng}）")
    print()
    print(K.md([[name, str(v[1]), str(v[0]), K.pct(v[0], v[1])] for name, v in counters.items()],
               ["口径", "总数", "NG 数", "NG 率"]))
    if examples:
        print()
        print("## 分项 NG 但总判 OK 的样本（前 5 条）")
        print()
        print(K.md(examples, ["BatteryPackCode", "路径", "断胶", "总判"]))
    print()
    print("> 三个结果列可能不一致：总判 OK 不代表过程没异常，需看分项。")
    return 0


def cmd_margin(args):
    rows = K.read_rows(args.csv)
    left_col = K.column(rows, "LeftMargin")
    right_col = K.column(rows, "RightMargin")
    out = 0
    shifted = 0
    samples = []
    for row in rows:
        left = K.as_float(K.field(row, left_col))
        right = K.as_float(K.field(row, right_col))
        if left is None or right is None:
            continue
        if left < 0 or right < 0:
            out += 1
        if left * right < 0 and abs(abs(left) - abs(right)) <= max(0.5, 0.1 * max(abs(left), abs(right))):
            shifted += 1
            if len(samples) < 5:
                samples.append([str(K.field(row, "BatteryPackCode", default="-")),
                                K.fmt(left), K.fmt(right)])
    print("# 涂胶边距检查")
    print()
    print(K.md([
        ["记录数", str(len(rows))],
        ["边距越界（<0）", f"{out}"],
        ["疑似整体偏移（左右一正一负且绝对值接近）", f"{shifted}"],
    ], ["检查项", "结果"]))
    if samples:
        print()
        print("## 偏移样本（前 5 条）")
        print()
        print(K.md(samples, ["BatteryPackCode", "LeftMargin", "RightMargin"]))
    print()
    print("> 整体偏移优先查轨迹/夹具；单侧越界查胶枪流量与出胶口。")
    return 0


def cmd_duration(args):
    rows = K.read_rows(args.csv)
    start_col = K.column(rows, "GlueStartTime", "StartTime")
    end_col = K.column(rows, "GlueEndTime", "EndTime")
    values = []
    short = []
    for row in rows:
        start = K.parse_dt(K.field(row, start_col))
        end = K.parse_dt(K.field(row, end_col))
        if not start or not end:
            continue
        seconds = (end - start).total_seconds()
        if seconds < 0:
            continue
        values.append(seconds)
        if seconds < args.min * 60:
            short.append([str(K.field(row, "BatteryPackCode", default="-")),
                          str(K.field(row, "ProgramCode", default="-")), K.fmt(seconds, 1)])
    if not values:
        print("没有可解析的 Start/End 时间对，检查列名或时间格式。")
        return 0
    stats = K.meslib().ct_stats(values)
    print(f"# 涂胶时长（阈值 {args.min} 分钟）")
    print()
    print(K.md([
        ["样本", stats["n"]],
        ["均值（秒）", K.fmt(stats["mean"], 1)],
        ["中位（秒）", K.fmt(stats["median"], 1)],
        ["P95（秒）", K.fmt(stats["p95"], 1)],
        ["最短（秒）", K.fmt(stats["min"], 1)],
        ["短于阈值", f"{len(short)} / {stats['n']}"],
    ], ["指标", "值"]))
    if short:
        print()
        print("## 疑似路径被跳过的记录（前 10 条）")
        print()
        print(K.md(short[:10], ["BatteryPackCode", "ProgramCode", "时长(秒)"]))
    return 0


def cmd_limits(args):
    rows = K.read_rows(args.csv)
    param_col = K.column(rows, "ParamterMapCode", "ParameterCode", "ParamCode")
    upper_col = K.column(rows, "UpperControlLimit", "UCL", "UpperLimit")
    lower_col = K.column(rows, "LowerControlLimit", "LCL", "LowerLimit")
    table = []
    for row in rows:
        param = str(K.field(row, param_col, default="")).strip()
        if args.param and args.param.lower() not in param.lower():
            continue
        upper = K.as_float(K.field(row, upper_col))
        lower = K.as_float(K.field(row, lower_col))
        state = "倒挂" if (upper is not None and lower is not None and upper <= lower) else "正常"
        table.append([param, K.fmt(lower), K.fmt(upper), str(K.field(row, "UOMCode", default="-")), state])
    print("# 涂胶限值（来自 Pack_RouteProcessParameter 导出）")
    print()
    print(K.md(table, ["参数", "下限", "上限", "单位", "状态"]) if table else "（没有匹配的参数行）")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "data"):
        K.sql_block("涂胶数据取数", SQL_GLUE, ["`Pack_GlueData` 无上下限列，超差判定需 join 参数表。"])
    if args.pack in ("all", "limits"):
        K.sql_block("涂胶限值取数", SQL_LIMITS, ["`ParamterMapCode` 是参数编码，按现场实际值过滤。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gluing", description="涂胶工艺数据分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("analyze", help="单参数分布 + 能力分析")
    p.add_argument("--csv", required=True)
    p.add_argument("--col", required=True)
    p.add_argument("--lsl", type=float, default=None)
    p.add_argument("--usl", type=float, default=None)
    p.add_argument("--target", type=float, default=None)
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("defects", help="路径/断胶/总判 一致性与 NG 率")
    p.add_argument("--csv", required=True)
    p.add_argument("--ng", default="2", help="NG 判定取值，默认 2")
    p.set_defaults(func=cmd_defects)

    p = sub.add_parser("margin", help="边距越界与整体偏移")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_margin)

    p = sub.add_parser("duration", help="涂胶时长分布（识别路径被跳过）")
    p.add_argument("--csv", required=True)
    p.add_argument("--min", type=float, default=5.0, help="时长阈值（分钟），默认 5")
    p.set_defaults(func=cmd_duration)

    p = sub.add_parser("limits", help="从参数表 CSV 里查限值")
    p.add_argument("--csv", required=True)
    p.add_argument("--param", default=None, help="参数名过滤，如 GlueWidth")
    p.set_defaults(func=cmd_limits)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "按「速度-压力-胶量-比例-温控-几何」六组分析 `Pack_GlueData` 的 43 列，"
            "识别断胶、偏移、宽度超差、温控异常，并判断是参数问题还是设备问题。",
            [
                ("analyze --csv glue.csv --col GlueWidth --lsl 8 --usl 12", "单参数分布 + Cpk", "离线"),
                ("defects --csv glue.csv [--ng 2]", "路径/断胶/总判一致性", "离线"),
                ("margin --csv glue.csv", "边距越界与整体偏移", "离线"),
                ("duration --csv glue.csv --min 5", "涂胶时长骤降（路径跳过）", "离线"),
                ("limits --csv params.csv --param GlueWidth", "从参数表查限值", "离线"),
                ("sql [--pack data|limits]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_GlueData", "Pack_RouteProcessParameter"],
            notes=["`Pack_GlueData` 不带限值列，超差必须 join `Pack_RouteProcessParameter`。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
