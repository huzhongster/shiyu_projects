"""售后与客诉（AS-001~023）服务。

覆盖：多渠道受理（AS-001）、必填校验（AS-002）、关键词自动分类（AS-003）、
分级时限（AS-004）、查重合并（AS-005）、六类售后工单（AS-006）、退货/换货/维修
流程（AS-007~008）、责任判定（AS-010）、费用归属（AS-011）、回访满意度（AS-012）、
超时升级（AS-013）、一键追溯（AS-014）、责任工序定位（AS-015）、供应商追溯
（AS-016）、同批次影响面（AS-017）、统计与客诉率（AS-018/019）、改进措施跟踪
（AS-020）、重复问题识别（AS-021）、AI 归因建议（AS-022）、知识库（AS-023）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.after_sales import (
    AfterSalesCost,
    AfterSalesOrder,
    Complaint,
    ComplaintAction,
    ComplaintImprovement,
    ComplaintKnowledge,
)
from app.models.quality import DefectRecord, Inspection
from app.models.sales import Shipment, ShipmentLine, SalesReturn, SalesReturnLine
from app.repositories.after_sales_repo import (
    OPEN_STATUSES,
    AfterSalesCostRepo,
    AfterSalesOrderRepo,
    ComplaintActionRepo,
    ComplaintImprovementRepo,
    ComplaintKnowledgeRepo,
    ComplaintRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import (
    BaseService,
    as_id_list,
    as_int,
    dec,
    get,
    num,
    parse_date,
    parse_datetime,
    q2,
    q4,
    required,
)
from app.services.numbering import NumberService
from app.services.state_machines import LABELS, allowed_events, transit
from app.services.trace_service import TraceService

settings = get_settings()

SOURCES = {
    "PHONE": "电话",
    "WECHAT": "微信",
    "EMAIL": "邮件",
    "PORTAL": "客户门户",
    "SALES": "业务反馈",
    "VISIT": "上门/走访",
    "OPEN_API": "开放接口",
}
CATEGORIES = {
    "APPEARANCE": "外观",
    "DIMENSION": "尺寸",
    "FUNCTION": "功能",
    "PACKAGE": "包装",
    "DELIVERY": "交付",
    "OTHER": "其他",
}
SEVERITIES = {"L1": "严重", "L2": "一般", "L3": "轻微"}
PRIORITIES = {"HIGH": "高", "NORMAL": "中", "LOW": "低"}
RESPONSIBILITIES = {
    "COMPANY": "本公司责任",
    "CUSTOMER": "客户责任",
    "CARRIER": "承运商责任",
    "SUPPLIER": "供应商责任",
}
ORDER_TYPES = {
    "RETURN": "退货",
    "EXCHANGE": "换货",
    "REPAIR": "维修",
    "REPLENISH": "补发",
    "ONSITE": "上门服务",
    "CLAIM": "索赔",
}
COST_TYPES = {
    "FREIGHT": "运费",
    "REWORK": "返工费",
    "COMPENSATION": "赔偿",
    "REPAIR": "维修费",
    "PARTS": "备件费",
    "OTHER": "其他",
}
COST_BEARERS = {"COMPANY": "我方承担", "CUSTOMER": "客户承担",
                "SUPPLIER": "供应商承担", "CARRIER": "承运商承担"}
COST_TARGETS = {"ORDER": "计入工单", "QUALITY": "计入质量成本"}
IMPROVEMENT_STATUSES = {"PENDING": "待开始", "DOING": "进行中", "DONE": "已完成",
                        "VERIFIED": "已验证", "CANCELLED": "已取消"}

STATUS_LABELS = {
    "NEW": "待受理",
    "ACCEPTED": "已受理",
    "ANALYZING": "分析中",
    "PROCESSING": "处理中",
    "PENDING_CUSTOMER": "待客户确认",
    "CLOSED": "已关闭",
    "REJECTED": "已驳回",
    "CANCELLED": "已取消",
}
STATUS_TONES = {
    "NEW": "delay",
    "ACCEPTED": "warning",
    "ANALYZING": "running",
    "PROCESSING": "running",
    "PENDING_CUSTOMER": "warning",
    "CLOSED": "done",
    "REJECTED": "neutral",
    "CANCELLED": "neutral",
}
ORDER_STATUS_LABELS = {
    "DRAFT": "草稿",
    "SUBMITTED": "已提交",
    "REJECTED": "已驳回",
    "APPROVED": "已审批",
    "PROCESSING": "处理中",
    "COMPLETED": "已完成",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
}
COMPLAINT_ACTION_LABELS = {
    "CREATE": "创建客诉",
    "UPDATE": "修改客诉",
    "ACCEPT": "受理",
    "ANALYZE": "分析",
    "PROCESS": "处理",
    "RESPOND": "答复客户",
    "CLOSE": "关闭",
    "REOPEN": "重新打开",
    "CANCEL": "取消",
    "MERGE": "合并",
    "MERGED_FROM": "被合并",
    "ESCALATE": "超时升级",
    "VISIT": "回访",
    "RESPONSIBILITY": "责任判定",
    "IMPROVE_ADD": "新增改进措施",
    "IMPROVE_VERIFY": "验证改进措施",
}
#: 分级时限（AS-004）：首次响应时限（小时）
SEVERITY_RESPONSE_HOURS = {"L1": 2, "L2": 8, "L3": 24}

#: 关键词自动分类（AS-003）：症状词 → 类别
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "APPEARANCE": ("划痕", "刮伤", "色差", "脏污", "变形", "凹陷", "锈", "毛刺",
                   "油污", "磕碰", "脱漆", "气泡"),
    "DIMENSION": ("尺寸", "公差", "超差", "偏大", "偏小", "厚度", "长度", "直径",
                  "孔径", "平面度", "同轴度", "装配不进", "装不上"),
    "FUNCTION": ("不工作", "功能", "故障", "死机", "短路", "断路", "异响", "漏油",
                 "漏气", "漏水", "无法启动", "失灵", "性能", "精度"),
    "PACKAGE": ("包装", "破损", "箱体", "泡沫", "标签", "受潮", "挤压", "唛头"),
    "DELIVERY": ("交期", "延期", "迟到", "少发", "漏发", "错发", "发货", "物流"),
}
SEVERITY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("L1", ("停产", "停线", "安全事故", "人身", "批量", "全部不合格", "客户投诉到",
            "索赔", "退货", "召回")),
    ("L2", ("不良", "返工", "无法使用", "影响交付", "反复", "多次")),
)


def _label(mapping: Mapping[str, str], code: str | None) -> str:
    if not code:
        return ""
    return mapping.get(code, code)


def _date_opt(value: Any) -> dt.date | None:
    """可空日期解析（``parse_date`` 在空值时会抛错，这里按可选处理）。"""
    if value in (None, ""):
        return None
    return parse_date(value)


class AfterSalesService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.complaints = ComplaintRepo(session)
        self.actions = ComplaintActionRepo(session)
        self.improvements = ComplaintImprovementRepo(session)
        self.orders = AfterSalesOrderRepo(session)
        self.costs = AfterSalesCostRepo(session)
        self.knowledge = ComplaintKnowledgeRepo(session)
        self.numbering = NumberService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        return {
            "sources": [{"value": k, "label": v} for k, v in SOURCES.items()],
            "categories": [{"value": k, "label": v} for k, v in CATEGORIES.items()],
            "severities": [{"value": k, "label": v} for k, v in SEVERITIES.items()],
            "priorities": [{"value": k, "label": v} for k, v in PRIORITIES.items()],
            "responsibilities": [{"value": k, "label": v} for k, v in RESPONSIBILITIES.items()],
            "orderTypes": [{"value": k, "label": v} for k, v in ORDER_TYPES.items()],
            "costTypes": [{"value": k, "label": v} for k, v in COST_TYPES.items()],
            "costBearers": [{"value": k, "label": v} for k, v in COST_BEARERS.items()],
            "costTargets": [{"value": k, "label": v} for k, v in COST_TARGETS.items()],
            "improvementStatuses": [
                {"value": k, "label": v} for k, v in IMPROVEMENT_STATUSES.items()
            ],
            "statusLabels": STATUS_LABELS,
            "statusTones": STATUS_TONES,
            "responseHours": SEVERITY_RESPONSE_HOURS,
            "completionEvents": {
                "complaint": {
                    "NEW": allowed_events("complaint", "NEW"),
                    "ACCEPTED": allowed_events("complaint", "ACCEPTED"),
                    "ANALYZING": allowed_events("complaint", "ANALYZING"),
                    "PROCESSING": allowed_events("complaint", "PROCESSING"),
                    "PENDING_CUSTOMER": allowed_events("complaint", "PENDING_CUSTOMER"),
                    "CLOSED": allowed_events("complaint", "CLOSED"),
                },
                "afterSales": {
                    "DRAFT": allowed_events("after_sales", "DRAFT"),
                    "SUBMITTED": allowed_events("after_sales", "SUBMITTED"),
                    "APPROVED": allowed_events("after_sales", "APPROVED"),
                    "PROCESSING": allowed_events("after_sales", "PROCESSING"),
                    "COMPLETED": allowed_events("after_sales", "COMPLETED"),
                },
            },
            "slaHours": SEVERITY_RESPONSE_HOURS,
            "dedupeDays": int(settings.as_auto_dedupe_days),
            "callbackDays": int(settings.as_callback_days),
            "closeRequiresImprovement": bool(settings.as_close_requires_improvement),
            "repeatDays": int(settings.as_repeat_days),
        }

    # ================================================================ 客诉台账
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.complaints.paginate(params, scope=self.data_scope())
        return page_payload(serialize_list(result.items), result.total, result.page,
                            result.page_size)

    async def detail(self, complaint_id: int) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        actions = await self.actions.of(row.id)
        improvements = await self.improvements.of(row.id)
        orders = await self.orders.of_complaint(row.id)
        costs = await self.costs.of_complaint(row.id)
        return {
            **self._view(row),
            "allowedEvents": allowed_events("complaint", row.status),
            "actions": [self._action_view(item) for item in actions],
            "improvements": [self._improvement_view(item) for item in improvements],
            "orders": [self._order_view(item) for item in orders],
            "costs": [self._cost_view(item) for item in costs],
            "costSummary": self._cost_summary(costs),
            "slaState": self._sla_state(row),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        source = str(get(payload, "source") or "PHONE").upper()
        if source not in SOURCES:
            raise AppError(ErrorCode.ENUM_INVALID, "客诉来源不合法",
                           detail={"field": "source"})
        customer_id = as_int(get(payload, "customerId"), "客户") if get(payload, "customerId") else None
        customer_name = get(payload, "customerName")
        if customer_id and not customer_name:
            customer_name = await self._customer_name(customer_id)
        description = str(get(payload, "description") or "").strip()
        if not description:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写问题描述",
                           detail={"field": "description"})
        # AS-001 多渠道接入：至少要有客户标识与联系方式之一
        contact = get(payload, "contact")
        contact_phone = get(payload, "contactPhone")
        if not (customer_id or customer_name) or not (contact or contact_phone):
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "请补全客户与联系方式",
                detail={"fields": ["customerId", "contact", "contactPhone"]},
            )

        category = (get(payload, "category") or "").upper() or None
        severity = (get(payload, "severity") or "").upper() or None
        ai_tags: list[str] = []
        # AS-003 自动分类（未指定时按症状关键词推断）
        guessed_category, guessed_severity, hits = self._classify(description)
        if not category:
            category = guessed_category
            ai_tags.append("分类:" + _label(CATEGORIES, category))
        if not severity:
            severity = guessed_severity
            ai_tags.append("分级:" + _label(SEVERITIES, severity))
        if category and category not in CATEGORIES:
            raise AppError(ErrorCode.ENUM_INVALID, "客诉类别不合法",
                           detail={"field": "category"})
        if severity and severity not in SEVERITIES:
            raise AppError(ErrorCode.ENUM_INVALID, "严重程度不合法",
                           detail={"field": "severity"})

        reported_at = parse_datetime(get(payload, "reportedAt")) or dt.datetime.now()
        hours = SEVERITY_RESPONSE_HOURS.get(severity or "L2", 8)
        response_due_at = reported_at + dt.timedelta(hours=hours)
        visit_due_at = reported_at + dt.timedelta(days=int(settings.as_callback_days))

        product_id = as_int(get(payload, "productId"), "产品") if get(payload, "productId") else None
        product_code, product_name = get(payload, "productCode"), get(payload, "productName")
        if product_id and not product_name:
            info = await self._product(product_id)
            if info is not None:
                product_code = product_code or info.get("code")
                product_name = product_name or info.get("name")

        batch_no = get(payload, "batchNo")
        # AS-005 查重（同客户 + 同批次/同类、N 天内）
        since = reported_at - dt.timedelta(days=int(settings.as_auto_dedupe_days))
        duplicates = await self.complaints.duplicate_candidates(
            customer_id=customer_id, batch_no=batch_no, category=category, since=since
        )
        # AS-021 重复问题识别（同客户 + 同产品 + 同类别，N 天内）
        repeat_of = await self.complaints.repeat_of(
            customer_id=customer_id, category=category or "", product_id=product_id,
            since=reported_at - dt.timedelta(days=int(settings.as_repeat_days)),
        )

        row = self.complaints.new(
            complaint_no=await self.numbering.generate("complaint", when=reported_at),
            source=source,
            customer_id=customer_id,
            customer_name=customer_name,
            contact=contact,
            contact_phone=contact_phone,
            sales_order_id=as_int(get(payload, "salesOrderId"), "销售订单") if get(payload, "salesOrderId") else None,
            sales_order_no=get(payload, "salesOrderNo") or get(payload, "soNo"),
            shipment_id=as_int(get(payload, "shipmentId"), "发货单") if get(payload, "shipmentId") else None,
            product_id=product_id,
            product_code=product_code,
            product_name=product_name,
            batch_no=batch_no,
            serial_no=get(payload, "serialNo"),
            qty=q4(dec(get(payload, "qty", 0))),
            unit_name=get(payload, "unitName"),
            category=category,
            severity=severity,
            priority=(get(payload, "priority") or "NORMAL"),
            description=description,
            expectation=get(payload, "expectation"),
            photos=get(payload, "photos") or [],
            status="NEW",
            reported_at=reported_at,
            response_due_at=response_due_at,
            visit_due_at=visit_due_at,
            repeat_flag=1 if repeat_of is not None else 0,
            repeat_of_id=repeat_of.id if repeat_of is not None else None,
            handler_id=as_int(get(payload, "handlerId"), "处理人") if get(payload, "handlerId") else None,
            handler_name=get(payload, "handlerName"),
            dept_id=as_int(get(payload, "deptId"), "部门") if get(payload, "deptId") else None,
            ai_suggestion={
                "keywords": list(hits),
                "tags": ai_tags,
                "duplicates": [
                    {"id": item.id, "complaintNo": item.complaint_no,
                     "status": item.status, "reportedAt": str(item.reported_at or "")}
                    for item in duplicates[:5]
                ],
                "repeatOfId": repeat_of.id if repeat_of is not None else None,
            },
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        await self._log(row, "CREATE", None, "NEW", note=get(payload, "note"))
        # IF-22：客诉创建事件推送
        from app.services.webhook_service import WebhookService

        await WebhookService(self.session).emit(
            "complaint.created", entity="complaint", entity_id=row.id,
            data={
                "complaintNo": row.complaint_no,
                "customerName": row.customer_name,
                "category": row.category,
                "severity": row.severity,
            },
        )
        result = await self.detail(row.id)
        result["duplicates"] = [
            {"id": item.id, "complaintNo": item.complaint_no, "status": item.status,
             "reportedAt": item.reported_at}
            for item in duplicates[:5]
        ]
        return result

    @transactional
    async def update(self, complaint_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        if row.status in ("CLOSED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "已关闭或已取消的客诉不可编辑")
        editable = {
            "contact": "contact",
            "contactPhone": "contact_phone",
            "category": "category",
            "severity": "severity",
            "priority": "priority",
            "description": "description",
            "expectation": "expectation",
            "batchNo": "batch_no",
            "serialNo": "serial_no",
            "handlerId": "handler_id",
            "handlerName": "handler_name",
            "deptId": "dept_id",
            "productCode": "product_code",
            "productName": "product_name",
            "customerName": "customer_name",
            "salesOrderNo": "sales_order_no",
        }
        for key, attr in editable.items():
            if key in payload:
                value = get(payload, key)
                if key in ("category", "severity", "priority") and value:
                    allowed = {"category": CATEGORIES, "severity": SEVERITIES,
                               "priority": PRIORITIES}[key]
                    if str(value).upper() not in allowed:
                        raise AppError(ErrorCode.ENUM_INVALID, f"{key} 取值不合法",
                                       detail={"field": key})
                    value = str(value).upper()
                setattr(row, attr, value)
        if "qty" in payload:
            row.qty = q4(dec(get(payload, "qty", 0)))
        if "photos" in payload:
            row.photos = get(payload, "photos") or []
        if get(payload, "severity"):
            hours = SEVERITY_RESPONSE_HOURS.get(row.severity or "L2", 8)
            base = row.reported_at or dt.datetime.now()
            row.response_due_at = base + dt.timedelta(hours=hours)
        if get(payload, "note"):
            row.note = get(payload, "note")
        await self.session.flush()
        await self._log(row, "UPDATE", row.status, row.status, note=get(payload, "note"))
        return await self.detail(row.id)

    # ================================================================ 流转
    async def do(self, complaint_id: int, event: str, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        event = (event or "").upper()
        targets = allowed_events("complaint", row.status)
        if event not in targets:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态不可执行该动作：{row.status}",
                detail={"status": row.status, "allowed": targets},
            )
        to_status = transit("complaint", row.status, event)
        now = dt.datetime.now()
        note = get(payload, "note")

        if event == "ACCEPT":
            row.accepted_at = now
            if not row.handler_id:
                row.handler_id = self.user_id
                row.handler_name = get(payload, "handlerName") or await self._user_name()
            if get(payload, "handlerId"):
                row.handler_id = as_int(get(payload, "handlerId"), "处理人")
                row.handler_name = get(payload, "handlerName") or row.handler_name
            if get(payload, "deptId"):
                row.dept_id = as_int(get(payload, "deptId"), "部门")
        elif event == "ANALYZE":
            row.analyzed_at = now
            await self._apply_responsibility(row, payload)
        elif event == "PROCESS":
            row.processed_at = now
        elif event == "RESPOND":
            row.responded_at = now
            row.responded_flag = 1
            if note:
                row.close_note = note
        elif event == "CLOSE":
            await self._guard_close(row, payload)
            row.closed_at = now
            row.close_note = note or row.close_note
            if get(payload, "satisfaction") is not None:
                self._set_satisfaction(row, payload)
        elif event == "REOPEN":
            row.closed_at = None
            row.responded_flag = 0
        elif event == "CANCEL":
            if not note:
                raise AppError(ErrorCode.MISSING_PARAM, "取消客诉需填写原因",
                               detail={"field": "note"})
            row.close_note = note
        from_status = row.status
        row.status = to_status
        await self.session.flush()
        await self._log(row, event, from_status, to_status, note=note)
        return await self.detail(row.id)

    # ================================================================ 回访（AS-012）
    @transactional
    async def visit(self, complaint_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        self._set_satisfaction(row, payload)
        row.visited_at = parse_datetime(get(payload, "visitedAt")) or dt.datetime.now()
        row.visit_note = get(payload, "visitNote") or get(payload, "note")
        await self.session.flush()
        await self._log(row, "VISIT", row.status, row.status,
                        note=f"满意度 {row.satisfaction}")
        return await self.detail(row.id)

    # ================================================================ 责任判定（AS-010）
    @transactional
    async def responsibility(self, complaint_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        await self._apply_responsibility(row, payload)
        await self.session.flush()
        await self._log(row, "RESPONSIBILITY", row.status, row.status,
                        note=_label(RESPONSIBILITIES, row.responsibility))
        return await self.detail(row.id)

    # ================================================================ 超时升级（AS-013）
    async def escalate(self, complaint_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        if row.status in ("CLOSED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "已关闭的客诉无需升级")
        if row.escalated and not get(payload, "force"):
            raise AppError(ErrorCode.INVALID_STATE, "该客诉已升级，无需重复操作")
        return await self._escalate(row, get(payload, "note"))

    @transactional
    async def escalate_scan(self, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        if not settings.andon_auto_escalate:
            return {"scanned": 0, "escalated": [], "skipped": "配置未开启自动升级"}
        now = dt.datetime.now()
        hours = int(get(payload, "graceHours", 0) or 0)
        moment = now - dt.timedelta(hours=hours)
        rows = await self.complaints.overdue(moment) if hours else await self.complaints.overdue()
        escalated: list[dict] = []
        for row in rows:
            try:
                result = await self._escalate(row, "系统自动升级：超时未响应")
            except AppError:
                continue
            escalated.append({"id": row.id, "complaintNo": row.complaint_no,
                              "status": result["status"]})
        return {"scanned": len(rows), "escalated": escalated, "count": len(escalated)}

    # ================================================================ 追溯与影响面
    async def trace(self, complaint_id: int, params: Mapping[str, Any] | None = None) -> dict:
        params = params or {}
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        code = get(params, "code") or self._trace_code(row)
        if not code:
            raise AppError(ErrorCode.MISSING_PARAM, "该客诉未登记批次号/序列号，无法追溯",
                           detail={"field": "batchNo"})
        data = await TraceService(self.session).timeline(
            str(code), direction=str(get(params, "direction") or "BACKWARD")
        )
        return {"code": code, "complaintNo": row.complaint_no, **data}

    async def impact(self, complaint_id: int) -> dict:
        """同批次影响面（AS-017）：同批次发货明细 + 客户清单 + 受影响数量。"""
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        if not row.batch_no:
            raise AppError(ErrorCode.MISSING_PARAM, "该客诉未登记批次号",
                           detail={"field": "batchNo"})
        stmt = (
            select(ShipmentLine, Shipment)
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .where(
                ShipmentLine.tenant_id == self.tenant_id,
                ShipmentLine.batch_no == row.batch_no,
            )
            .order_by(Shipment.id.desc())
            .limit(500)
        )
        pairs = (await self.session.execute(stmt)).all()
        customers: dict[int, dict] = {}
        total_qty = Decimal("0")
        shipments: dict[int, dict] = {}
        for line, shipment in pairs:
            total_qty += dec(line.qty)
            shipments[shipment.id] = {
                "id": shipment.id,
                "shipmentNo": shipment.shipment_no,
                "shipmentDate": shipment.shipment_date,
                "customerName": shipment.customer_name,
                "status": shipment.status,
                "carrier": shipment.carrier,
                "logisticsNo": shipment.logistics_no,
            }
            if shipment.customer_id:
                entry = customers.setdefault(
                    shipment.customer_id,
                    {"customerId": shipment.customer_id,
                     "customerName": shipment.customer_name, "qty": Decimal("0"), "times": 0},
                )
                entry["qty"] += dec(line.qty)
                entry["times"] += 1
        return {
            "complaintNo": row.complaint_no,
            "batchNo": row.batch_no,
            "totalQty": float(total_qty),
            "shipmentCount": len(shipments),
            "customerCount": len(customers),
            "shipments": list(shipments.values()),
            "customers": [
                {**item, "qty": float(item["qty"])} for item in customers.values()
            ],
        }

    # ================================================================ AI 归因（AS-022）
    async def ai_suggest(self, complaint_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        # 1) 责任工序定位（AS-015）：按批次/产品查不良记录
        processes: list[dict] = []
        defects: list[dict] = []
        if row.product_id:
            # 不良记录没有批次列，按产品定位（批次维度的追溯在 trace 接口）
            conditions = [DefectRecord.tenant_id == self.tenant_id,
                          DefectRecord.product_id == row.product_id]
            stmt = (
                select(DefectRecord)
                .where(*conditions)
                .order_by(DefectRecord.id.desc())
                .limit(50)
            )
            rows = list((await self.session.execute(stmt)).scalars().all())
            counter: dict[str, dict] = {}
            for item in rows:
                defects.append({
                    "id": item.id, "defectCode": item.defect_item_id,
                    "defectName": item.defect_item_name,
                    "processName": item.process_name,
                    "qty": float(getattr(item, "qty", 0) or 0),
                    "occurredAt": getattr(item, "occurred_at", None),
                })
                name = item.process_name or "未归因工序"
                slot = counter.setdefault(name, {"processName": name, "qty": 0.0,
                                                 "count": 0})
                slot["qty"] += float(getattr(item, "qty", 0) or 0)
                slot["count"] += 1
            processes = sorted(counter.values(), key=lambda x: -x["qty"])
        # 2) 供应商责任追溯（AS-016）：同批次的来料检验记录
        suppliers: list[dict] = []
        if row.batch_no:
            stmt = (
                select(Inspection)
                .where(
                    Inspection.tenant_id == self.tenant_id,
                    Inspection.batch_no == row.batch_no,
                )
                .order_by(Inspection.id.desc())
                .limit(20)
            )
            for item in (await self.session.execute(stmt)).scalars().all():
                suppliers.append({
                    "inspectionNo": getattr(item, "inspection_no", None),
                    "result": getattr(item, "result", None),
                    "supplierName": getattr(item, "supplier_name", None),
                    "receiptNo": getattr(item, "receipt_no", None),
                })
        # 3) 知识库召回（AS-023）
        keywords = self._keywords(row.description or "")
        knowledge = await self.knowledge.search(keywords, category=row.category)
        for item in knowledge:
            item.hit_count = int(item.hit_count or 0) + 1
        await self.session.flush()
        top_process = processes[0] if processes else None
        suspicion = row.responsibility or ("SUPPLIER" if any(
            (item.get("result") or "").upper() in ("FAIL", "NG", "REJECT") for item in suppliers
        ) else ("COMPANY" if top_process else None))
        confidence = round(
            min(0.95, 0.35 + 0.15 * bool(top_process) + 0.15 * bool(defects)
                + 0.15 * bool(knowledge) + 0.15 * bool(suppliers)), 2
        )
        suggestion = {
            "complaintNo": row.complaint_no,
            "category": row.category,
            "categoryLabel": _label(CATEGORIES, row.category),
            "keywords": keywords,
            "suspicionResponsibility": suspicion,
            "suspicionLabel": _label(RESPONSIBILITIES, suspicion or ""),
            "topProcess": top_process,
            "processes": processes[:5],
            "defects": defects[:10],
            "supplierChecks": suppliers[:5],
            "knowledge": [
                {"id": item.id, "title": item.title, "cause": item.cause,
                 "solution": item.solution, "hitCount": item.hit_count}
                for item in knowledge
            ],
            "confidence": confidence,
            "actions": self._suggest_actions(row, top_process, knowledge),
            "generatedAt": dt.datetime.now(),
        }
        if get(payload, "save", True):
            row.ai_suggestion = {
                **(row.ai_suggestion or {}),
                **{k: suggestion[k] for k in
                   ("keywords", "topProcess", "confidence", "suspicionResponsibility")},
            }
            await self.session.flush()
        return suggestion

    # ================================================================ 合并（AS-005）
    @transactional
    async def merge(self, complaint_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        target_id = as_int(required(payload, "targetId", "目标客诉"), "目标客诉")
        if target_id == row.id:
            raise AppError(ErrorCode.VALIDATION, "不能合并到自身")
        target = await self.complaints.require(target_id, message="目标客诉不存在")
        if target.status in ("CLOSED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "目标客诉已关闭，不能合并")
        row.merged_into_id = target.id
        row.status = "CANCELLED"
        row.close_note = f"合并至 {target.complaint_no}"
        await self.session.flush()
        await self._log(row, "MERGE", "NEW", "CANCELLED", note=row.close_note)
        await self._log(target, "MERGED_FROM", target.status, target.status,
                        note=row.complaint_no)
        return await self.detail(target.id)

    # ================================================================ 改进措施（AS-020）
    async def improvements_page(self, complaint_id: int) -> dict:
        await self.complaints.require(complaint_id, message="客诉单不存在")
        rows = await self.improvements.of(complaint_id)
        return {"list": [self._improvement_view(item) for item in rows],
                "total": len(rows)}

    @transactional
    async def improvement_create(self, complaint_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.complaints.require(complaint_id, message="客诉单不存在")
        content = str(get(payload, "content") or "").strip()
        if not content:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写改进措施内容",
                           detail={"field": "content"})
        item = self.improvements.new(
            complaint_id=row.id,
            content=content,
            dept_id=as_int(get(payload, "deptId"), "责任部门") if get(payload, "deptId") else row.dept_id,
            dept_name=get(payload, "deptName"),
            owner_id=as_int(get(payload, "ownerId"), "责任人") if get(payload, "ownerId") else None,
            owner_name=get(payload, "ownerName"),
            due_date=_date_opt(get(payload, "dueDate")),
            status="PENDING",
            note=get(payload, "note"),
        )
        self.session.add(item)
        await self.session.flush()
        await self._log(row, "IMPROVE_ADD", row.status, row.status, note=content[:120])
        return self._improvement_view(item)

    @transactional
    async def improvement_update(self, improvement_id: int, payload: Mapping[str, Any]) -> dict:
        item = await self.improvements.require(improvement_id, message="改进措施不存在")
        for key, attr in {"content": "content", "deptName": "dept_name",
                          "ownerName": "owner_name", "note": "note"}.items():
            if key in payload:
                setattr(item, attr, get(payload, key))
        if get(payload, "dueDate") is not None:
            item.due_date = _date_opt(get(payload, "dueDate"))
        target = (get(payload, "status") or "").upper()
        if target:
            await self._improvement_status(item, target, payload)
        await self.session.flush()
        return self._improvement_view(item)

    @transactional
    async def improvement_verify(self, improvement_id: int, payload: Mapping[str, Any]) -> dict:
        item = await self.improvements.require(improvement_id, message="改进措施不存在")
        if item.status not in ("DONE", "VERIFIED"):
            raise AppError(ErrorCode.INVALID_STATE, "改进措施完成后才能验证")
        ok = get(payload, "passed")
        ok = True if ok is None else bool(ok)
        item.verify_note = get(payload, "verifyNote") or get(payload, "note")
        item.verified_at = dt.datetime.now()
        item.verified_by = self.user_id
        item.status = "VERIFIED" if ok else "DOING"
        await self.session.flush()
        complaint = await self.complaints.require(item.complaint_id)
        await self._log(complaint, "IMPROVE_VERIFY", complaint.status, complaint.status,
                        note=("验证通过" if ok else "验证不通过"))
        return self._improvement_view(item)

    @transactional
    async def improvement_delete(self, improvement_id: int) -> dict:
        item = await self.improvements.require(improvement_id, message="改进措施不存在")
        await self.improvements.soft_delete(item)
        return {"success": True, "id": improvement_id}

    # ================================================================ 售后工单（AS-006~009）
    async def orders_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.orders.paginate(params, scope=self.data_scope())
        return page_payload([self._order_view(item) for item in result.items],
                            result.total, result.page, result.page_size)

    async def order_detail(self, order_id: int) -> dict:
        row = await self.orders.require(order_id, message="售后工单不存在")
        costs = await self.costs.of_order(row.id)
        complaint = None
        if row.complaint_id:
            complaint = await self.complaints.get_by_id(row.complaint_id)
        return {
            **self._order_view(row),
            "allowedEvents": allowed_events("after_sales", row.status),
            "costs": [self._cost_view(item) for item in costs],
            "costSummary": self._cost_summary(costs),
            "complaint": self._view(complaint) if complaint is not None else None,
        }

    @transactional
    async def order_create(self, payload: Mapping[str, Any]) -> dict:
        order_type = str(get(payload, "type") or get(payload, "orderType") or "").upper()
        if order_type not in ORDER_TYPES:
            raise AppError(ErrorCode.ENUM_INVALID, "售后类型不合法",
                           detail={"field": "type", "allowed": list(ORDER_TYPES)})
        reason = str(get(payload, "reason") or "").strip()
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写售后原因",
                           detail={"field": "reason"})
        complaint = None
        complaint_id = get(payload, "complaintId")
        if complaint_id:
            complaint = await self.complaints.require(
                as_int(complaint_id, "客诉单"), message="客诉单不存在"
            )
        customer_id = as_int(get(payload, "customerId"), "客户") if get(payload, "customerId") else None
        customer_name = get(payload, "customerName")
        if customer_id and not customer_name:
            customer_name = await self._customer_name(customer_id)
        if complaint is not None:
            customer_id = customer_id or complaint.customer_id
            customer_name = customer_name or complaint.customer_name
        if not (customer_id or customer_name):
            raise AppError(ErrorCode.MISSING_PARAM, "请指定客户",
                           detail={"field": "customerId"})
        qty = q4(dec(get(payload, "qty", 0)))
        if qty < 0:
            raise AppError(ErrorCode.VALIDATION, "售后数量不能为负数")
        order_product_id = (
            complaint.product_id if complaint is not None
            else (as_int(get(payload, "productId"), "产品") if get(payload, "productId") else None)
        )
        order_product_name = (
            complaint.product_name if complaint is not None
            else get(payload, "productName")
        )
        if order_product_id and not order_product_name:
            info = await self._product(order_product_id)
            if info is not None:
                order_product_name = info.get("name")
        row = self.orders.new(
            aso_no=await self.numbering.generate("after_sales"),
            complaint_id=complaint.id if complaint is not None else None,
            complaint_no=complaint.complaint_no if complaint is not None else get(payload, "complaintNo"),
            type=order_type,
            status="DRAFT",
            customer_id=customer_id,
            customer_name=customer_name,
            product_id=order_product_id,
            product_name=order_product_name,
            batch_no=(complaint.batch_no if complaint is not None else get(payload, "batchNo")),
            qty=qty,
            unit_name=get(payload, "unitName") or (complaint.unit_name if complaint else None),
            reason=reason,
            link_type=(get(payload, "linkType") or "NONE"),
            link_id=as_int(get(payload, "linkId"), "关联单据") if get(payload, "linkId") else None,
            link_no=get(payload, "linkNo"),
            service_content=get(payload, "serviceContent"),
            spare_parts=get(payload, "spareParts") or [],
            service_date=_date_opt(get(payload, "serviceDate")),
            service_engineer=get(payload, "serviceEngineer"),
            cost_amount=q2(dec(get(payload, "costAmount", 0))),
            expect_finish_at=parse_datetime(get(payload, "expectFinishAt")),
            applicant_id=self.user_id,
            applicant_name=await self._user_name(),
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        return await self.order_detail(row.id)

    @transactional
    async def order_update(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.orders.require(order_id, message="售后工单不存在")
        if row.status in ("COMPLETED", "CLOSED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "已完成的售后工单不可编辑")
        for key, attr in {
            "reason": "reason", "serviceContent": "service_content",
            "serviceEngineer": "service_engineer", "linkNo": "link_no",
            "unitName": "unit_name", "note": "note",
        }.items():
            if key in payload:
                setattr(row, attr, get(payload, key))
        if "qty" in payload:
            row.qty = q4(dec(get(payload, "qty", 0)))
        if "costAmount" in payload:
            row.cost_amount = q2(dec(get(payload, "costAmount", 0)))
        if get(payload, "serviceDate") is not None:
            row.service_date = _date_opt(get(payload, "serviceDate"))
        if get(payload, "spareParts") is not None:
            row.spare_parts = get(payload, "spareParts") or []
        await self.session.flush()
        return await self.order_detail(row.id)

    @transactional
    async def order_do(self, order_id: int, event: str, payload: Mapping[str, Any]) -> dict:
        row = await self.orders.require(order_id, message="售后工单不存在")
        event = (event or "").upper()
        targets = allowed_events("after_sales", row.status)
        if event not in targets:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态不可执行该动作：{row.status}",
                detail={"status": row.status, "allowed": targets},
            )
        to_status = transit("after_sales", row.status, event)
        now = dt.datetime.now()
        note = get(payload, "note")
        if event == "APPROVE":
            row.approved_at = now
        elif event == "START":
            if not row.service_date:
                row.service_date = now.date()
        elif event == "COMPLETE":
            row.finished_at = now
            if row.type == "RETURN" and get(payload, "createDocument"):
                await self._create_return_document(row, payload)
        elif event == "CLOSE":
            row.closed_at = now
        elif event == "REJECT":
            if not note:
                raise AppError(ErrorCode.MISSING_PARAM, "驳回需填写原因",
                               detail={"field": "note"})
        row.status = to_status
        if note:
            row.note = note
        await self.session.flush()
        return await self.order_detail(row.id)

    # ================================================================ 费用（AS-011）
    async def costs_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.costs.paginate(params)
        return page_payload([self._cost_view(item) for item in result.items],
                            result.total, result.page, result.page_size)

    @transactional
    async def cost_create(self, payload: Mapping[str, Any]) -> dict:
        cost_type = str(get(payload, "costType") or "").upper()
        if cost_type not in COST_TYPES:
            raise AppError(ErrorCode.ENUM_INVALID, "费用类型不合法",
                           detail={"field": "costType"})
        bearer = str(get(payload, "bearer") or "COMPANY").upper()
        if bearer not in COST_BEARERS:
            raise AppError(ErrorCode.ENUM_INVALID, "费用承担方不合法",
                           detail={"field": "bearer"})
        amount = q2(dec(get(payload, "amount", 0)))
        if amount < 0:
            raise AppError(ErrorCode.VALIDATION, "费用金额不能为负数")
        aso_id = as_int(get(payload, "asoId"), "售后工单") if get(payload, "asoId") else None
        order = await self.orders.require(aso_id, message="售后工单不存在") if aso_id else None
        complaint_id = (as_int(get(payload, "complaintId"), "客诉单")
                        if get(payload, "complaintId") else None)
        if complaint_id is None and order is not None:
            complaint_id = order.complaint_id
        if complaint_id:
            await self.complaints.require(complaint_id, message="客诉单不存在")
        if order is None and not complaint_id:
            raise AppError(ErrorCode.MISSING_PARAM, "请指定售后工单或客诉单",
                           detail={"field": "asoId"})
        row = self.costs.new(
            aso_id=aso_id,
            complaint_id=complaint_id,
            cost_type=cost_type,
            bearer=bearer,
            amount=amount,
            cost_target=(get(payload, "costTarget") or "QUALITY"),
            occurred_on=_date_opt(get(payload, "occurredOn")) or dt.date.today(),
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        if order is not None:
            order.cost_amount = q2(sum(
                (dec(item.amount) for item in await self.costs.of_order(order.id)), Decimal("0")
            ))
        if complaint_id:
            await self._sync_complaint_cost(complaint_id)
        return self._cost_view(row)

    @transactional
    async def cost_update(self, cost_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.costs.require(cost_id, message="费用记录不存在")
        if get(payload, "costType"):
            value = str(get(payload, "costType")).upper()
            if value not in COST_TYPES:
                raise AppError(ErrorCode.ENUM_INVALID, "费用类型不合法",
                               detail={"field": "costType"})
            row.cost_type = value
        if get(payload, "bearer"):
            value = str(get(payload, "bearer")).upper()
            if value not in COST_BEARERS:
                raise AppError(ErrorCode.ENUM_INVALID, "费用承担方不合法",
                               detail={"field": "bearer"})
            row.bearer = value
        if "amount" in payload:
            row.amount = q2(dec(get(payload, "amount", 0)))
        if get(payload, "costTarget"):
            row.cost_target = str(get(payload, "costTarget")).upper()
        if get(payload, "occurredOn") is not None:
            row.occurred_on = _date_opt(get(payload, "occurredOn")) or dt.date.today()
        if "note" in payload:
            row.note = get(payload, "note")
        await self.session.flush()
        await self._sync_complaint_cost(row.complaint_id)
        return self._cost_view(row)

    @transactional
    async def cost_delete(self, cost_id: int) -> dict:
        row = await self.costs.require(cost_id, message="费用记录不存在")
        complaint_id = row.complaint_id
        await self.costs.soft_delete(row)
        await self._sync_complaint_cost(complaint_id)
        return {"success": True, "id": cost_id}

    # ================================================================ 知识库（AS-023）
    async def knowledge_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.knowledge.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page,
                            result.page_size)

    @transactional
    async def knowledge_create(self, payload: Mapping[str, Any]) -> dict:
        title = str(get(payload, "title") or "").strip()
        if not title:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写知识标题",
                           detail={"field": "title"})
        row = self.knowledge.new(
            title=title,
            category=(get(payload, "category") or "OTHER"),
            symptom=get(payload, "symptom"),
            cause=get(payload, "cause"),
            solution=get(payload, "solution"),
            keywords=get(payload, "keywords") or "",
            hit_count=0,
            status=(get(payload, "status") or "ACTIVE"),
        )
        self.session.add(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def knowledge_update(self, knowledge_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.knowledge.require(knowledge_id, message="知识条目不存在")
        for key, attr in {"title": "title", "category": "category", "symptom": "symptom",
                          "cause": "cause", "solution": "solution",
                          "keywords": "keywords", "status": "status"}.items():
            if key in payload:
                setattr(row, attr, get(payload, key))
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def knowledge_delete(self, knowledge_id: int) -> dict:
        row = await self.knowledge.require(knowledge_id, message="知识条目不存在")
        await self.knowledge.soft_delete(row)
        return {"success": True, "id": knowledge_id}

    async def knowledge_suggest(self, params: Mapping[str, Any]) -> dict:
        text = str(get(params, "text") or get(params, "keyword") or "").strip()
        if not text:
            raise AppError(ErrorCode.MISSING_PARAM, "请输入症状描述",
                           detail={"field": "text"})
        keywords = self._keywords(text)
        rows = await self.knowledge.search(
            keywords, category=(get(params, "category") or "").upper() or None
        )
        for item in rows:
            item.hit_count = int(item.hit_count or 0) + 1
        await self.session.flush()
        return {
            "keywords": keywords,
            "list": [serialize_row(item) for item in rows],
            "total": len(rows),
        }

    # ================================================================ 统计（AS-018/019）
    async def stats(self, params: Mapping[str, Any]) -> dict:
        start, end = self._range(params)
        rows = await self._rows_between(start, end)
        total = len(rows)
        by_status: dict[str, int] = {}
        by_category: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        by_source: dict[str, int] = {}
        by_responsibility: dict[str, int] = {}
        by_day: dict[str, int] = {}
        response_minutes: list[float] = []
        resolve_minutes: list[float] = []
        satisfactions: list[int] = []
        cost_total = Decimal("0")
        escalated = 0
        repeats = 0
        open_count = 0
        for row in rows:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            if row.category:
                by_category[row.category] = by_category.get(row.category, 0) + 1
            if row.severity:
                by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
            if row.source:
                by_source[row.source] = by_source.get(row.source, 0) + 1
            if row.responsibility:
                by_responsibility[row.responsibility] = (
                    by_responsibility.get(row.responsibility, 0) + 1
                )
            if row.reported_at:
                key = row.reported_at.strftime("%Y-%m-%d")
                by_day[key] = by_day.get(key, 0) + 1
            if row.accepted_at and row.reported_at:
                response_minutes.append(
                    (row.accepted_at - row.reported_at).total_seconds() / 60
                )
            if row.closed_at and row.reported_at:
                resolve_minutes.append(
                    (row.closed_at - row.reported_at).total_seconds() / 60
                )
            if row.satisfaction:
                satisfactions.append(int(row.satisfaction))
            cost_total += dec(row.cost_total)
            if row.escalated:
                escalated += 1
            if row.repeat_flag:
                repeats += 1
            if row.status in OPEN_STATUSES:
                open_count += 1
        return {
            "from": start.date(),
            "to": end.date(),
            "total": total,
            "open": open_count,
            "closed": by_status.get("CLOSED", 0),
            "escalated": escalated,
            "repeat": repeats,
            "costTotal": float(cost_total),
            "avgResponseMinutes": round(sum(response_minutes) / len(response_minutes), 1)
            if response_minutes else None,
            "avgResolveMinutes": round(sum(resolve_minutes) / len(resolve_minutes), 1)
            if resolve_minutes else None,
            "satisfactionAvg": round(sum(satisfactions) / len(satisfactions), 2)
            if satisfactions else None,
            "responseRate": round(
                sum(1 for row in rows if row.responded_flag) / total, 4
            ) if total else 0,
            "byStatus": by_status,
            "byCategory": by_category,
            "bySeverity": by_severity,
            "bySource": by_source,
            "byResponsibility": by_responsibility,
            "byDay": [{"date": key, "count": by_day[key]} for key in sorted(by_day)],
            "labels": {
                "category": CATEGORIES,
                "severity": SEVERITIES,
                "source": SOURCES,
                "status": STATUS_LABELS,
                "responsibility": RESPONSIBILITIES,
            },
        }

    async def rate(self, params: Mapping[str, Any]) -> dict:
        """客诉率（AS-019）：每万件发货的客诉件数 + 按客户/产品 TOP。"""
        start, end = self._range(params)
        rows = await self._rows_between(start, end)
        stmt = (
            select(func.coalesce(func.sum(ShipmentLine.qty), 0))
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .where(
                Shipment.tenant_id == self.tenant_id,
                Shipment.shipment_date >= start.date(),
                Shipment.shipment_date <= end.date(),
                Shipment.status == "AUDITED",
            )
        )
        shipped = float(dec((await self.session.execute(stmt)).scalar() or 0))
        complaint_qty = sum(float(dec(row.qty)) for row in rows)
        by_customer: dict[str, int] = {}
        by_product: dict[str, int] = {}
        for row in rows:
            if row.customer_name:
                by_customer[row.customer_name] = by_customer.get(row.customer_name, 0) + 1
            if row.product_name:
                by_product[row.product_name] = by_product.get(row.product_name, 0) + 1
        count = len(rows)
        return {
            "from": start.date(),
            "to": end.date(),
            "complaintCount": count,
            "complaintQty": complaint_qty,
            "shippedQty": shipped,
            "ratePer10k": round(count / shipped * 10000, 2) if shipped else 0,
            "qtyRatePer10k": round(complaint_qty / shipped * 10000, 2) if shipped else 0,
            "topCustomers": sorted(
                ({"name": k, "count": v} for k, v in by_customer.items()),
                key=lambda x: -x["count"],
            )[:10],
            "topProducts": sorted(
                ({"name": k, "count": v} for k, v in by_product.items()),
                key=lambda x: -x["count"],
            )[:10],
        }

    # ================================================================ 内部
    def _view(self, row: Complaint) -> dict:
        data = serialize_row(row)
        data.update({
            "statusLabel": _label(STATUS_LABELS, row.status),
            "statusTone": STATUS_TONES.get(row.status or "", "neutral"),
            "sourceLabel": _label(SOURCES, row.source),
            "categoryLabel": _label(CATEGORIES, row.category),
            "severityLabel": _label(SEVERITIES, row.severity),
            "priorityLabel": _label(PRIORITIES, row.priority),
            "responsibilityLabel": _label(RESPONSIBILITIES, row.responsibility),
            "repeatFlag": bool(row.repeat_flag),
            "escalated": bool(row.escalated),
            "respondedFlag": bool(row.responded_flag),
        })
        return data

    def _action_view(self, row: ComplaintAction) -> dict:
        data = serialize_row(row)
        data["actionLabel"] = COMPLAINT_ACTION_LABELS.get(
            row.action or "", LABELS.get(row.action or "", row.action or "")
        )
        return data

    def _improvement_view(self, row: ComplaintImprovement) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = _label(IMPROVEMENT_STATUSES, row.status)
        data["overdue"] = bool(
            row.due_date and row.status in ("PENDING", "DOING")
            and row.due_date < dt.date.today()
        )
        return data

    def _order_view(self, row: AfterSalesOrder) -> dict:
        data = serialize_row(row)
        data.update({
            "typeLabel": _label(ORDER_TYPES, row.type),
            "statusLabel": _label(ORDER_STATUS_LABELS, row.status),
        })
        return data

    def _cost_view(self, row: AfterSalesCost) -> dict:
        data = serialize_row(row)
        data.update({
            "costTypeLabel": _label(COST_TYPES, row.cost_type),
            "bearerLabel": _label(COST_BEARERS, row.bearer),
            "costTargetLabel": _label(COST_TARGETS, row.cost_target),
        })
        return data

    def _cost_summary(self, rows: Sequence[AfterSalesCost]) -> dict:
        total = Decimal("0")
        by_type: dict[str, float] = {}
        by_bearer: dict[str, float] = {}
        for row in rows:
            amount = dec(row.amount)
            total += amount
            by_type[row.cost_type or "OTHER"] = round(
                by_type.get(row.cost_type or "OTHER", 0.0) + float(amount), 2
            )
            by_bearer[row.bearer or "COMPANY"] = round(
                by_bearer.get(row.bearer or "COMPANY", 0.0) + float(amount), 2
            )
        return {"total": float(total), "byType": by_type, "byBearer": by_bearer,
                "count": len(rows)}

    def _sla_state(self, row: Complaint) -> dict:
        now = dt.datetime.now()
        hours = SEVERITY_RESPONSE_HOURS.get(row.severity or "L2", 8)
        due = row.response_due_at
        remaining = None
        if due is not None:
            remaining = round((due - now).total_seconds() / 60)
        return {
            "hours": hours,
            "responseDueAt": due,
            "remainingMinutes": remaining,
            "overdue": bool(remaining is not None and remaining < 0
                            and not row.responded_flag),
            "responded": bool(row.responded_flag),
            "escalated": bool(row.escalated),
            "visitDueAt": row.visit_due_at,
            "visitOverdue": bool(
                row.visit_due_at is not None and row.visited_at is None
                and row.visit_due_at < now
            ),
        }

    async def _log(
        self,
        row: Complaint,
        action: str,
        from_status: str | None,
        to_status: str | None,
        note: str | None = None,
    ) -> None:
        self.session.add(
            self.actions.new(
                complaint_id=row.id,
                action=action,
                from_status=from_status,
                to_status=to_status,
                user_id=self.user_id,
                user_name=await self._user_name(),
                note=str(note) if note else None,
            )
        )
        await self.session.flush()

    async def _apply_responsibility(self, row: Complaint, payload: Mapping[str, Any]) -> None:
        value = get(payload, "responsibility")
        if value:
            value = str(value).upper()
            if value not in RESPONSIBILITIES:
                raise AppError(ErrorCode.ENUM_INVALID, "责任判定不合法",
                               detail={"field": "responsibility"})
            row.responsibility = value
        if get(payload, "responsibilityNote"):
            row.responsibility_note = get(payload, "responsibilityNote")
        if get(payload, "responsibleProcessId"):
            row.responsible_process_id = as_int(get(payload, "responsibleProcessId"), "责任工序")
        if get(payload, "responsibleProcessName"):
            row.responsible_process_name = get(payload, "responsibleProcessName")
        if get(payload, "supplierId"):
            row.supplier_id = as_int(get(payload, "supplierId"), "供应商")
        if get(payload, "supplierName"):
            row.supplier_name = get(payload, "supplierName")

    def _set_satisfaction(self, row: Complaint, payload: Mapping[str, Any]) -> None:
        value = get(payload, "satisfaction")
        if value in (None, ""):
            raise AppError(ErrorCode.MISSING_PARAM, "请填写回访满意度（1-5）",
                           detail={"field": "satisfaction"})
        score = int(num(value))
        if score < 1 or score > 5:
            raise AppError(ErrorCode.VALIDATION, "满意度取值 1-5",
                           detail={"field": "satisfaction"})
        row.satisfaction = score

    async def _guard_close(self, row: Complaint, payload: Mapping[str, Any]) -> None:
        # 回访（AS-012）：关闭前需完成回访，除非显式跳过（需具备 close 权限，由控制器把关）
        if row.visited_at is None and not get(payload, "skipVisit"):
            if get(payload, "satisfaction") is None:
                raise AppError(
                    ErrorCode.VALIDATION,
                    "请先完成回访（填写满意度）再关闭客诉",
                    detail={"field": "satisfaction"},
                )
            self._set_satisfaction(row, payload)
            row.visited_at = dt.datetime.now()
            row.visit_note = get(payload, "visitNote") or row.visit_note
        if settings.as_close_requires_improvement:
            items = await self.improvements.of(row.id)
            if items and not any(item.status == "VERIFIED" for item in items):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "改进措施尚未验证通过，不能关闭客诉",
                    detail={"open": [item.id for item in items
                                      if item.status in ("PENDING", "DOING", "DONE")]},
                )

    async def _escalate(self, row: Complaint, note: str | None) -> dict:
        row.escalated = 1
        row.escalated_at = dt.datetime.now()
        row.priority = "HIGH"
        await self.session.flush()
        await self._log(row, "ESCALATE", row.status, row.status,
                        note=note or "超时未响应，自动升级")
        # 联动安灯（L3 级）提醒管理层
        return await self.detail(row.id)

    async def _create_return_document(self, order: AfterSalesOrder, payload: Mapping[str, Any]) -> None:
        warehouse_id = as_int(get(payload, "warehouseId"), "仓库") if get(payload, "warehouseId") else None
        header = SalesReturn(
            tenant_id=self.tenant_id,
            return_no=await self.numbering.generate("sales_return"),
            customer_id=order.customer_id,
            customer_name=order.customer_name,
            status="DRAFT",
            warehouse_id=warehouse_id,
            return_date=dt.date.today(),
            reason=f"售后退货：{order.aso_no}",
            total_qty=order.qty,
            total_amount=Decimal("0"),
            source_shipment_id=order.link_id if order.link_type == "SHIPMENT" else None,
            source_shipment_no=order.link_no if order.link_type == "SHIPMENT" else None,
            is_rework=0,
        )
        self.session.add(header)
        await self.session.flush()
        if order.product_id:
            # 售后工单只存产品名称，物料编码需回查主数据补齐（销退行要冗余编码）
            info = await self._product(order.product_id)
            self.session.add(
                SalesReturnLine(
                    tenant_id=self.tenant_id,
                    return_id=header.id,
                    product_id=order.product_id,
                    product_code=(info or {}).get("code"),
                    product_name=order.product_name or (info or {}).get("name"),
                    qty=order.qty,
                    price=Decimal("0"),
                    amount=Decimal("0"),
                    batch_no=order.batch_no,
                )
            )
        order.link_type = "SALES_RETURN"
        order.link_id = header.id
        order.link_no = header.return_no
        await self.session.flush()

    async def _sync_complaint_cost(self, complaint_id: int | None) -> None:
        if not complaint_id:
            return
        row = await self.complaints.get_by_id(complaint_id)
        if row is None:
            return
        rows = await self.costs.of_complaint(complaint_id)
        row.cost_total = q2(sum((dec(item.amount) for item in rows), Decimal("0")))
        await self.session.flush()

    async def _improvement_status(
        self, item: ComplaintImprovement, target: str, payload: Mapping[str, Any]
    ) -> None:
        if target not in IMPROVEMENT_STATUSES:
            raise AppError(ErrorCode.ENUM_INVALID, "改进措施状态不合法",
                           detail={"field": "status"})
        allowed = {
            "PENDING": {"DOING", "CANCELLED"},
            "DOING": {"DONE", "CANCELLED"},
            "DONE": {"VERIFIED", "DOING"},
            "VERIFIED": set(),
            "CANCELLED": {"PENDING"},
        }
        if target != item.status and target not in allowed.get(item.status or "PENDING", set()):
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"改进措施状态不可从 {item.status} 变更为 {target}",
                detail={"allowed": sorted(allowed.get(item.status or "PENDING", set()))},
            )
        item.status = target
        if target == "DONE":
            item.done_at = dt.datetime.now()
        if target == "VERIFIED":
            item.verified_at = dt.datetime.now()
            item.verified_by = self.user_id
            item.verify_note = get(payload, "verifyNote") or item.verify_note

    async def _customer_name(self, customer_id: int) -> str | None:
        from app.models.master import Customer

        stmt = select(Customer).where(
            Customer.tenant_id == self.tenant_id, Customer.id == int(customer_id)
        ).limit(1)
        row = (await self.session.execute(stmt)).scalars().first()
        return row.name if row is not None else None

    async def _product(self, product_id: int) -> dict | None:
        from app.models.master import Product

        stmt = select(Product).where(
            Product.tenant_id == self.tenant_id, Product.id == int(product_id)
        ).limit(1)
        row = (await self.session.execute(stmt)).scalars().first()
        if row is None:
            return None
        return {"code": row.code, "name": row.name}

    async def _user_name(self) -> str | None:
        if not self.user_id:
            return None
        from app.models.org import User

        stmt = select(User).where(User.id == int(self.user_id)).limit(1)
        user = (await self.session.execute(stmt)).scalars().first()
        return user.name if user is not None else None

    def _classify(self, text: str) -> tuple[str | None, str | None, list[str]]:
        hits: list[str] = []
        category = None
        for code, words in CATEGORY_KEYWORDS.items():
            matched = [word for word in words if word in text]
            if matched:
                category = category or code
                hits.extend(matched)
        severity = "L3"
        for code, words in SEVERITY_KEYWORDS:
            matched = [word for word in words if word in text]
            if matched:
                severity = code
                hits.extend(matched)
                break
        return category, severity, hits[:12]

    def _keywords(self, text: str) -> list[str]:
        words = [word for group in CATEGORY_KEYWORDS.values() for word in group
                 if word in (text or "")]
        if not words:
            cleaned = (text or "").strip()
            words = [cleaned[:8]] if cleaned else []
        return list(dict.fromkeys(words))[:8]

    def _suggest_actions(
        self,
        row: Complaint,
        top_process: dict | None,
        knowledge: Sequence[ComplaintKnowledge],
    ) -> list[str]:
        actions: list[str] = []
        if top_process:
            actions.append(f"优先排查工序「{top_process['processName']}」近 {top_process['count']} 条不良记录")
        if knowledge:
            actions.append(f"参考知识库《{knowledge[0].title}》的处置方案")
        if row.severity == "L1":
            actions.append("L1 严重客诉：2 小时内完成首次响应并启动 8D 报告")
        elif row.severity == "L2":
            actions.append("L2 一般客诉：8 小时内响应，安排改进措施跟踪")
        else:
            actions.append("L3 轻微客诉：24 小时内响应，可直接答复客户")
        if row.repeat_flag:
            actions.append("该客户/产品近期重复投诉，建议升级为纠正预防措施")
        return actions

    def _trace_code(self, row: Complaint) -> str | None:
        return row.batch_no or row.serial_no

    def _range(self, params: Mapping[str, Any]) -> tuple[dt.datetime, dt.datetime]:
        start = _date_opt(get(params, "startDate") or get(params, "dateStart"))
        end = _date_opt(get(params, "endDate") or get(params, "dateEnd"))
        today = dt.date.today()
        if start is None and end is None:
            start, end = today - dt.timedelta(days=29), today
        elif start is None:
            start = end - dt.timedelta(days=29)
        elif end is None:
            end = today
        if start > end:
            raise AppError(ErrorCode.DATE_RANGE, "开始日期不能晚于结束日期")
        return (
            dt.datetime.combine(start, dt.time.min),
            dt.datetime.combine(end, dt.time.max),
        )

    async def _rows_between(self, start: dt.datetime, end: dt.datetime) -> list[Complaint]:
        stmt = (
            select(Complaint)
            .where(
                Complaint.tenant_id == self.tenant_id,
                Complaint.reported_at >= start,
                Complaint.reported_at <= end,
                Complaint.is_deleted == 0,
            )
            .order_by(Complaint.reported_at.asc())
            .limit(20000)
        )
        return list((await self.session.execute(stmt)).scalars().all())


__all__ = ["AfterSalesService", "SOURCES", "CATEGORIES", "SEVERITIES", "ORDER_TYPES"]
