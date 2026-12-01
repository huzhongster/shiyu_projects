"""工程变更（RD-017~023）：变更单 + 影响分析 + 审批链 + 执行 + 执行后核对。

设计要点（与 ``app/models/rd.py`` 的注释一致）：

* **不引入完整 BOM 版本链**：变更前快照落在 ``EcnLine``（逐行 old/new），
  审批与执行都以这份快照为准；
* **执行即发布新版本**：执行时克隆出一个新 ``Bom`` + 整套 ``BomLine``，
  切换 ``is_default``，旧 BOM 保留；历史工单因为 ``WorkOrder.bom_id`` 已钉住
  具体 BOM 行，天然继续按原版本生产；
* **影响分析四类对象**：在制工单 / 在途采购 / 库存旧料 / 待发订单，结果快照
  在 ``EcnImpact``；执行后 ``ecn_verify_days`` 天为核对截止，核对时重算并
  逐条比对（RD-022）；
* **审批链**：由 ``settings.ecn_approval_chain``（默认 ``PROCESS,PRODUCTION,
  BOSS``）逐节点串行；``risk_level=HIGH`` 且 ``ecn_high_risk_require_boss``
  为真时强制包含 ``BOSS`` 节点（RD-019/020）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import delete, select, update

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Bom, BomLine, Product, Route, RouteStep
from app.models.purchase import PurchaseOrder, PurchaseOrderLine
from app.models.rd import EcnApproval, EcnDoc, EcnImpact, EcnLine
from app.models.sales import Shipment, ShipmentLine
from app.models.stock import StockBalance
from app.models.work_order import WorkOrder
from app.repositories.rd_repo import (
    EcnApprovalRepo,
    EcnImpactRepo,
    EcnLineRepo,
    EcnRepo,
)
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService, dec, get, q2, q4, required
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, transit

# --------------------------------------------------------------------------- 字典
STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING": "审批中",
    "APPROVED": "已批准",
    "REJECTED": "已驳回",
    "EXECUTED": "已执行",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
}
CHANGE_TYPE_LABELS = {
    "BOM": "BOM 变更",
    "ROUTE": "工艺变更",
    "DRAWING": "图纸变更",
    "MATERIAL": "换料变更",
}
SOURCE_LABELS = {
    "CUSTOMER": "客户要求",
    "INTERNAL": "内部改善",
    "QUALITY": "质量问题",
    "COST": "降本需求",
}
RISK_LABELS = {"LOW": "低", "MID": "中", "HIGH": "高"}
RISK_TONES = {"LOW": "info", "MID": "warning", "HIGH": "danger"}
EFFECT_LABELS = {
    "IMMEDIATE": "立即生效",
    "DATE": "指定日期生效",
    "USE_UP": "旧料用尽生效",
}
NODE_LABELS = {"PROCESS": "工艺", "PRODUCTION": "生产", "BOSS": "总经理"}
NODE_STATUS_LABELS = {
    "PENDING": "待审批",
    "APPROVED": "已通过",
    "REJECTED": "已驳回",
    "SKIPPED": "已跳过",
}
LINE_ACTION_LABELS = {"ADD": "新增", "UPDATE": "修改", "DELETE": "删除"}
IMPACT_TYPE_LABELS = {
    "WORK_ORDER": "在制工单",
    "PURCHASE": "在途采购",
    "STOCK": "库存旧料",
    "SHIPMENT": "待发订单",
}
IMPACT_STAGE_LABELS = {
    "NOT_ISSUED": "未领料",
    "ISSUED": "已领料/已下单",
    "REMAINING": "剩余可用",
}
VERIFY_LABELS = {"PENDING": "待核对", "DONE": "已核对", "OVERDUE": "逾期未核对"}

#: 可编辑（草稿/驳回/取消后可改）
EDITABLE_STATUSES = ("DRAFT", "REJECTED")
#: 变更台账收录的状态（执行过即入台账）
LEDGER_STATUSES = ("EXECUTED", "CLOSED")
#: 尚未完结的工单状态（影响分析口径）
OPEN_WO_STATUSES = ("DRAFT", "PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
#: 尚未完结的采购/发货状态
OPEN_DOC_STATUSES = (
    "DRAFT",
    "PENDING_AUDIT",
    "AUDITED",
    "PARTIALLY_EXECUTED",
)


def _next_version(version: str | None) -> str:
    """``V1`` → ``V2``；非常规版本号追加 ``-ECN`` 序号。"""
    text = str(version or "V1").strip()
    if text[:1].upper() == "V" and text[1:].isdigit():
        return f"V{int(text[1:]) + 1}"
    return f"{text}-ECN"


class EcnService(BaseService):
    """工程变更单全流程（RD-017~023）。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.docs = EcnRepo(session)
        self.lines = EcnLineRepo(session)
        self.approvals = EcnApprovalRepo(session)
        self.impacts = EcnImpactRepo(session)
        self.numbering = NumberService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        return {
            "status": STATUS_LABELS,
            "changeType": CHANGE_TYPE_LABELS,
            "source": SOURCE_LABELS,
            "riskLevel": RISK_LABELS,
            "riskTones": RISK_TONES,
            "effectMode": EFFECT_LABELS,
            "node": NODE_LABELS,
            "nodeStatus": NODE_STATUS_LABELS,
            "lineAction": LINE_ACTION_LABELS,
            "impactType": IMPACT_TYPE_LABELS,
            "impactStage": IMPACT_STAGE_LABELS,
            "verifyResult": VERIFY_LABELS,
            "approvalChain": self._chain_nodes(None),
            "approvalChainText": " → ".join(
                NODE_LABELS.get(node, node) for node in self._chain_nodes(None)
            ),
            "verifyDays": int(settings.ecn_verify_days),
            "highRiskRequireBoss": bool(settings.ecn_high_risk_require_boss),
        }

    # ================================================================ 查询
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.docs.paginate(params, scope=self.data_scope())
        items = [await self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, ecn_id: int) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        data = await self._decorate(row)
        data["lines"] = [await self._decorate_line(line) for line in await self._lines_of(row.id)]
        data["approvals"] = await self._approvals_of(row.id)
        data["impacts"] = await self._impacts_of(row.id)
        data["currentNode"] = next(
            (item for item in data["approvals"] if item["status"] == "PENDING"), None
        )
        data["impactSummary"] = self._summarize_impacts(data["impacts"])
        return data

    async def lines_of(self, ecn_id: int) -> list[dict]:
        await self.docs.require(ecn_id, message="变更单不存在")
        return [await self._decorate_line(line) for line in await self._lines_of(ecn_id)]

    async def approvals_of(self, ecn_id: int) -> list[dict]:
        await self.docs.require(ecn_id, message="变更单不存在")
        return await self._approvals_of(ecn_id)

    async def impacts_of(self, ecn_id: int) -> dict:
        await self.docs.require(ecn_id, message="变更单不存在")
        items = await self._impacts_of(ecn_id)
        return {
            "ecnId": ecn_id,
            "count": len(items),
            "items": items,
            "summary": self._summarize_impacts(items),
        }

    async def stats(self, params: Mapping[str, Any] | None = None) -> dict:
        rows = await self.docs.find_all(limit=4000)
        buckets: dict[str, int] = {}
        for row in rows:
            buckets[row.status] = buckets.get(row.status, 0) + 1
        now = dt.datetime.now()
        overdue = sum(
            1
            for row in rows
            if row.verify_result == "PENDING"
            and row.verify_due_at is not None
            and row.verify_due_at < now
            and row.status in ("EXECUTED", "CLOSED")
        )
        high_risk = sum(1 for row in rows if row.risk_level == "HIGH")
        impact_rows = await self.impacts.find_all(limit=20000)
        impacted_amount = sum(float(dec(item.amount)) for item in impact_rows)
        return {
            "total": len(rows),
            "buckets": [
                {"code": code, "label": label, "count": buckets.get(code, 0)}
                for code, label in STATUS_LABELS.items()
            ],
            "pending": buckets.get("PENDING", 0),
            "approved": buckets.get("APPROVED", 0),
            "executed": buckets.get("EXECUTED", 0) + buckets.get("CLOSED", 0),
            "rejected": buckets.get("REJECTED", 0),
            "highRisk": high_risk,
            "verifyOverdue": overdue,
            "impactedAmount": str(q2(impacted_amount)),
            "verifyDays": int(settings.ecn_verify_days),
        }

    async def ledger(self, params: Mapping[str, Any]) -> dict:
        """执行台账：已执行/已关闭的变更单 + 核对情况。

        台账只收执行过的单据，因此把状态约束下推到 SQL（``status`` 支持逗号分隔
        的 IN 语义），而不是查完再在内存里过滤 —— 后者会让 ``total`` 与分页失真。
        """
        query = dict(params)
        status = str(query.get("status") or "").strip().upper()
        wanted = [item for item in status.split(",") if item]
        if not wanted or any(item not in LEDGER_STATUSES for item in wanted):
            wanted = list(LEDGER_STATUSES)
        query["status"] = ",".join(wanted)
        result = await self.docs.paginate(query, scope=self.data_scope())
        items = [await self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    # ================================================================ 单据写入
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        title = str(required(payload, "title", "变更标题")).strip()
        change_type = self._enum(payload, "changeType", CHANGE_TYPE_LABELS, "BOM", "变更类型")
        risk_level = self._enum(payload, "riskLevel", RISK_LABELS, "MID", "风险等级")
        effect_mode = self._enum(payload, "effectMode", EFFECT_LABELS, "IMMEDIATE", "生效方式")
        product_id = get(payload, "productId")
        product_name = get(payload, "productName")
        if product_id and not product_name:
            product = await self._get(Product, product_id)
            product_name = product.name if product is not None else None
        row = EcnDoc(
            tenant_id=self.tenant_id,
            ecn_no=await self.numbering.generate("ecn"),
            title=title,
            change_type=change_type,
            source=self._enum(payload, "source", SOURCE_LABELS, "INTERNAL", "变更来源"),
            product_id=int(product_id) if product_id else None,
            product_name=product_name,
            bom_id=get(payload, "bomId"),
            route_id=get(payload, "routeId"),
            reason=get(payload, "reason"),
            description=get(payload, "description"),
            risk_level=risk_level,
            effect_mode=effect_mode,
            effect_date=self._as_date(get(payload, "effectDate")),
            urgent=1 if get(payload, "urgent") else 0,
            status="DRAFT",
            applicant_id=self.user_id,
            applicant_name=await self._user_name(),
            created_by=self.user_id,
            verify_result=None,
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        return await self._decorate(row)

    @transactional
    async def update(self, ecn_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        if row.status not in EDITABLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态（{STATUS_LABELS.get(row.status, row.status)}）不可修改",
            )
        if get(payload, "title") is not None:
            row.title = str(get(payload, "title")).strip() or row.title
        if get(payload, "changeType") is not None:
            row.change_type = self._enum(payload, "changeType", CHANGE_TYPE_LABELS, row.change_type, "变更类型")
        if get(payload, "source") is not None:
            row.source = self._enum(payload, "source", SOURCE_LABELS, row.source or "INTERNAL", "变更来源")
        if get(payload, "riskLevel") is not None:
            row.risk_level = self._enum(payload, "riskLevel", RISK_LABELS, row.risk_level, "风险等级")
        if get(payload, "effectMode") is not None:
            row.effect_mode = self._enum(payload, "effectMode", EFFECT_LABELS, row.effect_mode, "生效方式")
        if get(payload, "effectDate") is not None:
            row.effect_date = self._as_date(get(payload, "effectDate"))
        for field, column in (
            ("productId", "product_id"),
            ("bomId", "bom_id"),
            ("routeId", "route_id"),
            ("reason", "reason"),
            ("description", "description"),
            ("note", "note"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, int(value) if field.endswith("Id") and value != "" else value)
        if get(payload, "productName") is not None:
            row.product_name = get(payload, "productName")
        elif get(payload, "productId") is not None:
            product = await self._get(Product, get(payload, "productId"))
            row.product_name = product.name if product is not None else row.product_name
        if get(payload, "urgent") is not None:
            row.urgent = 1 if get(payload, "urgent") else 0
        row.updated_by = self.user_id
        await self.session.flush()
        return await self._decorate(row)

    @transactional
    async def delete(self, ecn_id: int) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        if row.status not in ("DRAFT", "REJECTED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿、已驳回或已取消的变更单可以删除")
        await self.docs.soft_delete(row)
        return {"success": True, "id": ecn_id}

    # ================================================================ 明细
    @transactional
    async def add_line(self, ecn_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        self._ensure_editable(row, "变更明细")
        action = self._enum(payload, "action", LINE_ACTION_LABELS, "UPDATE", "变更动作")
        material_id = get(payload, "materialId")
        new_material_id = get(payload, "newMaterialId")
        if action in ("UPDATE", "DELETE") and not material_id:
            raise AppError(ErrorCode.VALIDATION, "修改/删除行必须指定原物料", detail={"field": "materialId"})
        material = await self._get(Product, material_id) if material_id else None
        new_material = await self._get(Product, new_material_id) if new_material_id else None
        seq = int(await self._max_seq(ecn_id)) + 1
        line = EcnLine(
            tenant_id=self.tenant_id,
            ecn_id=ecn_id,
            seq=seq,
            action=action,
            material_id=int(material_id) if material_id else None,
            material_code=get(payload, "materialCode") or (material.code if material else None),
            material_name=get(payload, "materialName") or (material.name if material else None),
            unit_id=get(payload, "unitId") or (material.unit_id if material else None),
            unit_name=get(payload, "unitName"),
            old_qty=q4(get(payload, "oldQty")) if get(payload, "oldQty") not in (None, "") else None,
            new_qty=q4(get(payload, "newQty")) if get(payload, "newQty") not in (None, "") else None,
            old_loss_rate=q4(get(payload, "oldLossRate")) if get(payload, "oldLossRate") not in (None, "") else None,
            new_loss_rate=q4(get(payload, "newLossRate")) if get(payload, "newLossRate") not in (None, "") else None,
            new_material_id=int(new_material_id) if new_material_id else None,
            new_material_code=get(payload, "newMaterialCode") or (new_material.code if new_material else None),
            new_material_name=get(payload, "newMaterialName") or (new_material.name if new_material else None),
            old_process_id=get(payload, "oldProcessId"),
            old_process_name=get(payload, "oldProcessName"),
            new_process_id=get(payload, "newProcessId"),
            new_process_name=get(payload, "newProcessName"),
            remark=get(payload, "remark"),
            created_by=self.user_id,
        )
        self.session.add(line)
        await self.session.flush()
        return await self._decorate_line(line)

    @transactional
    async def update_line(self, line_id: int, payload: Mapping[str, Any]) -> dict:
        line = await self.lines.require(line_id, message="变更明细不存在")
        row = await self.docs.require(line.ecn_id, message="变更单不存在")
        self._ensure_editable(row, "变更明细")
        if get(payload, "action") is not None:
            line.action = self._enum(payload, "action", LINE_ACTION_LABELS, line.action, "变更动作")
        for field, column in (
            ("materialId", "material_id"),
            ("materialCode", "material_code"),
            ("materialName", "material_name"),
            ("unitId", "unit_id"),
            ("unitName", "unit_name"),
            ("newMaterialId", "new_material_id"),
            ("newMaterialCode", "new_material_code"),
            ("newMaterialName", "new_material_name"),
            ("oldProcessId", "old_process_id"),
            ("oldProcessName", "old_process_name"),
            ("newProcessId", "new_process_id"),
            ("newProcessName", "new_process_name"),
            ("remark", "remark"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(line, column, value)
        for field, column in (
            ("oldQty", "old_qty"),
            ("newQty", "new_qty"),
            ("oldLossRate", "old_loss_rate"),
            ("newLossRate", "new_loss_rate"),
        ):
            value = get(payload, field)
            if value not in (None, ""):
                setattr(line, column, q4(value))
        line.updated_by = self.user_id
        await self.session.flush()
        return await self._decorate_line(line)

    @transactional
    async def delete_line(self, line_id: int) -> dict:
        line = await self.lines.require(line_id, message="变更明细不存在")
        row = await self.docs.require(line.ecn_id, message="变更单不存在")
        self._ensure_editable(row, "变更明细")
        await self.lines.soft_delete(line)
        return {"success": True, "id": line_id}

    # ================================================================ 流程
    @transactional
    async def submit(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "SUBMIT")
        lines = await self._lines_of(ecn_id)
        if row.change_type != "DRAWING" and not lines:
            raise AppError(ErrorCode.VALIDATION, "请至少录入一条变更明细后再提交")
        # 重新生成审批链（重提交时丢弃旧节点）
        await self.session.execute(delete(EcnApproval).where(EcnApproval.ecn_id == row.id))
        nodes = self._chain_nodes(row)
        for index, node in enumerate(nodes, start=1):
            self.session.add(
                EcnApproval(
                    tenant_id=self.tenant_id,
                    ecn_id=row.id,
                    seq=index,
                    node=node,
                    node_name=NODE_LABELS.get(node, node),
                    status="PENDING",
                    created_by=self.user_id,
                )
            )
        row.status = "PENDING"
        row.submitted_at = dt.datetime.now()
        row.rejected_reason = None
        row.approved_at = None
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def node_approve(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """审批当前节点；末节点通过后单据转为 APPROVED。"""
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "NODE")
        node = await self._current_node(row.id)
        if node is None:
            raise AppError(ErrorCode.INVALID_STATE, "没有待审批节点")
        comment = str(get(payload, "comment") or "").strip()
        node.status = "APPROVED"
        node.comment = comment or f"{NODE_LABELS.get(node.node, node.node)}审批通过"
        node.approver_user_id = self.user_id
        node.approver_name = get(payload, "approverName") or await self._user_name()
        node.acted_at = dt.datetime.now()
        await self.session.flush()
        remaining = await self._current_node(row.id)
        if remaining is None:
            row.status = "APPROVED"
            row.approved_at = dt.datetime.now()
        else:
            row.status = "PENDING"
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def approve(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """一次性通过全部剩余节点（admin/加急场景）。"""
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "APPROVE")
        approvals = await self.approvals.find_all(ecn_id=row.id, order_by="seq")
        now = dt.datetime.now()
        name = get(payload, "approverName") or await self._user_name()
        for item in approvals:
            if item.status == "PENDING":
                item.status = "APPROVED"
                item.comment = item.comment or str(get(payload, "comment") or "审批通过")
                item.approver_user_id = self.user_id
                item.approver_name = name
                item.acted_at = now
        row.status = "APPROVED"
        row.approved_at = now
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def reject(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "REJECT")
        reason = str(get(payload, "reason") or get(payload, "comment") or "").strip()
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写驳回原因", detail={"field": "reason"})
        node = await self._current_node(row.id)
        if node is not None:
            node.status = "REJECTED"
            node.comment = reason
            node.approver_user_id = self.user_id
            node.approver_name = get(payload, "approverName") or await self._user_name()
            node.acted_at = dt.datetime.now()
        row.status = "REJECTED"
        row.rejected_reason = reason[:500]
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def withdraw(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """撤回：审批中 → 草稿（审批节点清空重建）。"""
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "WITHDRAW")
        await self.session.execute(delete(EcnApproval).where(EcnApproval.ecn_id == row.id))
        row.status = "DRAFT"
        row.submitted_at = None
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def cancel(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "CANCEL")
        row.status = "CANCELLED"
        if get(payload, "reason"):
            row.rejected_reason = str(get(payload, "reason"))[:500]
        await self.session.flush()
        return await self._decorate(row)

    # ================================================================ 影响分析
    @transactional
    async def analyze(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        if row.status in ("CANCELLED", "CLOSED"):
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"{STATUS_LABELS.get(row.status, row.status)}的变更单不能再做影响分析",
            )
        items = await self._rebuild_impacts(row)
        return {
            "ecnId": row.id,
            "count": len(items),
            "items": items,
            "summary": self._summarize_impacts(items),
        }

    @transactional
    async def handle_impact(self, impact_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        impact = await self.impacts.require(impact_id, message="影响记录不存在")
        impact.handled = 1
        impact.handled_at = dt.datetime.now()
        if get(payload, "note"):
            impact.note = str(get(payload, "note"))
        impact.updated_by = self.user_id
        await self.session.flush()
        return serialize_row(impact)

    # ================================================================ 执行
    @transactional
    async def execute(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "EXECUTE")
        lines = await self._lines_of(row.id)
        notes: list[str] = []

        if row.effect_mode == "DATE" and row.effect_date:
            notes.append(f"计划生效日 {row.effect_date.isoformat()}")
        elif row.effect_mode == "USE_UP":
            available = await self._old_material_stock(row, lines)
            row.switch_when_qty = q4(available)
            notes.append(f"旧料可用 {q4(available)}，用尽后切换（阈值已回写）")

        if row.change_type in ("BOM", "MATERIAL"):
            bom, version = await self._clone_bom(row, lines)
            row.new_bom_id = bom.id
            row.new_bom_version = version
            notes.append(f"已发布 BOM {bom.code} {version}")
        elif row.change_type == "ROUTE":
            route, version = await self._clone_route(row, lines)
            if route is not None:
                row.new_route_id = route.id
                notes.append(f"已发布工艺路线 {route.code} {version}")
        else:
            notes.append("图纸变更：仅归档变更单，不改动 BOM/工艺")

        now = dt.datetime.now()
        row.status = "EXECUTED"
        row.executed_at = now
        row.verify_due_at = now + dt.timedelta(days=int(settings.ecn_verify_days))
        row.verify_result = "PENDING"
        if get(payload, "note"):
            notes.append(str(get(payload, "note")))
        row.execute_note = "；".join(notes) if notes else row.execute_note
        await self._rebuild_impacts(row)
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    @transactional
    async def verify(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """执行后核对（RD-022）：重算影响并与快照逐条比对。"""
        payload = payload or {}
        row = await self.docs.require(ecn_id, message="变更单不存在")
        if row.status not in ("EXECUTED", "CLOSED"):
            raise AppError(ErrorCode.INVALID_STATE, "只有已执行的变更单可以核对")
        snapshot = await self._impacts_of(row.id)
        fresh = await self._compute_impacts(row)
        diff = self._diff_impacts(snapshot, fresh)
        # 重算结果就地补上「跟进」状态与中文标签：核对弹窗展示的是**当前**影响清单，
        # 若不带已处理标记，前端会把处理过的旧料重新显示成「待处理」。
        marks = {(item.get("objectType"), item.get("objectId")): item for item in snapshot}
        for item in fresh:
            saved = marks.get((item.get("objectType"), item.get("objectId")), {})
            object_type = str(item.get("objectType") or "")
            stage = str(item.get("stage") or "")
            item["objectTypeLabel"] = IMPACT_TYPE_LABELS.get(object_type, object_type)
            item["stageLabel"] = IMPACT_STAGE_LABELS.get(stage, stage)
            item["id"] = saved.get("id")
            item["handledFlag"] = bool(saved.get("handledFlag"))
            item["handledAt"] = saved.get("handledAt")
            item["note"] = saved.get("note")
        row.verify_result = "DONE"
        row.verified_at = dt.datetime.now()
        if get(payload, "note"):
            row.execute_note = f"{row.execute_note or ''}\n核对备注：{get(payload, 'note')}".strip()
        await self.session.flush()
        return {
            "ecnId": row.id,
            "verifyResult": row.verify_result,
            "verifiedAt": row.verified_at.strftime("%Y-%m-%d %H:%M:%S"),
            "verifyDueAt": row.verify_due_at.strftime("%Y-%m-%d %H:%M:%S") if row.verify_due_at else None,
            "diff": diff,
            "items": fresh,
        }

    @transactional
    async def close(self, ecn_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.docs.require(ecn_id, message="变更单不存在")
        transit("ECN", row.status, "CLOSE")
        row.status = "CLOSED"
        row.closed_at = dt.datetime.now()
        await self.session.flush()
        return await self._decorate(row, with_relations=True)

    # ================================================================ 审批链
    @staticmethod
    def _chain_nodes(row: EcnDoc | None) -> list[str]:
        nodes = [
            part.strip().upper()
            for part in str(settings.ecn_approval_chain or "").split(",")
            if part.strip()
        ]
        if not nodes:
            nodes = ["PROCESS", "PRODUCTION", "BOSS"]
        nodes = [node for node in nodes if node in NODE_LABELS] or ["PROCESS"]
        if (
            row is not None
            and row.risk_level == "HIGH"
            and settings.ecn_high_risk_require_boss
            and "BOSS" not in nodes
        ):
            nodes.append("BOSS")
        return nodes

    async def _current_node(self, ecn_id: int) -> EcnApproval | None:
        stmt = (
            select(EcnApproval)
            .where(
                EcnApproval.tenant_id == self.tenant_id,
                EcnApproval.ecn_id == ecn_id,
                EcnApproval.status == "PENDING",
                EcnApproval.is_deleted == 0,
            )
            .order_by(EcnApproval.seq)
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def _approvals_of(self, ecn_id: int) -> list[dict]:
        rows = await self.approvals.find_all(ecn_id=ecn_id, order_by="seq")
        items = []
        for row in rows:
            data = serialize_row(row)
            data["nodeLabel"] = NODE_LABELS.get(row.node, row.node)
            data["statusLabel"] = NODE_STATUS_LABELS.get(row.status, row.status)
            items.append(data)
        return items

    # ================================================================ 影响计算
    async def _compute_impacts(self, row: EcnDoc) -> list[dict]:
        lines = await self._lines_of(row.id)
        old_ids, new_ids = self._material_ids(lines)
        items: list[dict] = []
        items.extend(await self._impact_work_orders(row))
        items.extend(await self._impact_purchases(row, old_ids))
        items.extend(await self._impact_stock(old_ids))
        items.extend(await self._impact_shipments(row))
        return items

    async def _rebuild_impacts(self, row: EcnDoc) -> list[dict]:
        fresh = await self._compute_impacts(row)
        existing = await self.impacts.find_all(ecn_id=row.id, limit=5000)
        handled = {
            (item.object_type, item.object_id): (item.handled, item.handled_at, item.note)
            for item in existing
            if item.handled
        }
        await self.session.execute(delete(EcnImpact).where(EcnImpact.ecn_id == row.id))
        for item in fresh:
            mark = handled.get((item["objectType"], item["objectId"]))
            self.session.add(
                EcnImpact(
                    tenant_id=self.tenant_id,
                    ecn_id=row.id,
                    object_type=item["objectType"],
                    object_id=item["objectId"],
                    object_no=item["objectNo"],
                    product_id=item["productId"],
                    product_name=item["productName"],
                    qty=q4(item["qty"]),
                    amount=q2(item["amount"]),
                    status=item["status"],
                    stage=item["stage"],
                    detail=item["detail"],
                    handled=1 if mark else 0,
                    handled_at=mark[1] if mark else None,
                    note=mark[2] if mark else None,
                    created_by=self.user_id,
                )
            )
        await self.session.flush()
        return await self._impacts_of(row.id)

    async def _impact_work_orders(self, row: EcnDoc) -> list[dict]:
        if not row.product_id:
            return []
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.product_id == row.product_id,
            WorkOrder.status.in_(OPEN_WO_STATUSES),
            WorkOrder.is_deleted == 0,
        )
        items = []
        for wo in (await self.session.execute(stmt)).scalars().all():
            stage = "NOT_ISSUED" if wo.status in ("DRAFT", "PLANNED", "DISPATCHED") else "ISSUED"
            items.append(
                {
                    "objectType": "WORK_ORDER",
                    "objectId": wo.id,
                    "objectNo": wo.wo_no,
                    "productId": wo.product_id,
                    "productName": wo.product_name,
                    "qty": dec(wo.plan_qty),
                    "amount": dec(0),
                    "status": wo.status,
                    "stage": stage,
                    "detail": {
                        "planQty": str(q4(wo.plan_qty)),
                        "bomId": wo.bom_id,
                        "bomPinned": bool(wo.bom_id),
                        "planStartAt": wo.plan_start_at.strftime("%Y-%m-%d %H:%M:%S") if wo.plan_start_at else None,
                    },
                }
            )
        return items

    async def _impact_purchases(self, row: EcnDoc, old_ids: Sequence[int]) -> list[dict]:
        if not old_ids:
            return []
        stmt = (
            select(PurchaseOrderLine, PurchaseOrder)
            .join(PurchaseOrder, PurchaseOrderLine.order_id == PurchaseOrder.id)
            .where(
                PurchaseOrder.tenant_id == self.tenant_id,
                PurchaseOrder.status.in_(OPEN_DOC_STATUSES),
                PurchaseOrder.is_deleted == 0,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrderLine.product_id.in_(list(old_ids)),
            )
        )
        items = []
        for line, order in (await self.session.execute(stmt)).all():
            remaining = dec(line.qty) - dec(line.received_qty) - dec(line.closed_qty)
            if remaining <= 0:
                continue
            items.append(
                {
                    "objectType": "PURCHASE",
                    "objectId": order.id,
                    "objectNo": order.po_no,
                    "productId": line.product_id,
                    "productName": line.product_name,
                    "qty": remaining,
                    "amount": dec(line.price) * remaining,
                    "status": order.status,
                    "stage": "ISSUED",
                    "detail": {
                        "supplierName": order.supplier_name,
                        "expectDate": order.expect_date.isoformat() if order.expect_date else None,
                        "lineQty": str(q4(line.qty)),
                        "remainingQty": str(q4(remaining)),
                    },
                }
            )
        return items

    async def _impact_stock(self, old_ids: Sequence[int]) -> list[dict]:
        if not old_ids:
            return []
        stmt = select(StockBalance).where(
            StockBalance.tenant_id == self.tenant_id,
            StockBalance.product_id.in_(list(old_ids)),
        )
        totals: dict[int, dict[str, Any]] = {}
        for balance in (await self.session.execute(stmt)).scalars().all():
            qty = dec(balance.qty)
            if qty <= 0:
                continue
            bucket = totals.setdefault(
                balance.product_id, {"qty": dec(0), "amount": dec(0)}
            )
            bucket["qty"] = bucket["qty"] + qty
            bucket["amount"] = bucket["amount"] + qty * dec(balance.avg_cost)
        items = []
        for product_id, bucket in totals.items():
            product = await self._get(Product, product_id)
            items.append(
                {
                    "objectType": "STOCK",
                    "objectId": product_id,
                    "objectNo": product.code if product is not None else None,
                    "productId": product_id,
                    "productName": product.name if product is not None else None,
                    "qty": bucket["qty"],
                    "amount": bucket["amount"],
                    "status": "ON_HAND",
                    "stage": "REMAINING",
                    "detail": {
                        "unit": product.unit_id if product is not None else None,
                        "avgCost": str(dec(bucket["amount"] / bucket["qty"])) if bucket["qty"] else "0",
                    },
                }
            )
        return items

    async def _impact_shipments(self, row: EcnDoc) -> list[dict]:
        if not row.product_id:
            return []
        stmt = (
            select(ShipmentLine, Shipment)
            .join(Shipment, ShipmentLine.shipment_id == Shipment.id)
            .where(
                Shipment.tenant_id == self.tenant_id,
                Shipment.status.in_(OPEN_DOC_STATUSES),
                Shipment.is_deleted == 0,
                ShipmentLine.is_deleted == 0,
                ShipmentLine.product_id == row.product_id,
            )
        )
        items = []
        for line, shipment in (await self.session.execute(stmt)).all():
            items.append(
                {
                    "objectType": "SHIPMENT",
                    "objectId": shipment.id,
                    "objectNo": shipment.shipment_no,
                    "productId": line.product_id,
                    "productName": line.product_name,
                    "qty": dec(line.qty),
                    "amount": dec(line.amount),
                    "status": shipment.status,
                    "stage": "NOT_ISSUED",
                    "detail": {
                        "customerName": shipment.customer_name,
                        "shipmentDate": shipment.shipment_date.isoformat()
                        if shipment.shipment_date
                        else None,
                    },
                }
            )
        return items

    @staticmethod
    def _summarize_impacts(items: Iterable[Mapping[str, Any]]) -> dict:
        by_type: dict[str, int] = {}
        amount = 0.0
        qty = 0.0
        handled = 0
        for item in items:
            object_type = str(item.get("objectType") or "")
            by_type[object_type] = by_type.get(object_type, 0) + 1
            amount += float(dec(item.get("amount")))
            qty += float(dec(item.get("qty")))
            if item.get("handled"):
                handled += 1
        return {
            "total": sum(by_type.values()),
            "byType": [
                {"code": code, "label": label, "count": by_type.get(code, 0)}
                for code, label in IMPACT_TYPE_LABELS.items()
            ],
            "amount": str(q2(amount)),
            "qty": str(q4(qty)),
            "handled": handled,
            "pending": sum(by_type.values()) - handled,
            "hasHighRisk": by_type.get("PURCHASE", 0) > 0 or by_type.get("STOCK", 0) > 0,
        }

    @staticmethod
    def _diff_impacts(snapshot: Sequence[Mapping[str, Any]], fresh: Sequence[Mapping[str, Any]]) -> dict:
        old = {(item.get("objectType"), item.get("objectId")): item for item in snapshot}
        new = {(item.get("objectType"), item.get("objectId")): item for item in fresh}
        added = [key for key in new if key not in old]
        removed = [key for key in old if key not in new]
        changed = []
        for key, item in new.items():
            previous = old.get(key)
            if previous is None:
                continue
            if abs(float(dec(previous.get("qty"))) - float(dec(item.get("qty")))) > 0.0001:
                changed.append(
                    {
                        "objectType": key[0],
                        "objectId": key[1],
                        "objectNo": item.get("objectNo"),
                        "beforeQty": previous.get("qty"),
                        "afterQty": q4(item.get("qty")),
                    }
                )
        return {
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "matched": len(new) - len(added) - len(changed),
            "changes": changed,
            "note": "新增/减少的对象表示变更执行后业务单据已流转（已领料、已到货、已出库等）",
        }

    # ================================================================ 执行动作
    async def _clone_bom(self, row: EcnDoc, lines: Sequence[EcnLine]) -> tuple[Bom, str]:
        source = await self._source_bom(row)
        if source is None:
            raise AppError(ErrorCode.VALIDATION, "变更单未关联 BOM，无法执行换版")
        version = _next_version(source.version_no)
        new_bom = Bom(
            tenant_id=self.tenant_id,
            code=source.code,
            product_id=source.product_id,
            version_no=version,
            base_qty=source.base_qty,
            unit_id=source.unit_id,
            is_default=1,
            status="ACTIVE",
            remark=f"由变更单 {row.ecn_no} 发布",
            created_by=self.user_id,
        )
        self.session.add(new_bom)
        await self.session.flush()

        stmt = (
            select(BomLine)
            .where(
                BomLine.tenant_id == self.tenant_id,
                BomLine.bom_id == source.id,
                BomLine.is_deleted == 0,
            )
            .order_by(BomLine.seq)
        )
        change_by_material = {line.material_id: line for line in lines if line.material_id}
        seq = 0
        for source_line in (await self.session.execute(stmt)).scalars().all():
            change = change_by_material.get(source_line.material_id)
            if change is not None and change.action == "DELETE":
                continue
            material_id = source_line.material_id
            qty = dec(source_line.qty)
            loss = dec(source_line.loss_rate)
            if change is not None and change.action == "UPDATE":
                material_id = change.new_material_id or material_id
                qty = dec(change.new_qty) if change.new_qty is not None else qty
                loss = dec(change.new_loss_rate) if change.new_loss_rate is not None else loss
            seq += 1
            self.session.add(
                BomLine(
                    tenant_id=self.tenant_id,
                    bom_id=new_bom.id,
                    seq=seq,
                    material_id=material_id,
                    qty=q4(qty),
                    unit_id=source_line.unit_id,
                    loss_rate=q4(loss),
                    warehouse_id=source_line.warehouse_id,
                    created_by=self.user_id,
                )
            )
        for change in lines:
            if change.action != "ADD":
                continue
            seq += 1
            self.session.add(
                BomLine(
                    tenant_id=self.tenant_id,
                    bom_id=new_bom.id,
                    seq=seq,
                    material_id=change.new_material_id or change.material_id,
                    qty=q4(change.new_qty or change.old_qty or 0),
                    unit_id=change.unit_id,
                    loss_rate=q4(change.new_loss_rate or 0),
                    created_by=self.user_id,
                )
            )
        await self.session.execute(
            update(Bom)
            .where(Bom.id == source.id, Bom.tenant_id == self.tenant_id)
            .values(is_default=0)
        )
        await self.session.flush()
        return new_bom, version

    async def _clone_route(self, row: EcnDoc, lines: Sequence[EcnLine]) -> tuple[Route | None, str]:
        route = None
        if row.route_id:
            route = await self._get(Route, row.route_id)
        elif row.product_id:
            stmt = select(Route).where(
                Route.tenant_id == self.tenant_id,
                Route.product_id == row.product_id,
                Route.is_deleted == 0,
            ).order_by(Route.is_default.desc(), Route.id)
            route = (await self.session.execute(stmt.limit(1))).scalars().first()
        if route is None:
            return None, ""
        version = _next_version(route.version_no)
        new_route = Route(
            tenant_id=self.tenant_id,
            code=route.code,
            name=route.name,
            product_id=route.product_id,
            version_no=version,
            is_default=1,
            status="ACTIVE",
            remark=f"由变更单 {row.ecn_no} 发布",
            created_by=self.user_id,
        )
        self.session.add(new_route)
        await self.session.flush()
        stmt = (
            select(RouteStep)
            .where(
                RouteStep.tenant_id == self.tenant_id,
                RouteStep.route_id == route.id,
                RouteStep.is_deleted == 0,
            )
            .order_by(RouteStep.seq)
        )
        replace = {
            line.old_process_id: line
            for line in lines
            if line.old_process_id and line.new_process_id
        }
        for step in (await self.session.execute(stmt)).scalars().all():
            change = replace.get(step.process_id)
            if change is not None and change.action == "DELETE":
                continue
            process_id = change.new_process_id if change is not None else step.process_id
            process_name = change.new_process_name if change is not None else step.process_name
            self.session.add(
                RouteStep(
                    tenant_id=self.tenant_id,
                    route_id=new_route.id,
                    seq=step.seq,
                    process_id=process_id,
                    process_name=process_name,
                    plan_factor=step.plan_factor,
                    standard_minutes=step.standard_minutes,
                    is_key=step.is_key,
                    is_last=step.is_last,
                    step_key=step.step_key,
                    rel_type=step.rel_type,
                    pre_keys=step.pre_keys,
                    allow_over_report=step.allow_over_report,
                    created_by=self.user_id,
                )
            )
        await self.session.execute(
            update(Route)
            .where(Route.id == route.id, Route.tenant_id == self.tenant_id)
            .values(is_default=0)
        )
        await self.session.flush()
        return new_route, version

    async def _source_bom(self, row: EcnDoc) -> Bom | None:
        if row.bom_id:
            bom = await self._get(Bom, row.bom_id)
            if bom is not None:
                return bom
        if not row.product_id:
            return None
        stmt = (
            select(Bom)
            .where(
                Bom.tenant_id == self.tenant_id,
                Bom.product_id == row.product_id,
                Bom.is_deleted == 0,
            )
            .order_by(Bom.is_default.desc(), Bom.id)
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def _old_material_stock(self, row: EcnDoc, lines: Sequence[EcnLine]) -> float:
        old_ids, _ = self._material_ids(lines)
        if not old_ids:
            return 0.0
        stmt = select(StockBalance).where(
            StockBalance.tenant_id == self.tenant_id,
            StockBalance.product_id.in_(list(old_ids)),
        )
        total = 0.0
        for balance in (await self.session.execute(stmt)).scalars().all():
            total += float(dec(balance.qty))
        return total

    @staticmethod
    def _material_ids(lines: Sequence[EcnLine]) -> tuple[list[int], list[int]]:
        """返回（受影响旧料 id、新增/新料 id）。"""
        old: list[int] = []
        new: list[int] = []
        for line in lines:
            if line.material_id:
                old.append(int(line.material_id))
            if line.new_material_id and int(line.new_material_id) not in old:
                new.append(int(line.new_material_id))
        return list(dict.fromkeys(old)), list(dict.fromkeys(new))

    # ================================================================ 工具
    async def _decorate(self, row: EcnDoc, *, with_relations: bool = False) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = STATUS_LABELS.get(row.status, row.status)
        data["changeTypeLabel"] = CHANGE_TYPE_LABELS.get(row.change_type, row.change_type)
        data["sourceLabel"] = SOURCE_LABELS.get(row.source or "", row.source)
        data["riskLabel"] = RISK_LABELS.get(row.risk_level, row.risk_level)
        data["riskTone"] = RISK_TONES.get(row.risk_level, "info")
        data["effectLabel"] = EFFECT_LABELS.get(row.effect_mode, row.effect_mode)
        data["verifyResultLabel"] = VERIFY_LABELS.get(row.verify_result or "", None)
        data["allowedEvents"] = allowed_events("ECN", row.status)
        data["verifyOverdue"] = bool(
            row.verify_result == "PENDING"
            and row.verify_due_at is not None
            and row.verify_due_at < dt.datetime.now()
            and row.status in ("EXECUTED", "CLOSED")
        )
        data["urgentFlag"] = bool(row.urgent)
        if with_relations:
            data["lines"] = [
                await self._decorate_line(line) for line in await self._lines_of(row.id)
            ]
            data["approvals"] = await self._approvals_of(row.id)
            data["impacts"] = await self._impacts_of(row.id)
            data["impactSummary"] = self._summarize_impacts(data["impacts"])
            data["currentNode"] = next(
                (item for item in data["approvals"] if item["status"] == "PENDING"), None
            )
        else:
            current = await self._current_node(row.id)
            data["currentNode"] = (
                {
                    "seq": current.seq,
                    "node": current.node,
                    "nodeLabel": NODE_LABELS.get(current.node, current.node),
                    "status": current.status,
                }
                if current is not None
                else None
            )
            data["lineCount"] = len(await self._lines_of(row.id))
        return data

    async def _decorate_line(self, line: EcnLine) -> dict:
        data = serialize_row(line)
        data["actionLabel"] = LINE_ACTION_LABELS.get(line.action, line.action)
        return data

    async def _lines_of(self, ecn_id: int) -> list[EcnLine]:
        return await self.lines.find_all(ecn_id=ecn_id, order_by="seq")

    async def _impacts_of(self, ecn_id: int) -> list[dict]:
        rows = await self.impacts.find_all(ecn_id=ecn_id, order_by="id")
        items = []
        for row in rows:
            data = serialize_row(row)
            data["objectTypeLabel"] = IMPACT_TYPE_LABELS.get(row.object_type, row.object_type)
            data["stageLabel"] = IMPACT_STAGE_LABELS.get(row.stage or "", row.stage)
            data["handledFlag"] = bool(row.handled)
            items.append(data)
        return items

    async def _max_seq(self, ecn_id: int) -> int:
        rows = await self._lines_of(ecn_id)
        return max((int(item.seq or 0) for item in rows), default=0)

    async def _get(self, model, pk: Any):
        if pk in (None, ""):
            return None
        stmt = select(model).where(
            model.id == int(pk),
            model.tenant_id == self.tenant_id,
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    @staticmethod
    def _ensure_editable(row: EcnDoc, what: str) -> None:
        if row.status not in EDITABLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态（{STATUS_LABELS.get(row.status, row.status)}）不可修改{what}",
            )

    @staticmethod
    def _enum(
        payload: Mapping[str, Any],
        field: str,
        labels: Mapping[str, str],
        default: str,
        label: str,
    ) -> str:
        value = get(payload, field)
        if value in (None, ""):
            return default
        text = str(value).strip().upper()
        if text not in labels:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"{label}不合法",
                detail={"field": field, "allowed": list(labels)},
            )
        return text

    async def _user_name(self) -> str | None:
        if not self.user_id:
            return None
        from app.models.org import User

        stmt = select(User).where(User.tenant_id == self.tenant_id, User.id == self.user_id)
        user = (await self.session.execute(stmt.limit(1))).scalars().first()
        return user.name if user is not None else None

    @staticmethod
    def _as_date(value: Any) -> dt.date | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION, f"日期格式不正确：{value}") from exc


__all__ = [
    "EcnService",
    "STATUS_LABELS",
    "CHANGE_TYPE_LABELS",
    "SOURCE_LABELS",
    "RISK_LABELS",
    "RISK_TONES",
    "EFFECT_LABELS",
    "NODE_LABELS",
    "LINE_ACTION_LABELS",
    "IMPACT_TYPE_LABELS",
    "EDITABLE_STATUSES",
]
