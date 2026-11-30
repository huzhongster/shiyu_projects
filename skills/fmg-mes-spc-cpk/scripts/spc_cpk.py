# -*- coding: utf-8 -*-
"""过程能力分析（SPC / Cpk / PPM）。

口径来源：``skills/fmg-mes-spc-cpk/SKILL.md``

* Cp/Cpk 用组内标准差（``statistics.stdev``），Pp/Ppk 用总体标准差；
* 判定档位：≥1.67 优秀 / 1.33~1.67 合格 / 1.0~1.33 临界 / <1.0 不足；
* ``Cpk - Ppk > 0.3`` 说明过程有异常波动（换批/换人/换设备），不是单纯偏移；
* 必须按点位/设备/班次分组才有可比性（8 个螺栓混算会得到假的好数字）。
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

SKILL = "fmg-mes-spc-cpk"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("Cpk 不足", "`analyze` 输出 Cpk < 1.33（< 1.0 视为阻断）", "重要", "1) 先看分布形态；2) 提工艺改进或加严来料；3) 改进前该参数不纳入放行判据", "工艺", "24 小时内"),
    ("分布双峰 / 明显非正态", "`analyze` 直方图双峰或偏度异常", "重要", "按可疑因子（设备 / 班次 / 供应商）分层重算 Cpk，不要用合并值", "工艺", "24 小时内"),
    ("Cpk 与 Ppk 背离明显", "两者差 > 0.3", "提示", "说明过程不稳定，查特殊原因（换型 / 校准 / 人员）", "工艺", "记入周报"),
    ("样本量不足", "样本 < 30", "提示", "结论标注「推断」，不作为停线或放行依据", "质量", "记入周报"),
    ("限值与工艺配置不符", "`limits` 与现行工艺卡不一致", "重要", "以工艺卡为准；改限值后必须重算全部历史 Cpk", "工艺 + 数据管理员", "24 小时内"),
]

SQL_TORQUE = """
SELECT ScrewBoltNo, Torque, Angle, Electric,
       TorqueMin, TorqueMax, AngleMin, AngleMax, Result,
       StationCode, EquipmentCode, FinishTime
FROM Pack_BatteryScrew
WHERE IsDeleted = 0 AND ReworkStatus = 0
  AND FinishTime >= '2026-10-01' AND FinishTime < '2026-12-01'
ORDER BY FinishTime;
"""

SQL_GLUE = """
SELECT BatteryPackCode, GlueWidth, GlueAmountA, GlueAmountB, GlueVolume,
       ProgramCode, ProcessCode, GlueStartTime
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND GlueStartTime < '2026-12-01'
ORDER BY GlueStartTime;
"""

SQL_GROUP = """
-- 分组能力（同一天同一设备才算同分布）
SELECT StationCode, EquipmentCode, ScrewBoltNo,
       COUNT(*) AS n, AVG(Torque) AS 均值, STDEV(Torque) AS 标准差,
       MIN(Torque) AS 最小, MAX(Torque) AS 最大,
       SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) AS NG
