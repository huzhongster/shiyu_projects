"""七大模块跨域一致性探察（CROSS-AUDIT）。

回答一个问题：**采购 → 库存 → 生产 → 销售 → 质量/设备 → 报表 → 配置**，
数据库、服务层、接口、前端看到的是不是同一份事实。

用法::

    python -m tools.audit_cross_module                 # 全量探察
    python -m tools.audit_cross_module --group I2      # 只跑某一组，可重复
    python -m tools.audit_cross_module --json          # 另存 var/cross-audit.json
    python -m tools.audit_cross_module -v              # 打印全部违规行

判定口径（四条不变量 + 一组缺口）
--------------------------------

* **I1 状态机**：单据状态与实际流水必须同向 —— 已审核的单据必须有库存流水，
  已确认的库存单必须能查到自己的流水，作废必须留冲销痕迹。
* **I2 数量守恒**：余额 == Σ签名流水；订单已收/已发 == Σ下游单据；
  单据头合计 == 明细合计；工单/任务累计 == Σ计入统计的报工。
* **I3 金额守恒**：行金额 == 数量 × 单价；单据总额 == 行金额合计；
  工资明细 == 计件 + 计时 + 计点 + 调整 − 扣款 + 圆整。
* **I4 引用完整性**：``src_doc_type/src_doc_id``、``wo_id/task_id``、
  ``report_id/backfill_report_id`` 必须双向可达，不得有孤儿行。
* **GAP 结构性缺口**：设计上缺一条边（不是数据错，而是链路根本没接），
  单独统计、不计入失败，用于缺陷登记。

历史种子与现役数据分开计分
--------------------------
演示库里存在大量直接写状态、绕过服务层的 ``DEMO-*`` 单据。脚本按单号把它们
归为「历史种子」，只报不判负；只有**现役数据**的违规才让退出码变 1。

只读脚本：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import and_, func, select  # noqa: E402

from app.infra.db import session_scope  # noqa: E402
from app.models.config import (  # noqa: E402
    CustomEvent,
    CustomField,
    CustomFieldValue,
    PrintTemplate,
    ValidateRule,
)
from app.models.master import Device, Product, Route, RouteEdge, RouteStep, Warehouse  # noqa: E402
from app.models.purchase import (  # noqa: E402
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from app.models.quality import DefectRecord, Inspection, ReworkOrder  # noqa: E402
from app.models.sales import (  # noqa: E402
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Shipment,
    ShipmentLine,
)
from app.models.stock import StockBalance, StockOrder, StockOrderLine, StockTxn  # noqa: E402
from app.models.tenant import TenantFeature  # noqa: E402
from app.models.platform import (  # noqa: E402
    ConfigOverride,
    FeatureActivationLog,
    IndustryMatrix,
    PackVersion,
    TermAlias,
    TenantHealthDaily,
)
from app.models.system import ImportJob  # noqa: E402
from app.services import feature_gate  # noqa: E402
from app.services.health_service import tier_of  # noqa: E402
from app.models.wage import WageDetail  # noqa: E402
from app.models.work_order import WorkOrder, WorkOrderTask  # noqa: E402
from app.models.work_report import WorkReport  # noqa: E402

#: 金额比对容差
TOL = 0.01
#: 数量恒等式容差（与 stock_service 的 1e-4 同量级）
QTY_TOL = 0.0001
#: 单组最多打印的明细行（-v 时不限制）
DETAIL_LIMIT = 8
#: 历史种子单号标记（直接写状态、绕过服务层的演示数据）
LEGACY_MARKS = ("DEMO", "SEED", "MOCK", "SAMPLE")

#: 与 app.repositories.production_repo 保持同一口径 —— 计入产量的报工状态
COUNTED_STATUSES = ("NONE", "APPROVED")
#: 成品入库类业务类型
PROD_IN_BIZ = ("PROD_IN", "FINISHED_IN", "PROD_MANUAL", "FINISHED_MANUAL", "WORK_ORDER_IN")
#: 库存流水已知业务类型字典
KNOWN_BIZ_TYPES = {
    "IN_MANUAL", "OUT_MANUAL", "PUR_IN", "PUR_RETURN", "SALES_OUT", "SALES_RETURN",
    "WO_ISSUE", "WO_RETURN", "PROD_IN", "FINISHED_IN", "PROD_MANUAL", "FINISHED_MANUAL",
    "WORK_ORDER_IN", "TRANSFER", "TRANSFER_IN", "TRANSFER_OUT", "STOCKTAKE",
    "ADJUST_IN", "ADJUST_OUT", "OPENING", "OTHER_IN", "OTHER_OUT",
    "PICK", "PICK_OUT",
}
_KNOWN_VOID = {f"{item}_VOID" for item in KNOWN_BIZ_TYPES}
KNOWN_BIZ_TYPES |= _KNOWN_VOID


def counted_clause():
    """「计入产量」的报工口径，与服务层完全一致。"""
    return and_(
        WorkReport.is_deleted == 0,
        WorkReport.is_reverse == 0,
        WorkReport.approve_status.in_(COUNTED_STATUSES),
    )


def _is_legacy(text: Any) -> bool:
    """历史种子数据标记：直连写库、绕过服务层，因此不参与判负。"""
    upper = str(text or "").upper()
    return any(mark in upper for mark in LEGACY_MARKS)


class Check:
    """单条一致性检查结果。现役违规与历史种子分开保存。"""

    __slots__ = ("group", "name", "ok", "detail", "violations", "legacy")

    def __init__(self, group: str, name: str, ok: bool, detail: str = "",
                 violations: Sequence[Any] | None = None,
                 legacy: Sequence[Any] | None = None) -> None:
        self.group = group
        self.name = name
        self.ok = ok
        self.detail = detail
        self.violations = list(violations or ())
        self.legacy = list(legacy or ())

    def as_dict(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "violations": [str(item) for item in self.violations[:80]],
            "legacyViolations": [str(item) for item in self.legacy[:80]],
        }


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _docs(group: str, name: str, entries: Sequence[tuple[Any, str]],
          ok_text: str = "无违规") -> Check:
    """entries 为 ``(单号, 描述)``；单号命中历史种子标记的只报不判负。"""
    live = [msg for no, msg in entries if not _is_legacy(no)]
    old = [msg for no, msg in entries if _is_legacy(no)]
    if not live and not old:
        return Check(group, name, True, ok_text)
    detail = f"现役 {len(live)} 处违规"
    if old:
        detail += f"，另有历史种子 {len(old)} 处"
    return Check(group, name, not live, detail, live, old)


def _count(group: str, name: str, offenders: Sequence[str],
           ok_text: str = "无违规") -> Check:
    if not offenders:
        return Check(group, name, True, ok_text)
    return Check(group, name, False, f"{len(offenders)} 处违规", offenders)


def _compare(group: str, name: str, items: Sequence[tuple[Any, Any, Any]],
             tol: float = TOL, legacy_key: bool = False) -> Check:
    """逐 key 比对 ``(key, 实际, 期望)``；``legacy_key`` 时按 key 单号分流。"""
    bad = [
        (key, _num(actual), _num(expected))
        for key, actual, expected in items
        if abs(_num(actual) - _num(expected)) > tol
    ]
    if not bad:
        return Check(group, name, True, "全部一致")
    live = [row for row in bad if not (legacy_key and _is_legacy(row[0]))]
    old = [row for row in bad if legacy_key and _is_legacy(row[0])]
    if live:
        worst = max(live, key=lambda row: abs(row[1] - row[2]))
        detail = f"现役 {len(live)} 处不一致，最大偏差 {worst[1] - worst[2]:.6g}（{worst[0]}）"
        if old:
            detail += f"，另有历史种子 {len(old)} 处"
    else:
        worst = max(old, key=lambda row: abs(row[1] - row[2]))
        detail = (f"现役全部一致；历史种子 {len(old)} 处，"
                  f"最大偏差 {worst[1] - worst[2]:.6g}（{worst[0]}）")
    fmt = [f"{key}: 实际={actual:.6g} 期望={expected:.6g}" for key, actual, expected in bad]
    live_fmt = [f"{key}: 实际={actual:.6g} 期望={expected:.6g}" for key, actual, expected in live]
    old_fmt = [f"{key}: 实际={actual:.6g} 期望={expected:.6g}" for key, actual, expected in old]
    return Check(group, name, not live, detail, live_fmt or fmt, old_fmt)


async def _header_line(session, tenant: int, label: str, header, no_col, line,
                       line_fk, line_qty, line_amount,
                       statuses: Sequence[str] | None = None) -> Check:
    """通用「单据头合计 == 明细合计」。"""
    stmt = select(header.id, no_col, header.total_qty, header.total_amount).where(
        header.tenant_id == tenant, header.is_deleted == 0,
    )
    if statuses:
        stmt = stmt.where(header.status.in_(statuses))
    heads = {
        row[0]: (row[1], _num(row[2]), _num(row[3]))
        for row in (await session.execute(stmt)).all()
    }
    agg: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for doc_id, qty, amount in (
        await session.execute(
            select(line_fk, line_qty, line_amount)
            .where(line.tenant_id == tenant, line.is_deleted == 0)
        )
    ).all():
        agg[doc_id][0] += _num(qty)
        agg[doc_id][1] += _num(amount)

    entries: list[tuple[Any, str]] = []
    for doc_id, (doc_no, head_qty, head_amount) in heads.items():
        line_qty_sum, line_amount_sum = agg[doc_id]
        if abs(head_qty - line_qty_sum) > TOL:
            entries.append((doc_no, f"{doc_no} 数量: 头={head_qty:.6g} 行合计={line_qty_sum:.6g}"))
        if abs(head_amount - line_amount_sum) > TOL:
            entries.append((doc_no, f"{doc_no} 金额: 头={head_amount:.2f} 行合计={line_amount_sum:.2f}"))
    return _docs("I2", f"{label} 头合计 == 行合计", entries, "全部一致")


# ===================================================================== I1 状态机
async def _posted_doc_nos(session, tenant: int, biz_types: tuple[str, ...]) -> set[str]:
    """哪些上游单据号已经有对应的库存流水。

    服务层的写法是：流水的 ``biz_no`` 是**库存单号**，上游单据号记在
    ``stock_order.src_doc_no`` 上；历史种子数据则直接把上游单号写进 ``biz_no``。
    两种约定都要认，否则会把正常链路误判成「审核未入库」。
    """
    direct = set((await session.execute(
        select(StockTxn.biz_no).where(
            StockTxn.tenant_id == tenant, StockTxn.biz_type.in_(biz_types),
            StockTxn.biz_no.is_not(None),
        )
    )).scalars().all())
    linked = set((await session.execute(
        select(StockOrder.src_doc_no).where(
            StockOrder.tenant_id == tenant,
            StockOrder.src_doc_no.is_not(None),
            StockOrder.order_no.in_(direct or {""}),
        )
    )).scalars().all())
    return direct | {no for no in linked if no}


async def check_state_machine(session, tenant: int) -> list[Check]:
    results: list[Check] = []

    orders = (
        await session.execute(
            select(StockOrder.id, StockOrder.order_no, StockOrder.status,
                   StockOrder.total_qty, StockOrder.biz_type)
            .where(StockOrder.tenant_id == tenant, StockOrder.is_deleted == 0)
        )
    ).all()
    # 流水与单据的匹配以单号为准：biz_id 只在单类型内自增，不同单据类型会撞号
    # （库存单 31 与生产入库 31 共存），只按 biz_id 归组会把别家流量混进来。
    # 单号为空的早期流水退回按 biz_id 归组。
    txn_by_no: dict[str, list[tuple[str, float]]] = defaultdict(list)
    txn_by_id: dict[int, list[tuple[str, float]]] = defaultdict(list)
    for biz_id, biz_type, biz_no, direction, qty in (
        await session.execute(
            select(StockTxn.biz_id, StockTxn.biz_type, StockTxn.biz_no,
                   StockTxn.direction, StockTxn.qty)
            .where(StockTxn.tenant_id == tenant)
        )
    ).all():
        move = (biz_type or "", _num(qty) * (1 if direction == 1 else -1))
        if biz_no:
            txn_by_no[biz_no].append(move)
        elif biz_id is not None:
            txn_by_id[biz_id].append(move)

    missing: list[tuple[Any, str]] = []
    voided: list[tuple[Any, str]] = []
    for order_id, order_no, status, total_qty, biz_type in orders:
        moves = txn_by_no.get(order_no, []) + txn_by_id.get(order_id, [])
        if status == "CONFIRMED" and _num(total_qty) > 0 and not moves:
            missing.append((order_no, f"{order_no}（CONFIRMED 但无流水）"))
        if status == "VOID":
            if not any(kind.endswith("_VOID") for kind, _ in moves):
                voided.append((order_no, f"{order_no}（VOID 但无 *_VOID 冲销流水）"))
            elif abs(sum(q for _, q in moves)) > QTY_TOL:
                voided.append((order_no, f"{order_no}（冲销后净额 {sum(q for _, q in moves):.4g} ≠ 0）"))
    results.append(_docs("I1", "I1-1 已确认库存单必有流水", missing))
    results.append(_docs("I1", "I1-2 作废库存单必有冲销流水", voided))

    # 业务单据审核 → 库存流水（按单号匹配，不依赖 stock_order_id 是否回填）
    for name, model, no_col, biz_types in (
        ("I1-3 采购收货审核→入库流水", PurchaseReceipt, PurchaseReceipt.receipt_no, ("PUR_IN",)),
        ("I1-4 采购退货审核→出库流水", PurchaseReturn, PurchaseReturn.return_no, ("PUR_RETURN",)),
        ("I1-5 销售发货审核→出库流水", Shipment, Shipment.shipment_no, ("SALES_OUT",)),
        ("I1-6 销售退货审核→入库流水", SalesReturn, SalesReturn.return_no, ("SALES_RETURN",)),
    ):
        audited = (
            await session.execute(
                select(no_col).where(
                    model.tenant_id == tenant, model.is_deleted == 0, model.status == "AUDITED",
                )
            )
        ).scalars().all()
        posted = await _posted_doc_nos(session, tenant, biz_types)
        results.append(_docs("I1", name, [
            (no, f"{no}（AUDITED 但无 {biz_types[0]} 流水）")
            for no in audited if no not in posted
        ]))

    return results


# ===================================================================== I2 数量守恒
async def check_quantity(session, tenant: int) -> list[Check]:
    results: list[Check] = []

    # I2-1 余额 == Σ签名流水（产品 × 仓库）
    product_names = dict(
        (row[0], row[1]) for row in (
            await session.execute(
                select(Product.id, Product.name).where(Product.tenant_id == tenant)
            )
        ).all()
    )
    ledger: dict[tuple[int, int], float] = defaultdict(float)
    for product_id, warehouse_id, direction, qty in (
        await session.execute(
            select(StockTxn.product_id, StockTxn.warehouse_id, StockTxn.direction, StockTxn.qty)
            .where(StockTxn.tenant_id == tenant)
        )
    ).all():
        ledger[(product_id, warehouse_id)] += _num(qty) * (1 if direction == 1 else -1)
    balances: dict[tuple[int, int], float] = defaultdict(float)
    for product_id, warehouse_id, qty in (
        await session.execute(
            select(StockBalance.product_id, StockBalance.warehouse_id, StockBalance.qty)
            .where(StockBalance.tenant_id == tenant)
        )
    ).all():
        balances[(product_id, warehouse_id)] += _num(qty)
    keys = sorted(set(ledger) | set(balances))
    mismatch = [
        (f"{product_names.get(pid, pid)}@{wid}", balances.get((pid, wid), 0.0),
         ledger.get((pid, wid), 0.0))
        for pid, wid in keys
        if abs(balances.get((pid, wid), 0.0) - ledger.get((pid, wid), 0.0)) > QTY_TOL
    ]
    if mismatch:
        no_ledger = sum(
            1 for pid, wid in keys
            if abs(balances.get((pid, wid), 0.0)) > QTY_TOL
            and abs(ledger.get((pid, wid), 0.0)) <= QTY_TOL
        )
        results.append(Check(
            "I2", "I2-1 库存余额 == Σ签名流水（产品×仓库）", False,
            f"{len(mismatch)}/{len(keys)} 组不一致，其中 {no_ledger} 组「有余额无流水」"
            f"（期初余额未落流水）",
            [f"{key}: 余额={actual:.6g} 流水合计={expected:.6g}"
             for key, actual, expected in mismatch],
        ))
    else:
        results.append(Check("I2", "I2-1 库存余额 == Σ签名流水（产品×仓库）", True,
                             f"{len(keys)} 组全部一致"))

    # I2-2 库存单头 == 行合计
    results.append(await _header_line(
        session, tenant, "I2-2 库存单", StockOrder, StockOrder.order_no, StockOrderLine,
        StockOrderLine.order_id, StockOrderLine.qty, StockOrderLine.amount,
        statuses=("DRAFT", "CONFIRMED"),
    ))

    # I2-3 采购订单行已收 == Σ已审核收货行
    po_lines = {
        row[0]: (row[1], _num(row[2])) for row in (
            await session.execute(
                select(PurchaseOrderLine.id, PurchaseOrderLine.order_id,
                       PurchaseOrderLine.received_qty)
                .where(PurchaseOrderLine.tenant_id == tenant, PurchaseOrderLine.is_deleted == 0)
            )
        ).all()
    }
    received: dict[int, float] = defaultdict(float)
    for po_line_id, qty in (
        await session.execute(
            select(PurchaseReceiptLine.po_line_id, PurchaseReceiptLine.qty)
            .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
            .where(
                PurchaseReceiptLine.tenant_id == tenant,
                PurchaseReceiptLine.is_deleted == 0,
                PurchaseReceipt.status == "AUDITED",
                PurchaseReceipt.is_deleted == 0,
            )
        )
    ).all():
        if po_line_id:
            received[po_line_id] += _num(qty)
    results.append(_compare(
        "I2", "I2-3 采购行已收 == Σ已审核收货行",
        [(f"采购行{lid}", value[1], received.get(lid, 0.0)) for lid, value in sorted(po_lines.items())],
    ))

    # I2-4 收货单头 == 行合计；I2-5 行 数量 == 合格 + 不良
    results.append(await _header_line(
        session, tenant, "I2-4 采购收货单", PurchaseReceipt, PurchaseReceipt.receipt_no,
        PurchaseReceiptLine, PurchaseReceiptLine.receipt_id, PurchaseReceiptLine.qty,
        PurchaseReceiptLine.amount,
    ))
    results.append(_docs("I2", "I2-5 收货行 数量 == 合格 + 不良", [
        (no, f"{no} 行{row_id}: 数量={_num(qty):.6g} 合格={_num(qualified):.6g} "
             f"不良={_num(defect):.6g}")
        for row_id, no, qty, qualified, defect in (
            await session.execute(
                select(PurchaseReceiptLine.id, PurchaseReceipt.receipt_no,
                       PurchaseReceiptLine.qty, PurchaseReceiptLine.qualified_qty,
                       PurchaseReceiptLine.defect_qty)
                .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
                .where(PurchaseReceiptLine.tenant_id == tenant,
                       PurchaseReceiptLine.is_deleted == 0)
            )
        ).all()
        if abs(_num(qualified) + _num(defect) - _num(qty)) > TOL
    ]))

    # I2-6 销售订单行已发 == Σ已审核发货行
    so_no = dict(
        (row[0], row[1]) for row in (
            await session.execute(
                select(SalesOrderLine.id, SalesOrder.so_no)
                .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
                .where(SalesOrderLine.tenant_id == tenant, SalesOrderLine.is_deleted == 0)
            )
        ).all()
    )
    shipped: dict[int, float] = defaultdict(float)
    for so_line_id, qty in (
        await session.execute(
            select(ShipmentLine.so_line_id, ShipmentLine.qty)
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .where(ShipmentLine.tenant_id == tenant, ShipmentLine.is_deleted == 0,
                   Shipment.status == "AUDITED", Shipment.is_deleted == 0)
        )
    ).all():
        if so_line_id:
            shipped[so_line_id] += _num(qty)
    shipped_qty = dict(
        (row[0], _num(row[1])) for row in (
            await session.execute(
                select(SalesOrderLine.id, SalesOrderLine.shipped_qty)
                .where(SalesOrderLine.tenant_id == tenant, SalesOrderLine.is_deleted == 0)
            )
        ).all()
    )
    results.append(_compare(
        "I2", "I2-6 销售行已发 == Σ已审核发货行",
        [(f"{so_no.get(lid, lid)} 行{lid}", shipped_qty.get(lid, 0.0), shipped.get(lid, 0.0))
         for lid in sorted(so_no)],
        legacy_key=True,
    ))

    results.append(await _header_line(
        session, tenant, "I2-7 销售发货单", Shipment, Shipment.shipment_no, ShipmentLine,
        ShipmentLine.shipment_id, ShipmentLine.qty, ShipmentLine.amount,
    ))
    results.append(await _header_line(
        session, tenant, "I2-8 采购退货单", PurchaseReturn, PurchaseReturn.return_no,
        PurchaseReturnLine, PurchaseReturnLine.return_id, PurchaseReturnLine.qty,
        PurchaseReturnLine.amount,
    ))
    results.append(await _header_line(
        session, tenant, "I2-9 销售退货单", SalesReturn, SalesReturn.return_no,
        SalesReturnLine, SalesReturnLine.return_id, SalesReturnLine.qty, SalesReturnLine.amount,
    ))

    # I2-10 工单良品累计 == Σ计入统计的报工（口径与服务层 _recount 一致）
    wo_good: dict[int, float] = defaultdict(float)
    for wo_id, good in (
        await session.execute(
            select(WorkReport.wo_id, WorkReport.good_qty).where(
                WorkReport.tenant_id == tenant, counted_clause(),
            )
        )
    ).all():
        wo_good[wo_id] += _num(good)
    wo_rows = (
        await session.execute(
            select(WorkOrder.id, WorkOrder.wo_no, WorkOrder.good_qty_total, WorkOrder.plan_qty)
            .where(WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0)
        )
    ).all()
    results.append(_compare(
        "I2", "I2-10 工单良品累计 == Σ计入统计报工",
        [(no, _num(total), wo_good.get(wid, 0.0)) for wid, no, total, _plan in wo_rows],
        legacy_key=True,
    ))

    # I2-11 任务良品 == Σ该任务计入统计的报工
    task_good: dict[int, float] = defaultdict(float)
    for task_id, good in (
        await session.execute(
            select(WorkReport.task_id, WorkReport.good_qty).where(
                WorkReport.tenant_id == tenant, counted_clause(),
            )
        )
    ).all():
        task_good[task_id] += _num(good)
    task_rows = (
        await session.execute(
            select(WorkOrderTask.id, WorkOrder.wo_no, WorkOrderTask.seq, WorkOrderTask.good_qty)
            .join(WorkOrder, WorkOrder.id == WorkOrderTask.wo_id)
            .where(WorkOrderTask.tenant_id == tenant, WorkOrderTask.is_deleted == 0)
        )
    ).all()
    results.append(_compare(
        "I2", "I2-11 任务良品 == Σ该任务计入统计报工",
        [(f"{no}/工序{seq}", _num(good), task_good.get(tid, 0.0))
         for tid, no, seq, good in task_rows],
        legacy_key=True,
    ))

    # I2-12 is_counted 冗余标记 与 approve_status 口径一致（双真相源漂移检测）
    drift = [
        f"{no}: is_counted={int(flag)} approve={status} is_reverse={int(rev)}"
        for no, flag, status, rev in (
            await session.execute(
                select(WorkReport.report_no, WorkReport.is_counted, WorkReport.approve_status,
                       WorkReport.is_reverse)
                .where(WorkReport.tenant_id == tenant, WorkReport.is_deleted == 0)
            )
        ).all()
        if (int(flag or 0) == 1) != (status in COUNTED_STATUSES and int(rev or 0) == 0)
    ]
    results.append(_count("I2", "I2-12 is_counted 与审核状态口径一致", drift))

    # I2-13 报工数量 == 良品 + 不良
    results.append(_count("I2", "I2-13 报工数量 == 良品 + 不良", [
        f"{no}: 报工={_num(qty):.6g} 良品={_num(good):.6g} 不良={_num(defect):.6g}"
        for no, qty, good, defect in (
            await session.execute(
                select(WorkReport.report_no, WorkReport.report_qty, WorkReport.good_qty,
                       WorkReport.defect_qty)
                .where(WorkReport.tenant_id == tenant, WorkReport.is_deleted == 0)
            )
        ).all()
        if abs(_num(good) + _num(defect) - _num(qty)) > TOL
    ]))
    return results


# ===================================================================== I3 金额守恒
async def check_amount(session, tenant: int) -> list[Check]:
    results: list[Check] = []

    for label, model in (
        ("库存单行", StockOrderLine),
        ("采购订单行", PurchaseOrderLine),
        ("采购收货行", PurchaseReceiptLine),
        ("采购退货行", PurchaseReturnLine),
        ("销售订单行", SalesOrderLine),
        ("销售发货行", ShipmentLine),
        ("销售退货行", SalesReturnLine),
    ):
        offenders = [
            f"{label}{row_id}: 金额={_num(amount):.2f} 数量×单价={_num(qty) * _num(price):.2f}"
            for row_id, qty, price, amount in (
                await session.execute(
                    select(model.id, model.qty, model.price, model.amount)
                    .where(model.tenant_id == tenant, model.is_deleted == 0)
                )
            ).all()
            if abs(_num(qty) * _num(price) - _num(amount)) > TOL
        ]
        results.append(_count("I3", f"I3-1 {label} 金额 == 数量 × 单价", offenders))

    results.append(_count("I3", "I3-2 工资明细 == 分项合计", [
        f"工资明细{row_id}: 合计={_num(total):.2f} 分项合计="
        f"{_num(piece) + _num(time) + _num(point) + _num(adjust) - _num(deduct) + _num(round_):.2f}"
        for row_id, total, piece, time, point, adjust, deduct, round_ in (
            await session.execute(
                select(WageDetail.id, WageDetail.total_amount, WageDetail.piece_amount,
                       WageDetail.time_amount, WageDetail.point_amount, WageDetail.adjust_amount,
                       WageDetail.deduct_amount, WageDetail.round_adjust)
                .where(WageDetail.tenant_id == tenant, WageDetail.is_deleted == 0)
            )
        ).all()
        if abs(_num(piece) + _num(time) + _num(point) + _num(adjust)
               - _num(deduct) + _num(round_) - _num(total)) > TOL
    ]))
    return results


# ===================================================================== I4 引用完整性
async def check_reference(session, tenant: int) -> list[Check]:
    results: list[Check] = []

    resolvers: dict[str, Any] = {
        "PURCHASE_RECEIPT": PurchaseReceipt,
        "PURCHASE_RETURN": PurchaseReturn,
        "SHIPMENT": Shipment,
        "SALES_RETURN": SalesReturn,
        "WORK_ORDER": WorkOrder,
        # 工单领/退料单的来源单据就是工单本身（srcDocType 复用 biz_type）
        "WO_ISSUE": WorkOrder,
        "WO_RETURN": WorkOrder,
    }
    id_cache: dict[str, set[int]] = {}
    for doc_type, model in resolvers.items():
        id_cache[doc_type] = set(
            (await session.execute(select(model.id).where(model.tenant_id == tenant))).scalars().all()
        )
    results.append(_count("I4", "I4-1 库存单来源单据存在", [
        f"{order_no}: src={doc_type}#{src_id}"
        for order_no, doc_type, src_id in (
            await session.execute(
                select(StockOrder.order_no, StockOrder.src_doc_type, StockOrder.src_doc_id)
                .where(StockOrder.tenant_id == tenant, StockOrder.is_deleted == 0,
                       StockOrder.src_doc_type.is_not(None))
            )
        ).all()
        if doc_type not in id_cache or src_id not in id_cache[doc_type]
    ]))

    unknown: dict[str, int] = defaultdict(int)
    for biz_type, count in (
        await session.execute(
            select(StockTxn.biz_type, func.count())
            .where(StockTxn.tenant_id == tenant)
            .group_by(StockTxn.biz_type)
        )
    ).all():
        if (biz_type or "") not in KNOWN_BIZ_TYPES:
            unknown[biz_type or "<NULL>"] = count
    results.append(Check(
        "I4", "I4-2 库存流水业务类型在字典内", not unknown,
        "全部合法" if not unknown else f"{len(unknown)} 种字典外取值",
        [f"{key}: {value} 行" for key, value in unknown.items()],
    ))

    set_cache: dict[str, set[int]] = {}
    for key, stmt in (
        ("sales_order", select(SalesOrder.id).where(SalesOrder.tenant_id == tenant)),
        ("work_order", select(WorkOrder.id).where(WorkOrder.tenant_id == tenant)),
        ("task", select(WorkOrderTask.id).where(WorkOrderTask.tenant_id == tenant)),
        ("report", select(WorkReport.id).where(WorkReport.tenant_id == tenant)),
        ("receipt", select(PurchaseReceipt.id).where(PurchaseReceipt.tenant_id == tenant)),
        ("product", select(Product.id).where(Product.tenant_id == tenant)),
        ("warehouse", select(Warehouse.id).where(Warehouse.tenant_id == tenant)),
    ):
        set_cache[key] = set((await session.execute(stmt)).scalars().all())

    results.append(_count("I4", "I4-3 工单来源销售订单存在", [
        f"{wo_no}: sales_order_id={so_id}"
        for wo_no, so_id in (
            await session.execute(
                select(WorkOrder.wo_no, WorkOrder.sales_order_id)
                .where(WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0,
                       WorkOrder.sales_order_id.is_not(None))
            )
        ).all()
        if so_id not in set_cache["sales_order"]
    ]))

    results.append(_count("I4", "I4-4 报工关联工单/任务存在", [
        f"{no}: wo_id={wo_id} task_id={task_id}"
        for no, wo_id, task_id in (
            await session.execute(
                select(WorkReport.report_no, WorkReport.wo_id, WorkReport.task_id)
                .where(WorkReport.tenant_id == tenant, WorkReport.is_deleted == 0)
            )
        ).all()
        if wo_id not in set_cache["work_order"] or task_id not in set_cache["task"]
    ]))

    results.append(_count("I4", "I4-5 不良记录关联报工存在", [
        f"不良{row_id}: report_id={report_id}"
        for row_id, report_id in (
            await session.execute(
                select(DefectRecord.id, DefectRecord.report_id)
                .where(DefectRecord.tenant_id == tenant, DefectRecord.is_deleted == 0,
                       DefectRecord.report_id.is_not(None))
            )
        ).all()
        if report_id not in set_cache["report"]
    ]))

    results.append(_count("I4", "I4-6 返工回填报工存在", [
        f"{rw_no}: backfill_report_id={report_id}"
        for rw_no, report_id in (
            await session.execute(
                select(ReworkOrder.rw_no, ReworkOrder.backfill_report_id)
                .where(ReworkOrder.tenant_id == tenant, ReworkOrder.is_deleted == 0,
                       ReworkOrder.backfill_report_id.is_not(None))
            )
        ).all()
        if report_id not in set_cache["report"]
    ]))

    results.append(_count("I4", "I4-7 检验单关联采购收货存在", [
        f"{ins_no}: receipt_id={receipt_id}"
        for ins_no, receipt_id in (
            await session.execute(
                select(Inspection.ins_no, Inspection.receipt_id)
                .where(Inspection.tenant_id == tenant, Inspection.is_deleted == 0,
                       Inspection.receipt_id.is_not(None))
            )
        ).all()
        if receipt_id not in set_cache["receipt"]
    ]))

    results.append(_count("I4", "I4-8 库存余额产品/仓库存在", [
        f"产品{product_id}@{warehouse_id}"
        for product_id, warehouse_id in (
            await session.execute(
                select(StockBalance.product_id, StockBalance.warehouse_id)
                .where(StockBalance.tenant_id == tenant)
            )
        ).all()
        if product_id not in set_cache["product"] or warehouse_id not in set_cache["warehouse"]
    ]))

    # I4-9 流水 biz_no 可回查对应单据（业务单据类流水）
    receipt_nos = set((await session.execute(
        select(PurchaseReceipt.receipt_no).where(PurchaseReceipt.tenant_id == tenant)
    )).scalars().all())
    return_nos = set((await session.execute(
        select(PurchaseReturn.return_no).where(PurchaseReturn.tenant_id == tenant)
    )).scalars().all())
    shipment_nos = set((await session.execute(
        select(Shipment.shipment_no).where(Shipment.tenant_id == tenant)
    )).scalars().all())
    sales_return_nos = set((await session.execute(
        select(SalesReturn.return_no).where(SalesReturn.tenant_id == tenant)
    )).scalars().all())
    checks = {
        "PUR_IN": receipt_nos, "PUR_IN_VOID": receipt_nos,
        "PUR_RETURN": return_nos, "PUR_RETURN_VOID": return_nos,
        "SALES_OUT": shipment_nos, "SALES_OUT_VOID": shipment_nos,
        "SALES_RETURN": sales_return_nos, "SALES_RETURN_VOID": sales_return_nos,
    }
    # 服务层的真实约定：流水的 biz_no 是**库存单号**，上游单据号存在 stock_order 上。
    order_map = {
        order_no: (dtype, src_no)
        for order_no, dtype, src_no in (await session.execute(
            select(StockOrder.order_no, StockOrder.src_doc_type, StockOrder.src_doc_no)
            .where(StockOrder.tenant_id == tenant)
        )).all()
    }
    txn_rows = (await session.execute(
        select(StockTxn.biz_type, StockTxn.biz_no)
        .where(StockTxn.tenant_id == tenant, StockTxn.biz_type.in_(tuple(checks)))
    )).all()
    # 可回查 = 指向库存单（服务层写法）或直接指向上游单据（早期/演示写法）
    results.append(_docs("I4", "I4-9 流水 biz_no 可回查库存单", [
        (biz_no, f"{biz_type}/{biz_no}")
        for biz_type, biz_no in txn_rows
        if biz_no and biz_no not in order_map and biz_no not in checks[biz_type]
    ]))

    src_tables = {
        "PURCHASE_RECEIPT": receipt_nos,
        "PURCHASE_RETURN": return_nos,
        "SHIPMENT": shipment_nos,
        "SALES_RETURN": sales_return_nos,
    }
    upstream = [(dtype, src_no) for dtype, src_no in order_map.values() if src_no]
    results.append(_docs("I4", "I4-10 单据驱动的库存单可回查上游单据", [
        (src_no, f"{src_no}（srcDocType={dtype} 但找不到上游单据）")
        for dtype, src_no in upstream
        if dtype in src_tables and src_no not in src_tables[dtype]
    ]))
    return results


# ===================================================================== IDX 健康度指标
async def check_indicator(session, tenant: int) -> list[Check]:
    """只统计、不判负的健康度指标（0% 反映的是历史数据没走服务层）。"""
    results: list[Check] = []

    for name, model, id_col in (
        ("IDX-1 采购收货→库存单回填率", PurchaseReceipt, PurchaseReceipt.stock_order_id),
        ("IDX-2 采购退货→库存单回填率", PurchaseReturn, PurchaseReturn.stock_order_id),
        ("IDX-3 销售发货→库存单回填率", Shipment, Shipment.stock_order_id),
        ("IDX-4 销售退货→库存单回填率", SalesReturn, SalesReturn.stock_order_id),
    ):
        rows = (
            await session.execute(
                select(model.id, id_col).where(
                    model.tenant_id == tenant, model.is_deleted == 0, model.status == "AUDITED",
                )
            )
        ).all()
        if not rows:
            continue
        filled = sum(1 for _id, val in rows if val)
        results.append(Check(
            "IDX", name, filled == len(rows),
            f"已审核 {len(rows)} 张，回填 {filled} 张（{filled * 100 // len(rows)}%）"
            + ("" if filled else " ⇒ 审核后无源单反查链路"),
        ))

    total = int((await session.execute(
        select(func.count()).select_from(StockOrder)
        .where(StockOrder.tenant_id == tenant, StockOrder.is_deleted == 0)
    )).scalar() or 0)
    with_src = int((await session.execute(
        select(func.count()).select_from(StockOrder)
        .where(StockOrder.tenant_id == tenant, StockOrder.is_deleted == 0,
               StockOrder.src_doc_type.is_not(None))
    )).scalar() or 0)
    results.append(Check(
        "IDX", "IDX-5 库存单来源单据覆盖率", with_src == total,
        f"{with_src}/{total} 张库存单带 srcDocType（{with_src * 100 // max(total, 1)}%）"
        + ("" if with_src else " ⇒ 无法从库存单反查采购收货/销售发货/工单"),
    ))

    wo_total = int((await session.execute(
        select(func.count()).select_from(WorkOrder)
        .where(WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0)
    )).scalar() or 0)
    wo_from_so = int((await session.execute(
        select(func.count()).select_from(WorkOrder)
        .where(WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0,
               WorkOrder.sales_order_id.is_not(None))
    )).scalar() or 0)
    results.append(Check(
        "IDX", "IDX-6 工单来源销售订单覆盖率", wo_from_so > 0,
        f"{wo_from_so}/{wo_total} 张工单带 salesOrderId"
        + ("" if wo_from_so else " ⇒ 销售履约靠 orderNo 模糊匹配，无法下钻"),
    ))
    return results


# ===================================================================== GAP 结构性缺口
async def check_gap(session, tenant: int) -> list[Check]:
    """量化「链路根本没接」的缺口：不是数据错，是设计缺失。"""
    results: list[Check] = []

    wo_rows = (
        await session.execute(
            select(WorkOrder.id, WorkOrder.wo_no, WorkOrder.status, WorkOrder.plan_qty,
                   WorkOrder.good_qty_total)
            .where(WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0)
        )
    ).all()
    finished = [row for row in wo_rows if row[2] == "FINISHED"]

    # GAP-1 完工工单是否有成品入库流水
    inbound_ids: set[int] = set()
    inbound_nos: set[str] = set()
    for biz_id, biz_no in (
        await session.execute(
            select(StockTxn.biz_id, StockTxn.biz_no)
            .where(StockTxn.tenant_id == tenant, StockTxn.biz_type.in_(PROD_IN_BIZ),
                   StockTxn.direction == 1)
        )
    ).all():
        if biz_id:
            inbound_ids.add(biz_id)
        if biz_no:
            inbound_nos.add(biz_no)
    gap1 = [
        f"{wo_no}（计划={_num(plan):.6g} 良品={_num(good):.6g}）"
        for wo_id, wo_no, _status, plan, good in finished
        if wo_id not in inbound_ids and wo_no not in inbound_nos
    ]
    results.append(Check(
        "GAP", "GAP-1 已完工工单是否有成品入库流水", not gap1,
        f"完工 {len(finished)} 张，缺成品入库 {len(gap1)} 张", gap1,
    ))

    # GAP-2 领料覆盖
    reported_wo = set((await session.execute(
        select(WorkReport.wo_id).where(WorkReport.tenant_id == tenant,
                                       WorkReport.is_deleted == 0)
    )).scalars().all())
    issued_wo = set((await session.execute(
        select(StockTxn.biz_id).where(StockTxn.tenant_id == tenant,
                                      StockTxn.biz_type.in_(("WO_ISSUE", "WO_ISSUE_VOID")),
                                      StockTxn.biz_id.is_not(None))
    )).scalars().all())
    missing_issue = [no for wo_id, no, _s, _p, _g in wo_rows
                     if wo_id in reported_wo and wo_id not in issued_wo]
    results.append(Check(
        "GAP", "GAP-2 有报工的工单是否都已领料", not missing_issue,
        f"有报工 {len(reported_wo)} 张，未领料 {len(missing_issue)} 张", missing_issue,
    ))

    # GAP-3 来料检验关联
    inspections = (
        await session.execute(
            select(Inspection.ins_no, Inspection.receipt_id, Inspection.receipt_no)
            .where(Inspection.tenant_id == tenant, Inspection.is_deleted == 0)
        )
    ).all()
    linked = [row for row in inspections if row[1] or row[2]]
    results.append(Check(
        "GAP", "GAP-3 来料检验单是否关联采购收货",
        bool(inspections) and len(linked) == len(inspections),
        f"检验单 {len(inspections)} 张，已关联收货 {len(linked)} 张",
        [f"{no}（未关联）" for no, rid, rno in inspections if not rid and not rno],
    ))

    # GAP-4 配置声明 vs 实际消费
    async def _count_of(model) -> int:
        stmt = select(func.count()).select_from(model).where(model.tenant_id == tenant)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted == 0)
        return int((await session.execute(stmt)).scalar() or 0)

    field_count = await _count_of(CustomField)
    value_count = await _count_of(CustomFieldValue)
    event_count = await _count_of(CustomEvent)
    rule_count = await _count_of(ValidateRule)
    print_count = await _count_of(PrintTemplate)
    results.append(Check(
        "GAP", "GAP-4 自定义字段是否落到业务数据", field_count == 0 or value_count > 0,
        f"已配置 {field_count} 个字段，值表 custom_field_value 有 {value_count} 条有效值"
        f"（建字段 → 写值 → 列表投影 cf_ext 与 cf. 检索均已打通）。"
        f"校验规则 {rule_count} 条、打印模板 {print_count} 张仍只做 CRUD。",
    ))
    results.append(Check(
        "GAP", "GAP-5 自定义事件是否有触发者", event_count == 0,
        f"已配置 {event_count} 个事件；config_service.emit_event 全库 0 调用者 ⇒ 事件永不触发",
    ))

    features = (
        await session.execute(
            select(TenantFeature.feature_code, TenantFeature.enabled)
            .where(TenantFeature.tenant_id == tenant)
        )
    ).all()
    # GAP-6 已关闭：能力开关已由 feature_gate.require 落地为服务层门禁，
    # 由 P11 守护覆盖点。

    trace_products = int((await session.execute(
        select(func.count()).select_from(Product)
        .where(Product.tenant_id == tenant, Product.trace_mode != "NONE")
    )).scalar() or 0)
    batch_txns = int((await session.execute(
        select(func.count()).select_from(StockTxn)
        .where(StockTxn.tenant_id == tenant, StockTxn.batch_no.is_not(None),
               StockTxn.batch_no != "")
    )).scalar() or 0)
    results.append(Check(
        "GAP", "GAP-7 追溯模式是否为必填强制", trace_products == 0,
        f"{trace_products} 个产品设了 trace_mode，但服务层无读取点；"
        f"带批次号的流水 {batch_txns} 条 ⇒ 批次可空、强制未生效",
    ))

    device_count = int((await session.execute(
        select(func.count()).select_from(Device).where(Device.tenant_id == tenant)
    )).scalar() or 0)
    task_with_device = int((await session.execute(
        select(func.count()).select_from(WorkOrderTask)
        .where(WorkOrderTask.tenant_id == tenant, WorkOrderTask.device_id.is_not(None))
    )).scalar() or 0)
    report_with_device = int((await session.execute(
        select(func.count()).select_from(WorkReport)
        .where(WorkReport.tenant_id == tenant, WorkReport.device_id.is_not(None))
    )).scalar() or 0)
    results.append(Check(
        "GAP", "GAP-8 设备与任务/报工的联动覆盖",
        bool(task_with_device or report_with_device),
        f"设备 {device_count} 台；任务绑定设备 {task_with_device} 条、报工带设备 "
        f"{report_with_device} 条 ⇒ 设备故障不阻断任务，稼动率仅靠 REPORT_DERIVED 兜底",
    ))

    # GAP-9 已关闭：末道汇聚口径落地为 output_qty_total，由 P 组不变量持续守护。
    return results


# =========================================================== P 平台治理不变量
#: 服务层能力门禁的正则（``feature_gate.require(session, "CODE")``）
_GATE_PATTERN = re.compile(r'feature_gate\.require\(\s*[\w.,\s]*?"([A-Z_]+)"')

#: 必须已接门禁的能力（阶段 B 能力化范围）
_REQUIRED_GATES = frozenset({
    "PARALLEL_ROUTE",
    "REWORK",
    "MULTI_UNIT",
    "PAY_DSL",
    "BATCH",
    "SERIAL",
    "IMPORT_TEMPLATE",
    "CONFIG_PACK",
    "TERM_ALIAS",
})


async def check_platform(session, tenant: int) -> list[Check]:
    """P 组：阶段 B/C/D 新增能力的跨表不变量（只读）。"""

    results: list[Check] = []

    # ---------------- P1 末道汇聚产出 == Σ末道「计入产出」的报工（原 GAP-9）
    last_task_ids = {
        int(task_id): int(wo_id)
        for task_id, wo_id in (
            await session.execute(
                select(WorkOrderTask.id, WorkOrderTask.wo_id).where(
                    WorkOrderTask.tenant_id == tenant,
                    WorkOrderTask.is_deleted == 0,
                    WorkOrderTask.is_last == 1,
                )
            )
        ).all()
    }
    last_sum: dict[int, float] = defaultdict(float)
    all_sum: dict[int, float] = defaultdict(float)
    for wo_id, task_id, good in (
        await session.execute(
            select(WorkReport.wo_id, WorkReport.task_id, WorkReport.good_qty)
            .where(WorkReport.tenant_id == tenant, counted_clause())
        )
    ).all():
        key = int(wo_id)
        all_sum[key] += _num(good)
        if task_id is not None and int(task_id) in last_task_ids:
            last_sum[key] += _num(good)
    p1_items = []
    wo_with_last = set(last_task_ids.values())
    for wo_id, wo_no, output in (
        await session.execute(
            select(WorkOrder.id, WorkOrder.wo_no, WorkOrder.output_qty_total).where(
                WorkOrder.tenant_id == tenant, WorkOrder.is_deleted == 0
            )
        )
    ).all():
        key = int(wo_id)
        expected = last_sum[key] if key in wo_with_last else all_sum[key]
        p1_items.append((wo_no, _num(output), expected))
    results.append(_compare(
        "P", "P1 末道汇聚产出 == Σ末道计入报工", p1_items,
        tol=QTY_TOL, legacy_key=True,
    ))

    # ---------------- P2 主末道工序唯一且必须是终点
    steps = (await session.execute(
        select(RouteStep.route_id, RouteStep.id, RouteStep.is_last, RouteStep.seq).where(
            RouteStep.tenant_id == tenant, RouteStep.is_deleted == 0
        )
    )).all()
    step_route = {int(sid): int(rid) for rid, sid, _flag, _seq in steps}
    routes = (await session.execute(
        select(Route.id, Route.code, Route.main_last_step_id).where(
            Route.tenant_id == tenant, Route.is_deleted == 0
        )
    )).all()
    out_degree: dict[int, int] = defaultdict(int)
    edges_per_route: dict[int, int] = defaultdict(int)
    for from_step, to_step, edge_route in (
        await session.execute(
            select(RouteEdge.from_step_id, RouteEdge.to_step_id, RouteEdge.route_id)
            .where(RouteEdge.tenant_id == tenant, RouteEdge.is_deleted == 0)
        )
    ).all():
        out_degree[int(from_step)] += 1
        edges_per_route[int(edge_route)] += 1
        if step_route.get(int(from_step)) != int(edge_route) or step_route.get(
            int(to_step)
        ) != int(edge_route):
            out_degree[-1] += 1  # 悬挂边，由 P3 单独报出
    p2: list[str] = []
    for route_id, code, main_last in routes:
        mine = [(sid, _seq, _flag) for rid, sid, _flag, _seq in steps
                if int(rid) == int(route_id)]
        lasts = [sid for sid, _seq, flag in mine if int(flag or 0) == 1]
        if len(lasts) > 1:
            p2.append(f"{code}: 存在 {len(lasts)} 个 is_last=1 的工序")
        if main_last is not None:
            if int(main_last) not in {sid for sid, _seq, _flag in mine}:
                p2.append(f"{code}: main_last_step_id={main_last} 不属于本路线")
            elif out_degree.get(int(main_last), 0) > 0:
                p2.append(f"{code}: 主末道工序 {main_last} 仍有 {out_degree[int(main_last)]} 条出边")
        if not mine:
            continue
        if edges_per_route.get(int(route_id), 0) == 0:
            # 旧路线：未物化边，末道按 seq 最大倾定
            tail = max(mine, key=lambda row: int(row[1] or 0))
            if int(tail[2] or 0) != 1:
                p2.append(f"{code}: 末道工序(seq 最大 {tail[0]}) 未标记 is_last")
            else:
                for sid, _seq, flag in mine:
                    if sid != tail[0] and int(flag or 0) == 1:
                        p2.append(f"{code}: 非末道工序 {sid} 误标 is_last")
                if main_last is not None and int(main_last) != int(tail[0]):
                    p2.append(f"{code}: main_last_step_id 指向非末道工序 {main_last}")
        else:
            for sid, _seq, flag in mine:
                if out_degree.get(sid, 0) == 0 and int(flag or 0) != 1:
                    p2.append(f"{code}: 终点工序 {sid} 未标记 is_last")
    results.append(_count("P", "P2 主末道工序唯一且为终点", p2))

    # ---------------- P3 工序图与任务依赖引用完整
    p3: list[str] = []
    for from_step, to_step, edge_route in (
        await session.execute(
            select(RouteEdge.from_step_id, RouteEdge.to_step_id, RouteEdge.route_id)
            .where(RouteEdge.tenant_id == tenant, RouteEdge.is_deleted == 0)
        )
    ).all():
        for endpoint in (from_step, to_step):
            if step_route.get(int(endpoint)) != int(edge_route):
                p3.append(f"route_edge {from_step}->{to_step} 端点 {endpoint} 不属于路线 {edge_route}")
    task_ids = {
        int(tid) for (tid,) in (
            await session.execute(
                select(WorkOrderTask.id).where(
                    WorkOrderTask.tenant_id == tenant,
                    WorkOrderTask.is_deleted == 0,
                )
            )
        ).all()
    }
    for tid, wo_id, pre in (
        await session.execute(
            select(WorkOrderTask.id, WorkOrderTask.wo_id, WorkOrderTask.pre_task_ids)
            .where(WorkOrderTask.tenant_id == tenant, WorkOrderTask.is_deleted == 0)
        )
    ).all():
        for item in (pre or []):
            if int(item) not in task_ids:
                p3.append(f"task {tid}（工单 {wo_id}）前置任务 {item} 不存在")
    results.append(_count("P", "P3 工序图与任务依赖引用完整", p3))

    # ---------------- P4 能力开关关闭必须留痕 + 必须填原因
    disabled_rows = (
        await session.execute(
            select(TenantFeature.feature_code, TenantFeature.enabled_at).where(
                TenantFeature.tenant_id == tenant,
                TenantFeature.enabled == 0,
            )
        )
    ).all()
    disable_logs = {
        str(code or "").upper(): reason
        for code, reason in (
            await session.execute(
                select(FeatureActivationLog.feature_code, FeatureActivationLog.reason)
                .where(
                    FeatureActivationLog.tenant_id == tenant,
                    FeatureActivationLog.action == "DISABLE",
                    FeatureActivationLog.status == "APPLIED",
                )
            )
        ).all()
    }
    p4_live: list[str] = []
    p4_legacy: list[str] = []
    for code, enabled_at in disabled_rows:
        feature = str(code or "").upper()
        if feature in disable_logs or f"{feature}_ENABLED" in disable_logs:
            continue
        message = f"{feature}: 已关闭但没有 DISABLE 留痕"
        # ``enabled_at`` 为空说明从未经过开关治理接口，属历史种子直写
        (p4_live if enabled_at is not None else p4_legacy).append(message)
    p4_live += [f"{code}: 关闭未填写原因" for code, reason in disable_logs.items()
                if not str(reason or "").strip()]
    if not p4_live and not p4_legacy:
        results.append(Check("P", "P4 能力关闭留痕与原因", True, "无违规"))
    else:
        detail = f"现役 {len(p4_live)} 处违规"
        if p4_legacy:
            detail += f"，另有历史种子 {len(p4_legacy)} 处"
        results.append(Check("P", "P4 能力关闭留痕与原因", not p4_live,
                             detail, p4_live, p4_legacy))

    # ---------------- P5 术语别名跨对象唯一（BR-PLT-052）
    alias_owner: dict[str, list[str]] = defaultdict(list)
    for entity, field_key, alias in (
        await session.execute(
            select(TermAlias.entity, TermAlias.field_key, TermAlias.alias).where(
                TermAlias.tenant_id == tenant, TermAlias.is_deleted == 0
            )
        )
    ).all():
        alias_owner[str(alias or "").strip().lower()].append(f"{entity}.{field_key}")
    p5 = [
        f"别名「{alias}」被多处占用：{' / '.join(owners)}"
        for alias, owners in alias_owner.items()
        if alias and len(owners) > 1
    ]
    results.append(_count("P", "P5 术语别名跨对象唯一", p5))

    # ---------------- P6 配置包版本自洽（checksum 与计数）
    p6: list[str] = []
    for pack_id, version, checksum, manifest, payload in (
        await session.execute(
            select(
                PackVersion.pack_id, PackVersion.version, PackVersion.checksum,
                PackVersion.manifest, PackVersion.payload,
            )
        )
    ).all():
        label = f"pack {pack_id} v{version}"
        if not checksum or len(str(checksum)) != 64:
            p6.append(f"{label}: checksum 非法")
        if not payload:
            p6.append(f"{label}: payload 为空")
            continue
        counts = (manifest or {}).get("counts") or {}
        for key, rows in payload.items():
            if int(counts.get(key, -1)) != len(rows or []):
                p6.append(f"{label}: manifest.counts[{key}]={counts.get(key)} 与实际 {len(rows or [])} 不符")
    results.append(_count("P", "P6 配置包版本 checksum 与计数自洽", p6))

    # ---------------- P7 三方值溯源必须指向真实版本
    version_index = {
        (int(pid), str(ver))
        for pid, ver in (
            await session.execute(select(PackVersion.pack_id, PackVersion.version))
        ).all()
    }
    p7 = [
        f"config_override#{row_id}: 来源 pack {pack_id} v{version} 不存在"
        for row_id, pack_id, version in (
            await session.execute(
                select(
                    ConfigOverride.id, ConfigOverride.source_pack_id,
                    ConfigOverride.source_version,
                ).where(ConfigOverride.tenant_id == tenant)
            )
        ).all()
        if pack_id is None or (int(pack_id), str(version)) not in version_index
    ]
    results.append(_count("P", "P7 三方值溯源指向真实版本", p7))

    # ---------------- P8 健康度快照档位与分值一致
    p8 = [
        f"{stat_date}: score={score} 应为 {tier_of(_num(score))[0]}，实际 {tier}"
        for stat_date, score, tier in (
            await session.execute(
                select(TenantHealthDaily.stat_date, TenantHealthDaily.score,
                       TenantHealthDaily.tier)
                .where(TenantHealthDaily.tenant_id == tenant)
            )
        ).all()
        if tier_of(_num(score))[0] != str(tier)
    ]
    results.append(_count("P", "P8 健康度快照档位一致", p8))

    # ---------------- P9 导入任务计数自洽
    p9: list[str] = []
    for job_no, status, row_cnt, ok_cnt, err_cnt, skip_cnt in (
        await session.execute(
            select(ImportJob.job_no, ImportJob.status, ImportJob.row_cnt,
                   ImportJob.ok_cnt, ImportJob.err_cnt, ImportJob.skip_cnt)
            .where(ImportJob.tenant_id == tenant)
        )
    ).all():
        total = int(ok_cnt or 0) + int(err_cnt or 0) + int(skip_cnt or 0)
        if total > int(row_cnt or 0):
            p9.append(f"{job_no}: 成功+失败+跳过={total} 超过总行数 {row_cnt}")
        if str(status) == "DONE" and int(err_cnt or 0) > 0:
            p9.append(f"{job_no}: 状态 DONE 但失败 {err_cnt} 行")
        if str(status) == "FAILED" and int(ok_cnt or 0) > 0:
            p9.append(f"{job_no}: 状态 FAILED 但已写 {ok_cnt} 行")
    results.append(_count("P", "P9 导入任务计数自洽", p9))

    # ---------------- P10 行业能力矩阵完整性
    catalog = set(feature_gate.FEATURE_CATALOG)
    matrix = (await session.execute(
        select(IndustryMatrix.industry_code, IndustryMatrix.feature_code,
               IndustryMatrix.required)
    )).all()
    p10 = [
        f"{industry}: 能力 {code} 不在能力目录中"
        for industry, code, _req in matrix
        if str(code).upper() not in catalog
    ]
    required_by_industry: dict[str, int] = defaultdict(int)
    for industry, _code, req in matrix:
        if int(req or 0) == 1:
            required_by_industry[str(industry)] += 1
    p10 += [
        f"{industry}: 没有任何「不可关闭」能力"
        for industry in {str(row[0]) for row in matrix}
        if required_by_industry[str(industry)] == 0
    ]
    results.append(_count("P", "P10 行业能力矩阵完整", p10))

    # ---------------- P11 能力开关在服务层有真实门禁点
    gated: dict[str, list[str]] = defaultdict(list)
    gate_files = list((ROOT / "app" / "services").glob("*.py"))
    gate_files += list((ROOT / "app" / "api" / "v1").glob("*.py"))
    for path in sorted(gate_files):
        text = path.read_text(encoding="utf-8")
        for code in _GATE_PATTERN.findall(text):
            gated[code].append(path.name)
    missing_gates = sorted(_REQUIRED_GATES - set(gated))
    results.append(Check(
        "P", "P11 能力开关已落地服务层门禁",
        not missing_gates,
        (f"{len(gated)} 项能力已接门禁" if not missing_gates
         else f"以下能力尚无 require 调用点：{', '.join(missing_gates)}"),
        [f"{code}: 缺少 feature_gate.require" for code in missing_gates],
    ))

    return results


# ===================================================================== 入口
GROUPS: dict[str, Callable[..., Any]] = {
    "I1": check_state_machine,
    "I2": check_quantity,
    "I3": check_amount,
    "I4": check_reference,
    "IDX": check_indicator,
    "GAP": check_gap,
    "P": check_platform,
}

#: 不计入失败的分组：指标（需要读数据判断趋势）与结构性缺口（需单独立项）
NON_FAILING = frozenset({"IDX", "GAP"})


async def audit(groups: Sequence[str], tenant: int) -> list[Check]:
    results: list[Check] = []
    async with session_scope() as session:
        for key, fn in GROUPS.items():
            if groups and key not in groups:
                continue
            results.extend(await fn(session, tenant))
    return results


def _print(results: Sequence[Check], verbose: bool) -> None:
    current = None
    for item in results:
        if item.group != current:
            current = item.group
            print(f"\n[{current}]")
        flag = "✓" if item.ok else ("△" if item.group in NON_FAILING else "✗")
        print(f"  {flag} {item.name:<40} {item.detail}")
        if item.violations:
            shown = item.violations if verbose else item.violations[:DETAIL_LIMIT]
            for line in shown:
                print(f"      - {line}")
            if not verbose and len(item.violations) > DETAIL_LIMIT:
                print(f"      … 另有 {len(item.violations) - DETAIL_LIMIT} 行（-v 查看全部）")


async def main_async(args: argparse.Namespace) -> int:
    results = await audit(args.groups, args.tenant)

    print("七大模块跨域一致性探察\n" + "=" * 78)
    _print(results, args.verbose)

    hard = [item for item in results if not item.ok and item.group not in NON_FAILING]
    gaps = [item for item in results if not item.ok and item.group == "GAP"]
    inds = [item for item in results if not item.ok and item.group == "IDX"]
    clean = [item for item in results if item.ok]
    print("\n" + "=" * 78)
    print(f"数据一致性：{len(clean)} 项通过 / {len(clean) + len(hard)} 项"
          f"（不通过 {len(hard)}）")
    seed_count = sum(len(item.legacy) for item in results)
    if seed_count:
        print(f"历史种子数据：{seed_count} 处（仅报不判负，见 -v）")
    print(f"健康度指标：{len(inds)} 项未达标（不计入失败，反映历史数据未走服务层）")
    print(f"结构性缺口：{len(gaps)} 项待决策（不计入失败，用于缺陷登记）")

    if hard:
        print("\n数据不一致清单：")
        for item in hard:
            print(f"  - [{item.group}] {item.name}: {item.detail}")
    if gaps:
        print("\n结构性缺口清单：")
        for item in gaps:
            print(f"  - {item.name}: {item.detail}")

    if args.json:
        out = ROOT / "var" / "cross-audit.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
                    "tenant": args.tenant,
                    "summary": {
                        "passed": len(clean),
                        "failed": len(hard),
                        "indicators": len(inds),
                        "gaps": len(gaps),
                        "legacyFindings": seed_count,
                    },
                    "checks": [item.as_dict() for item in results],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\n结果已写入：{out.relative_to(ROOT)}")

    return 1 if hard else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="七大模块跨域一致性探察（只读）")
    parser.add_argument("--group", action="append", default=[],
                        choices=sorted(GROUPS), help="只跑指定分组，可重复")
    parser.add_argument("--tenant", type=int, default=1, help="租户 ID，默认 1")
    parser.add_argument("--json", action="store_true", help="结果写入 var/cross-audit.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印全部违规行")
    args = parser.parse_args()
    args.groups = [item.upper() for item in args.group]
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
