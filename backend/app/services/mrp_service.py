"""MRP 物料需求运算（PU-006~016）。

运算流程（标准 MRP，逐层展开）：::

    需求来源（销售订单未发量）
        ↓ 低层码排序后逐层处理
    毛需求 gross  = Σ 上层计划订单量 × BOM 单位用量 × (1 + 损耗率)
    净需求 net    = gross − 现有库存 − 在途采购 − 在制产出 + 安全库存      (PU-009)
    计划订单量    = 批量规则(net)                                          (PU-010)
    建议下单日    = 需求日 − 采购提前期 − 检验天数（早于今天 → 已逾期）      (PU-011)
        ↓ 有 BOM 的物料继续向下展开，无 BOM 的物料产出采购建议
    采购建议 → 转采购订单                                                  (PU-014)

* ``simulate`` 与 ``run`` 共用同一套算法，只是不落库（PU-016）；
* 一次运算的全部中间量写入 ``MrpRun.trace``，供运算日志排查（PU-015）。
"""

from __future__ import annotations

import datetime as dt
import time
from decimal import ROUND_CEILING, Decimal
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Bom, BomLine, Product
from app.models.mrp import MaterialPlan, MrpRun, MrpSuggestion
from app.models.purchase import PurchaseOrder, PurchaseOrderLine
from app.models.sales import SalesOrder, SalesOrderLine
from app.models.stock import StockBalance
from app.models.work_order import WorkOrder
from app.repositories.cost_repo import MaterialPlanRepo, MrpRunRepo, MrpSuggestionRepo
from app.repositories.master_repo import ProductRepo
from app.repositories.trade_repo import SalesOrderRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import ZERO, BaseService, as_id_list, dec, get, q4, required
from app.services.numbering import NumberService

SCOPES: dict[str, str] = {
    "ALL_ORDERS": "全部销售订单",
    "SELECTED_ORDERS": "选定销售订单",
    "SELECTED_MATERIALS": "选定物料",
}
LOT_RULES: dict[str, str] = {
    "L4L": "按需定量（L4L）",
    "FIXED": "固定批量",
    "MOQ": "最小起订量",
    "MULTIPLE": "倍数取整",
    "COVER_DAYS": "覆盖天数",
}
RUN_STATUS_LABELS = {"RUNNING": "运算中", "COMPLETED": "已完成", "FAILED": "失败"}
SUGGEST_STATUS_LABELS = {"OPEN": "待处理", "CONVERTED": "已转采购", "IGNORED": "已忽略"}
#: 视为「未完成」的销售订单状态（这些订单的未发量构成需求）
OPEN_SO_STATUSES = ("AUDITED", "PARTIALLY_EXECUTED", "PENDING_AUDIT")
#: 视为「在制」的工单状态
OPEN_WO_STATUSES = ("PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
#: 视为「在途」的采购订单状态
OPEN_PO_STATUSES = ("AUDITED", "PARTIALLY_EXECUTED", "PENDING_AUDIT")
MAX_LEVELS = 20


def _today() -> dt.date:
    return dt.date.today()


def _as_date(value: Any, label: str = "日期") -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, f"{label}格式不正确：{value}") from exc


