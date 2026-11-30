# -*- coding: utf-8 -*-
"""物料绑定与批次对账。

口径来源：``skills/fmg-mes-material-bind/SKILL.md``

* 三表分工：`Pack_BatteryMaterial`（包×物料×条码）、`Pack_BatteryMaterialBatch`（批次×工站，
  记 `Quantity/ConsumeNum/ExpiredDate`）、`Module_ModuleMaterial`（模组×电芯×`CellPosition`）；
* 对账核心：绑定明细合计 vs 批次已扣 `ConsumeNum`，差额不为 0 就是账实不符；
* 风险：同条码绑多包、已下线未解绑（`IsUnbind = 0` 且 `PackStatus IN (1,2)`）、超期上料。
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

SKILL = "fmg-mes-material-bind"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("物料对不上账（BOM 用量 ≠ 绑定数）", "`reconcile` 存在非零差异", "阻断", "1) 隔离该批次；2) 现场盘点；3) 差异写清是漏扫还是多扫", "生产 + 质量", "立即"),
    ("一包多绑（同一电芯绑多个包）", "`reconcile` 命中电芯码重复", "阻断", "追溯链被污染，先锁定受影响的包码，再逐条解绑重建", "质量", "立即"),
    ("超期物料", "`risks` 命中超过有效期", "重要", "1) 隔离评估；2) 需要特采的走特采单并留痕", "质量", "24 小时内"),
    ("断料 / 欠料", "`shortage` 为非空清单", "重要", "按清单补料或调整排产，不要用替代料顶替（会污染 BOM 追溯）", "生产", "24 小时内"),
    ("电芯位置缺失", "`risks` 位置列为空", "提示", "补录位置；补不了的该包不允许做模组级追溯查询", "数据管理员", "记入周报"),
]

SQL_BATCH = """
SELECT Id, MaterialId AS MaterialCode, MaterialName, ProductNo, LotNo, StationCode,
       Quantity, ConsumeNum, DownQuantity, IsDown, IsRunout, ExpiredDate,
       CreateTime AS BindTime, IsDeleted
FROM Pack_BatteryMaterialBatch
WHERE IsDeleted = 0;
"""

SQL_BIND = """
SELECT Id, BatteryPackCode, MaterialId AS MaterialCode, MaterialSerialNo,
       LotNo, Quantity, ProductNo, FinishTime AS BindTime, ReworkStatus, IsDeleted
