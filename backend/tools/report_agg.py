"""跨模块聚合与勾稽自检（生产 / 库存 / 采购 / 销售 / 工资）。

用法::

    python -m tools.report_agg                  # 全量聚合 + 12 项勾稽
    python -m tools.report_agg --tenant 1
    python -m tools.report_agg --json           # 结果另存 var/report-agg.json
    python -m tools.report_agg --strict         # 有勾稽不平时退出码 1

与 ``tools.tenant_health``（看**齐不齐**）、``tools.report_reconcile``
（看**报表引擎算得对不对**）互补，本脚本回答两个问题：

1. **聚合总量**：各模块单据规模与数量/金额合计，一眼看总量对不对；
2. **勾稽恒等**：单据头合计 = 明细行合计、工单累计 = 计入口径报工、
   结存 = 流水签名合计、工资明细合计 = 各分项之和。
   任何一条不平都说明某次写入漏改了冗余汇总列——这是最容易悄悄漂移的一类缺陷。

早期种子脚本直接 insert 单据、没有回填这些冗余列，所以单号含 DEMO/SEED/MOCK/SAMPLE
的不平项单列为「历史种子数据」（口径同 ``tools.audit_cross_module``），只报不判负；
只有真实单据不平才会让 ``--strict`` 失败。

只读：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
from decimal import Decimal
from typing import Any, Iterable

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.infra.db import session_scope  # noqa: E402
from app.models.purchase import (  # noqa: E402
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from app.models.sales import (  # noqa: E402
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Shipment,
    ShipmentLine,
)
from app.models.stock import Batch, StockBalance, StockOrder, StockOrderLine, StockTxn  # noqa: E402
from app.models.wage import WageDetail  # noqa: E402
from app.models.work_order import WorkOrder  # noqa: E402
from app.models.work_report import WorkReport  # noqa: E402
from app.repositories.production_repo import counted_report_clause  # noqa: E402

#: 数量比对容差（Numeric(18,4)）
TOL = Decimal("0.0001")
#: 金额比对容差（Numeric(18,2)）
MONEY_TOL = Decimal("0.02")
#: 历史种子/演示单号标记（与 tools/audit_cross_module.py 同口径）
LEGACY_MARKS = ("DEMO", "SEED", "MOCK", "SAMPLE")


def is_legacy(no: Any) -> bool:
    """种子/演示单号：早期脚本直接 insert，冗余合计未回填，仅报不判负。"""
    text = str(no or "").upper()
    return any(mark in text for mark in LEGACY_MARKS)


# ------------------------------------------------------------------ 基础工具
class Check:
    """单条勾稽结果。

    ``legacy`` 收集历史种子单号上的不平（不参与 ok 判定，但仍会展示）。
    """

    __slots__ = ("name", "ok", "detail", "legacy")

    def __init__(
        self, name: str, ok: bool, detail: str = "", legacy: list[str] | None = None
    ) -> None:
        self.name = name
        self.ok = ok
        self.detail = detail
        self.legacy = list(legacy or [])

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "legacy": self.legacy[:20],
            "legacyCount": len(self.legacy),
        }


def _dec(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return Decimal("0")


def _f(value: Any) -> float:
    return float(_dec(value))


async def _one(session: Any, stmt: Any) -> Any:
    """取首行首列（无行时返回 0）。"""
    row = (await session.execute(stmt)).first()
    return 0 if row is None else row[0]


async def _sum_of(session: Any, column: Any, *where: Any) -> Decimal:
    stmt = select(func.coalesce(func.sum(column), 0))
    if where:
        stmt = stmt.where(*where)
    return _dec(await _one(session, stmt))


async def _count_of(session: Any, column: Any, *where: Any) -> int:
    stmt = select(func.count(column))
    if where:
        stmt = stmt.where(*where)
    return int(await _one(session, stmt) or 0)


async def _value_by(session: Any, key: Any, value: Any, *where: Any) -> dict[Any, Decimal]:
    """按主键取单列值，返回 ``{id: Decimal}``。"""
    stmt = select(key, value)
    if where:
        stmt = stmt.where(*where)
    return {row[0]: _dec(row[1]) for row in (await session.execute(stmt)).all()}


async def _sum_by(session: Any, key: Any, value: Any, *where: Any) -> dict[Any, Decimal]:
    """按外键分组求和，返回 ``{key: Decimal}``（缺失键视为 0）。"""
    stmt = select(key, func.coalesce(func.sum(value), 0))
    if where:
        stmt = stmt.where(*where)
    stmt = stmt.group_by(key)
    return {row[0]: _dec(row[1]) for row in (await session.execute(stmt)).all()}


async def _no_map(session: Any, model: Any, no_col: Any, *where: Any) -> dict[Any, str]:
    """``{id: 单号}``，用于把不平项定位到具体单据。"""
    stmt = select(model.id, no_col)
    if where:
        stmt = stmt.where(*where)
    return {row[0]: str(row[1] or "") for row in (await session.execute(stmt)).all()}


def _diff_check(
    name: str,
    left: dict[Any, Decimal],
    right: dict[Any, Decimal],
    *,
    tol: Decimal = TOL,
    hint: str = "",
    no_map: dict[Any, str] | None = None,
) -> Check:
    """逐键比较两个 map；种子/演示单号的不平单列入 ``legacy``，不判负。"""
    live: list[str] = []
    legacy: list[str] = []
    for key in set(left) | set(right):
        a, b = left.get(key, Decimal("0")), right.get(key, Decimal("0"))
        if abs(a - b) <= tol:
            continue
        label = (no_map or {}).get(key) or f"#{key}"
        message = f"{label} {a}≠{b}"
        (legacy if is_legacy(label) else live).append(message)

    checked = len(set(left) | set(right))
    if not live and not legacy:
        return Check(name, True, f"{checked} 项全部一致（容差 {tol}）")

    parts: list[str] = []
    if live:
        parts.append(f"{len(live)} 项不平，例：{'; '.join(live[:3])}")
        if hint:
            parts.append(hint)
    if legacy:
        parts.append(f"另有 {len(legacy)} 处历史种子数据不平（仅报不判负）")
    detail = "；".join(parts)
    return Check(name, not live, detail, legacy=legacy)


async def _doc_vs_lines(
    session: Any,
    tenant: int,
    *,
    label: str,
    header: Any,
    line: Any,
    fk: Any,
    pairs: Iterable[tuple[str, Any, Any]],
    no_col: Any,
) -> list[Check]:
    """单据头冗余合计 vs 明细行合计。"""
    checks: list[Check] = []
    alive = (header.tenant_id == tenant, header.is_deleted == 0)
    line_filters = (line.tenant_id == tenant, line.is_deleted == 0)
    no_map = await _no_map(session, header, no_col, *alive)
    for title, header_col, line_col in pairs:
        tol = MONEY_TOL if "amount" in str(header_col) else TOL
        heads = await _value_by(session, header.id, header_col, *alive)
        sums = await _sum_by(session, fk, line_col, *line_filters)
        checks.append(
            _diff_check(f"{label} {title}", heads, sums, tol=tol, no_map=no_map)
        )
    return checks


# ------------------------------------------------------------------ 生产
async def _production(session: Any, tenant: int) -> tuple[dict[str, Any], list[Check]]:
    wo_alive = (WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0)
    orders = await _count_of(session, WorkOrder.id, *wo_alive)
    plan_qty = await _sum_of(session, WorkOrder.plan_qty, *wo_alive)
    good_qty = await _sum_of(session, WorkOrder.good_qty_total, *wo_alive)
    output_qty = await _sum_of(session, WorkOrder.output_qty_total, *wo_alive)
    defect_qty = await _sum_of(session, WorkOrder.defect_qty_total, *wo_alive)
    wo_report_count = await _sum_of(session, WorkOrder.report_count, *wo_alive)

    counted = counted_report_clause()
    report_filters = (WorkReport.tenant_id == tenant, *counted)
    reports = await _count_of(session, WorkReport.id, *report_filters)
    report_good = await _sum_of(session, WorkReport.good_qty, *report_filters)
    report_defect = await _sum_of(session, WorkReport.defect_qty, *report_filters)

    heads_good = await _value_by(session, WorkOrder.id, WorkOrder.good_qty_total, *wo_alive)
    heads_defect = await _value_by(session, WorkOrder.id, WorkOrder.defect_qty_total, *wo_alive)
    heads_count = await _value_by(session, WorkOrder.id, WorkOrder.report_count, *wo_alive)
    no_map = await _no_map(session, WorkOrder, WorkOrder.wo_no, *wo_alive)
    sums_good = await _sum_by(session, WorkReport.wo_id, WorkReport.good_qty, *report_filters)
    sums_defect = await _sum_by(
        session, WorkReport.wo_id, WorkReport.defect_qty, *report_filters
    )
    sums_count = {
        row[0]: _dec(row[1])
        for row in (
            await session.execute(
                select(WorkReport.wo_id, func.count(WorkReport.id))
                .where(*report_filters)
                .group_by(WorkReport.wo_id)
            )
        ).all()
    }

    # 冗余标记 is_counted 必须与 counted_report_clause() 同口径（历史上漂过 8 行）；
    # 用集合对称差比对，避免 ``NOT(and_(...))`` 在 NULL 上静默漏行。
    counted_ids = {
        row[0]
        for row in (await session.execute(select(WorkReport.id).where(*report_filters))).all()
    }
    flagged_ids = {
        row[0]
        for row in (
            await session.execute(
                select(WorkReport.id).where(
                    WorkReport.tenant_id == tenant, WorkReport.is_counted == 1
                )
            )
        ).all()
    }
    stale_flag = len(counted_ids ^ flagged_ids)

    checks = [
        _diff_check("工单累计良品 = 报工良品", heads_good, sums_good, no_map=no_map),
        _diff_check("工单累计不良 = 报工不良", heads_defect, sums_defect, no_map=no_map),
        _diff_check("工单报工笔数 = 计入报工笔数", heads_count, sums_count, no_map=no_map),
        Check(
            "报工 is_counted 冗余标记与计入口径一致",
            stale_flag == 0,
            "全部一致" if stale_flag == 0 else f"{stale_flag} 行标记漂移",
        ),
    ]
    data = {
        "orders": orders,
        "planQty": _f(plan_qty),
        "goodQty": _f(good_qty),
        "outputQty": _f(output_qty),
        "defectQty": _f(defect_qty),
        "defectRate": round(_f(defect_qty) * 100 / _f(good_qty + defect_qty), 2)
        if _f(good_qty + defect_qty)
        else 0.0,
        "reports": reports,
        "reportGoodQty": _f(report_good),
        "reportDefectQty": _f(report_defect),
    }
    return data, checks


# ------------------------------------------------------------------ 库存
async def _inventory(session: Any, tenant: int) -> tuple[dict[str, Any], list[Check]]:
    order_alive = (StockOrder.tenant_id == tenant, StockOrder.is_deleted == 0)
    orders = await _count_of(session, StockOrder.id, *order_alive)
    in_qty = await _sum_of(
        session, StockOrder.total_qty, *order_alive, StockOrder.order_type == "IN"
    )
    out_qty = await _sum_of(
        session,
        StockOrder.total_qty,
        *order_alive,
        StockOrder.order_type.in_(("OUT", "TRANSFER")),
    )
    balance = await _sum_of(session, StockBalance.qty, StockBalance.tenant_id == tenant)
    ledger = await _sum_of(
        session,
        StockTxn.direction * StockTxn.qty,
        StockTxn.tenant_id == tenant,
    )
    batches = await _count_of(
        session, Batch.id, Batch.tenant_id == tenant, Batch.qty > 0
    )

    checks = [
        _diff_check(
            "结存数量 = 流水签名合计",
            {1: balance},
            {1: ledger},
            hint="运行 python -m tools.reset_demo_baseline 可预演补期初",
        )
    ]
    checks += await _doc_vs_lines(
        session,
        tenant,
        label="库存单据",
        header=StockOrder,
        line=StockOrderLine,
        fk=StockOrderLine.order_id,
        no_col=StockOrder.order_no,
        pairs=(
            ("头数量 = 行合计", StockOrder.total_qty, StockOrderLine.qty),
            ("头金额 = 行合计", StockOrder.total_amount, StockOrderLine.amount),
        ),
    )
    data = {
        "orders": orders,
        "inQty": _f(in_qty),
        "outQty": _f(out_qty),
        "balanceQty": _f(balance),
        "ledgerQty": _f(ledger),
        "batches": batches,
    }
    return data, checks


# ------------------------------------------------------------------ 采购
async def _purchase(session: Any, tenant: int) -> tuple[dict[str, Any], list[Check]]:
    po_alive = (PurchaseOrder.tenant_id == tenant, PurchaseOrder.is_deleted == 0)
    po_count = await _count_of(session, PurchaseOrder.id, *po_alive)
    po_amount = await _sum_of(session, PurchaseOrder.total_amount, *po_alive)
    po_received = await _sum_of(session, PurchaseOrder.received_qty, *po_alive)

    rc_alive = (PurchaseReceipt.tenant_id == tenant, PurchaseReceipt.is_deleted == 0)
    rc_count = await _count_of(session, PurchaseReceipt.id, *rc_alive)
    rc_amount = await _sum_of(session, PurchaseReceipt.total_amount, *rc_alive)

    rt_alive = (PurchaseReturn.tenant_id == tenant, PurchaseReturn.is_deleted == 0)
    rt_count = await _count_of(session, PurchaseReturn.id, *rt_alive)
    rt_amount = await _sum_of(session, PurchaseReturn.total_amount, *rt_alive)

    checks = await _doc_vs_lines(
        session,
        tenant,
        label="采购订单",
        header=PurchaseOrder,
        line=PurchaseOrderLine,
        fk=PurchaseOrderLine.order_id,
        no_col=PurchaseOrder.po_no,
        pairs=(
            ("头数量 = 行合计", PurchaseOrder.total_qty, PurchaseOrderLine.qty),
            ("头金额 = 行合计", PurchaseOrder.total_amount, PurchaseOrderLine.amount),
        ),
    )
    checks.append(
        _diff_check(
            "采购订单已收数量 = 行已收合计",
            await _value_by(session, PurchaseOrder.id, PurchaseOrder.received_qty, *po_alive),
            await _sum_by(
                session,
                PurchaseOrderLine.order_id,
                PurchaseOrderLine.received_qty,
                PurchaseOrderLine.tenant_id == tenant,
                PurchaseOrderLine.is_deleted == 0,
            ),
            no_map=await _no_map(session, PurchaseOrder, PurchaseOrder.po_no, *po_alive),
        )
    )
    checks += await _doc_vs_lines(
        session,
        tenant,
        label="采购收货",
        header=PurchaseReceipt,
        line=PurchaseReceiptLine,
        fk=PurchaseReceiptLine.receipt_id,
        no_col=PurchaseReceipt.receipt_no,
        pairs=(
            ("头数量 = 行合计", PurchaseReceipt.total_qty, PurchaseReceiptLine.qty),
            ("头金额 = 行合计", PurchaseReceipt.total_amount, PurchaseReceiptLine.amount),
        ),
    )
    checks += await _doc_vs_lines(
        session,
        tenant,
        label="采购退货",
        header=PurchaseReturn,
        line=PurchaseReturnLine,
        fk=PurchaseReturnLine.return_id,
        no_col=PurchaseReturn.return_no,
        pairs=(
            ("头数量 = 行合计", PurchaseReturn.total_qty, PurchaseReturnLine.qty),
            ("头金额 = 行合计", PurchaseReturn.total_amount, PurchaseReturnLine.amount),
        ),
    )
    data = {
        "orders": po_count,
        "orderAmount": _f(po_amount),
        "receivedQty": _f(po_received),
        "receipts": rc_count,
        "receiptAmount": _f(rc_amount),
        "returns": rt_count,
        "returnAmount": _f(rt_amount),
    }
    return data, checks


# ------------------------------------------------------------------ 销售
async def _sales(session: Any, tenant: int) -> tuple[dict[str, Any], list[Check]]:
    so_alive = (SalesOrder.tenant_id == tenant, SalesOrder.is_deleted == 0)
    so_count = await _count_of(session, SalesOrder.id, *so_alive)
    so_amount = await _sum_of(session, SalesOrder.total_amount, *so_alive)
    so_shipped = await _sum_of(session, SalesOrder.shipped_qty, *so_alive)

    sp_alive = (Shipment.tenant_id == tenant, Shipment.is_deleted == 0)
    sp_count = await _count_of(session, Shipment.id, *sp_alive)
    sp_amount = await _sum_of(session, Shipment.total_amount, *sp_alive)

    sr_alive = (SalesReturn.tenant_id == tenant, SalesReturn.is_deleted == 0)
    sr_count = await _count_of(session, SalesReturn.id, *sr_alive)
    sr_amount = await _sum_of(session, SalesReturn.total_amount, *sr_alive)

    checks = await _doc_vs_lines(
        session,
        tenant,
        label="销售订单",
        header=SalesOrder,
        line=SalesOrderLine,
        fk=SalesOrderLine.order_id,
        no_col=SalesOrder.so_no,
        pairs=(
            ("头数量 = 行合计", SalesOrder.total_qty, SalesOrderLine.qty),
            ("头金额 = 行合计", SalesOrder.total_amount, SalesOrderLine.amount),
        ),
    )
    checks.append(
        _diff_check(
            "销售订单已发数量 = 行已发合计",
            await _value_by(session, SalesOrder.id, SalesOrder.shipped_qty, *so_alive),
            await _sum_by(
                session,
                SalesOrderLine.order_id,
                SalesOrderLine.shipped_qty,
                SalesOrderLine.tenant_id == tenant,
                SalesOrderLine.is_deleted == 0,
            ),
            no_map=await _no_map(session, SalesOrder, SalesOrder.so_no, *so_alive),
        )
    )
    checks += await _doc_vs_lines(
        session,
        tenant,
        label="销售发货",
        header=Shipment,
        line=ShipmentLine,
        fk=ShipmentLine.shipment_id,
        no_col=Shipment.shipment_no,
        pairs=(
            ("头数量 = 行合计", Shipment.total_qty, ShipmentLine.qty),
            ("头金额 = 行合计", Shipment.total_amount, ShipmentLine.amount),
        ),
    )
    checks += await _doc_vs_lines(
        session,
        tenant,
        label="销售退货",
        header=SalesReturn,
        line=SalesReturnLine,
        fk=SalesReturnLine.return_id,
        no_col=SalesReturn.return_no,
        pairs=(
            ("头数量 = 行合计", SalesReturn.total_qty, SalesReturnLine.qty),
            ("头金额 = 行合计", SalesReturn.total_amount, SalesReturnLine.amount),
        ),
    )
    data = {
        "orders": so_count,
        "orderAmount": _f(so_amount),
        "shippedQty": _f(so_shipped),
        "shipments": sp_count,
        "shipmentAmount": _f(sp_amount),
        "returns": sr_count,
        "returnAmount": _f(sr_amount),
    }
    return data, checks


# ------------------------------------------------------------------ 工资
async def _wage(session: Any, tenant: int) -> tuple[dict[str, Any], list[Check]]:
    filters = (WageDetail.tenant_id == tenant, WageDetail.is_deleted == 0)
    rows = await _count_of(session, WageDetail.id, *filters)
    employees = int(
        await _one(
            session,
            select(func.count(func.distinct(WageDetail.employee_id))).where(*filters),
        )
        or 0
    )
    total = await _sum_of(session, WageDetail.total_amount, *filters)
    locked = await _count_of(session, WageDetail.id, *filters, WageDetail.locked == 1)

    # 恒等式：应发 = 计件 + 计时 + 计点 + 调整 − 扣除 + 尾差
    bad: list[str] = []
    stmt = select(
        WageDetail.id,
        WageDetail.period_month,
        WageDetail.total_amount,
        WageDetail.piece_amount,
        WageDetail.time_amount,
        WageDetail.point_amount,
        WageDetail.adjust_amount,
        WageDetail.deduct_amount,
        WageDetail.round_adjust,
    ).where(*filters)
    for row in (await session.execute(stmt)).all():
        expect = (
            _dec(row[3])
            + _dec(row[4])
            + _dec(row[5])
            + _dec(row[6])
            - _dec(row[7])
            + _dec(row[8])
        )
        if abs(_dec(row[2]) - expect) > MONEY_TOL:
            bad.append(f"{row[1]}#{row[0]} {_dec(row[2])}≠{expect}")

    checks = [
        Check(
            "工资明细 应发 = 计件+计时+计点+调整−扣除+尾差",
            not bad,
            f"{rows} 行全部一致" if not bad else f"{len(bad)} 行不平，例：{'; '.join(bad[:3])}",
        )
    ]
    data = {
        "rows": rows,
        "employees": employees,
        "totalAmount": _f(total),
        "lockedRows": locked,
    }
    return data, checks


# ------------------------------------------------------------------ 汇总
async def aggregate(tenant: int) -> dict[str, Any]:
    report: dict[str, Any] = {"tenant": tenant}
    checks: list[Check] = []

    async with session_scope() as session:
        for key, worker in (
            ("production", _production),
            ("inventory", _inventory),
            ("purchase", _purchase),
            ("sales", _sales),
            ("wage", _wage),
        ):
            data, items = await worker(session, tenant)
            report[key] = data
            checks.extend(items)

    report["checks"] = [item.as_dict() for item in checks]
    report["failed"] = [item.as_dict() for item in checks if not item.ok]
    report["legacy"] = sum(len(item.legacy) for item in checks)
    report["ok"] = not report["failed"]
    return report


def _print(report: dict[str, Any]) -> None:
    print("跨模块聚合与勾稽\n" + "=" * 78)
    print(f"租户 {report['tenant']}\n")

    prod = report["production"]
    print(
        f"生产：工单 {prod['orders']} 张 · 计划 {prod['planQty']:.4f} · 良品 {prod['goodQty']:.4f}"
        f" · 末道产出 {prod['outputQty']:.4f} · 不良 {prod['defectQty']:.4f}"
        f"（不良率 {prod['defectRate']}%）"
    )
    print(f"      计入报工 {prod['reports']} 笔 · 良品 {prod['reportGoodQty']:.4f}")

    inv = report["inventory"]
    print(
        f"库存：单据 {inv['orders']} 张 · 入库 {inv['inQty']:.4f} · 出库 {inv['outQty']:.4f}"
        f" · 结存 {inv['balanceQty']:.4f} · 批次 {inv['batches']} 个"
    )

    pur = report["purchase"]
    print(
        f"采购：订单 {pur['orders']} 张 / {pur['orderAmount']:.2f} 元 · 已收 {pur['receivedQty']:.4f}"
        f" · 收货 {pur['receipts']} 张 / {pur['receiptAmount']:.2f} 元"
        f" · 退货 {pur['returns']} 张 / {pur['returnAmount']:.2f} 元"
    )

    sal = report["sales"]
    print(
        f"销售：订单 {sal['orders']} 张 / {sal['orderAmount']:.2f} 元 · 已发 {sal['shippedQty']:.4f}"
        f" · 发货 {sal['shipments']} 张 / {sal['shipmentAmount']:.2f} 元"
        f" · 退货 {sal['returns']} 张 / {sal['returnAmount']:.2f} 元"
    )

    wage = report["wage"]
    print(
        f"工资：明细 {wage['rows']} 行 / {wage['employees']} 人 · 应发 {wage['totalAmount']:.2f} 元"
        f" · 已锁定 {wage['lockedRows']} 行"
    )

    print("-" * 78)
    for item in report["checks"]:
        mark = "✓" if item["ok"] else "✗"
        print(f"[{mark}] {item['name']}：{item['detail']}")
    print("=" * 78)
    total = len(report["checks"])
    if report["ok"]:
        print(f"全部 {total} 项勾稽通过：单据头与明细、工单累计与报工、结存与流水均一致")
    else:
        print(f"{len(report['failed'])}/{total} 项勾稽不平，请按上面的明细定位写入路径")
    if report["legacy"]:
        print(
            f"另有 {report['legacy']} 处历史种子单号的不平（早期脚本直插未回填汇总，"
            "仅报不判负，口径同 tools.audit_cross_module）"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="跨模块聚合与勾稽自检（只读）")
    parser.add_argument("--tenant", type=int, default=1, help="租户 ID，默认 1")
    parser.add_argument("--json", action="store_true", help="写入 var/report-agg.json")
    parser.add_argument("--strict", action="store_true", help="勾稽不平时退出码 1")
    args = parser.parse_args()

    report = asyncio.run(aggregate(args.tenant))
    _print(report)

    if args.json:
        target = ROOT / "var" / "report-agg.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        print(f"已写入 {target}")

    return 0 if (report["ok"] or not args.strict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