def _ceil_div(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        return value
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


class MrpService(BaseService):
    """MRP 运算、采购建议与物料计划参数。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.runs = MrpRunRepo(session)
        self.suggestions = MrpSuggestionRepo(session)
        self.plans = MaterialPlanRepo(session)
        self.products = ProductRepo(session)
        self.orders = SalesOrderRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 元数据
    def meta(self) -> dict:
        return {
            "scopes": [{"value": k, "label": v} for k, v in SCOPES.items()],
            "lotRules": [{"value": k, "label": v} for k, v in LOT_RULES.items()],
            "runStatuses": [{"value": k, "label": v} for k, v in RUN_STATUS_LABELS.items()],
            "suggestStatuses": [
                {"value": k, "label": v} for k, v in SUGGEST_STATUS_LABELS.items()
            ],
        }

    # ------------------------------------------------------------------ 基础数据
    async def _bom_map(self) -> dict[int, dict]:
        stmt = select(Bom).where(
            Bom.tenant_id == self.tenant_id,
            Bom.is_deleted == 0,
            Bom.status == "ACTIVE",
        )
        boms = list((await self.session.execute(stmt)).scalars().all())
        # 同一产品优先取默认版本，否则取 id 最大者
        chosen: dict[int, Bom] = {}
        for bom in boms:
            current = chosen.get(int(bom.product_id))
            if current is None or (bom.is_default and not current.is_default) or (
                bool(bom.is_default) == bool(current.is_default) and bom.id > current.id
            ):
                chosen[int(bom.product_id)] = bom
        if not chosen:
            return {}
        line_stmt = select(BomLine).where(
            BomLine.tenant_id == self.tenant_id,
            BomLine.is_deleted == 0,
            BomLine.bom_id.in_([bom.id for bom in chosen.values()]),
        )
        lines = list((await self.session.execute(line_stmt)).scalars().all())
        grouped: dict[int, list[BomLine]] = {}
        for line in lines:
            grouped.setdefault(int(line.bom_id), []).append(line)
        result: dict[int, dict] = {}
        for product_id, bom in chosen.items():
            result[product_id] = {
                "bomId": bom.id,
                "code": bom.code,
                "versionNo": bom.version_no,
                "baseQty": dec(bom.base_qty) or Decimal("1"),
                "lines": grouped.get(int(bom.id), []),
            }
        return result

    @staticmethod
    def _depth_map(bom_map: Mapping[int, dict], roots: Sequence[int]) -> dict[int, int]:
        """低层码（PU-008）：同一物料出现在多层 BOM 时取最深层级汇总。"""
        depth: dict[int, int] = {}

        def walk(product_id: int, level: int, stack: frozenset[int]) -> None:
            if level > MAX_LEVELS or product_id in stack:
                return
            depth[product_id] = max(depth.get(product_id, -1), level)
            bom = bom_map.get(product_id)
            if not bom:
                return
            for line in bom["lines"]:
                walk(int(line.material_id), level + 1, stack | {product_id})

        for root in roots:
            walk(int(root), 0, frozenset())
        return depth

    async def _on_hand(self, product_id: int, warehouse_id: int | None = None) -> Decimal:
        stmt = select(func.coalesce(func.sum(StockBalance.qty), 0)).where(
            StockBalance.product_id == product_id
        )
        if warehouse_id:
            stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
        return q4(dec((await self.session.execute(stmt)).scalar_one()))

    async def _in_transit(self, product_id: int) -> Decimal:
        stmt = (
            select(
                func.coalesce(
                    func.sum(
                        PurchaseOrderLine.qty
                        - PurchaseOrderLine.received_qty
                        - PurchaseOrderLine.closed_qty
                    ),
                    0,
                )
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrderLine.product_id == product_id,
                PurchaseOrder.status.in_(OPEN_PO_STATUSES),
            )
        )
        remain = q4(dec((await self.session.execute(stmt)).scalar_one()))
        return remain if remain > ZERO else ZERO

    async def _wip(self, product_id: int) -> Decimal:
        stmt = select(
            func.coalesce(
                func.sum(WorkOrder.plan_qty - WorkOrder.output_qty_total), 0
            )
        ).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.product_id == product_id,
            WorkOrder.status.in_(OPEN_WO_STATUSES),
        )
        remain = q4(dec((await self.session.execute(stmt)).scalar_one()))
        return remain if remain > ZERO else ZERO

    async def _plan_of(self, product_id: int) -> MaterialPlan | None:
        return await self.plans.by_product(product_id)

    # ------------------------------------------------------------------ 需求来源
    async def _demands(
        self, scope: str, source_ids: Sequence[int]
    ) -> list[dict]:
        stmt = (
            select(
                Product.id,
                Product.code,
                Product.name,
                func.coalesce(func.sum(SalesOrderLine.qty - SalesOrderLine.shipped_qty), 0),
                func.min(func.coalesce(SalesOrder.delivery_date, SalesOrder.order_date)),
            )
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
            .join(Product, Product.id == SalesOrderLine.product_id)
            .where(
                SalesOrderLine.tenant_id == self.tenant_id,
                SalesOrderLine.is_deleted == 0,
                SalesOrderLine.status != "CLOSED",
                SalesOrder.tenant_id == self.tenant_id,
                SalesOrder.is_deleted == 0,
                SalesOrder.status.in_(OPEN_SO_STATUSES),
            )
            .group_by(Product.id, Product.code, Product.name)
        )
        if scope == "SELECTED_ORDERS":
            if not source_ids:
                raise AppError(ErrorCode.MISSING_PARAM, "请选择销售订单")
            stmt = stmt.where(SalesOrder.id.in_(source_ids))
        rows = (await self.session.execute(stmt)).all()
        demands: list[dict] = []
        default_need = _today()
        for product_id, code, name, qty, expect in rows:
            remain = q4(dec(qty))
            if remain <= ZERO:
                continue
            demands.append(
                {
                    "productId": int(product_id),
                    "productCode": code,
                    "productName": name,
                    "qty": remain,
                    "needDate": (expect or default_need),
                    "sources": [
                        {"type": "SALES_ORDER", "productId": int(product_id), "qty": str(remain)}
                    ],
                }
            )
        return demands

    # ------------------------------------------------------------------ 批量规则
    def _apply_lot_rule(
        self, net: Decimal, plan: MaterialPlan | None, cover_days_avg: Decimal = ZERO
    ) -> Decimal:
        if net <= ZERO:
            return ZERO
        if plan is None:
            return q4(net)
        rule = str(plan.lot_rule or "L4L").upper()
        if rule == "FIXED":
            size = dec(plan.lot_size)
            return q4(_ceil_div(net, size)) if size > ZERO else q4(net)
        if rule == "MOQ":
            return q4(max(net, dec(plan.min_order_qty)))
        if rule == "MULTIPLE":
            step = dec(plan.lot_size) or dec(plan.min_order_qty)
            return q4(_ceil_div(net, step)) if step > ZERO else q4(net)
        if rule == "COVER_DAYS":
            days = int(dec(plan.cover_days) or 0)
            if days > 0 and cover_days_avg > ZERO:
                return q4(max(net, cover_days_avg * Decimal(days)))
            return q4(net)
        return q4(net)

    # ------------------------------------------------------------------ 核心运算
    async def _explode(
        self, scope: str, source_ids: Sequence[int]
    ) -> dict:
        started = time.perf_counter()
        bom_map = await self._bom_map()
        demands = await self._demands(scope, source_ids)
        restricted: set[int] | None = None
        if scope == "SELECTED_MATERIALS":
            if not source_ids:
                raise AppError(ErrorCode.MISSING_PARAM, "请选择物料")
            restricted = {int(item) for item in source_ids}
        roots = [item["productId"] for item in demands]
        depth = self._depth_map(bom_map, roots)
        if restricted:
            for product_id in restricted:
                depth.setdefault(product_id, 0)
        gross: dict[int, Decimal] = {}
        need_date: dict[int, dt.date] = {}
        sources: dict[int, list] = {}
        for item in demands:
            pid = item["productId"]
            gross[pid] = gross.get(pid, ZERO) + item["qty"]
            need_date[pid] = min(need_date.get(pid, item["needDate"]), item["needDate"])
            sources.setdefault(pid, []).extend(item["sources"])
        levels = sorted({level for level in depth.values()})
        trace: list[dict] = []
        suggestions: list[dict] = []
        product_cache: dict[int, Product] = {}
        max_level = max(levels) if levels else 0
        for level in range(0, max_level + 1):
            current = [pid for pid, value in depth.items() if value == level]
            for pid in current:
                qty = gross.get(pid, ZERO)
                if qty <= ZERO:
                    continue
                product = product_cache.get(pid)
                if product is None:
                    product = await self.products.get_by_id(pid)
                    if product is None:
                        continue
                    product_cache[pid] = product
                plan = await self._plan_of(pid)
                warehouse_id = plan.warehouse_id if plan and plan.warehouse_id else None
                on_hand = await self._on_hand(pid, warehouse_id)
                in_transit = await self._in_transit(pid)
                wip = await self._wip(pid)
                safety = (
                    dec(plan.safety_stock)
                    if plan and dec(plan.safety_stock) > ZERO
                    else dec(product.safety_stock)
                )
                net = q4(qty - on_hand - in_transit - wip + safety)
                order_qty = self._apply_lot_rule(net, plan) if net > ZERO else ZERO
                bom = bom_map.get(pid)
                day = need_date.get(pid, _today())
                lead = int(dec(plan.lead_time_days) or 0) if plan else 0
                inspection = int(dec(plan.inspection_days) or 0) if plan else 0
                suggest_date = day - dt.timedelta(days=lead + inspection)
                overdue = bool(order_qty > ZERO and suggest_date < _today())
                entry = {
                    "level": level,
                    "productId": pid,
                    "productCode": product.code,
                    "productName": product.name,
                    "grossQty": str(q4(qty)),
                    "onHandQty": str(q4(on_hand)),
                    "inTransitQty": str(q4(in_transit)),
                    "wipQty": str(q4(wip)),
                    "safetyStock": str(q4(safety)),
                    "netQty": str(q4(net)),
                    "suggestQty": str(q4(order_qty)),
                    "hasBom": bool(bom),
                    "needDate": day.isoformat(),
                    "suggestDate": suggest_date.isoformat(),
                    "isOverdue": overdue,
                }
                trace.append(entry)
                if order_qty <= ZERO:
                    continue
                if bom is None:
                    if restricted is not None and pid not in restricted:
                        continue
                    suggestions.append(
                        {
                            "level": level,
                            "product_id": pid,
                            "product_code": product.code,
                            "product_name": product.name,
                            "unit_id": product.unit_id,
                            "unit_name": product.unit_name,
                            "gross_qty": q4(qty),
                            "on_hand_qty": q4(on_hand),
                            "in_transit_qty": q4(in_transit),
                            "wip_qty": q4(wip),
                            "allocated_qty": ZERO,
                            "safety_stock": q4(safety),
                            "net_qty": q4(net),
                            "suggest_qty": q4(order_qty),
                            "lot_rule": plan.lot_rule if plan else "L4L",
                            "need_date": day,
                            "suggest_date": suggest_date,
                            "is_overdue": 1 if overdue else 0,
                            "lead_time_days": lead,
                            "supplier_id": plan.supplier_id if plan else None,
                            "supplier_name": plan.supplier_name if plan else None,
                            "ref_price": (
                                dec(plan.ref_price)
                                if plan and dec(plan.ref_price) > ZERO
                                else dec(product.standard_cost)
                            ),
                            "amount": q2_safe(order_qty, plan, product),
                            "sources": sources.get(pid, []),
                        }
                    )
                    continue
                # 有 BOM：计划订单量继续向下展开
                factor = order_qty / (dec(bom["baseQty"]) or Decimal("1"))
                child_need = suggest_date
                for line in bom["lines"]:
                    child = int(line.material_id)
                    usage = dec(line.qty) or ZERO
                    loss = dec(line.loss_rate)
                    need_qty = factor * usage * (Decimal("1") + loss / Decimal("100"))
                    if need_qty <= ZERO:
                        continue
                    gross[child] = gross.get(child, ZERO) + q4(need_qty)
                    need_date[child] = min(need_date.get(child, child_need), child_need)
                    sources.setdefault(child, []).append(
                        {
                            "type": "BOM",
                            "parentId": pid,
                            "parentCode": product.code,
                            "qty": str(q4(need_qty)),
                        }
                    )
                    if child not in depth:
                        depth[child] = level + 1
        duration = int((time.perf_counter() - started) * 1000)
        suggestions.sort(
            key=lambda item: (item["level"], item["suggest_date"], item["product_code"] or "")
        )
        return {
            "demands": demands,
            "suggestions": suggestions,
            "trace": trace,
            "durationMs": duration,
            "orderCount": len(demands),
            "materialCount": len({item["product_id"] for item in suggestions}),
            "suggestionCount": len(suggestions),
            "overdueCount": len([item for item in suggestions if item["is_overdue"]]),
        }

    # ------------------------------------------------------------------ 对外：模拟
    async def simulate(self, payload: Mapping[str, Any]) -> dict:
        """试算（PU-016）：不落库，只返回本次运算结果。"""
        scope = str(get(payload, "scope") or "ALL_ORDERS").upper()
        if scope not in SCOPES:
            raise AppError(ErrorCode.VALIDATION, "运算范围不合法", detail={"scope": scope})
        source_ids = as_id_list(get(payload, "sourceIds") or get(payload, "orderIds"))
        result = await self._explode(scope, source_ids)
        return {
            "scope": scope,
            "scopeLabel": SCOPES[scope],
            "isSimulation": True,
            "durationMs": result["durationMs"],
            "orderCount": result["orderCount"],
            "materialCount": result["materialCount"],
            "suggestionCount": result["suggestionCount"],
            "overdueCount": result["overdueCount"],
            "suggestions": [self._decorate_suggestion(item) for item in result["suggestions"]],
            "trace": result["trace"],
        }

    # ------------------------------------------------------------------ 对外：正式运算
    @transactional
    async def run(self, payload: Mapping[str, Any]) -> dict:
        """执行 MRP 运算并落库采购建议（PU-006~PU-015）。"""
        scope = str(get(payload, "scope") or "ALL_ORDERS").upper()
        if scope not in SCOPES:
            raise AppError(ErrorCode.VALIDATION, "运算范围不合法", detail={"scope": scope})
        source_ids = as_id_list(get(payload, "sourceIds") or get(payload, "orderIds"))
        started_at = dt.datetime.now()
        run = self.runs.new(
            run_no=await self.numbering.generate("mrp_run"),
            scope=scope,
            source_ids=list(source_ids),
            started_at=started_at,
            status="RUNNING",
            is_simulation=0,
            operator_name=get(payload, "operatorName"),
        )
        await self.session.flush()
        try:
            result = await self._explode(scope, source_ids)
        except AppError as exc:
            run.status = "FAILED"
            run.finished_at = dt.datetime.now()
            run.error_message = str(exc)[:500]
            await self.session.flush()
            raise
        for item in result["suggestions"]:
            self.suggestions.new(run_id=run.id, **item)
        run.finished_at = dt.datetime.now()
        run.duration_ms = result["durationMs"]
        run.order_count = result["orderCount"]
        run.material_count = result["materialCount"]
        run.suggestion_count = result["suggestionCount"]
        run.overdue_count = result["overdueCount"]
        run.status = "COMPLETED"
        run.trace = result["trace"]
        await self.session.flush()
        return await self.run_detail(run.id)

    # ------------------------------------------------------------------ 运算日志
    def _decorate_run(self, row: MrpRun) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = RUN_STATUS_LABELS.get(row.status or "", row.status)
        data["scopeLabel"] = SCOPES.get(row.scope or "", row.scope)
        data.pop("trace", None)
        return data

    async def run_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.runs.paginate(params, scope=self.data_scope())
        items = [self._decorate_run(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def run_detail(self, run_id: int) -> dict:
        row = await self.runs.require(run_id, message="运算记录不存在")
        data = self._decorate_run(row)
        items = await self.suggestions.for_run(row.id)
        data["suggestions"] = [self._decorate_suggestion(item) for item in items]
        data["trace"] = row.trace or []
        return data

    def _decorate_suggestion(self, item: Any) -> dict:
        if isinstance(item, MrpSuggestion):
            data = serialize_row(item)
            data["lotRuleLabel"] = LOT_RULES.get(str(data.get("lotRule") or ""), "")
            data["statusLabel"] = SUGGEST_STATUS_LABELS.get(str(data.get("status") or ""), "")
            return data
        need_date = item.get("need_date")
        suggest_date = item.get("suggest_date")
        return {
            "id": None,
            "runId": None,
            "level": item.get("level"),
            "productId": item.get("product_id"),
            "productCode": item.get("product_code"),
            "productName": item.get("product_name"),
            "unitId": item.get("unit_id"),
            "unitName": item.get("unit_name"),
            "grossQty": str(item.get("gross_qty")),
            "onHandQty": str(item.get("on_hand_qty")),
            "inTransitQty": str(item.get("in_transit_qty")),
            "wipQty": str(item.get("wip_qty")),
            "allocatedQty": str(item.get("allocated_qty")),
            "safetyStock": str(item.get("safety_stock")),
            "netQty": str(item.get("net_qty")),
            "suggestQty": str(item.get("suggest_qty")),
            "lotRule": item.get("lot_rule"),
            "lotRuleLabel": LOT_RULES.get(str(item.get("lot_rule") or ""), ""),
            "needDate": need_date.isoformat() if isinstance(need_date, dt.date) else need_date,
            "suggestDate": (
                suggest_date.isoformat() if isinstance(suggest_date, dt.date) else suggest_date
            ),
            "isOverdue": bool(item.get("is_overdue")),
            "leadTimeDays": item.get("lead_time_days"),
            "supplierId": item.get("supplier_id"),
            "supplierName": item.get("supplier_name"),
            "refPrice": str(item.get("ref_price") or ZERO),
            "amount": str(item.get("amount") or ZERO),
            "sources": item.get("sources") or [],
            "status": "OPEN",
            "statusLabel": SUGGEST_STATUS_LABELS["OPEN"],
        }

    # ------------------------------------------------------------------ 采购建议
    async def suggestion_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.suggestions.paginate(params, scope=self.data_scope())
        items = [self._decorate_suggestion(row) for row in result.items]
        payload = page_payload(items, result.total, result.page, result.page_size)
        payload["summary"] = {
            "amount": str(
                sum((dec(item.get("amount")) for item in items), ZERO)
            ),
            "overdueCount": len([item for item in items if item.get("isOverdue")]),
        }
        return payload

    @transactional
    async def ignore_suggestions(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "suggestionIds") or get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择采购建议")
        rows = await self.suggestions.find_all()
        updated = 0
        for row in rows:
            if int(row.id) in ids and row.status == "OPEN":
                row.status = "IGNORED"
                updated += 1
        await self.session.flush()
        return {"success": True, "updated": updated}

    @transactional
    async def convert(self, payload: Mapping[str, Any]) -> dict:
        """采购建议转采购订单（PU-014）：按供应商合并生成。"""
        from app.services.purchase_service import PurchaseOrderService

        ids = as_id_list(get(payload, "suggestionIds") or get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择采购建议")
        rows = [row for row in await self.suggestions.find_all() if int(row.id) in ids]
        rows = [row for row in rows if row.status == "OPEN" and dec(row.suggest_qty) > ZERO]
        if not rows:
            raise AppError(ErrorCode.INVALID_STATE, "所选建议均已处理，无可转采购的条目")
        overrides: dict = {}
        for item in get(payload, "overrides") or []:
            suggestion_id = get(item, "suggestionId") or get(item, "id")
            if suggestion_id:
                overrides[int(suggestion_id)] = item
        supplier_override = get(payload, "supplierId")
        grouped: dict[int, list[MrpSuggestion]] = {}
        for row in rows:
            supplier_id = supplier_override or row.supplier_id
            if not supplier_id:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    f"物料 {row.product_code} 未指定供应商，请先维护物料计划参数或手工选择供应商",
                    detail={"productId": row.product_id},
                )
            grouped.setdefault(int(supplier_id), []).append(row)
        order_svc = PurchaseOrderService(self.session)
        created: list[dict] = []
        for supplier_id, items in grouped.items():
            lines = []
            for row in items:
                override = overrides.get(int(row.id)) or {}
                lines.append(
                    {
                        "productId": row.product_id,
                        "qty": str(dec(override.get("qty") or row.suggest_qty)),
                        "price": str(dec(override.get("price") or row.ref_price)),
                        "expectDate": row.suggest_date.isoformat() if row.suggest_date else None,
                    }
                )
            po = await order_svc.create(
                {
                    "supplierId": supplier_id,
                    "orderDate": _today().isoformat(),
                    "expectDate": get(payload, "expectDate"),
                    "warehouseId": get(payload, "warehouseId"),
                    "note": get(payload, "note") or "MRP 建议自动生成",
                    "lines": lines,
                }
            )
            for row in items:
                row.status = "CONVERTED"
                row.po_id = po.get("id")
                row.po_no = po.get("poNo")
            created.append({"poId": po.get("id"), "poNo": po.get("poNo"), "lines": len(lines)})
        await self.session.flush()
        return {"success": True, "orders": created, "converted": len(rows)}

    # ------------------------------------------------------------------ 物料计划参数
    def _decorate_plan(self, row: MaterialPlan) -> dict:
        data = serialize_row(row)
        data["lotRuleLabel"] = LOT_RULES.get(row.lot_rule or "", row.lot_rule)
        return data

    async def plan_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.plans.paginate(params, scope=self.data_scope())
        items = [self._decorate_plan(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    @transactional
    async def save_plan(self, payload: Mapping[str, Any]) -> dict:
        product_id = required(payload, "productId", "物料")
        product = await self.products.require(int(product_id), message="物料不存在")
        lot_rule = str(get(payload, "lotRule") or "L4L").upper()
        if lot_rule not in LOT_RULES:
            raise AppError(
                ErrorCode.VALIDATION,
                "批量规则不合法",
                detail={"field": "lotRule", "allowed": list(LOT_RULES)},
            )
        plan_id = get(payload, "id")
        row = await self.plans.by_product(product.id)
        if plan_id and (row is None or int(row.id) != int(plan_id)):
            row = await self.plans.require(int(plan_id), message="物料计划参数不存在")
        if row is None:
            row = self.plans.new(product_id=product.id, status="ACTIVE")
        row.product_code = product.code
        row.product_name = product.name
        row.lot_rule = lot_rule
        row.lot_size = dec(get(payload, "lotSize"))
        row.min_order_qty = dec(get(payload, "minOrderQty"))
        row.cover_days = int(dec(get(payload, "coverDays")))
        row.lead_time_days = int(dec(get(payload, "leadTimeDays")))
        row.inspection_days = int(dec(get(payload, "inspectionDays")))
        row.safety_stock = dec(get(payload, "safetyStock"))
        row.warehouse_id = get(payload, "warehouseId")
        row.warehouse_name = get(payload, "warehouseName")
        row.supplier_id = get(payload, "supplierId")
        row.supplier_name = get(payload, "supplierName")
        row.ref_price = dec(get(payload, "refPrice")) or dec(product.standard_cost)
        if (status := get(payload, "status")) is not None:
            row.status = str(status).upper()
        await self.session.flush()
        return self._decorate_plan(row)

    @transactional
    async def delete_plan(self, plan_id: int) -> dict:
        row = await self.plans.require(plan_id, message="物料计划参数不存在")
        await self.plans.soft_delete(row)
        return {"success": True, "id": plan_id}


def q2_safe(qty: Decimal, plan: MaterialPlan | None, product: Product) -> Decimal:
    """建议金额 = 建议量 × 参考价（无参考价时退化为标准成本）。"""
    price = dec(plan.ref_price) if plan else ZERO
    if price <= ZERO:
        price = dec(product.standard_cost)
    return (q4(qty) * price).quantize(Decimal("0.01"))


__all__ = [
    "SCOPES",
    "LOT_RULES",
    "RUN_STATUS_LABELS",
    "SUGGEST_STATUS_LABELS",
    "MrpService",
]
