"""报表查询公共设施。

提供：

- :class:`ReportRequest` —— 统一入参解析（时间区间 / 维度 / 颗粒度 / 筛选 / 排序 / 分页）
- :class:`Column`        —— 列元数据（前端表头、对齐、合计、冻结）
- :class:`Lookups`       —— 主数据名称字典（批量预热，避免 N+1）
- :class:`ReportContext` —— 报表构建上下文（租户、数据范围、分页、KPI/图表组装）
- :class:`ReportBuilder` —— 报表构建器协议
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Mapping, Protocol, Sequence

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.models.master import DefectItem, Employee, Process, Product, Warehouse
from app.models.org import Dept, Team, User
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport
from app.repositories.production_repo import COUNTED_STATUSES
from app.services.base import BaseService, dec

#: 工单「在制」状态（未完结、未取消）
OPEN_STATUSES = ("DRAFT", "PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
CLOSED_STATUSES = ("FINISHED", "RECEIVED")
GRANULARITIES = ("DAY", "WEEK", "MONTH")
MAX_PAGE_SIZE = 500


# --------------------------------------------------------------------------- 列
@dataclass(slots=True)
class Column:
    """表格列元数据（接口输出 camelCase）。"""

    key: str
    label: str
    type: str = "string"      # string | number | money | percent | date | datetime | tag | progress
    unit: str | None = None
    width: int | None = None
    align: str = "left"
    summable: bool = False
    fixed: bool = False
    tag: str | None = None

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "unit": self.unit,
            "width": self.width,
            "align": self.align,
            "summable": self.summable,
            "fixed": self.fixed,
            "tag": self.tag,
        }


# --------------------------------------------------------------------------- 入参
def _as_date(value: Any, default: dt.date) -> dt.date:
    if value in (None, ""):
        return default
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, "日期格式应为 YYYY-MM-DD") from exc


def as_ids(value: Any) -> list[int]:
    if value in (None, "", []):
        return []
    if isinstance(value, (list, tuple, set)):
        out: list[int] = []
        for item in value:
            out.extend(as_ids(item))
        return out
    if isinstance(value, str):
        return [int(part) for part in value.split(",") if part.strip().lstrip("-").isdigit()]
    try:
        return [int(value)]
    except (TypeError, ValueError):
        return []


def as_list(value: Any) -> list[str]:
    if value in (None, "", []):
        return []
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            out.extend(as_list(item))
        return out
    return [part.strip() for part in str(value).split(",") if part.strip()]


def as_bool(value: Any) -> bool:
    return str(value).lower() in {"1", "true", "yes", "y", "on"}


@dataclass(slots=True)
class ReportRequest:
    date_from: dt.date
    date_to: dt.date
    granularity: str = "DAY"
    dimensions: list[str] = field(default_factory=list)
    filters: dict[str, Any] = field(default_factory=dict)
    sort_field: str | None = None
    sort_dir: str = "asc"
    page: int = 1
    page_size: int = 50
    refresh: bool = False
    month: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    # ---- 常用筛选的归一化读取 -------------------------------------------
    @property
    def start(self) -> dt.datetime:
        return dt.datetime.combine(self.date_from, dt.time.min)

    @property
    def end(self) -> dt.datetime:
        """右开区间：``dateTo`` 当天 24:00。"""
        return dt.datetime.combine(self.date_to + dt.timedelta(days=1), dt.time.min)

    def get(self, key: str, default: Any = None) -> Any:
        return self.filters.get(key, default)

    def ids(self, key: str) -> list[int]:
        return as_ids(self.filters.get(key))

    def text(self, key: str) -> str | None:
        value = self.filters.get(key)
        if value in (None, ""):
            return None
        return str(value).strip() or None


def parse_request(params: Mapping[str, Any] | None) -> ReportRequest:
    params = dict(params or {})
    today = dt.date.today()
    raw_filters = params.get("filters")
    filters: dict[str, Any] = dict(raw_filters) if isinstance(raw_filters, Mapping) else {}
    # 兼容「筛选条件平铺在顶层」的调用方式（GET 查询串）
    for key in (
        "productId", "processId", "employeeId", "employeeIds", "teamIds", "warehouseIds",
        "statuses", "woNo", "woId", "productKeyword", "customerId", "keyword", "defectItemId",
    ):
        if key in params and key not in filters:
            filters[key] = params[key]

    date_from = _as_date(
        params.get("dateFrom") or params.get("startDate") or filters.get("dateFrom"),
        today.replace(day=1),
    )
    date_to = _as_date(
        params.get("dateTo") or params.get("endDate") or filters.get("dateTo"),
        today,
    )
    if date_to < date_from:
        raise AppError(ErrorCode.VALIDATION, "结束日期不能早于开始日期", detail={"field": "dateTo"})

    granularity = str(params.get("granularity") or "DAY").upper()
    if granularity not in GRANULARITIES:
        granularity = "DAY"

    dims = [d for d in as_list(params.get("dimensions") or params.get("dimension")) if d]
    if len(dims) > 3:
        raise AppError(ErrorCode.VALIDATION, "维度最多选择 3 个", detail={"field": "dimensions"})

    sort_raw = params.get("sort")
    sort_field: str | None = None
    sort_dir = "asc"
    if isinstance(sort_raw, Mapping):
        sort_field = str(sort_raw.get("field") or "") or None
        sort_dir = "desc" if str(sort_raw.get("direction") or "asc").lower() == "desc" else "asc"
    elif isinstance(sort_raw, str) and sort_raw:
        sort_field = sort_raw.lstrip("-+")
        sort_dir = "desc" if sort_raw.startswith("-") else "asc"
    if params.get("order") and str(params.get("order")).lower() == "desc":
        sort_dir = "desc"

    page = max(1, int(params.get("page") or 1))
    page_size = int(params.get("pageSize") or params.get("page_size") or 50)
    page_size = max(1, min(MAX_PAGE_SIZE, page_size))

    return ReportRequest(
        date_from=date_from,
        date_to=date_to,
        granularity=granularity,
        dimensions=dims,
        filters=filters,
        sort_field=sort_field,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
        refresh=as_bool(params.get("refresh")),
        month=str(params.get("month") or "") or None,
        raw=params,
    )


# --------------------------------------------------------------------------- 数值
def fnum(value: Any, digits: int = 4) -> float:
    """Decimal/None → float，去尾 0。"""
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return round(float(value), digits)
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return 0.0


def pct(numerator: Any, denominator: Any, digits: int = 1) -> float:
    """百分比 0~100，保留 1 位；分母 0 时返回 0。"""
    den = float(denominator or 0)
    if not den:
        return 0.0
    return round(float(numerator or 0) / den * 100, digits)


def safe_div(numerator: Any, denominator: Any, digits: int = 4) -> float:
    den = float(denominator or 0)
    if not den:
        return 0.0
    return round(float(numerator or 0) / den, digits)


def bucket_start(moment: dt.datetime | dt.date, granularity: str) -> dt.date:
    day = moment.date() if isinstance(moment, dt.datetime) else moment
    if granularity == "MONTH":
        return day.replace(day=1)
    if granularity == "WEEK":
        return day - dt.timedelta(days=day.weekday())
    return day


def bucket_label(moment: dt.datetime | dt.date, granularity: str) -> str:
    day = moment.date() if isinstance(moment, dt.datetime) else moment
    if granularity == "MONTH":
        return f"{day.year:04d}-{day.month:02d}"
    if granularity == "WEEK":
        iso = day.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    return day.isoformat()


def iter_buckets(date_from: dt.date, date_to: dt.date, granularity: str) -> list[dt.date]:
    """生成完整时间桶序列（补零用）。"""
    out: list[dt.date] = []
    cursor = bucket_start(date_from, granularity)
    last = bucket_start(date_to, granularity)
    step = 1
    while cursor <= last:
        out.append(cursor)
        if granularity == "MONTH":
            cursor = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        elif granularity == "WEEK":
            cursor += dt.timedelta(days=7 * step)
        else:
            cursor += dt.timedelta(days=step)
    return out


# --------------------------------------------------------------------------- 主数据字典
@dataclass(slots=True)
class Lookups:
    """主数据名称字典（一次批量查询，供行集拼接）。"""

    products: dict[int, dict] = field(default_factory=dict)
    processes: dict[int, str] = field(default_factory=dict)
    employees: dict[int, dict] = field(default_factory=dict)
    users: dict[int, dict] = field(default_factory=dict)
    depts: dict[int, str] = field(default_factory=dict)
    teams: dict[int, str] = field(default_factory=dict)
    warehouses: dict[int, str] = field(default_factory=dict)
    defect_items: dict[int, str] = field(default_factory=dict)

    @classmethod
    async def load(cls, session, tenant_id: int) -> "Lookups":
        inst = cls()
        for pid, code, name, spec, unit in (
            await session.execute(
                select(Product.id, Product.code, Product.name, Product.spec, Product.unit_name)
                .where(Product.tenant_id == tenant_id)
            )
        ).all():
            inst.products[pid] = {"code": code, "name": name, "spec": spec, "unit": unit}
        inst.processes = {
            pid: name
            for pid, name in (
                await session.execute(
                    select(Process.id, Process.name).where(Process.tenant_id == tenant_id)
                )
            ).all()
        }
        inst.employees = {
            eid: {
                "no": no, "name": name, "deptId": dept, "teamId": team,
                "userId": uid, "position": position,
            }
            for eid, no, name, dept, team, uid, position in (
                await session.execute(
                    select(Employee.id, Employee.employee_no, Employee.name, Employee.dept_id,
                           Employee.team_id, Employee.user_id, Employee.position)
                    .where(Employee.tenant_id == tenant_id)
                )
            ).all()
        }
        inst.users = {
            uid: {"name": name, "employeeId": emp, "deptId": dept}
            for uid, name, emp, dept in (
                await session.execute(
                    select(User.id, User.name, User.employee_id, User.dept_id)
                    .where(User.tenant_id == tenant_id)
                )
            ).all()
        }
        inst.depts = {
            did: name
            for did, name in (
                await session.execute(select(Dept.id, Dept.name).where(Dept.tenant_id == tenant_id))
            ).all()
        }
        inst.teams = {
            tid: name
            for tid, name in (
                await session.execute(select(Team.id, Team.name).where(Team.tenant_id == tenant_id))
            ).all()
        }
        inst.warehouses = {
            wid: f"{code} {name}"
            for wid, code, name in (
                await session.execute(
                    select(Warehouse.id, Warehouse.code, Warehouse.name)
                    .where(Warehouse.tenant_id == tenant_id)
                )
            ).all()
        }
        inst.defect_items = {
            did: name
            for did, name in (
                await session.execute(
                    select(DefectItem.id, DefectItem.name).where(DefectItem.tenant_id == tenant_id)
                )
            ).all()
        }
        return inst

    # ---- 便捷读取 --------------------------------------------------------
    def product_label(self, pid: int | None) -> str:
        item = self.products.get(int(pid or 0))
        return f"{item['name']}" if item else "-"

    def product_code(self, pid: int | None) -> str:
        item = self.products.get(int(pid or 0))
        return item["code"] if item else "-"

    def product_spec(self, pid: int | None) -> str:
        item = self.products.get(int(pid or 0))
        return (item["spec"] or "-") if item else "-"

    def employee_name(self, eid: int | None) -> str:
        item = self.employees.get(int(eid or 0))
        return item["name"] if item else "-"


# --------------------------------------------------------------------------- 构建器
class ReportBuilder(Protocol):
    """报表构建器：返回列定义与**全量**行集（分页由服务层统一裁剪）。"""

    code: str
    name: str
    group: str

    async def build(self, ctx: "ReportContext") -> Iterable[Any]:  # pragma: no cover - protocol
        ...


@dataclass(slots=True)
class ReportResult:
    columns: list[Column]
    rows: list[dict]
    kpis: list[dict] = field(default_factory=list)
    chart: dict | None = None
    summary: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)


class ReportContext(BaseService):
    """报表构建上下文。"""

    def __init__(self, session, request: ReportRequest, *, entity_name: str = "自定义报表") -> None:
        super().__init__(session)
        self.request = request
        self.entity_name = entity_name
        self._lookups: Lookups | None = None

    # ---- 主数据 ---------------------------------------------------------
    async def lookups(self) -> Lookups:
        if self._lookups is None:
            self._lookups = await Lookups.load(self.session, self.tenant_id)
        return self._lookups

    # ---- 数据范围 -------------------------------------------------------
    async def allowed_user_ids(self) -> list[int] | None:
        """按角色数据范围返回可见的「用户 ID」白名单；``None`` 表示不限制。"""
        scope = self.data_scope()
        if not scope:
            return None
        user_ids = [int(x) for x in (scope.get("userIds") or [])]
        dept_ids = [int(x) for x in (scope.get("deptIds") or [])]
        if dept_ids:
            rows = (
                await self.session.execute(
                    select(User.id).where(
                        User.tenant_id == self.tenant_id, User.dept_id.in_(dept_ids)
                    )
                )
            ).scalars().all()
            user_ids.extend(int(x) for x in rows)
        if self.user_id:
            user_ids.append(int(self.user_id))
        return sorted(set(user_ids)) or None

    async def allowed_dept_ids(self) -> list[int] | None:
        scope = self.data_scope()
        if not scope:
            return None
        return [int(x) for x in (scope.get("deptIds") or [])] or None

    # ---- 报工查询（报表口径统一入口） ------------------------------------
    def report_clause(self) -> list[Any]:
        req = self.request
        return [
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_deleted == 0,
            WorkReport.is_reverse == 0,
            WorkReport.approve_status.in_(COUNTED_STATUSES),
            WorkReport.end_at >= req.start,
            WorkReport.end_at < req.end,
        ]

    async def load_reports(self, clause: list[Any] | None = None) -> list[WorkReport]:
        stmt = select(WorkReport).where(*(clause or self.report_clause()))
        stmt = self._apply_report_filters(stmt)
        allowed = await self.allowed_user_ids()
        if allowed is not None:
            stmt = stmt.where(WorkReport.reporter_user_id.in_(allowed))
        stmt = stmt.order_by(WorkReport.end_at.asc(), WorkReport.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    def _apply_report_filters(self, stmt):
        req = self.request
        if pid := req.ids("productId"):
            stmt = stmt.where(WorkReport.product_id.in_(pid))
        if pid := req.ids("processId"):
            stmt = stmt.where(WorkReport.process_id.in_(pid))
        employee_ids = req.ids("employeeIds") or req.ids("employeeId")
        if employee_ids:
            stmt = stmt.where(WorkReport.reporter_id.in_(employee_ids))
        if wo_ids := req.ids("woId"):
            stmt = stmt.where(WorkReport.wo_id.in_(wo_ids))
        if wo_no := req.text("woNo"):
            stmt = stmt.where(WorkReport.wo_no.like(f"%{wo_no}%"))
        return stmt

    async def load_orders(self, clause: list[Any] | None = None) -> list[WorkOrder]:
        req = self.request
        base = clause or [
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
        ]
        stmt = select(WorkOrder).where(*base)
        statuses = as_list(req.get("statuses")) or as_list(req.get("status"))
        if statuses:
            if "DELAYED" in statuses:
                rest = [s for s in statuses if s != "DELAYED"]
                if rest:
                    stmt = stmt.where(WorkOrder.status.in_(rest))
            else:
                stmt = stmt.where(WorkOrder.status.in_(statuses))
        if pid := req.ids("productId"):
            stmt = stmt.where(WorkOrder.product_id.in_(pid))
        if cid := req.ids("customerId"):
            stmt = stmt.where(WorkOrder.customer_id.in_(cid))
        if wo_ids := req.ids("woId"):
            stmt = stmt.where(WorkOrder.id.in_(wo_ids))
        if wo_no := req.text("woNo"):
            stmt = stmt.where(WorkOrder.wo_no.like(f"%{wo_no}%"))
        if keyword := req.text("productKeyword"):
            stmt = stmt.where(
                (WorkOrder.product_name.like(f"%{keyword}%"))
                | (WorkOrder.product_code.like(f"%{keyword}%"))
                | (WorkOrder.product_spec.like(f"%{keyword}%"))
            )
        dept_ids = await self.allowed_dept_ids()
        if dept_ids:
            stmt = stmt.where(WorkOrder.dept_id.in_(dept_ids))
        stmt = stmt.order_by(WorkOrder.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def load_tasks(self, wo_ids: Sequence[int] | None = None) -> list[WorkOrderTask]:
        stmt = select(WorkOrderTask).where(
            WorkOrderTask.tenant_id == self.tenant_id,
            WorkOrderTask.is_deleted == 0,
        )
        if wo_ids is not None:
            stmt = stmt.where(WorkOrderTask.wo_id.in_(list(wo_ids) or [0]))
        stmt = stmt.order_by(WorkOrderTask.wo_id.asc(), WorkOrderTask.seq.asc())
        return list((await self.session.execute(stmt)).scalars().all())


def task_progress_pct(task: WorkOrderTask) -> float:
    plan = float(dec(task.plan_qty))
    good = float(dec(task.good_qty))
    if plan <= 0:
        return 100.0 if good > 0 else 0.0
    return round(min(100.0, good / plan * 100), 1)


def order_progress_pct(order: WorkOrder) -> float:
    plan = float(dec(order.plan_qty))
    good = float(dec(order.good_qty_total))
    if plan <= 0:
        return 100.0 if good > 0 else 0.0
    return round(min(100.0, good / plan * 100), 1)


def natural_offset(offset: int | None) -> int:
    return int(offset or 0)


__all__ = [
    "CLOSED_STATUSES",
    "Column",
    "GRANULARITIES",
    "Lookups",
    "MAX_PAGE_SIZE",
    "OPEN_STATUSES",
    "ReportBuilder",
    "ReportContext",
    "ReportRequest",
    "ReportResult",
    "as_bool",
    "as_ids",
    "as_list",
    "bucket_label",
    "bucket_start",
    "fnum",
    "iter_buckets",
    "order_progress_pct",
    "parse_request",
    "pct",
    "safe_div",
    "task_progress_pct",
]
