"""自定义报表定义服务。

提供：
- :class:`ReportDefService` —— 报表定义 CRUD + 配置校验 + 预览
- :class:`ReportSubscriptionService` —— 订阅管理（cron / 渠道 / 收件人）
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.repositories.report_repo import ReportDefRepo, ReportSubscriptionRepo
from app.services.base import get
from app.services.crud import CrudService

#: 允许作为数据源的表（白名单，避免任意表被暴露）
DATA_SOURCES: dict[str, dict[str, Any]] = {
    "work_order": {"model": "WorkOrder", "label": "生产工单"},
    "work_report": {"model": "WorkReport", "label": "报工记录"},
    "work_order_task": {"model": "WorkOrderTask", "label": "工单工序任务"},
    "stock_txn": {"model": "StockTxn", "label": "库存流水"},
    "stock_balance": {"model": "StockBalance", "label": "库存余额"},
    "defect_record": {"model": "ReportDefect", "label": "不良明细"},
    "purchase_order": {"model": "PurchaseOrder", "label": "采购订单"},
    "sales_order": {"model": "SalesOrder", "label": "销售订单"},
    "wage_detail": {"model": "WageDetail", "label": "工资明细"},
    "employee": {"model": "Employee", "label": "员工"},
}

AGGREGATES = ("SUM", "AVG", "COUNT", "MAX", "MIN")
AGG_LABELS = {"SUM": "合计", "AVG": "平均", "COUNT": "计数", "MAX": "最大", "MIN": "最小"}
MAX_DIMENSIONS = 3
MAX_METRICS = 9
MAX_FILTERS = 10
MAX_FIELDS = 12
CHANNELS = ("IN_APP", "EMAIL", "WECOM")

_CRON_RE = re.compile(r"^[\d*/,\-\s]+$")

#: 设计器里展示的中文字段名（未收录的字段回退为 camelCase 列名）
FIELD_LABELS: dict[str, str] = {
    # 通用
    "id": "ID",
    "tenant_id": "租户ID",
    "created_by": "创建人",
    "updated_by": "更新人",
    "created_at": "创建时间",
    "updated_at": "更新时间",
    "version": "版本号",
    "remark": "备注",
    "note": "备注",
    "status": "状态",
    "priority": "优先级",
    "source": "来源",
    "is_deleted": "已删除",
    # 产品 / 单位 / 客户 / 供应商
    "product_id": "产品ID",
    "product_code": "产品编号",
    "product_name": "产品名称",
    "product_spec": "产品规格",
    "material_id": "物料ID",
    "material_name": "物料",
    "unit_id": "单位ID",
    "unit_name": "单位",
    "customer_id": "客户ID",
    "customer_name": "客户",
    "supplier_id": "供应商ID",
    "supplier_name": "供应商",
    # 工单
    "wo_no": "工单编号",
    "wo_id": "工单ID",
    "work_order_id": "工单ID",
    "route_id": "工艺路线ID",
    "bom_id": "BOM ID",
    "sales_order_id": "销售订单ID",
    "plan_qty": "计划数量",
    "done_qty": "完成数量",
    "good_qty": "良品数",
    "defect_qty": "不良数",
    "good_qty_total": "良品数合计",
    "defect_qty_total": "不良数合计",
    "report_count": "报工次数",
    "is_delayed": "是否延期",
    "split_from_id": "拆分来源工单ID",
    "merged_into_id": "合并至工单ID",
    "cancel_reason": "取消原因",
    "cancelled_at": "取消时间",
    "finished_at": "完工时间",
    "owner_user_id": "负责人账号",
    "plan_start_at": "计划开工",
    "plan_end_at": "计划完工",
    "planned_start_at": "计划开工",
    "planned_end_at": "计划完工",
    "actual_start_at": "实际开工",
    "actual_end_at": "实际完工",
    "start_at": "开始时间",
    "end_at": "结束时间",
    # 工序任务
    "seq": "工序顺序",
    "process_id": "工序ID",
    "process_name": "工序",
    "process_name_snapshot": "工序名称",
    "process_code_snapshot": "工序编码",
    "task_id": "任务ID",
    "task_no": "任务编号",
    "task_type": "任务类型",
    "dispatched_qty": "派工数量",
    "assignee_type": "执行人类型",
    "assignee_id": "执行人ID",
    "assignee_name": "执行人",
    "assigned_at": "派工时间",
    "claimed_by": "领取人",
    "claimed_at": "领取时间",
    "is_last": "末道工序",
    "is_key": "关键工序",
    "pre_task_ids": "前置任务",
    "rework_to": "返工至工序",
    "outsource_order_id": "委外单ID",
    "outsource_status": "委外状态",
    "device_id": "设备ID",
    "qr_code": "二维码",
    # 报工
    "report_id": "报工单ID",
    "report_no": "报工单号",
    "qty": "数量",
    "report_qty": "报工数量",
    "reported_qty": "报工数量",
    "reported_at": "报工时间",
    "reporter_id": "报工人ID",
    "reporter_name": "报工人",
    "reporter_user_id": "报工人账号",
    "qualified_qty": "合格数",
    "unqualified_qty": "不合格数",
    "scrap_qty": "报废数",
    "rework_qty": "返工数",
    "defect_items": "不良明细",
    "duration_min": "工时（分钟）",
    "standard_hours": "标准工时",
    "actual_hours": "实际工时",
    "hours": "工时",
    "work_hours": "工时",
    "pricing_type": "计价方式",
    "unit_price": "单价",
    "piece_rate": "计件单价",
    "piece_qty": "计件数量",
    "piece_amount": "计件金额",
    "point_qty": "点数",
    "metric_value": "计量值",
    "wage_amount": "工资额",
    "pay_snapshot": "计价快照",
    "price_missing": "缺价标记",
    "approve_status": "审核状态",
    "approver_id": "审核人ID",
    "approver_name": "审核人",
    "approved_at": "审核时间",
    "reject_reason": "驳回原因",
    "is_counted": "计入产量",
    "device": "设备标识",
    "client_uuid": "客户端标识",
    "import_batch_no": "导入批次",
    "sop_viewed_at": "SOP 查看时间",
    "is_reverse": "是否反冲",
    "reverses_id": "反冲原单ID",
    "reversed_by": "反冲人",
    "reverse_reason": "反冲原因",
    "reverse_reason_code": "反冲原因码",
    "wage_locked": "工资锁定",
    # 库存
    "txn_no": "流水号",
    "txn_type": "出入库类型",
    "direction": "出入方向",
    "warehouse_id": "仓库ID",
    "warehouse_name": "仓库",
    "location_id": "库位ID",
    "batch_no": "批次号",
    "unit_cost": "单位成本",
    "avg_cost": "平均成本",
    "biz_type": "业务类型",
    "biz_id": "业务ID",
    "biz_no": "业务单号",
    "biz_line_id": "业务行ID",
    "biz_date": "业务日期",
    "balance_after": "结存数量",
    "operator_id": "操作人ID",
    "occurred_at": "发生时间",
    "on_hand_qty": "在库数量",
    "locked_qty": "锁定数量",
    # 不良
    "defect_item_id": "不良项ID",
    "defect_item_name": "不良项",
    "responsibility": "责任归属",
    # 采购 / 销售
    "po_no": "采购单号",
    "so_no": "销售单号",
    "order_no": "单号",
    "order_date": "单据日期",
    "expect_date": "期望到货日期",
    "delivery_date": "交货日期",
    "total_qty": "数量合计",
    "received_qty": "已收货数量",
    "shipped_qty": "已发货数量",
    "buyer_id": "采购员ID",
    "salesman_id": "业务员ID",
    "tax_amount": "税额",
    "audited_at": "审核时间",
    "audited_by": "审核人",
    "closed_at": "关闭时间",
    "amount": "金额",
    "price": "单价",
    "total_amount": "金额合计",
    # 工资 / 员工
    "employee_id": "员工ID",
    "employee_no": "工号",
    "employee_name": "姓名",
    "name": "姓名",
    "phone": "手机号",
    "user_id": "账号ID",
    "dept_id": "部门ID",
    "dept_name": "部门",
    "team_id": "班组ID",
    "team_name": "班组",
    "position": "岗位",
    "pay_type": "计薪方式",
    "pay_scheme_id": "薪酬方案ID",
    "hourly_rate": "时薪",
    "entry_date": "入职日期",
    "work_date": "工作日期",
    "period_month": "工资月份",
    "time_minutes": "计时分钟数",
    "time_amount": "计时金额",
    "point_amount": "点数金额",
    "adjust_amount": "调整金额",
    "deduct_amount": "扣款金额",
    "round_adjust": "取整调整",
    "detail": "明细",
    "locked": "已锁定",
    # 其他
    "latitude": "纬度",
    "longitude": "经度",
}


def _model_of(data_source: str):
    import app.models as models

    item = DATA_SOURCES.get(data_source)
    if not item:
        raise AppError(ErrorCode.VALIDATION, f"不支持的数据源：{data_source}",
                       detail={"field": "dataSource"})
    model = getattr(models, item["model"], None)
    if model is None:
        raise AppError(ErrorCode.VALIDATION, f"数据源模型缺失：{item['model']}",
                       detail={"field": "dataSource"})
    return model


def _check_fields(model, fields: Any, label: str, limit: int) -> list[str]:
    items = [str(item) for item in (fields or []) if str(item or "").strip()]
    if len(items) > limit:
        raise AppError(ErrorCode.VALIDATION, f"{label}最多 {limit} 个", detail={"field": label})
    columns = set(model.__table__.columns.keys())
    unknown = [item for item in items if item not in columns]
    if unknown:
        raise AppError(
            ErrorCode.VALIDATION,
            f"{label}包含未知字段：{'、'.join(unknown)}",
            detail={"field": label, "unknown": unknown},
        )
    return items


class ReportDefService(CrudService):
    repo_class = ReportDefRepo
    entity = "报表定义"
    unique_fields = ("code",)
    writable_fields = (
        "code", "name", "group", "description", "dataSource", "dims", "metrics",
        "filters", "chart", "sort", "permissions", "pushEnabled", "pushCron",
        "quotaPlan", "status", "isBuiltin", "isShared", "remark",
    )

    # ---- 校验 -----------------------------------------------------------
    def validate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """校验并归一化配置；返回清洗后的片段（camelCase 无关，直接用于落库）。"""
        data_source = payload.get("dataSource") or payload.get("data_source")
        dims = payload.get("dims") or []
        metrics = payload.get("metrics") or []
        filters = payload.get("filters") or []
        if not data_source:
            return {}
        model = _model_of(str(data_source))

        dim_fields = _check_fields(model, dims, "维度", MAX_DIMENSIONS)
        metric_fields: list[str] = []
        for metric in metrics:
            if isinstance(metric, Mapping):
                field = str(metric.get("field") or "")
                agg = str(metric.get("agg") or "SUM").upper()
                if agg not in AGGREGATES:
                    raise AppError(ErrorCode.VALIDATION, f"不支持的聚合方式：{agg}",
                                   detail={"field": "metrics"})
                metric_fields.append(field)
            else:
                metric_fields.append(str(metric))
        if len(metric_fields) > MAX_METRICS:
            raise AppError(ErrorCode.VALIDATION, f"指标最多 {MAX_METRICS} 个",
                           detail={"field": "metrics"})
        checked_metrics = _check_fields(model, metric_fields, "指标", MAX_METRICS)
        if len(dim_fields) + len(checked_metrics) > MAX_FIELDS:
            raise AppError(ErrorCode.VALIDATION, f"维度与指标合计最多 {MAX_FIELDS} 个",
                           detail={"field": "fields"})
        filter_fields = [str((item or {}).get("field") if isinstance(item, Mapping) else item)
                         for item in filters]
        _check_fields(model, [f for f in filter_fields if f], "筛选条件", MAX_FILTERS)

        cron = payload.get("pushCron") or payload.get("push_cron")
        if cron and not _CRON_RE.match(str(cron)):
            raise AppError(ErrorCode.VALIDATION, "推送表达式格式不正确", detail={"field": "pushCron"})
        return {
            "dims": dim_fields,
            "metrics": checked_metrics,
            "filters": list(filters),
        }

    async def create(self, payload: Mapping[str, Any]) -> dict:
        payload = dict(payload)
        payload.update({key: value for key, value in self.validate(payload).items()})
        return await super().create(payload)

    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        payload = dict(payload)
        current = await self.repo.require(pk, message="报表定义不存在")
        merged = {
            "dataSource": payload.get("dataSource") or current.data_source,
            "dims": payload.get("dims", current.dims),
            "metrics": payload.get("metrics", current.metrics),
            "filters": payload.get("filters", current.filters),
            "pushCron": payload.get("pushCron", current.push_cron),
        }
        payload.update(self.validate(merged))
        return await super().update(pk, payload)

    # ---- 预览 -----------------------------------------------------------
    async def preview(self, payload: Mapping[str, Any]) -> dict:
        """按配置实时聚合一段数据（上限 100 行），供设计器预览。"""
        data_source = str(get(payload, "dataSource") or "")
        model = _model_of(data_source) if data_source else None
        if model is None:
            raise AppError(ErrorCode.VALIDATION, "请先选择数据源", detail={"field": "dataSource"})
        config = self.validate(payload)
        dim_keys = config["dims"]
        metric_specs: list[tuple[str, str]] = []
        for metric in payload.get("metrics") or []:
            if isinstance(metric, Mapping):
                metric_specs.append((str(metric.get("agg") or "SUM").upper(), str(metric.get("field") or "")))
            else:
                metric_specs.append(("SUM", str(metric)))

        columns: list[dict] = []
        select_parts: list[Any] = []
        column_types = {col.name: col for col in model.__table__.columns}
        for key in dim_keys:
            column = getattr(model, key)
            select_parts.append(column.label(key))
            source_type = column_types[key].type.python_type.__name__
            columns.append({
                "key": key,
                "label": FIELD_LABELS.get(key, key),
                "type": "date" if source_type in ("date", "datetime") else "string",
                "role": "dimension",
            })

        for agg, field in metric_specs:
            if not field:
                continue
            column = getattr(model, field)
            expr = getattr(func, agg.lower())(column).label(f"{field}_{agg.lower()}")
            select_parts.append(expr)
            columns.append({"key": f"{field}_{agg.lower()}",
                            "label": f"{AGG_LABELS.get(agg, agg)}·{FIELD_LABELS.get(field, field)}",
                            "type": "number", "role": "metric", "agg": agg,
                            "summable": agg == "SUM"})

        if not select_parts:
            raise AppError(ErrorCode.VALIDATION, "请至少选择一个维度或指标",
                           detail={"field": "dims"})

        stmt = select(*select_parts)
        if hasattr(model, "tenant_id"):
            stmt = stmt.where(model.tenant_id == self.tenant_id)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted == 0)
        for item in payload.get("filters") or []:
            if not isinstance(item, Mapping):
                continue
            field = str(item.get("field") or "")
            if field not in model.__table__.columns:
                continue
            column = getattr(model, field)
            op = str(item.get("op") or "eq").lower()
            value = item.get("value")
            if op in ("eq", "="):
                stmt = stmt.where(column == value)
            elif op in ("ne", "!="):
                stmt = stmt.where(column != value)
            elif op in ("gt", ">"):
                stmt = stmt.where(column > value)
            elif op in ("gte", ">="):
                stmt = stmt.where(column >= value)
            elif op in ("lt", "<"):
                stmt = stmt.where(column < value)
            elif op in ("lte", "<="):
                stmt = stmt.where(column <= value)
            elif op == "like":
                stmt = stmt.where(column.like(f"%{value}%"))
            elif op == "in" and isinstance(value, (list, tuple)):
                stmt = stmt.where(column.in_(value))
        if dim_keys:
            stmt = stmt.group_by(*[getattr(model, key) for key in dim_keys])
        stmt = stmt.limit(100)

        rows = (await self.session.execute(stmt)).all()
        return {
            "columns": columns,
            "rows": [dict(zip([column["key"] for column in columns], row)) for row in rows],
            "total": len(rows),
            "limit": 100,
            "sqlPreview": str(stmt.compile(compile_kwargs={"literal_binds": False})),
            "dataSourceLabel": DATA_SOURCES[data_source]["label"],
        }

    async def meta(self) -> dict:
        """设计器所需的字段元数据。"""
        from app.schemas.serializer import to_camel

        sources = []
        for key, item in DATA_SOURCES.items():
            try:
                model = _model_of(key)
            except AppError:
                continue
            fields = []
            for column in model.__table__.columns:
                if column.name in ("is_deleted", "deleted_at", "deleted_by"):
                    continue
                kind = column.type.python_type.__name__ if hasattr(column.type, "python_type") else "str"
                fields.append({
                    "key": column.name,
                    "label": FIELD_LABELS.get(column.name, to_camel(column.name)),
                    "type": {"int": "number", "float": "number", "Decimal": "number",
                             "datetime": "datetime", "date": "date"}.get(kind, "string"),
                    "numeric": kind in ("int", "float", "Decimal"),
                    "time": kind in ("datetime", "date"),
                })
            sources.append({"key": key, "label": item["label"], "fields": fields})
        return {"sources": sources, "aggregates": list(AGGREGATES),
                "channels": list(CHANNELS),
                "limits": {"dimensions": MAX_DIMENSIONS, "metrics": MAX_METRICS,
                           "filters": MAX_FILTERS, "fields": MAX_FIELDS}}

    async def publish(self, pk: int, status: str) -> dict:
        return await self.update(pk, {"status": str(status or "").upper()})


class ReportSubscriptionService(CrudService):
    repo_class = ReportSubscriptionRepo
    entity = "报表订阅"
    writable_fields = (
        "reportCode", "reportDefId", "name", "cron", "channels", "recipients",
        "params", "withChart", "enabled", "remark",
    )

    def _validate(self, payload: Mapping[str, Any]) -> None:
        channels = payload.get("channels") or []
        if isinstance(channels, str):
            channels = [channels]
        bad = [str(item) for item in channels if str(item).upper() not in CHANNELS]
        if bad:
            raise AppError(ErrorCode.VALIDATION, f"不支持的推送渠道：{'、'.join(bad)}",
                           detail={"field": "channels"})
        cron = payload.get("cron")
        if cron and not _CRON_RE.match(str(cron)):
            raise AppError(ErrorCode.VALIDATION, "推送表达式格式不正确", detail={"field": "cron"})
        recipients = payload.get("recipients") or []
        if isinstance(recipients, str):
            recipients = [item.strip() for item in recipients.split(",") if item.strip()]
        if "EMAIL" in [str(item).upper() for item in channels]:
            invalid = [item for item in recipients if "@" not in str(item)]
            if invalid:
                raise AppError(ErrorCode.VALIDATION, "邮件渠道需配置邮箱地址",
                               detail={"field": "recipients"})

    async def create(self, payload: Mapping[str, Any]) -> dict:
        self._validate(payload)
        payload = dict(payload)
        payload.setdefault("createdBy", self.ctx.user_id)
        return await super().create(payload)

    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        self._validate(payload)
        return await super().update(pk, payload)

    async def toggle(self, pk: int, enabled: bool) -> dict:
        return await self.update(pk, {"enabled": bool(enabled)})

    @transactional
    async def run_now(self, pk: int) -> dict:
        """立即执行一次（演示用：记录时间与状态，不真正发信）。"""
        obj = await self.repo.require(pk, message="订阅不存在")
        import datetime as dt

        obj.last_run_at = dt.datetime.now()
        obj.last_status = "SUCCESS"
        obj.last_error = None
        obj.run_count = int(obj.run_count or 0) + 1
        await self.session.flush()
        return {"success": True, "id": pk, "runCount": obj.run_count,
                "lastRunAt": obj.last_run_at.isoformat(sep=" ", timespec="seconds")}

    async def by_report(self, report_code: str) -> list[dict]:
        rows = await self.repo.by_report(report_code)
        return [self._serialize(row) for row in rows]


__all__ = ["AGGREGATES", "CHANNELS", "DATA_SOURCES", "ReportDefService",
           "ReportSubscriptionService"]
