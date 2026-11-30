# -*- coding: utf-8 -*-
"""拧紧工艺数据分析（`Pack_BatteryScrew` 一螺栓一次拧紧）。

口径来源：``skills/fmg-mes-tightening/SKILL.md``

* 包级一次合格 = 该包（或 `TightenId`）全部 `Result <> 0`（`Result`：1=OK，0=NG）；
* 螺栓数应等于工艺配置的 `ScrewBoltNo` 总数（常见 8），缺一颗即为漏拧；
* `ScrewOrderNum` 重复/缺失/非 1..N 即顺序异常；
* 单点 σ 显著高于其他点位 → 夹具/枪头；均值偏离公差中值 → 标定/程序。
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

SKILL = "fmg-mes-tightening"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("螺栓不齐套（点位数不足）", "`pack` 命中点数少于标准", "阻断", "该包隔离返工，补齐所有螺栓后重新拧紧并留曲线", "工艺", "立即"),
    ("单点扭矩偏差超限", "`points` 报某点位超上下限", "重要", "1) 复紧或返工；2) 校准该轴扭矩传感器", "工艺", "24 小时内"),
    ("限值漂移（字典 ≠ 工艺卡）", "`drift` 命中", "重要", "以工艺卡为准，改限值后重算历史合格率", "工艺", "24 小时内"),
    ("拧紧顺序异常", "`sequence` 报顺序与工艺不符", "重要", "查拧紧程序与工位号映射，顺序错会影响密封性能", "设备 + 工艺", "24 小时内"),
    ("扭矩曲线缺失", "`pack` 显示曲线记录为空", "提示", "查采集与存储；无曲线的螺栓无法做失效分析", "数据管理员", "记入周报"),
]

SQL_SCREW = """
SELECT BatteryPackCode, ScrewBoltNo, ScrewOrderNum, TightenId, TightenPositionId,
       Torque, TorqueMin, TorqueMax, Angle, AngleMin, AngleMax,
       Electric, ElectricMin, ElectricMax, Result, ReworkStatus, ReworkId,
       StationCode, EquipmentCode, ProcessCode, RouteCode, Version,
       ScrewProgramNo, FinishTime
FROM Pack_BatteryScrew
WHERE FinishTime >= '2026-10-01' AND FinishTime < '2026-12-01'
  AND IsDeleted = 0
