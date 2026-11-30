# -*- coding: utf-8 -*-
"""工单进度与 BOM 齐套核算。

口径来源：``skills/fmg-mes-workorder-bom/SKILL.md``

* 工单已达成的“已生产数”优先取 `Factory_WorkOrder.ProducedQty`；Pack 工单 ERP 为 0 时
  回退 `Pack_BatteryPackInfo` 条码数。模组/电芯工单不能用 Pack 条码数；
* 达成率 = 已生产数 / `RequiredQty`；Pack 良品 = `PackStatus = 1` 单独展示；
* 模组/电芯没有 Pack 良品判定，输出 `—`，不能当 0；
* 齐套 = `SUM(绑定数量) / (单包用量 × 包数)`，单包用量来自 `BomItem.Quantity`；
* 领料单重复提交看 `MaterialSerialNo` 是否在同单内出现多次。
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

SKILL = "fmg-mes-workorder-bom"


def _find_column(rows, *names):
    """在 CSV 表头里找一个可用列名；不调用会打印错误的 K.column。"""
    if not rows:
        K.fail("CSV 没有数据行")
    keys = set(rows[0].keys())
    for name in names:
        if name in keys:
            return name
    K.fail(f"CSV 缺少列：{' / '.join(names)}；实际列：{', '.join(rows[0].keys())}")

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("超产（实际产出 > 计划）", "`progress` 超出计划数量", "重要", "1) 停投产；2) 核对是否跨工单串号；3) 多出的包单独隔离确认归属", "生产", "24 小时内"),
    ("零产出", "`progress` 计划 > 0 但实际为 0", "重要", "查是否未开工、未回传，或工单号与包码对不上", "生产", "24 小时内"),
    ("孤儿包（不属于任何工单）", "`anomaly` 命中", "阻断", "追溯无法归批：先冻结，再按生产时间窗回找工单", "质量", "立即"),
    ("BOM 缺项 / 用量为 0", "`bom-check` 命中", "阻断", "停投产，补齐 BOM 后重下发；缺项会导致漏投料", "工艺", "立即"),
    ("工单接收异常（接收数 ≠ 下发数）", "`receive` 差异非零", "重要", "重推工单并核对条数，差异期间按实际接收数为准", "IT", "24 小时内"),
]

SQL_ORDER = """
SELECT Id, WorkOrderCode AS OrderNo, OrderType, CustomerPartNo AS ProductPN,
       RequiredQty, ProducedQty, OrderStatus,
       PlanStart AS PlanStartTime, PlanEnd AS PlanEndTime
FROM Factory_WorkOrder
WHERE IsDeleted = 0
  AND ISNULL(OrderStatus, '') NOT IN ('9', 'CLOSED', 'CANCELLED', '已关闭');
"""

SQL_BOM = """
SELECT Id, fmMaterialCode AS ProductPN, MaterialCode, Quantity AS UnitQty,
       IsNecessary AS IsKeyMaterial
