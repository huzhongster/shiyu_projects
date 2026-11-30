# -*- coding: utf-8 -*-
"""模组 / 电芯段分析（来料检验 → OCV 分档 → 模组绑定 → 工艺参数）。

口径来源：``skills/fmg-mes-module-cell/SKILL.md``

* 来料合格率按 `final_judge_status` 统计，整型码语义先用 `DISTINCT` 确认；
* 混档 = 同一模组内 `COUNT(DISTINCT primary_voltage_range) > 1`，压差 = MAX - MIN；
* `Module_ProcessDataCollection` 是纵表，自带 `LowerLimit/UpperLimit`，最可靠。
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

SKILL = "fmg-mes-module-cell"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("同模组混档（档位不一致的电芯成组）", "`mixgrade` 命中", "阻断", "拆组重配，混档模组不得流入下工序", "工艺", "立即"),
    ("来料合格率异常下降", "`incoming` 某供应商/批次明显低于基线", "重要", "通知供应商并加严来料抽检，必要时切换供应商", "质量", "24 小时内"),
    ("追溯断链（电芯 → 模组 → 包）", "`trace` 缺环", "阻断", "断链模组不出货，按编码逐级补录", "质量", "立即"),
    ("关键参数未采集", "`params` 某参数整列为空", "重要", "查采集配置与设备接口；补齐前该站参数结论标注「数据缺失」", "设备 + IT", "24 小时内"),
    ("在途超时（模组停留过久）", "`transit` 超过阈值", "提示", "现场核对在制品，避免长时间静置影响电性能", "生产", "记入周报"),
]

SQL_INCOMING = """
SELECT cell_barcode, material_code, customer_name, acr_resistance, k_value,
       capacity_mah, final_judge_status, import_time AS IncomingTime
FROM Module_CellIncomingData
WHERE import_time >= '2026-10-01' AND import_time < '2026-12-01';
"""

SQL_OCV = """
SELECT cell_barcode, voltage, primary_voltage_range, internal_resistance_range,
       recipe_code, CreateTime
FROM Module_CellOcvTestData
WHERE CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""