ORDER BY BatteryPackCode, ScrewOrderNum;
"""

SQL_POINTS = """
SELECT p.RouteCode, p.ScrewBoltNo, p.PointX, p.PointY, p.Sort, p.ScrewGunNo
FROM Pack_RouteProcessTightenPosition p
ORDER BY p.RouteCode, p.Sort;
"""


def _bolt_key(row):
    # 一颗螺栓的唯一键优先 ScrewBoltNo / TightenPositionId；TightenId 是一次
    # 拧紧作业（可能含多颗螺栓），放最后，避免把整包算成 1 颗。
    return str(
        K.field(row, "ScrewBoltNo", "TightenPositionId", "TightenId", default="")
    ).strip()


def cmd_pack(args):
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode")
    result_col = K.column(rows, "Result")
    ng = str(args.ng)
    packs = {}
    for row in rows:
        pack = str(K.field(row, pack_col, default="")).strip() or "(空)"
        packs.setdefault(pack, []).append(row)
    table = []
    bad = 0
    for pack, items in packs.items():
        ng_count = sum(1 for item in items if str(K.field(item, result_col, default="")).strip() == ng)
        bolts = len({_bolt_key(item) for item in items})
        shortage = ""
        if args.expect_bolts and bolts < args.expect_bolts:
            shortage = f"缺 {args.expect_bolts - bolts} 颗"
        ok = ng_count == 0 and not shortage
        bad += 0 if ok else 1
        table.append([pack, str(len(items)), str(bolts), str(ng_count), shortage or "-",
                      "OK" if ok else "NG"])
    table.sort(key=lambda r: (r[5] == "OK", r[0]))
    print("# 包级一次合格率")
    print()
    print(K.md(table[:40], ["电池包", "记录数", "螺栓数", "NG 螺栓", "缺螺栓", "包级判定"]))
    if len(table) > 40:
        print(f"\n> 仅显示前 40 个包（共 {len(table)} 个）。")
    print()
    print(K.md([
        ["包数", str(len(table))],
        ["一次合格包数", f"{len(table) - bad}"],
        ["包级一次合格率", K.pct(len(table) - bad, len(table))],
    ], ["指标", "值"]))
    return 0


def cmd_points(args):
    rows = K.read_rows(args.csv)
    bolt_col = K.column(rows, "ScrewBoltNo")
    torque_col = K.column(rows, "Torque")
    result_col = K.column(rows, "Result")
    groups = {}
    for row in rows:
        value = K.as_float(K.field(row, torque_col))
        if value is None:
            continue
        bolt = str(K.field(row, bolt_col, default="(空)")).strip()
        groups.setdefault(bolt, []).append((value, row))
    table = []
    all_sigma = []
    for bolt, items in groups.items():
        values = [v for v, _ in items]
        res = K.meslib().cpk(values)
        ng = sum(1 for _, row in items
                 if str(K.field(row, result_col, default="")).strip() == str(args.ng))
        sigma = statistics.stdev(values) if len(values) > 1 else 0.0
        all_sigma.append(sigma)
        lower = K.as_float(K.field(items[0][1], "TorqueMin"))
        upper = K.as_float(K.field(items[0][1], "TorqueMax"))
        mid = (lower + upper) / 2 if lower is not None and upper is not None else None
        offset = (res["mean"] - mid) if mid is not None else None
        table.append([bolt, str(res["n"]), K.fmt(res["mean"], 3), K.fmt(sigma, 3),
                      K.fmt(res["min"], 3), K.fmt(res["max"], 3),
                      f"{ng}（{K.pct(ng, res['n'])}）", K.fmt(offset, 3)])
    table.sort(key=lambda r: -float(r[3]))
    print("# 单点扭矩分布（按 σ 降序）")
    print()
    print(K.md(table, ["点位", "n", "均值", "σ", "最小", "最大", "NG", "偏离中值"]))
    if all_sigma:
        mean_sigma = sum(all_sigma) / len(all_sigma)
        print()
        print(f"整体平均 σ = {mean_sigma:.3f}；σ 明显高于此值（>1.5 倍）的点位优先查夹具/枪头。")
    return 0


def cmd_drift(args):
    rows = K.read_rows(args.csv)
    lower_col = K.column(rows, "TorqueMin")
    upper_col = K.column(rows, "TorqueMax")
    stamp_col = K.column(rows, "FinishTime", "StartTime")
    values = {}
    for row in rows:
        lower = K.field(row, lower_col)
        upper = K.field(row, upper_col)
        if lower is None or upper is None:
            continue
        key = f"{str(lower).strip()} ~ {str(upper).strip()}"
        stamp = K.parse_dt(K.field(row, stamp_col))
        entry = values.setdefault(key, {"count": 0, "first": stamp, "last": stamp})
        entry["count"] += 1
        if stamp and (entry["first"] is None or stamp < entry["first"]):
            entry["first"] = stamp
        if stamp and (entry["last"] is None or stamp > entry["last"]):
            entry["last"] = stamp
    table = []
    for key, info in sorted(values.items(), key=lambda kv: -kv[1]["count"]):
        table.append([key, str(info["count"]),
                      info["first"].strftime("%Y-%m-%d %H:%M") if info["first"] else "-",
                      info["last"].strftime("%Y-%m-%d %H:%M") if info["last"] else "-"])
    print("# 限值漂移检查")
    print()
    if len(table) <= 1:
        print("数据内限值一致，未发现漂移。")
    else:
        print(K.md(table, ["Torque 限值区间", "条数", "首次出现", "最后出现"]))
        print()
        print("> 同一分析窗口内出现多套限值 = 中途改过工艺/程序版本，按时间切开分段分析。")
    return 0


def cmd_sequence(args):
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode")
    order_col = K.column(rows, "ScrewOrderNum", "ScrewBoltNo")
    if args.pack:
        rows = [r for r in rows if str(K.field(r, pack_col, default="")).strip() == args.pack]
        if not rows:
            K.fail(f"CSV 里没有电池包 {args.pack}")
    groups = {}
    for row in rows:
        groups.setdefault(str(K.field(row, pack_col, default="")).strip(), []).append(row)
    table = []
    for pack, items in groups.items():
        orders = [K.as_int(K.field(item, order_col)) for item in items]
        orders = [o for o in orders if o is not None]
        dupes = sorted({o for o in orders if orders.count(o) > 1})
        missing = [i for i in range(1, (max(orders) if orders else 0) + 1) if i not in orders]
        if dupes or missing:
            table.append([pack, str(len(items)), ",".join(map(str, dupes)) or "-",
                          ",".join(map(str, missing)) or "-"])
    print("# 螺栓顺序异常")
    print()
    print(K.md(table, ["电池包", "记录数", "重复序号", "缺失序号"]) if table
          else "未发现顺序异常（序号唯一且连续）。")
    return 0


def cmd_position_map(args):
    table = K.table_check(args.route or "Pack_RouteProcessTightenPosition")
    rows = []
    for col in table["columns"]:
        rows.append([col["name"], col["type"], col["comment"] or ""])
    print(f"# 点位图配置表 · {K.meslib().short(table['table'])}")
    print()
    print(K.md(rows, ["列", "类型", "注释"]))
    print()
    print("> 点位图（`PointX/PointY/Sort/ScrewGunNo`）与实测顺序对照，可定位「点位图与实际打紧顺序不一致」。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "screw"):
        K.sql_block("拧紧数据取数", SQL_SCREW, ["必须带 `IsDeleted = 0`；返修用 `ReworkStatus` 区分。"])
    if args.pack in ("all", "points"):
        K.sql_block("点位图配置", SQL_POINTS, ["`ScrewGunNo` 用于判断双枪是否被区分。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tightening", description="拧紧工艺数据分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("pack", help="包级一次合格率")
    p.add_argument("--csv", required=True)
    p.add_argument("--ng", default="0")
    p.add_argument("--expect-bolts", dest="expect_bolts", type=int, default=8,
                   help="工艺要求的螺栓数，默认 8")
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("points", help="单点扭矩分布与 NG 排行")
    p.add_argument("--csv", required=True)
    p.add_argument("--ng", default="0")
    p.set_defaults(func=cmd_points)

    p = sub.add_parser("drift", help="限值漂移（同一窗口出现多套限值）")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_drift)

    p = sub.add_parser("sequence", help="螺栓顺序异常")
    p.add_argument("--csv", required=True)
    p.add_argument("--pack", default=None, help="只看某个电池包")
    p.set_defaults(func=cmd_sequence)

    p = sub.add_parser("position-map", help="点位图配置表结构")
    p.add_argument("--route", default=None, help="表名，默认 Pack_RouteProcessTightenPosition")
    p.set_defaults(func=cmd_position_map)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "以 `Pack_BatteryScrew` 一螺栓一次拧紧为粒度，算包级一次合格率、单点偏差、限值漂移、"
            "螺栓顺序异常，并关联点位图定位夹具/枪头/标定问题。",
            [
                ("pack --csv screw.csv", "包级一次合格率", "离线"),
                ("points --csv screw.csv", "单点扭矩分布与 NG 排行", "离线"),
                ("drift --csv screw.csv", "限值漂移", "离线"),
                ("sequence --csv screw.csv [--pack PK...]", "螺栓顺序异常", "离线"),
                ("position-map [--route ...]", "点位图配置表结构", "离线"),
                ("sql [--pack screw|points]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_BatteryScrew", "Pack_RouteProcessTightenPosition", "Pack_RouteProcess"],
            notes=["8 颗螺栓混算 Cpk 会得到假的好数字，必须按点位分组。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