FROM Factory_BomItem
WHERE IsDeleted = 0;
"""


def _order_type_of(row, order_type_col):
    if not order_type_col:
        return 0
    try:
        return K.as_int(K.field(row, order_type_col)) or 0
    except Exception:
        return 0


def cmd_progress(args):
    orders = K.read_rows(args.orders_csv)
    packs = K.read_rows(args.packs_csv) if args.packs_csv else []
    order_col = K.column(orders, "OrderNo", "WorkOrderNo")
    required_col = K.column(orders, "RequiredQty")
    pn_col = None
    try:
        pn_col = K.column(orders, "ProductPN", "MaterialCode")
    except SystemExit:
        pn_col = None
    produced_col = None
    try:
        produced_col = K.column(orders, "ProducedQty")
    except SystemExit:
        produced_col = None
    order_type_col = None
    try:
        order_type_col = K.column(orders, "OrderType")
    except SystemExit:
        order_type_col = None
    actual, finished, status_col = {}, {}, None
    if packs:
        pack_col = K.column(packs, "BatteryPackCode", "PackCode", "SN")
        order_ref = _find_column(
            packs, "OrderNo", "WorkOrderNo", "WorkOrderCode", "WorkOrderId"
        )
        try:
            status_col = K.column(packs, "PackStatus")
        except SystemExit:
            status_col = None
        for row in packs:
            key = str(K.field(row, order_ref, default="")).strip()
            actual[key] = actual.get(key, 0) + 1
            if status_col and str(K.field(row, status_col, default="")).strip() in {"1", "1.0"}:
                finished[key] = finished.get(key, 0) + 1

    table = []
    for row in orders:
        order = str(K.field(row, order_col, default="")).strip()
        required = K.as_int(K.field(row, required_col)) or 0
        order_type = _order_type_of(row, order_type_col)
        produced = K.as_int(K.field(row, produced_col)) if produced_col else 0
        pack_made = actual.get(order, 0)
        # 已生产主口径：优先 ERP ProducedQty；为 0 时 Pack 工单回退电池包条码数。
        made = produced if produced > 0 else (pack_made if order_type in (0, 4) else 0)
        good = finished.get(order, 0) if order_type == 4 and status_col else None
        good_text = str(good) if good is not None else "—"
        rate = K.pct(made, required) if required else "-"
        verdict = (
            "超额" if required and made > required
            else ("达成" if required and made >= required else ("无产出" if made == 0 else "进行中"))
        )
        table.append([
            order,
            str(K.field(row, pn_col, default="-")) if pn_col else "-",
            str(required), str(made), good_text, rate, verdict,
        ])
    table.sort(key=lambda r: r[0])
    print("# 工单进度（已生产数优先 ERP ProducedQty，Pack 回退电池包条码）")
    print()
    header = ["工单", "产品", "计划", "已生产", "Pack良品", "达成率", "判定"]
    print(K.md(table, header) if table else "（无工单）")
    print()
    print("> 模组/电芯工单没有 Pack 良品判定，Pack良品显示 `—`，不能当 0；")
    print("> 无 Pack CSV 时仍可用订单 CSV 的 ProducedQty 算已生产。")
    return 0


def cmd_anomaly(args):
    orders = K.read_rows(args.orders_csv)
    packs = K.read_rows(args.packs_csv) if args.packs_csv else []
    order_col = K.column(orders, "OrderNo", "WorkOrderNo")
    required_col = K.column(orders, "RequiredQty")
    produced_col = None
    try:
        produced_col = K.column(orders, "ProducedQty")
    except SystemExit:
        produced_col = None
    order_type_col = None
    try:
        order_type_col = K.column(orders, "OrderType")
    except SystemExit:
        order_type_col = None
    order_set = {str(K.field(r, order_col, default="")).strip() for r in orders}
    actual, orphans = {}, []
    if packs:
        pack_col = K.column(packs, "BatteryPackCode", "PackCode", "SN")
        order_ref = _find_column(
            packs, "OrderNo", "WorkOrderNo", "WorkOrderCode", "WorkOrderId"
        )
        for row in packs:
            key = str(K.field(row, order_ref, default="")).strip()
            actual[key] = actual.get(key, 0) + 1
            if key and key not in order_set:
                orphans.append([str(K.field(row, pack_col, default="-")), key])
    issues = []
    for row in orders:
        order = str(K.field(row, order_col, default="")).strip()
        required = K.as_int(K.field(row, required_col)) or 0
        order_type = _order_type_of(row, order_type_col)
        produced = K.as_int(K.field(row, produced_col)) if produced_col else 0
        made = produced if produced > 0 else (actual.get(order, 0) if order_type in (0, 4) else 0)
        if required and made > required:
            issues.append([order, "超产", f"已生产 {made} > 计划 {required}"])
        if required and made == 0:
            issues.append([order, "零产出", f"计划 {required}，已生产 0"])
    print("# 工单异常检测")
    print()
    if issues:
        print(K.md(issues, ["工单", "问题", "详情"]))
    else:
        print("没有超产/零产出工单。")
    print()
    print(f"## 无归属工单的电池包（{len(orphans)} 个）")
    print()
    print(K.md(orphans[:20], ["电池包", "工单号"]) if orphans else "无")
    print()
    print("> 模组/电芯工单不能用电池包条码数算产出；需用 ProducedQty 或对应 MES 表。")
    return 0


def cmd_kit(args):
    bom = K.read_rows(args.bom_csv)
    mats = K.read_rows(args.material_csv)
    bom_material = K.column(bom, "MaterialCode")
    unit_col = K.column(bom, "UnitQty", "Quantity", "Qty")
    pack_count = args.packs
    if args.packs_csv:
        packs = K.read_rows(args.packs_csv)
        pack_count = len(packs)
    mat_code = K.column(mats, "MaterialCode")
    bound_col = None
    for name in ("Quantity", "BoundQty", "Qty"):
        try:
            bound_col = K.column(mats, name)
            break
        except SystemExit:
            continue
    bound = {}
    for row in mats:
        key = str(K.field(row, mat_code, default="")).strip()
        bound[key] = bound.get(key, 0.0) + (K.as_float(K.field(row, bound_col)) or 0.0)
    table = []
    for row in bom:
        material = str(K.field(row, bom_material, default="")).strip()
        unit = K.as_float(K.field(row, unit_col)) or 0.0
        need = unit * pack_count
        have = bound.get(material, 0.0)
        rate = have / need if need else 0.0
        table.append((rate, [material, K.fmt(unit, 3), str(pack_count), K.fmt(need, 2), K.fmt(have, 2),
                             K.pct(rate * 100, 100) if need else "-",
                             "齐套" if need and have >= need else "缺料"]))
    table.sort(key=lambda pair: pair[0])
    table = [row for _, row in table]
    print(f"# BOM 齐套核算（{pack_count} 台）")
    print()
    print(K.md(table, ["物料", "单包用量", "计划台数", "需求", "已绑", "齐套率", "判定"]) if table
          else "（无 BOM 数据）")
    print()
    print("> 齐套率 = 已绑定数量 / (单包用量 × 计划台数)；缺料物料按缺口排序就是采购优先级。")
    return 0


def cmd_bom_check(args):
    bom = K.read_rows(args.bom_csv)
    pn_col = K.column(bom, "ProductPN")
    material_col = K.column(bom, "MaterialCode")
    unit_col = K.column(bom, "UnitQty", "Quantity", "Qty")
    groups = {}
    for row in bom:
        pn = str(K.field(row, pn_col, default="")).strip()
        groups.setdefault(pn, []).append(row)
    issues = []
    for pn, items in groups.items():
        seen = {}
        for row in items:
            material = str(K.field(row, material_col, default="")).strip()
            seen[material] = seen.get(material, 0) + 1
        for material, count in seen.items():
            if count > 1:
                issues.append([pn, material, f"重复出现 {count} 次"])
        for row in items:
            unit = K.as_float(K.field(row, unit_col))
            if unit is None or unit <= 0:
                issues.append([pn, str(K.field(row, material_col, default="")), f"用量非法 {K.field(row, unit_col)}"])
    print("# BOM 结构检查")
    print()
    print(f"产品数 {len(groups)}，BOM 行数 {len(bom)}。")
    print()
    print(K.md(issues, ["产品", "物料", "问题"]) if issues else "未发现重复物料或非法用量。")
    return 0


def cmd_receive(args):
    rows = K.read_rows(args.csv)
    serial_col = None
    for name in ("MaterialSerialNo", "SerialNo", "Barcode"):
        try:
            serial_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not serial_col:
        K.fail("CSV 缺少条码列（MaterialSerialNo）")
    counter = {}
    for row in rows:
        key = str(K.field(row, serial_col, default="")).strip()
        if key:
            counter[key] = counter.get(key, 0) + 1
    dupes = [[code, str(count)] for code, count in counter.items() if count > 1]
    print(f"# 领料单去重检查（{len(rows)} 行，{len(counter)} 个唯一条码）")
    print()
    print(K.md(dupes[:30], ["条码", "出现次数"]) if dupes
          else "没有重复条码，领料单无重复提交。")
    print()
    print("> 同一领料单内条码重复 = 重复提交；跨单重复才是正常的多次分批领料。")
    return 0


def cmd_fields(args):
    print("# 关键字段语义")
    print()
    print(K.md([
        ["Factory_WorkOrder.OrderStatus", "整型码", "取值需先 `SELECT DISTINCT`；当前 0/2/4 均可能出现"],
        ["Factory_WorkOrder.OrderType", "1/2/3/4", "1 电芯 / 2 模组1P19S / 3 模组1P14S / 4 Pack"],
        ["Factory_WorkOrder.ProducedQty", "已生产主口径", "优先使用；ERP 为 0 时按工单类型回退 MES 记录数"],
        ["Pack_BatteryPackInfo.IslastOrder", "0/1", "尾单标记，影响备料策略"],
        ["Factory_BomItem.Quantity", "单包用量", "齐套分母"],
        ["Pack_BatteryMaterial.MaterialSerialNo", "物料条码", "去重键"],
    ], ["字段", "类型", "注意事项"]))
    return 0


def cmd_sql(args):
    if args.pack in ("all", "order"):
        K.sql_block("工单取数", SQL_ORDER,
                    ["工单主表是 `Factory_WorkOrder`，工单号列 `WorkOrderCode`、计划时间 `PlanStart/PlanEnd`。"])
    if args.pack in ("all", "bom"):
        K.sql_block("BOM 取数", SQL_BOM,
                    ["BOM 明细是 `Factory_BomItem`，产品料号列 `fmMaterialCode`。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="workorder-bom", description="工单进度与 BOM 齐套")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("progress", help="工单完工进度")
    p.add_argument("--orders-csv", dest="orders_csv", required=True)
    p.add_argument("--packs-csv", dest="packs_csv", default=None)
    p.set_defaults(func=cmd_progress)

    p = sub.add_parser("anomaly", help="超产/零产出/无归属")
    p.add_argument("--orders-csv", dest="orders_csv", required=True)
    p.add_argument("--packs-csv", dest="packs_csv", default=None)
    p.set_defaults(func=cmd_anomaly)

    p = sub.add_parser("kit", help="BOM 齐套核算")
    p.add_argument("--bom-csv", dest="bom_csv", required=True)
    p.add_argument("--material-csv", dest="material_csv", required=True)
    p.add_argument("--packs", type=int, default=100, help="计划台数（给 --packs-csv 时自动取）")
    p.add_argument("--packs-csv", dest="packs_csv", default=None)
    p.set_defaults(func=cmd_kit)

    p = sub.add_parser("bom-check", help="BOM 结构与用量检查")
    p.add_argument("--bom-csv", dest="bom_csv", required=True)
    p.set_defaults(func=cmd_bom_check)

    p = sub.add_parser("receive", help="领料单重复提交")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_receive)

    p = sub.add_parser("fields", help="关键字段语义")
    p.set_defaults(func=cmd_fields)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "以 ProducedQty 为已生产主口径，按 OrderType 对账 MES 记录数，"
            "检测超产/零产出/无归属，并按 BOM 单包用量核算齐套率与缺料优先级。",
            [
                ("progress --orders-csv orders.csv --packs-csv packs.csv", "工单进度", "离线"),
                ("anomaly --orders-csv orders.csv --packs-csv packs.csv", "工单异常", "离线"),
                ("kit --bom-csv bom.csv --material-csv material.csv --packs 100", "齐套核算", "离线"),
                ("bom-check --bom-csv bom.csv", "BOM 结构检查", "离线"),
                ("receive --csv receive.csv", "领料单去重", "离线"),
                ("fields", "字段语义", "-"),
                ("sql [--pack order|bom]", "打印取数 SQL", "需取数"),
            ],
            tables=["Factory_WorkOrder", "Factory_BomItem",
                    "Pack_BatteryPackInfo", "Pack_BatteryMaterial"],
            notes=["已生产数优先 ProducedQty；Pack 为 0 时回退条码数；模组/电芯不要用 Pack 表。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
