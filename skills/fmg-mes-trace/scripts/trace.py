# -*- coding: utf-8 -*-
"""全链路追溯（电池包 → 电芯 → 物料 → 螺丝 → 测试）。

口径来源：``skills/fmg-mes-trace/SKILL.md``

追溯靠**合表**而不是单表查询：把 5 类事件表按电池包条码拼成一条时间线，再看
5 个断点（主档缺失 / 无工步 / 无物料绑定 / 无扭矩记录 / 无测试记录）哪个为空。

事件表都没有 `IsDeleted` 列，不要加软删除条件——加了会直接报错。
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

SKILL = "fmg-mes-trace"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("追溯断链（五项任一断）", "`gaps` 命中非空", "阻断", "断链批次不出货；按包码 → 模组 → 电芯逐级补录，补齐后用 `gaps` 复验", "质量", "立即"),
    ("反查范围过大", "`reverse` 命中超过 10 万条", "提示", "缩小时间窗或按设备/工单分批，避免拖垮库也不便于人工核对", "IT", "记入周报"),
    ("跨版本路线追溯", "`chain` 显示同一包跨了两个路线版本", "重要", "结论中标注「推断」，跨版本工步对应关系需工艺确认", "工艺", "24 小时内"),
    ("数据未落库", "`forward` / `reverse` 查不到应有记录", "阻断", "查落库服务与队列积压；未落库期间的包按「追溯不可用」处理", "IT + 质量", "立即"),
]

STAGES = [
    ("00-主档", "Pack_BatteryPackInfo", "BatteryPackCode", "CreateTime"),
    ("01-过站", "Pack_StationCrossInfo", "BatteryPackCode", "CreateTime"),
    ("02-生命周期", "Pack_RouteProcessLifeCycle", "BatteryPackCode", "StartTime"),
    ("03-物料", "Pack_BatteryMaterial", "BatteryPackCode", "FinishTime"),
    ("04-扭矩", "Pack_BatteryScrew", "BatteryPackCode", "FinishTime"),
    ("05-测试", "Pack_TestEOL", "BatteryPackCode", "StartTime"),
]

SQL_TRACE = """
SELECT '00-主档' AS Stage, BatteryPackCode, CreateTime AS EventTime
FROM Pack_BatteryPackInfo WHERE BatteryPackCode = '{pack}'
UNION ALL
SELECT '01-过站', BatteryPackCode, CreateTime
FROM Pack_StationCrossInfo WHERE BatteryPackCode = '{pack}'
UNION ALL
SELECT '02-生命周期', BatteryPackCode, StartTime
FROM Pack_RouteProcessLifeCycle WHERE BatteryPackCode = '{pack}' AND IsDeleted = 0
UNION ALL
SELECT '03-物料', BatteryPackCode, FinishTime
FROM Pack_BatteryMaterial WHERE BatteryPackCode = '{pack}' AND IsDeleted = 0
UNION ALL
SELECT '04-扭矩', BatteryPackCode, FinishTime
FROM Pack_BatteryScrew WHERE BatteryPackCode = '{pack}' AND IsDeleted = 0
UNION ALL
SELECT '05-测试', BatteryPackCode, StartTime
FROM Pack_TestEOL WHERE BatteryPackCode = '{pack}' AND IsDeleted = 0
ORDER BY EventTime;
"""


def cmd_forward(args):
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode", "PackCode", "SN")
    stage_col = None
    for name in ("Stage", "stage", "StageName", "Source"):
        try:
            stage_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    time_col = None
    for name in ("EventTime", "CreateTime", "StartTime", "Time"):
        try:
            time_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if args.pack:
        rows = [r for r in rows if str(K.field(r, pack_col, default="")).strip() == args.pack]
        if not rows:
            print(f"# 正向追溯 {args.pack}\n\n没有命中记录，检查条码是否带空格。")
            return 0
    items = [(K.parse_dt(K.field(r, time_col)) if time_col else None, r) for r in rows]
    items.sort(key=lambda x: (x[0] is None, x[0]))
    table = []
    for stamp, row in items[: args.limit]:
        table.append([
            str(K.field(row, stage_col, default="-")) if stage_col else "-",
            str(K.field(row, pack_col, default="-")),
            stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else "-",
        ])
    print(f"# 全链路时间线（{len(rows)} 个事件，显示前 {min(args.limit, len(table))} 条）")
    print()
    print(K.md(table, ["阶段", "电池包", "时间"]))
    if args.pack:
        present = {str(K.field(r, stage_col, default="")).strip() for r in rows} if stage_col else set()
        missing = [label for label, *_ in STAGES if label not in present] if stage_col else []
        if missing:
            print()
            print(f"**断点**：缺少阶段 {', '.join(missing)}")
    return 0


def cmd_reverse(args):
    if not args.lot and not args.equipment:
        K.fail("请给 `--lot` 或 `--equipment`")
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode", "PackCode", "SN")
    if args.lot:
        col = K.column(rows, "LotNo", "MaterialLotNo", "BatchNo")
        value = args.lot
    else:
        col = K.column(rows, "EquipmentCode", "Equipment", "MachineCode")
        value = args.equipment
    hits = [row for row in rows if str(K.field(row, col, default="")).strip() == value]
    packs = sorted({str(K.field(row, pack_col, default="")).strip() for row in hits if K.field(row, pack_col)})
    print(f"# 反向追溯 · {'批次' if args.lot else '设备'} {value}")
    print()
    print(K.md([["命中记录", str(len(hits))], ["涉及电池包", str(len(packs))]], ["指标", "值"]))
    print()
    if packs:
        print(K.md([[p] for p in packs[:40]], ["电池包"]))
        if len(packs) > 40:
            print(f"\n> 仅列前 40 个（共 {len(packs)} 个）。")
        print()
        print("> 反向追溯到包后，必须逐个再跑 `forward --pack <条码>` 才能确认影响范围。")
    return 0


def cmd_gaps(args):
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode", "PackCode", "SN")
    stage_col = None
    for name in ("Stage", "stage", "StageName", "Source"):
        try:
            stage_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not stage_col:
        K.fail("CSV 缺少 Stage 列，无法判断断点")
    label2index = {label: i for i, (label, *_) in enumerate(STAGES)}
    by_pack = {}
    for row in rows:
        pack = str(K.field(row, pack_col, default="")).strip()
        stage = str(K.field(row, stage_col, default="")).strip()
        by_pack.setdefault(pack, set()).add(stage)
    summary = {label: 0 for label, *_ in STAGES}
    worst = []
    for pack, stages in by_pack.items():
        missing = [label for label in summary if label not in stages]
        for label in missing:
            summary[label] += 1
        if missing:
            worst.append([pack, ", ".join(sorted(missing, key=lambda s: label2index[s]))])
    table = [[label, str(count), K.pct(count, len(by_pack))] for label, count in summary.items()]
    print(f"# 断点统计（{len(by_pack)} 个电池包）")
    print()
    print(K.md(table, ["阶段", "缺失包数", "缺失率"]))
    print()
    if worst:
        print(K.md(worst[:20], ["电池包", "缺失阶段"]))
        print()
        print("> 缺失率最高的阶段就是追溯断链点，优先补该环节的数据采集。")
    else:
        print("所有电池包 6 个阶段齐全。")
    return 0


def cmd_chain(args):
    if not args.cell:
        K.fail("请给 `--cell <电芯条码>`")
    print(f"# 电芯 → 模组 → 电池包（{args.cell}）")
    print()
    print("该链路跨 3 张表，需要逐级查询：")
    print()
    K.sql_block("电芯向上追溯", f"""