FROM Pack_BatteryMaterial
WHERE IsDeleted = 0;
"""


def cmd_reconcile(args):
    batch_rows = K.read_rows(args.csv)
    bind_rows = K.read_rows(args.bind)
    batch_key = K.column(batch_rows, "MaterialCode")
    lot_col = K.column(batch_rows, "LotNo")
    consume_col = K.column(batch_rows, "ConsumeNum")
    batches = {}
    for row in batch_rows:
        key = (str(K.field(row, batch_key, default="")).strip(),
               str(K.field(row, lot_col, default="")).strip())
        consume = K.as_float(K.field(row, consume_col)) or 0.0
        entry = batches.setdefault(key, {"consume": 0.0, "quantity": 0.0, "ids": []})
        entry["consume"] += consume
        entry["quantity"] += K.as_float(K.field(row, "Quantity")) or 0.0
        entry["ids"].append(str(K.field(row, "Id", default="")))
    bind_key = K.column(bind_rows, "MaterialCode")
    bind_lot = K.column(bind_rows, "LotNo")
    bound = {}
    for row in bind_rows:
        key = (str(K.field(row, bind_key, default="")).strip(),
               str(K.field(row, bind_lot, default="")).strip())
        bound[key] = bound.get(key, 0.0) + (K.as_float(K.field(row, "Quantity")) or 0.0)
    table = []
    for key in sorted(set(batches) | set(bound)):
        consumed = batches.get(key, {}).get("consume", 0.0)
        bound_qty = bound.get(key, 0.0)
        diff = bound_qty - consumed
        if abs(diff) < 1e-6:
            continue
        table.append([key[0], key[1], K.fmt(consumed, 2), K.fmt(bound_qty, 2), K.fmt(diff, 2)])
    print("# 批次对账（绑定明细合计 vs 批次已扣）")
    print()
    print(K.md(table[:40], ["物料", "批次", "ConsumeNum", "绑定合计", "差额"]) if table
          else "批次已扣与绑定明细合计一致。")
    if len(table) > 40:
        print(f"\n> 仅显示前 40 条差异（共 {len(table)} 条）。")
    print()
    print("> 差额为正 = 绑定了但批次没扣（漏扣）；为负 = 扣了但没绑定（漏扫/解绑未回写）。")
    return 0


def cmd_risks(args):
    rows = K.read_rows(args.csv)
    barcode_col = K.column(rows, "MaterialBarcode", "MaterialSerialNo")
    pack_col = K.column(rows, "BatteryPackCode")
    unbind_col = None
    try:
        unbind_col = K.column(rows, "IsUnbind")
    except SystemExit:
        unbind_col = None
    expire_col = None
    try:
        expire_col = K.column(rows, "ExpiredDate")
    except SystemExit:
        expire_col = None
    packs = {}
    for row in rows:
        barcode = str(K.field(row, barcode_col, default="")).strip()
        pack = str(K.field(row, pack_col, default="")).strip()
        if barcode:
            packs.setdefault(barcode, set()).add(pack)
    multi = [[code, str(len(ps)), ", ".join(sorted(ps))] for code, ps in packs.items() if len(ps) > 1]
    print("# 绑定风险检查")
    print()
    print(f"## 同一物料条码绑定多个电池包（{len(multi)} 条）")
    print()
    print(K.md(multi[:20], ["条码", "包数", "电池包"]) if multi else "无")
    forced = []
    overdue = 0
    if expire_col:
        for row in rows:
            stamp = K.parse_dt(K.field(row, "BindTime"))
            expired = K.parse_dt(K.field(row, expire_col))
            if stamp and expired and stamp > expired:
                overdue += 1
                if str(K.field(row, "IsForced", default="0")).strip() in {"1", "1.0", "true", "True"}:
                    forced.append([str(K.field(row, pack_col, default="-")),
                                   str(K.field(row, "MaterialCode", default="-")),
                                   expired.strftime("%Y-%m-%d")])
        print()
        print(f"## 超期上料：{overdue} 条（其中强制放行 {len(forced)} 条）")
        print()
        if forced:
            print(K.md(forced[:20], ["电池包", "物料", "有效期"]))
    unbind = 0
    if unbind_col:
        unbind = sum(1 for row in rows if str(K.field(row, unbind_col, default="0")).strip() in {"0", "0.0"})
        print()
        print(f"## 未解绑记录：{unbind} / {len(rows)}")
        print()
        print("> 未解绑本身不算错，需要 join 包主档看 `PackStatus`；已下线未解绑才是问题。")
    return 0


def cmd_shortage(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, "MaterialCode")
    quantity_col = K.column(rows, "Quantity")
    consume_col = K.column(rows, "ConsumeNum")
    expire_col = None
    try:
        expire_col = K.column(rows, "ExpiredDate")
    except SystemExit:
        expire_col = None
    now = datetime.now()
    groups = {}
    for row in rows:
        key = str(K.field(row, code_col, default="(空)")).strip()
        entry = groups.setdefault(key, {"left": 0.0, "lots": 0, "expire_days": None})
        entry["left"] += (K.as_float(K.field(row, quantity_col)) or 0.0) - \
                         (K.as_float(K.field(row, consume_col)) or 0.0)
        entry["lots"] += 1
        expired = K.parse_dt(K.field(row, expire_col)) if expire_col else None
        if expired:
            days = (expired - now).days
            entry["expire_days"] = days if entry["expire_days"] is None else min(entry["expire_days"], days)
    table = []
    for material, entry in groups.items():
        table.append([material, str(entry["lots"]), K.fmt(entry["left"], 2),
                      "-" if entry["expire_days"] is None else str(entry["expire_days"])])
    table.sort(key=lambda r: float(r[2]))
    print("# 断料预警（剩余量 = Quantity - ConsumeNum）")
    print()
    print(K.md(table[: args.top], ["物料", "批次数", "剩余量", "最近到期(天)"]) if table else "（无数据）")
    print()
    print("> 可用工时 ≈ 剩余量 / 单包用量 × 节拍；到期天数 ≤ 0 表示已过期。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "batch"):
        K.sql_block("批次表取数", SQL_BATCH, ["`ConsumeNum` 是已扣数量，用于和绑定明细对账；批次表没有 `MaterialCode`/`BindTime`，已用 `MaterialId`/`CreateTime` 别名对齐。"])
    if args.pack in ("all", "bind"):
        K.sql_block("绑定明细取数", SQL_BIND, ["`Pack_BatteryMaterial` 没有 `MaterialBarcode`/`IsUnbind`/`UnbindTime`，物料条码用 `MaterialSerialNo`。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="material-bind", description="物料绑定与批次对账")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("reconcile", help="批次已扣 vs 绑定明细合计")
    p.add_argument("--csv", required=True, help="批次表 CSV")
    p.add_argument("--bind", required=True, help="绑定明细 CSV")
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser("risks", help="重复绑定/超期上料/未解绑")
    p.add_argument("--csv", required=True, help="绑定明细 CSV")
    p.set_defaults(func=cmd_risks)

    p = sub.add_parser("shortage", help="断料预警")
    p.add_argument("--csv", required=True, help="批次表 CSV")
    p.add_argument("--top", type=int, default=10)
    p.set_defaults(func=cmd_shortage)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "对账电池包物料绑定与批次扣减，识别重复绑定、超期上料、已下线未解绑与断料风险。",
            [
                ("reconcile --csv batch.csv --bind bind.csv", "批次对账", "离线"),
                ("risks --csv bind.csv", "重复绑定/超期/未解绑", "离线"),
                ("shortage --csv batch.csv --top 10", "断料预警", "离线"),
                ("sql [--pack batch|bind]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_BatteryMaterial", "Pack_BatteryMaterialBatch", "Module_ModuleMaterial"],
            notes=["对账口径是「绑定明细合计 vs 批次 ConsumeNum」，不是 vs Quantity。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