FROM Pack_BatteryScrew
WHERE FinishTime >= '2026-10-01' AND IsDeleted = 0 AND ReworkStatus = 0
GROUP BY StationCode, EquipmentCode, ScrewBoltNo
HAVING COUNT(*) >= 30
ORDER BY 标准差 DESC;
"""


def _capability(values, lsl, usl, target):
    try:
        return K.meslib().cpk(values, lsl=lsl, usl=usl, target=target)
    except SystemExit as exc:
        K.fail(str(exc))


def _summary_rows(res):
    grade, advice = K.grade_cpk(res.get("cpk"))
    drift = ""
    if res.get("cpk") is not None and res.get("ppk") is not None:
        gap = res["cpk"] - res["ppk"]
        drift = f"{K.fmt(gap)} {'（>0.3 有异常波动）' if gap > 0.3 else ''}"
    rows = [
        ["n", res["n"]],
        ["均值", K.fmt(res["mean"], 4)],
        ["标准差（组内）", K.fmt(res["stdev"], 4)],
        ["最小 / 最大", f"{K.fmt(res['min'], 4)} / {K.fmt(res['max'], 4)}"],
    ]
    for key, label in (("cp", "Cp"), ("cpk", "Cpk"), ("pp", "Pp"), ("ppk", "Ppk")):
        if key in res:
            rows.append([label, K.fmt(res[key], 3)])
    if "ooc" in res:
        rows.append(["超差件数", f"{res['ooc']} / {res['n']}"])
        rows.append(["超差 ppm", f"{res['ooc_ppm']:.0f}"])
    if "ca" in res and res["ca"] is not None:
        rows.append(["Ca 偏移率", K.fmt(res["ca"], 3)])
    rows.append(["判定", f"{grade} —— {advice}"])
    if drift:
        rows.append(["Cpk-Ppk", drift])
    return rows


def cmd_analyze(args):
    rows = K.read_rows(args.csv)
    col = K.column(rows, args.col)
    values = K.nums(rows, col)
    if not values:
        K.fail(f"列 {col} 没有可解析的数值")
    print(f"# 过程能力分析 · {args.col}")
    print()
    if args.by:
        print(f"## 分组：{args.by}")
        print()
        keys = [k.strip() for k in args.by.split(",") if k.strip()]
        try:
            key_cols = [K.column(rows, k) for k in keys]
        except SystemExit:
            key_cols = []
        table = []
        groups = {}
        for row in rows:
            value = K.as_float(row.get(col))
            if value is None:
                continue
            group = " / ".join(str(row.get(k) or "(空)") for k in key_cols) or "(空)"
            groups.setdefault(group, []).append(value)
        for group, vals in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            if len(vals) < args.min_n:
                continue
            res = _capability(vals, args.lsl, args.usl, args.target)
            grade, _ = K.grade_cpk(res.get("cpk"))
            table.append([
                group, str(res["n"]), K.fmt(res["mean"], 3), K.fmt(res["stdev"], 3),
                K.fmt(res.get("cpk"), 3), K.fmt(res.get("ppk"), 3),
                str(res.get("ooc", "-")), grade,
            ])
        if not table:
            print(f"没有分组的样本量达到 --min-n {args.min_n}，降低阈值或减少分组维度。")
        else:
            print(K.md(table, ["分组", "n", "均值", "σ", "Cpk", "Ppk", "超差", "判定"]))
        print()
        print("> 组间差异会被混算吞掉：分组比较才是有效结论。")
        print()
    else:
        res = _capability(values, args.lsl, args.usl, args.target)
        print(K.md(_summary_rows(res), ["指标", "值"]))
        print()
        print("## 直方图")
        print()
        print("```")
        print(K.meslib().histogram(values, bins=args.bins, lsl=args.lsl, usl=args.usl))
        print("```")
        print()
        if args.lsl is None or args.usl is None:
            print("> 未同时给 `--lsl` 与 `--usl`，Cp/Cpk/Pp/Ppk 与超差率无法计算。")
            print()
    return 0


def cmd_limits(args):
    table = K.table_check(args.table)
    rows = []
    for col in table["columns"]:
        name = col["name"]
        if any(tag in name for tag in ("Min", "Max")) and col["type"].lower() in {
            "decimal", "numeric", "float", "real", "int", "bigint", "smallint"
        }:
            rows.append([name, col["type"], col["comment"] or ""])
    print(f"# 限值列 · {K.meslib().short(table['table'])}")
    print()
    print(K.md(rows, ["列", "类型", "注释"]) if rows else "（该表没有 *Min/*Max 限值列，需用 Pack_RouteProcessParameter）")
    print()
    print("> 限值优先级：同表快照 > 路线配置（`Pack_RouteProcessParameter`）> 人工 `--lsl/--usl`。")
    return 0


def cmd_check(args):
    rows = K.read_rows(args.csv)
    numeric = []
    for name in rows[0].keys():
        values = K.nums(rows, name)
        if len(values) >= max(args.min_n, 2):
            numeric.append((name, values))
    if not numeric:
        print(f"没有列的可解析数值达到 {args.min_n} 条。")
        return 0
    table = []
    for name, values in numeric:
        res = K.meslib().cpk(values)
        table.append([name, str(res["n"]), K.fmt(res["mean"], 3),
                      K.fmt(res["stdev"], 3), K.fmt(res["min"], 3), K.fmt(res["max"], 3)])
    print("# 数值列候选（用于选 Cpk 分析对象）")
    print()
    print(K.md(table, ["列", "n", "均值", "σ", "最小", "最大"]))
    print()
    print("> 选好列后执行：`analyze --csv <文件> --col <列> --lsl <下限> --usl <上限>`。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "torque"):
        K.sql_block("拧紧扭矩取数", SQL_TORQUE,
                    ["必须带 `IsDeleted = 0`；返修数据用 `ReworkStatus` 排除或单列。"])
    if args.pack in ("all", "glue"):
        K.sql_block("涂胶参数取数", SQL_GLUE, ["`Pack_GlueData` 不带限值列，需 join 路线参数表。"])
    if args.pack in ("all", "group"):
        K.sql_block("分组能力", SQL_GROUP, ["`HAVING COUNT(*) >= 30` 才具备统计意义。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="spc-cpk", description="过程能力分析（Cpk/PPM/直方图）")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("analyze", help="算 Cp/Cpk/Pp/Ppk + 直方图，可分组")
    p.add_argument("--csv", required=True)
    p.add_argument("--col", required=True, help="特性列，如 Torque/GlueWidth")
    p.add_argument("--lsl", type=float, default=None, help="下限")
    p.add_argument("--usl", type=float, default=None, help="上限")
    p.add_argument("--target", type=float, default=None)
    p.add_argument("--by", default=None, help="分组列，逗号分隔，如 ScrewBoltNo,EquipmentCode")
    p.add_argument("--bins", type=int, default=12)
    p.add_argument("--min-n", dest="min_n", type=int, default=30, help="分组最小样本量")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("limits", help="列出表里的 *Min/*Max 限值列")
    p.add_argument("--table", required=True)
    p.set_defaults(func=cmd_limits)

    p = sub.add_parser("check", help="扫描 CSV 里哪些列适合做能力分析")
    p.add_argument("--csv", required=True)
    p.add_argument("--min-n", dest="min_n", type=int, default=30)
    p.set_defaults(func=cmd_check)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "对扭矩/角度/涂胶量/焊接功率/重量/OCV 压差等连续特性算 Cp/Cpk/Pp/Ppk、超差 ppm、"
            "画直方图并分组比较，判断工序是否稳定、限值够不够。",
            [
                ("analyze --csv x.csv --col Torque --lsl 30 --usl 40 [--by ScrewBoltNo]", "单特性/分组能力分析", "离线"),
                ("check --csv x.csv", "扫描可分析的数值列", "离线"),
                ("limits --table Pack_BatteryScrew", "列出表内限值列", "离线"),
                ("sql [--pack torque|glue|group]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_BatteryScrew", "Pack_GlueData", "Pack_Welding",
                    "Pack_BatteryWeigh", "Pack_TestOCV", "Module_ProcessDataCollection"],
            notes=["Cpk 与 Ppk 差距 > 0.3 说明过程有异常波动，不要只当成偏移。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