SQL_PARAMS = """
SELECT Barcode AS ModuleBarcode, ParamCode, ParamValue, LowerLimit, UpperLimit, JudgeResult, CreateTime
FROM Module_ProcessDataCollection
WHERE ISNUMERIC(ParamValue) = 1
  AND CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""


def cmd_incoming(args):
    rows = K.read_rows(args.csv)
    status_col = K.column(rows, "final_judge_status", "FinalJudgeStatus")
    values = [str(K.field(r, status_col, default="")).strip() for r in rows]
    distinct = sorted({v for v in values if v})
    ok_values = {str(v).strip() for v in (args.ok or "1").split(",")}
    ok = sum(1 for v in values if v in ok_values)
    print("# 电芯来料检验")
    print()
    print(K.md([
        ["记录数", str(len(rows))],
        ["final_judge_status 取值", ", ".join(distinct) or "-"],
        ["按 --ok 判定的合格数", f"{ok}（{K.pct(ok, len(rows))}）"],
    ], ["指标", "值"]))
    print()
    metrics = []
    for label, names in (("ACR 内阻", ("acr_resistance", "AcrResistance")),
                         ("K 值", ("k_value", "KValue")),
                         ("容量 mAh", ("capacity_mah", "CapacityMah"))):
        vals = K.nums(rows, *names)
        if len(vals) >= 2:
            metrics.append([label, str(len(vals)), K.fmt(statistics.fmean(vals), 3),
                            K.fmt(statistics.stdev(vals), 3), K.fmt(min(vals), 3), K.fmt(max(vals), 3)])
    if metrics:
        print("## 关键特性分布")
        print()
        print(K.md(metrics, ["特性", "n", "均值", "σ", "最小", "最大"]))
    print()
    print("> `final_judge_status` 是整型码，务必先在库里 `SELECT DISTINCT` 确认语义再下合格结论。")
    return 0


def cmd_trace(args):
    if not args.cell and not args.module:
        K.fail("请给 `--cell <电芯条码>` 或 `--module <模组条码>`")
    rows = K.read_rows(args.csv)
    cell_col = K.column(rows, "cell_barcode", "CellBarcode", "MaterialBarcode")
    module_col = None
    try:
        module_col = K.column(rows, "ModuleBarcode")
    except SystemExit:
        module_col = None
    hits = []
    for row in rows:
        if args.cell and str(K.field(row, cell_col, default="")).strip() == args.cell:
            hits.append(row)
        elif args.module and module_col and str(K.field(row, module_col, default="")).strip() == args.module:
            hits.append(row)
    print(f"# 正反查 · {'电芯 ' + args.cell if args.cell else '模组 ' + args.module}")
    print()
    if not hits:
        print("没有命中记录（检查条码是否带前后空格或大小写差异）。")
        return 0
    table = []
    for row in hits[:30]:
        table.append([str(K.field(row, cell_col, default="-")),
                      str(K.field(row, module_col, default="-")) if module_col else "-",
                      str(K.field(row, "CellPosition", default="-")),
                      str(K.field(row, "primary_voltage_range", default="-"))])
    print(K.md(table, ["电芯条码", "模组条码", "位置", "电压档"]))
    return 0


def cmd_mixgrade(args):
    rows = K.read_rows(args.csv)
    module_col = K.column(rows, "ModuleBarcode")
    grade_col = None
    for name in ("primary_voltage_range", "PrimaryVoltageRange", "voltage_range"):
        try:
            grade_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not grade_col:
        K.fail("CSV 缺少电压档位列（primary_voltage_range）")
    voltage_col = None
    try:
        voltage_col = K.column(rows, "voltage", "Voltage")
    except SystemExit:
        voltage_col = None
    groups = {}
    for row in rows:
        key = str(K.field(row, module_col, default="")).strip() or "(空)"
        groups.setdefault(key, []).append(row)
    table = []
    for module, items in groups.items():
        grades = {str(K.field(r, grade_col, default="")).strip() for r in items if K.field(r, grade_col)}
        values = [v for v in (K.as_float(K.field(r, voltage_col)) for r in items) if v is not None] if voltage_col else []
        table.append([module, str(len(items)), str(len(grades)), ", ".join(sorted(grades)) or "-",
                      K.fmt(max(values) - min(values), 3) if values else "-",
                      K.fmt(statistics.stdev(values), 3) if len(values) > 1 else "-"])
    table.sort(key=lambda r: -int(r[2]))
    print("# 混档检查（同一模组是否混入多个电压档）")
    print()
    print(K.md(table[:40], ["模组", "电芯数", "档位数", "档位", "压差(V)", "σ"]) if table else "（无数据）")
    print()
    print("> 档位数 > 1 即混档；压差与 σ 越大，一致性越差。")
    return 0


def cmd_params(args):
    rows = K.read_rows(args.csv)
    code_col = None
    try:
        code_col = K.column(rows, "ParamCode", "ParamterMapCode", "ParameterCode")
    except SystemExit:
        code_col = None
    value_col = K.column(rows, "ParamValue", "Value")
    low_col = K.column(rows, "LowerLimit", "LCL")
    high_col = K.column(rows, "UpperLimit", "UCL")
    groups = {}
    for row in rows:
        value = K.as_float(K.field(row, value_col))
        if value is None:
            continue
        key = str(K.field(row, code_col, default="(全部)")).strip() if code_col else "(全部)"
        groups.setdefault(key, []).append(row)
    table = []
    for param, items in groups.items():
        values, ng = [], 0
        for row in items:
            value = K.as_float(K.field(row, value_col))
            if value is None:
                continue
            values.append(value)
            low = K.as_float(K.field(row, low_col))
            high = K.as_float(K.field(row, high_col))
            judge = str(K.field(row, "JudgeResult", default="")).strip()
            if judge in {"2", "NG", "ng"} or (low is not None and value < low) or (high is not None and value > high):
                ng += 1
        if not values:
            continue
        table.append([param, str(len(values)), K.fmt(statistics.fmean(values), 3),
                      K.fmt(statistics.stdev(values), 3) if len(values) > 1 else "-",
                      K.fmt(min(values), 3), K.fmt(max(values), 3),
                      f"{ng}（{K.pct(ng, len(values))}）"])
    table.sort(key=lambda r: -len(r[1]))
    print("# 模组工艺参数（纵表自带上下限）")
    print()
    print(K.md(table[:30], ["参数", "n", "均值", "σ", "最小", "最大", "NG"]) if table else "（无数据）")
    print()
    print("> 取数时必须 `ISNUMERIC(ParamValue) = 1`，否则字符串值会污染统计。")
    return 0


def cmd_transit(args):
    rows = K.read_rows(args.csv)
    type_col = K.column(rows, "TransitType")
    code_col = None
    for name in ("ModuleBarcode", "cell_barcode", "BatteryPackCode"):
        try:
            code_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    time_col = None
    for name in ("TransitTime", "CreateTime", "RecordTime"):
        try:
            time_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    items = []
    for row in rows:
        stamp = K.parse_dt(K.field(row, time_col)) if time_col else None
        items.append((stamp, row))
    items.sort(key=lambda x: (x[0] is None, x[0]))
    table = []
    for stamp, row in items[:40]:
        table.append([str(K.field(row, type_col, default="-")),
                      str(K.field(row, code_col, default="-")) if code_col else "-",
                      stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else "-"])
    print("# 模组过站流水（按时间排序）")
    print()
    print(K.md(table, ["过站类型", "条码", "时间"]) if table else "（无数据）")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "incoming"):
        K.sql_block("来料检验取数", SQL_INCOMING, ["来料时间列是 `import_time`（不是 `IncomingTime`），SQL 已别名对齐。"])
    if args.pack in ("all", "ocv"):
        K.sql_block("OCV 分档取数", SQL_OCV)
    if args.pack in ("all", "params"):
        K.sql_block("工艺参数取数", SQL_PARAMS, ["`ISNUMERIC` 过滤是必须的；模组条码列是 `Barcode`。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="module-cell", description="模组/电芯段分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("incoming", help="来料合格率与关键特性")
    p.add_argument("--csv", required=True)
    p.add_argument("--ok", default="1", help="合格状态取值，逗号分隔，默认 1")
    p.set_defaults(func=cmd_incoming)

    p = sub.add_parser("trace", help="电芯↔模组正反查")
    p.add_argument("--csv", required=True)
    p.add_argument("--cell", default=None)
    p.add_argument("--module", default=None)
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("mixgrade", help="混档检查")
    p.add_argument("--csv", required=True, help="OCV 数据 CSV（含 ModuleBarcode）")
    p.set_defaults(func=cmd_mixgrade)

    p = sub.add_parser("params", help="工艺参数分布与 NG")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_params)

    p = sub.add_parser("transit", help="过站流水")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_transit)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "串起来料检验 → OCV 分档 → 模组绑定 → 工艺参数，算来料合格率、混档/压差、"
            "参数 NG 率，并支持电芯与模组正反查。",
            [
                ("incoming --csv incoming.csv", "来料合格率与特性分布", "离线"),
                ("trace --csv ocv.csv --cell CELL001", "电芯→模组正反查", "离线"),
                ("mixgrade --csv ocv.csv", "混档与压差", "离线"),
                ("params --csv params.csv", "工艺参数 NG 率", "离线"),
                ("transit --csv transit.csv", "过站流水", "离线"),
                ("sql [--pack incoming|ocv|params]", "打印取数 SQL", "需取数"),
            ],
            tables=["Module_CellIncomingData", "Module_CellOcvTestData", "Module_ModuleMaterial",
                    "Module_TransitRecord", "Module_ProcessDataCollection"],
            notes=["事件表没有 `IsDeleted`，不要给它们加软删除条件。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