SELECT b.BatteryPackCode, m.ModuleBarcode, mm.CellPosition, c.cell_barcode
FROM Module_ModuleMaterial mm
JOIN Module_ModuleBarcode m ON m.Id = mm.ModuleId
JOIN Pack_BatteryMaterial b ON b.MaterialSerialNo = m.ModuleBarcode
LEFT JOIN Module_CellIncomingData c ON c.cell_barcode = mm.CellBarcode
WHERE mm.CellBarcode = '{args.cell}';
""".strip(), ["`CellPosition` 用于定位电芯在模组内的物理位置，是失效分析的关键。"])
    return 0


def cmd_sql(args):
    pack = getattr(args, "pack", None)
    if not pack or pack in {"all", "tour"}:
        pack = "<BatteryPackCode>"
    K.sql_block("全链路合表查询", SQL_TRACE.format(pack=pack),
                ["把 `<BatteryPackCode>` 换成实际包码；事件表无 `IsDeleted`，只有主档/生命周期/物料有软删除标记。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="trace", description="全链路追溯")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("forward", help="正向时间线")
    p.add_argument("--csv", required=True, help="合表后的时间线 CSV")
    p.add_argument("--pack", default=None)
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_forward)

    p = sub.add_parser("reverse", help="按批次/设备反查电池包")
    p.add_argument("--csv", required=True)
    p.add_argument("--lot", default=None)
    p.add_argument("--equipment", default=None)
    p.set_defaults(func=cmd_reverse)

    p = sub.add_parser("gaps", help="断点统计")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_gaps)

    p = sub.add_parser("chain", help="电芯→模组→电池包")
    p.add_argument("--cell", default=None)
    p.set_defaults(func=cmd_chain)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印合表 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "把主档 / 过站 / 生命周期 / 物料 / 扭矩 / 测试 6 类事件按电池包拼成时间线，"
            "做正向追溯、反向追溯与 5 类断点统计。",
            [
                ("forward --csv timeline.csv --pack PACK0001", "正向时间线", "离线"),
                ("reverse --csv timeline.csv --lot LOT20261101", "按批次反查", "离线"),
                ("gaps --csv timeline.csv", "断点统计", "离线"),
                ("chain --cell CELL001", "电芯→模组→包", "需取数"),
                ("sql", "打印合表 SQL", "需取数"),
            ],
            tables=["Pack_BatteryPackInfo", "Pack_StationCrossInfo", "Pack_RouteProcessLifeCycle",
                    "Pack_BatteryMaterial", "Pack_BatteryScrew", "Pack_TestEOL"],
            notes=["事件表没有 `IsDeleted`，加了条件会直接报错；主档是 `Pack_BatteryPackInfo`，"
                   "扭矩是 `Pack_BatteryScrew`，测试主表是 `Pack_TestEOL`（没有 `Pack_BatteryPack` / "
                   "`Pack_TorqueRecord` / `Pack_TestData` 这三张表）。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
