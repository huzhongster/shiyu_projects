"""批次追溯时间线服务。

与 ``QualityService.trace_batch``（返回原始边与库存流水）不同，本服务把追溯关系
解析成**可直接渲染的时间线**，供 QC-04「追溯查询」页面使用。

设计要点：

* 追溯关系以 ``trace_link`` 为图结构（``src_type/src_id → dst_type/dst_id``），
  ``BACKWARD`` 逆向找上游客、``FORWARD`` 正向找下游客，最多展开 5 层防止环。
* 每个节点按 ``node_type`` 解析真实单据，读取编号、时间、数量、状态等展示字段。
* BR-QC-031 数据降级：找不到任何追溯边时返回 ``degraded=True``，前端展示
  「追溯数据不完整」提示而不是空白页。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.models.quality import TraceLink
from app.repositories.production_repo import ReportRepo
from app.repositories.stock_repo import StockTxnRepo
from app.repositories.trade_repo import (
    InspectionRepo,
    PurchaseReceiptRepo,
    ReworkOrderRepo,
    ShipmentRepo,
    TraceLinkRepo,
)
from app.services.base import BaseService, dec

NodeKey = tuple[str, int]

NODE_CATALOG: dict[str, dict[str, str]] = {
    "RECEIPT": {"label": "采购到货", "icon": "truck", "color": "#2f9e44"},
    "PICK": {"label": "领料出库", "icon": "box", "color": "#1c7ed6"},
    "REPORT": {"label": "生产报工", "icon": "hammer", "color": "#7048e8"},
    "INSPECTION": {"label": "质量检验", "icon": "shield", "color": "#f08c00"},
    "REWORK": {"label": "返工处理", "icon": "refresh", "color": "#e8590c"},
    "INBOUND": {"label": "完工入库", "icon": "warehouse", "color": "#0c8599"},
    "SHIPMENT": {"label": "销售出货", "icon": "send", "color": "#c2255c"},
}

#: 节点状态中文名（不同单据的状态字段语义不同，这里做统一字典）
STATUS_LABELS: dict[str, str] = {
    # 采购 / 销售单据
    "DRAFT": "草稿",
    "PENDING_AUDIT": "待审核",
    "AUDITED": "已审核",
    "PARTIALLY_EXECUTED": "部分执行",
    "CLOSED": "已关闭",
    "REJECTED": "已驳回",
    "CANCELLED": "已取消",
    "DELETED": "已删除",
    # 库存流水业务类型
    "PICK": "领料出库",
    "WORK_ORDER_IN": "完工入库",
    "PUR_IN": "采购入库",
    "PUR_RETURN": "采购退货",
    "PROD_IN": "生产入库",
    "FINISHED_IN": "生产入库",
    "SALES_OUT": "销售出库",
    "SALES_RETURN": "销售退货",
    "WO_ISSUE": "工单领料",
    "WO_RETURN": "工单退料",
    "TRANSFER_IN": "调拨入库",
    "TRANSFER_OUT": "调拨出库",
    "ADJUST_IN": "盘盈调整",
    "ADJUST_OUT": "盘亏调整",
    "OUTSOURCE_OUT": "委外发出",
    "OUTSOURCE_IN": "委外入库",
    "SCRAP": "报废",
    # 报工审核状态
    "PENDING": "待审核",
    "APPROVED": "已审核",
    # 检验结果
    "PASS": "合格",
    "FAIL": "不合格",
    "CONCESSION": "让步接收",
    # 返工状态
    "IN_PROGRESS": "返工中",
    "COMPLETED": "已完成",
    "SCRAPPED": "已报废",
}

#: 节点类型 → 上/下游在 ``trace_link`` 中的写法归一
_TYPE_ALIASES = {
    "PURCHASE_RECEIPT": "RECEIPT",
    "RECEIPT": "RECEIPT",
    "STOCK_TXN": "PICK",
    "PICK": "PICK",
    "STOCK_ORDER": "PICK",
    "WORK_REPORT": "REPORT",
    "REPORT": "REPORT",
    "INSPECTION": "INSPECTION",
    "REWORK": "REWORK",
    "INBOUND": "INBOUND",
    "SHIPMENT": "SHIPMENT",
}

_MAX_LEVEL = 5


def _canonical(raw: str | None) -> str | None:
    if not raw:
        return None
    return _TYPE_ALIASES.get(str(raw).upper(), str(raw).upper())


class TraceService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.traces = TraceLinkRepo(session)
        self.receipts = PurchaseReceiptRepo(session)
        self.txns = StockTxnRepo(session)
        self.reports = ReportRepo(session)
        self.inspections = InspectionRepo(session)
        self.reworks = ReworkOrderRepo(session)
        self.shipments = ShipmentRepo(session)

    # ------------------------------------------------------------------ 元数据
    async def catalog(self) -> list[dict]:
        return [
            {"type": key, **meta} for key, meta in NODE_CATALOG.items()
        ]

    # ------------------------------------------------------------------ 图展开
    async def _edges(self, key: NodeKey, direction: str) -> list[TraceLink]:
        typ, ident = key
        raws = [name for name, canon in _TYPE_ALIASES.items() if canon == typ] or [typ]
        stmt = select(TraceLink).where(
            TraceLink.tenant_id == self.tenant_id,
            TraceLink.is_reverse == 0,
        )
        if direction == "FORWARD":
            stmt = stmt.where(
                TraceLink.src_type.in_(raws), TraceLink.src_id == ident
            )
        else:
            stmt = stmt.where(
                TraceLink.dst_type.in_(raws), TraceLink.dst_id == ident
            )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _expand(self, seed: list[TraceLink], direction: str) -> dict[NodeKey, TraceLink]:
        """从种子边出发按方向做 BFS，返回 ``{(type,id): 抵达该节点的边}``。"""
        visited: dict[NodeKey, TraceLink] = {}
        for link in seed:
            src = (_canonical(link.src_type) or "UNKNOWN", int(link.src_id or 0))
            dst = (_canonical(link.dst_type) or "UNKNOWN", int(link.dst_id or 0))
            visited.setdefault(src, link)
            visited.setdefault(dst, link)
        frontier = set(visited)
        for _level in range(_MAX_LEVEL):
            discovered: set[NodeKey] = set()
            for key in frontier:
                for link in await self._edges(key, direction):
                    other = (_canonical(link.dst_type) or "UNKNOWN", int(link.dst_id or 0)) \
                        if direction == "FORWARD" else \
                        (_canonical(link.src_type) or "UNKNOWN", int(link.src_id or 0))
                    if other in visited:
                        continue
                    visited[other] = link
                    discovered.add(other)
            if not discovered:
                break
            frontier = discovered
        return visited

    # ------------------------------------------------------------------ 节点解析
    async def _resolve(self, key: NodeKey) -> dict | None:
        typ, ident = key
        if not ident:
            return None
        if typ == "RECEIPT":
            row = await self.receipts.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.receipt_no,
                "title": "采购到货",
                "subtitle": row.supplier_name,
                "qty": float(dec(get_row(row, "total_qty"))),
                "status": row.status,
                "time": _as_dt(get_row(row, "receipt_date") or row.created_at),
                "ref": {"receiptId": row.id, "batchNo": None},
            }
        if typ == "PICK":
            row = await self.txns.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.txn_no,
                "title": "领料出库" if int(row.direction or 0) < 0 else "入库",
                "subtitle": row.product_name,
                "qty": float(dec(row.qty)),
                "status": row.biz_type,
                "time": _as_dt(row.occurred_at or row.created_at),
                "ref": {"txnId": row.id, "batchNo": row.batch_no},
            }
        if typ == "REPORT":
            row = await self.reports.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.report_no,
                "title": "生产报工",
                "subtitle": row.reporter_name,
                "qty": float(dec(row.good_qty)),
                "defectQty": float(dec(row.defect_qty)),
                "status": row.approve_status,
                "time": _as_dt(row.end_at or row.created_at),
                "ref": {"reportId": row.id, "woNo": row.wo_no},
            }
        if typ == "INSPECTION":
            row = await self.inspections.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.ins_no,
                "title": "质量检验",
                "subtitle": row.inspector_name or row.type,
                "qty": float(dec(row.sample_qty)),
                "defectQty": float(dec(row.defect_qty)),
                "status": row.result,
                "time": _as_dt(row.inspected_at or row.created_at),
                "ref": {"inspectionId": row.id, "batchNo": row.batch_no},
            }
        if typ == "REWORK":
            row = await self.reworks.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.rw_no,
                "title": "返工处理",
                "subtitle": row.defect_item_name or row.reason,
                "qty": float(dec(row.qty)),
                "defectQty": float(dec(row.scrap_qty)),
                "status": row.status,
                "time": _as_dt(row.finished_at or row.started_at or row.created_at),
                "ref": {"reworkId": row.id},
            }
        if typ == "SHIPMENT":
            row = await self.shipments.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": typ,
                "id": row.id,
                "code": row.shipment_no,
                "title": "销售出货",
                "subtitle": row.customer_name,
                "qty": float(dec(get_row(row, "total_qty"))),
                "status": row.status,
                "time": _as_dt(get_row(row, "shipment_date") or row.created_at),
                "ref": {"shipmentId": row.id},
            }
        if typ == "INBOUND":
            row = await self.txns.get_by_id(ident)
            if row is None:
                return None
            return {
                "type": "INBOUND",
                "id": row.id,
                "code": row.txn_no,
                "title": "完工入库",
                "subtitle": row.product_name,
                "qty": float(dec(row.qty)),
                "status": row.biz_type,
                "time": _as_dt(row.occurred_at or row.created_at),
                "ref": {"txnId": row.id, "batchNo": row.batch_no},
            }
        return None

    # ------------------------------------------------------------------ 时间线
    async def timeline(
        self,
        code: str,
        *,
        direction: str = "BACKWARD",
        node_types: Iterable[str] | None = None,
    ) -> dict:
        code = (code or "").strip()
        if not code:
            raise AppError(
                ErrorCode.VALIDATION,
                "请输入批次号或追溯码",
                detail={"field": "code"},
                errors=[{"field": "code", "message": "必填"}],
            )
        direction = "FORWARD" if str(direction).upper() == "FORWARD" else "BACKWARD"
        wanted = {str(t).upper() for t in (node_types or []) if str(t).strip()}

        seed = await self.traces.find_all(batch_no=code, limit=500)
        degraded = not seed
        visited = await self._expand(seed, direction) if seed else {}

        nodes: list[dict] = []
        for key in visited:
            node = await self._resolve(key)
            if node is None:
                continue
            if wanted and node["type"] not in wanted:
                continue
            node["nodeType"] = node["type"]
            node["typeLabel"] = NODE_CATALOG.get(node["type"], {}).get("label", node["type"])
            raw_status = node.get("status")
            node["statusLabel"] = STATUS_LABELS.get(str(raw_status), raw_status)
            nodes.append(node)

        nodes.sort(key=lambda item: (item.get("time") or dt.datetime.min))
        groups = _group_by_date(nodes)

        summary = await self._summary(code, nodes)
        return {
            "code": code,
            "batchNo": code,
            "direction": direction,
            "degraded": degraded,
            "degradedReason": "未找到该批次的追溯关系，请确认批次号或补齐追溯数据" if degraded else None,
            "nodeTypes": sorted(wanted) if wanted else sorted(NODE_CATALOG),
            "catalog": await self.catalog(),
            "summary": summary,
            "total": len(nodes),
            "nodes": nodes,
            "groups": groups,
        }

    async def _summary(self, code: str, nodes: list[Mapping[str, Any]]) -> dict:
        """批次概览：产出/不良/在手数量。"""
        product_name = next(
            (node.get("subtitle") for node in nodes if node["type"] in ("INBOUND", "PICK")
             and node.get("subtitle")),
            None,
        )
        good = sum(float(node.get("qty") or 0) for node in nodes if node["type"] == "INBOUND")
        defect = sum(float(node.get("defectQty") or 0) for node in nodes
                     if node["type"] in ("REPORT", "INSPECTION", "REWORK"))
        return {
            "batchNo": code,
            "productName": product_name,
            "goodQty": round(good, 4),
            "defectQty": round(defect, 4),
            "nodeCount": len(nodes),
            "hasInspection": any(node["type"] == "INSPECTION" for node in nodes),
            "hasRework": any(node["type"] == "REWORK" for node in nodes),
            "hasShipment": any(node["type"] == "SHIPMENT" for node in nodes),
        }


def _as_dt(value: Any) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time())
    return None


def _group_by_date(nodes: list[dict]) -> list[dict]:
    buckets: list[dict] = []
    current: dict | None = None
    for node in nodes:
        moment = node.get("time")
        day = moment.strftime("%Y-%m-%d") if isinstance(moment, dt.datetime) else "未知日期"
        if current is None or current["date"] != day:
            current = {"date": day, "nodes": []}
            buckets.append(current)
        current["nodes"].append(node)
    return buckets


def get_row(row: Any, attribute: str) -> Any:
    return getattr(row, attribute, None)


__all__ = ["TraceService", "NODE_CATALOG", "STATUS_LABELS"]
