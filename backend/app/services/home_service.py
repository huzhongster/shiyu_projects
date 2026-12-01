"""首页驾驶舱聚合服务。

一次请求汇总跨域 KPI（生产 / 库存 / 采购 / 销售 / 质量 / 工资）、待办清单与产量趋势，
替代前端原先「4 个报表查询 + 客户端聚合」的做法。

口径约定
--------
1. 产量、不良、报工笔数一律走**计入报工**口径
   （``approve_status in ('NONE','APPROVED')`` 且 ``is_reverse = 0``，
   ``end_at ∈ [start, end)``），与 ``/reports/PROD_PROGRESS``、``/rs/RS-01`` 同源；
2. 工单张数（在制 / 延期 / 3 天内到期 / 平均进度）直接复用报表引擎
   ``PROD_PROGRESS`` 的 KPI，不重复实现延期判定，保证与 RS-01 完全一致；
3. **不使用** ``work_order.good_qty_total``（GAP-9：36 张多工序工单存的是末道工序值）；
4. 聚合查询全部只读；唯一的写操作是 ``record_todo_action``（待办处置台账），
   它也**不写审计日志**——台账自己就是审计，避免同一动作被记两遍。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Awaitable, Callable, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.andon import AndonCall
from app.models.master import Device
from app.models.purchase import PurchaseOrder, PurchaseOrderLine
from app.models.quality import DefectRecord, ReworkOrder
from app.models.sales import SalesOrder
from app.models.stock import InventoryAlert, StockOrder
from app.models.wage import WageDetail
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport
from app.repositories.andon_repo import OPEN_STATUSES
from app.repositories.production_repo import COUNTED_STATUSES
from app.services.base import BaseService, dec, get, parse_date, q2, q4, required
from app.services.quality_service import QualityService
from app.services.report_query import ReportQueryService
from app.services.stock_service import StockService
from app.services.wage_service import WageService

#: 首页缓存 TTL：略短于前端 30 秒轮询周期，保证每次刷新都能拿到新数字
CACHE_TTL_SECONDS = 20

#: 文档状态里仍在流转的采购/销售单（``DocStatus``）
DOC_OPEN = ("AUDITED", "PARTIALLY_EXECUTED")

#: 「在制工单」判定：``CLOSED_STATUSES`` 的补集，再排除已终止的分裂/合并单
WO_ACTIVE_EXCLUDED = ("FINISHED", "RECEIVED", "CANCELLED", "SPLIT", "MERGED")

#: 可被 ``overview`` 原样回显的 scope 键（其余显式区间一律归为 ``custom``）
KNOWN_SCOPES = ("today", "yesterday", "month", "delivery3", "batch")

#: 「近 3 天交付窗口」= 今天前 2 天 ~ 今天后 2 天（共 5 天）
DELIVERY_WINDOW_DAYS = 2

#: 「本批次周期」找不到在产工单时的兜底跨度
BATCH_FALLBACK_DAYS = 7

#: ``(tenant|endpoint|...) -> (expire_ts, payload)``
_CACHE: dict[str, tuple[float, dict]] = {}


def clear_cache() -> None:
    """清空首页聚合缓存（测试与 ``refresh=1`` 之外的手工排查用）。"""
    _CACHE.clear()


def _truthy(value: Any) -> bool:
    if value in (None, "", 0, "0", False, "false", "False"):
        return False
    return True


def _as_date(value: Any) -> dt.date:
    """把 ``datetime`` / ``date`` / ``str`` 统一成 ``date``（逾期天数计算用）。"""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


class HomeService(BaseService):
    """首页驾驶舱：总览 KPI、待办清单、产量趋势。"""

    ttl_seconds = CACHE_TTL_SECONDS

    # ---------------------------------------------------------------- 缓存
    async def _cached(
        self,
        key: str,
        params: Mapping[str, Any] | None,
        loader: Callable[[], Awaitable[dict]],
    ) -> dict:
        now = dt.datetime.now().timestamp()
        if not _truthy(get(params, "refresh")):
            cached = _CACHE.get(key)
            if cached and cached[0] > now:
                return {**cached[1], "cacheHit": True}
        payload = await loader()
        _CACHE[key] = (now + self.ttl_seconds, payload)
        return {**payload, "cacheHit": False}

    # ---------------------------------------------------------------- 区间
    @staticmethod
    def _range(params: Mapping[str, Any] | None) -> tuple[str, dt.date, dt.date]:
        """解析 ``scope`` 或显式 ``dateFrom``/``dateTo``。

        支持 ``today|yesterday|month|delivery3`` 四个可静态换算的键；
        ``batch`` 依赖在产工单开工时间，只能由 :meth:`time_scopes` 算出后
        以 ``dateFrom/dateTo`` 回传，因此这里只把它当作合法回显名。
        """
        today = dt.date.today()
        raw_from = get(params, "dateFrom")
        raw_to = get(params, "dateTo")
        scope = str(get(params, "scope") or "").strip().lower()

        if raw_from or raw_to:
            start_date = parse_date(raw_from) if raw_from else today.replace(day=1)
            end_date = parse_date(raw_to) if raw_to else today
            scope = scope if scope in KNOWN_SCOPES else "custom"
        elif scope == "yesterday":
            start_date = end_date = today - dt.timedelta(days=1)
        elif scope == "month":
            start_date, end_date = today.replace(day=1), today
        elif scope == "delivery3":
            start_date = today - dt.timedelta(days=DELIVERY_WINDOW_DAYS)
            end_date = today + dt.timedelta(days=DELIVERY_WINDOW_DAYS)
        else:
            scope = "today"
            start_date = end_date = today

        if end_date < start_date:
            raise AppError(ErrorCode.VALIDATION, "结束日期不能早于开始日期",
                           detail={"dateFrom": str(start_date), "dateTo": str(end_date)})
        return scope, start_date, end_date

    # ------------------------------------------------------- 时间快捷筛选
    async def time_scopes(self, params: Mapping[str, Any] | None = None) -> dict:
        """返回 5 个快捷时间区间 + 一条「AI 推荐」。

        推荐由**确定性规则**给出（不依赖大模型），这样理由可解释、可回归：
        有临期/超期工单 → 交付窗口；否则有在产工单 → 本批次周期；否则今天。
        """
        params = params or {}
        today = dt.date.today()
        key = f"{self.tenant_id}|scopes|{today}"
        return await self._cached(key, params, lambda: self._build_time_scopes(today))

    async def _build_time_scopes(self, today: dt.date) -> dict:
        engine = await ReportQueryService(self.session).query(
            "PROD_PROGRESS",
            {"dateFrom": today.isoformat(), "dateTo": today.isoformat(), "pageSize": 1},
        )
        kpi = {item.get("key"): item.get("value") for item in engine.get("kpis") or []}
        delayed = int(kpi.get("delayed") or 0)
        due_soon = int(kpi.get("dueSoon") or 0)
        running = await self._count(
            select(func.count(WorkOrder.id)).where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.is_deleted == 0,
                WorkOrder.status == "RUNNING",
            )
        )

        batch_start = await self._batch_start()
        if batch_start is None:
            batch_start = today - dt.timedelta(days=BATCH_FALLBACK_DAYS - 1)

        if delayed or due_soon:
            recommended = "delivery3"
            parts = []
            if due_soon:
                parts.append(f"{due_soon} 张工单 3 天内到期")
            if delayed:
                parts.append(f"{delayed} 张已超期")
            reason = "，".join(parts) + "，先盯交付窗口"
        elif running:
            recommended = "batch"
            reason = f"{running} 张工单在产，按本批次周期复盘更完整"
        else:
            recommended = "today"
            reason = "当前没有临期或在产工单，按今天汇总即可"

        def item(key: str, label: str, start_date: dt.date, end_date: dt.date,
                 hint: str, badge: int | None = None, badge_label: str | None = None) -> dict:
            return {
                "key": key,
                "label": label,
                "dateFrom": start_date.isoformat(),
                "dateTo": end_date.isoformat(),
                "hint": hint,
                "badge": badge,
                "badgeLabel": badge_label,
                "recommended": key == recommended,
            }

        items = [
            item("today", "今天", today, today, "当日产出与报工"),
            item("yesterday", "昨天", today - dt.timedelta(days=1),
                 today - dt.timedelta(days=1), "昨日产出与报工"),
            item("delivery3", "近 3 天交付",
                 today - dt.timedelta(days=DELIVERY_WINDOW_DAYS),
                 today + dt.timedelta(days=DELIVERY_WINDOW_DAYS),
                 "前后各 2 天的交付窗口",
                 due_soon or None, f"{due_soon} 张临期" if due_soon else None),
            item("batch", "本批次周期", batch_start, today, "在产批次开工至今",
                 running or None, f"{running} 张在产" if running else None),
            item("month", "本月", today.replace(day=1), today, "本月累计"),
        ]
        return {
            "asOf": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "recommended": recommended,
            "reason": reason,
            "items": items,
        }

    async def _batch_start(self) -> dt.date | None:
        """在产工单最早开工日（实际开工优先，其次计划开工）。"""
        stmt = select(
            func.min(func.coalesce(WorkOrder.actual_start_at, WorkOrder.plan_start_at))
        ).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.status == "RUNNING",
        )
        value = (await self.session.execute(stmt)).scalar()
        if value in (None, ""):
            return None
        try:
            return _as_date(value)
        except (TypeError, ValueError):
            return None

    # ---------------------------------------------------------------- 总览
    async def overview(self, params: Mapping[str, Any] | None = None) -> dict:
        """首页全部 KPI 卡片（一次取回，不返回明细行）。"""
        params = params or {}
        scope, start_date, end_date = self._range(params)
        key = f"{self.tenant_id}|overview|{scope}|{start_date}|{end_date}"
        return await self._cached(
            key, params, lambda: self._build_overview(scope, start_date, end_date)
        )

    async def _build_overview(self, scope: str, start_date: dt.date, end_date: dt.date) -> dict:
        today = dt.date.today()
        period = await self._report_totals(start_date, end_date)
        today_totals = await self._report_totals(today, today)
        yesterday_totals = await self._report_totals(
            today - dt.timedelta(days=1), today - dt.timedelta(days=1)
        )
        production = await self._production(scope, start_date, end_date, period,
                                            today_totals, yesterday_totals)
        inventory = await self._inventory()
        purchase = await self._purchase(today)
        sales = await self._sales(today)
        quality = await self._quality(period)
        wage = await self._wage()
        andon = await self._andon()
        return {
            "asOf": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "scope": {"key": scope, "dateFrom": start_date.isoformat(),
                      "dateTo": end_date.isoformat()},
            "production": production,
            "inventory": inventory,
            "purchase": purchase,
            "sales": sales,
            "quality": quality,
            "wage": wage,
            "andon": andon,
        }

    # ------------------------------------------------------------ 生产块
    async def _production(
        self,
        scope: str,
        start_date: dt.date,
        end_date: dt.date,
        period: dict,
        today_totals: dict,
        yesterday_totals: dict,
    ) -> dict:
        engine = await ReportQueryService(self.session).query(
            "PROD_PROGRESS",
            {
                "dateFrom": start_date.isoformat(),
                "dateTo": end_date.isoformat(),
                "pageSize": 1,
            },
        )
        kpi = {item.get("key"): item.get("value") for item in engine.get("kpis") or []}
        summary = engine.get("summary") or {}
        running = await self._count(
            select(func.count(WorkOrder.id)).where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.is_deleted == 0,
                WorkOrder.status == "RUNNING",
            )
        )
        spark = await self._spark(7)
        # 月初打开首页时「本月/今日」往往还是 0，近 7 日汇总是更稳定的头条数字
        last7_good = round(sum(row["goodQty"] for row in spark), 4)
        last7_defect = round(sum(row["defectQty"] for row in spark), 4)
        last7_total = last7_good + last7_defect
        return {
            "woOpen": int(kpi.get("wipOrders") or 0),
            "woRunning": running,
            "woDelayed": int(kpi.get("delayed") or 0),
            "woDueSoon": int(kpi.get("dueSoon") or 0),
            "avgProgress": round(float(kpi.get("avgProgress") or 0), 1),
            "planQty": round(float(summary.get("planQty") or 0), 4),
            # 区间口径（计入报工）
            "goodQty": period["goodQty"],
            "defectQty": period["defectQty"],
            "defectRate": period["defectRate"],
            "reportCount": period["reportCount"],
            # 当日口径（固定为「今天」，不随 scope 变化）
            "todayGoodQty": today_totals["goodQty"],
            "todayDefectQty": today_totals["defectQty"],
            "todayDefectRate": today_totals["defectRate"],
            "todayReportCount": today_totals["reportCount"],
            "yesterdayGoodQty": yesterday_totals["goodQty"],
            # 近 7 日口径（含今天，不随 scope 变化）
            "last7GoodQty": last7_good,
            "last7DefectQty": last7_defect,
            "last7DefectRate": round(last7_defect / last7_total * 100, 2) if last7_total else 0.0,
            "last7ReportCount": sum(row["reportCount"] for row in spark),
            "spark": spark,
        }

    async def _report_totals(self, start_date: dt.date, end_date: dt.date) -> dict:
        """区间内的良品 / 不良 / 报工笔数（计入报工口径）。"""
        row = (
            await self.session.execute(
                select(
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                    func.count(WorkReport.id),
                ).where(*self._report_clause(start_date, end_date))
            )
        ).one()
        good = dec(row[0])
        defect = dec(row[1])
        total = good + defect
        return {
            "goodQty": float(q4(good)),
            "defectQty": float(q4(defect)),
            "reportCount": int(row[2] or 0),
            "defectRate": round(float(defect / total * 100), 2) if total else 0.0,
        }

    def _report_clause(self, start_date: dt.date, end_date: dt.date) -> list[Any]:
        start = dt.datetime.combine(start_date, dt.time.min)
        end = dt.datetime.combine(end_date + dt.timedelta(days=1), dt.time.min)
        return [
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_deleted == 0,
            WorkReport.is_reverse == 0,
            WorkReport.approve_status.in_(COUNTED_STATUSES),
            WorkReport.end_at >= start,
            WorkReport.end_at < end,
        ]

    async def _spark(self, days: int) -> list[dict]:
        """近 N 日良品 / 不良日序列（缺日补 0），供 KPI 卡迷你走势使用。"""
        today = dt.date.today()
        start_date = today - dt.timedelta(days=days - 1)
        column = func.date(WorkReport.end_at)
        rows = (
            await self.session.execute(
                select(
                    column.label("day"),
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                    func.count(WorkReport.id),
                )
                .where(*self._report_clause(start_date, today))
                .group_by(column)
            )
        ).all()
        bucket = {
            str(day)[:10]: (float(q4(good)), float(q4(defect)), int(reports or 0))
            for day, good, defect, reports in rows
        }
        out: list[dict] = []
        for index in range(days):
            day = (start_date + dt.timedelta(days=index)).isoformat()
            good, defect, reports = bucket.get(day, (0.0, 0.0, 0))
            out.append({"date": day, "goodQty": good, "defectQty": defect,
                        "reportCount": reports})
        return out

    # ------------------------------------------------------------ 库存块
    async def _inventory(self) -> dict:
        summary = await StockService(self.session).overview({})
        data = {
            key: summary.get(key)
            for key in ("skuCount", "zeroSkuCount", "belowSafetyCount",
                        "openAlertCount", "warehouseCount")
        }
        # 数量/金额在 ``StockService`` 里是 Decimal 序列化成字符串，首页要直接参与计算
        for key in ("totalQty", "totalAmount", "todayInQty", "todayOutQty"):
            data[key] = float(dec(summary.get(key)))
        data["totalAmount"] = round(data["totalAmount"], 2)
        return data

    # ------------------------------------------------------------ 安灯块
    async def _andon(self) -> dict:
        """安灯（MF-055~059）实时态：未闭环、超响应、停线与 5M1E 分布。

        这是 AI 简报里「今天最该先处理什么」的第一手依据：一条停线安灯
        压过十张待审批报工，所以这一块单独出数，不复用质量指标。
        """
        now = dt.datetime.now()
        open_clause = [
            AndonCall.tenant_id == self.tenant_id,
            AndonCall.is_deleted == 0,
            AndonCall.status.in_(OPEN_STATUSES),
        ]
        open_total = await self._count(select(func.count(AndonCall.id)).where(*open_clause))
        unacked = await self._count(
            select(func.count(AndonCall.id)).where(*open_clause, AndonCall.acked_at.is_(None))
        )
        overdue_response = await self._count(
            select(func.count(AndonCall.id)).where(
                *open_clause,
                AndonCall.acked_at.is_(None),
                AndonCall.response_due_at.is_not(None),
                AndonCall.response_due_at < now,
            )
        )
        line_stop = await self._count(
            select(func.count(AndonCall.id)).where(*open_clause, AndonCall.is_line_stop == 1)
        )
        unassigned = await self._count(
            select(func.count(AndonCall.id)).where(*open_clause, AndonCall.assignee_id.is_(None))
        )
        groups = (
            await self.session.execute(
                select(AndonCall.category_5m1e, func.count(AndonCall.id))
                .where(*open_clause)
                .group_by(AndonCall.category_5m1e)
            )
        ).all()
        by_category = {
            str(key or "UNKNOWN"): int(count or 0) for key, count in groups
        }
        return {
            "open": open_total,
            "unacked": unacked,
            "overdueResponse": overdue_response,
            "lineStop": line_stop,
            "unassigned": unassigned,
            "byCategory5m1e": by_category,
        }

    # ------------------------------------------------------------ 采购块
    async def _purchase(self, today: dt.date) -> dict:
        head = (
            await self.session.execute(
                select(
                    func.count(PurchaseOrder.id),
                    func.coalesce(
                        func.sum(PurchaseOrder.total_qty - PurchaseOrder.received_qty), 0
                    ),
                    func.coalesce(func.sum(PurchaseOrder.total_amount), 0),
                ).where(*self._doc_clause(PurchaseOrder, DOC_OPEN))
            )
        ).one()
        overdue = await self._count(
            select(func.count(PurchaseOrderLine.id))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.tenant_id == self.tenant_id,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.in_(DOC_OPEN),
                PurchaseOrderLine.expect_date.is_not(None),
                PurchaseOrderLine.expect_date < today,
                PurchaseOrderLine.qty
                - PurchaseOrderLine.received_qty
                - PurchaseOrderLine.closed_qty > 0,
            )
        )
        return {
            "openOrders": int(head[0] or 0),
            "pendingQty": float(q4(head[1])),
            "amount": round(float(q2(head[2])), 2),
            "overdueLines": overdue,
        }

    # ------------------------------------------------------------ 销售块
    async def _sales(self, today: dt.date) -> dict:
        head = (
            await self.session.execute(
                select(
                    func.count(SalesOrder.id),
                    func.coalesce(func.sum(SalesOrder.total_qty - SalesOrder.shipped_qty), 0),
                    func.coalesce(func.sum(SalesOrder.total_amount), 0),
                ).where(*self._doc_clause(SalesOrder, DOC_OPEN))
            )
        ).one()
        overdue = await self._count(
            select(func.count(SalesOrder.id)).where(
                *self._doc_clause(SalesOrder, DOC_OPEN),
                SalesOrder.delivery_date.is_not(None),
                SalesOrder.delivery_date < today,
            )
        )
        return {
            "openOrders": int(head[0] or 0),
            "pendingQty": float(q4(head[1])),
            "amount": round(float(q2(head[2])), 2),
            "overdue": overdue,
        }

    # ------------------------------------------------------------ 质量块
    async def _quality(self, period: dict) -> dict:
        stats = await QualityService(self.session).defect_stats({})
        top = (stats.get("list") or [{}])[0]
        open_defects = await self._count(
            select(func.count(DefectRecord.id)).where(
                DefectRecord.tenant_id == self.tenant_id,
                DefectRecord.is_deleted == 0,
                DefectRecord.status.in_(("OPEN", "HANDLING")),
            )
        )
        rework_open = await self._count(
            select(func.count(ReworkOrder.id)).where(
                ReworkOrder.tenant_id == self.tenant_id,
                ReworkOrder.is_deleted == 0,
                ReworkOrder.status.in_(("PENDING", "IN_PROGRESS")),
            )
        )
        return {
            "defectQty": period["defectQty"],
            "defectRate": period["defectRate"],
            "topItem": top.get("name") or "",
            "topItemQty": round(float(top.get("qty") or 0), 4),
            "openDefects": open_defects,
            "reworkOpen": rework_open,
        }

    # ------------------------------------------------------------ 工资块
    async def _wage(self) -> dict:
        """本月应付工资；若本月尚未生成明细，回退到最近一个有数据的期间。

        月初打开首页时本月必然为空，直接显示 0 会让人以为工资丢了，
        因此带上 ``isCurrentPeriod`` 让前端把标签改成「上月」口径。
        """
        month = dt.date.today().strftime("%Y-%m")
        summary = await WageService(self.session).summary({})
        is_current = int(summary.get("count") or 0) > 0
        if not is_current:
            latest = (
                await self.session.execute(
                    select(func.max(WageDetail.period_month)).where(
                        WageDetail.tenant_id == self.tenant_id,
                        WageDetail.is_deleted == 0,
                    )
                )
            ).scalar()
            if latest:
                month = str(latest)
                summary = await WageService(self.session).summary({"month": month})
        return {
            "periodMonth": month,
            "isCurrentPeriod": is_current,
            "payableAmount": round(float(summary.get("totalAmount") or 0), 2),
            "employeeCount": int(summary.get("count") or 0),
            "locked": bool(summary.get("locked")),
        }

    # ---------------------------------------------------------------- 待办
    async def todos(self, params: Mapping[str, Any] | None = None) -> dict:
        """首页待办清单：只返回 ``count > 0`` 的项，每项自带深链。"""
        key = f"{self.tenant_id}|todos"
        return await self._cached(key, params, self._build_todos)

    async def _build_todos(self) -> dict:
        today = dt.date.today()
        day_start = dt.datetime.combine(today, dt.time.min)
        due_end = dt.datetime.combine(today + dt.timedelta(days=4), dt.time.min)

        pending_reports = await self._count(
            select(func.count(WorkReport.id)).where(
                WorkReport.tenant_id == self.tenant_id,
                WorkReport.is_deleted == 0,
                WorkReport.is_reverse == 0,
                WorkReport.approve_status == "PENDING",
            )
        )
        pending_tasks = await self._count(
            select(func.count(WorkOrderTask.id)).where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.is_deleted == 0,
                WorkOrderTask.status.in_(("PENDING", "READY")),
            )
        )
        active_wo = [
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.status.notin_(WO_ACTIVE_EXCLUDED),
            WorkOrder.plan_end_at.is_not(None),
        ]
        overdue_wo = await self._count(
            select(func.count(WorkOrder.id)).where(*active_wo, WorkOrder.plan_end_at < day_start)
        )
        due_soon_wo = await self._count(
            select(func.count(WorkOrder.id)).where(
                *active_wo,
                WorkOrder.plan_end_at >= day_start,
                WorkOrder.plan_end_at < due_end,
            )
        )
        pending_docs = 0
        for model in (PurchaseOrder, SalesOrder, StockOrder):
            pending_docs += await self._count(
                select(func.count(model.id)).where(
                    model.tenant_id == self.tenant_id,
                    model.is_deleted == 0,
                    model.status == "PENDING_AUDIT",
                )
            )
        overdue_po = await self._count(
            select(func.count(PurchaseOrderLine.id))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.tenant_id == self.tenant_id,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.in_(DOC_OPEN),
                PurchaseOrderLine.expect_date.is_not(None),
                PurchaseOrderLine.expect_date < today,
                PurchaseOrderLine.qty
                - PurchaseOrderLine.received_qty
                - PurchaseOrderLine.closed_qty > 0,
            )
        )
        overdue_so = await self._count(
            select(func.count(SalesOrder.id)).where(
                *self._doc_clause(SalesOrder, DOC_OPEN),
                SalesOrder.delivery_date.is_not(None),
                SalesOrder.delivery_date < today,
            )
        )
        open_alerts = await self._count(
            select(func.count(InventoryAlert.id)).where(
                InventoryAlert.tenant_id == self.tenant_id,
                InventoryAlert.status == "OPEN",
            )
        )
        open_defects = await self._count(
            select(func.count(DefectRecord.id)).where(
                DefectRecord.tenant_id == self.tenant_id,
                DefectRecord.is_deleted == 0,
                DefectRecord.status.in_(("OPEN", "HANDLING")),
            )
        )
        open_reworks = await self._count(
            select(func.count(ReworkOrder.id)).where(
                ReworkOrder.tenant_id == self.tenant_id,
                ReworkOrder.is_deleted == 0,
                ReworkOrder.status.in_(("PENDING", "IN_PROGRESS")),
            )
        )
        device_due = await self._count(
            select(func.count(Device.id)).where(
                Device.tenant_id == self.tenant_id,
                Device.is_deleted == 0,
                Device.next_maintenance_date.is_not(None),
                Device.next_maintenance_date <= today,
                Device.status != "DISABLED",
            )
        )
        andon_overdue = await self._count(
            select(func.count(AndonCall.id)).where(
                AndonCall.tenant_id == self.tenant_id,
                AndonCall.is_deleted == 0,
                AndonCall.status.in_(OPEN_STATUSES),
                AndonCall.acked_at.is_(None),
                AndonCall.response_due_at.is_not(None),
                AndonCall.response_due_at < dt.datetime.now(),
            )
        )

        items = [
            self._todo("approval", "待审批报工", pending_reports, "warn",
                       "/rpt/RPT-01", "提交后需审批才计入产量与工资"),
            self._todo("dispatch", "待派工任务", pending_tasks, "info",
                       "/wo/WO-05", "PENDING / READY 状态的工序任务"),
            self._todo("overdueWo", "逾期未完工工单", overdue_wo, "danger",
                       "/rs/RS-01", "计划完工已过但仍未结案"),
            self._todo("dueSoonWo", "3 天内到期工单", due_soon_wo, "warn",
                       "/rs/RS-01", "含今天，不含已逾期"),
            self._todo("pendingAudit", "待审核单据", pending_docs, "warn",
                       "/pur/PUR-01", "采购 / 销售 / 库存单据处于待审核"),
            self._todo("overduePurchase", "逾期采购行", overdue_po, "danger",
                       "/pur/PUR-06", "交期已过且仍有未收货数量"),
            self._todo("overdueDelivery", "逾期未发货订单", overdue_so, "danger",
                       "/sal/SAL-03", "交货日期已过、仍有未发货数量"),
            self._todo("stockAlert", "库存预警", open_alerts, "warn",
                       "/inv/INV-10", "低于安全库存或呆滞未处理"),
            self._todo("defect", "待处理不良", open_defects, "warn",
                       "/qc/QC-01", "OPEN / HANDLING 状态的不良记录"),
            self._todo("rework", "未完成返工", open_reworks, "info",
                       "/qc/QC-02", "PENDING / IN_PROGRESS 状态的返工单"),
            self._todo("device", "设备保养到期", device_due, "info",
                       "/qc/EQ-02", "下次保养日期已到或已过"),
            self._todo("andon", "安灯超时未响应", andon_overdue, "danger",
                       "/mf/MF-03", "OPEN/ACK 且已过响应时限、仍无人接单"),
        ]
        visible = [item for item in items if item["count"] > 0]
        await self._enrich_todos(visible, today)
        visible.sort(key=lambda item: (-int(item.get("priority") or 0), item["key"]))
        return {
            "asOf": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "kinds": len(visible),
            "total": sum(item["count"] for item in visible),
            "items": visible,
        }

    # ------------------------------------------------------ 待办优先级（P0）
    #: 待办等级 → 基础分。``danger`` 起手就压过任何数量的 ``warn``，
    #: 保证「逾期」类永远排在「待审批」前面 —— 这是业务共识，不是调参结果。
    TODO_BASE_PRIORITY = {"danger": 62, "warn": 40, "info": 20}

    #: 各待办的处置时限（小时）。逾期类当天不处理就会放大损失，给最短。
    TODO_SLA_HOURS = {
        "andon": 1,
        "overdueWo": 4,
        "overduePurchase": 8,
        "overdueDelivery": 8,
        "dueSoonWo": 24,
        "stockAlert": 24,
        "defect": 24,
        "approval": 12,
        "dispatch": 12,
        "pendingAudit": 24,
        "rework": 48,
        "device": 48,
    }

    async def _enrich_todos(self, items: list[dict], today: dt.date) -> None:
        """就地补充 ``priority`` / ``overdueDays`` / ``slaDueAt`` / ``estDelayRisk`` /
        ``recommendAssignee``（P0 需求条目）。

        * ``priority`` 是 **确定性公式**：等级基础分 + 条数饱和加成 + 逾期天数加成，
          上限 100。之所以不用大模型，是因为排序结果必须可解释、可单测；
        * ``estDelayRisk`` 是 0~1 的经验值（不是概率），只用来决定红色深浅；
        * ``recommendAssignee`` 取该待办历史上最常处置它的人（来自 ``todo_action_log``），
          没有历史时留空，前端回落到「一键派单」的默认选人。
        """
        overdue_days = await self._overdue_days(today)
        history = await self._assignee_history()
        now = dt.datetime.now()
        for item in items:
            key = str(item["key"])
            days = int(overdue_days.get(key, 0))
            base = self.TODO_BASE_PRIORITY.get(str(item.get("level")), 20)
            count = int(item["count"])
            # 饱和加成：1 条 ≈ 4 分，永远不会因为条数无限膨胀
            count_boost = min(25, int(25 * count / (count + 5)))
            priority = base + count_boost + min(15, days * 3)
            item["priority"] = max(0, min(100, priority))
            item["overdueDays"] = days
            item["slaDueAt"] = (
                now + dt.timedelta(hours=self.TODO_SLA_HOURS.get(key, 24))
            ).isoformat(sep=" ", timespec="seconds")
            item["estDelayRisk"] = round(
                min(0.95, count / (count + 5) + (0.1 if days else 0.0)), 2
            )
            item["recommendAssignee"] = history.get(key)
            item["recommendReason"] = (
                "历史上多由该同事处置" if history.get(key) else "暂无处置历史，需人工指定"
            )

    async def _overdue_days(self, today: dt.date) -> dict[str, int]:
        """各逾期类待办的「最早一条逾期了几天」，用于优先级与文案。"""
        day_start = dt.datetime.combine(today, dt.time.min)
        out: dict[str, int] = {}
        active_wo = [
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.status.notin_(WO_ACTIVE_EXCLUDED),
            WorkOrder.plan_end_at.is_not(None),
            WorkOrder.plan_end_at < day_start,
        ]
        oldest = (await self.session.execute(
            select(func.min(WorkOrder.plan_end_at)).where(*active_wo)
        )).scalar()
        if oldest:
            out["overdueWo"] = max(0, (today - _as_date(oldest)).days)

        oldest = (await self.session.execute(
            select(func.min(PurchaseOrderLine.expect_date))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.tenant_id == self.tenant_id,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.in_(DOC_OPEN),
                PurchaseOrderLine.expect_date.is_not(None),
                PurchaseOrderLine.expect_date < today,
                PurchaseOrderLine.qty
                - PurchaseOrderLine.received_qty
                - PurchaseOrderLine.closed_qty > 0,
            )
        )).scalar()
        if oldest:
            out["overduePurchase"] = max(0, (today - _as_date(oldest)).days)

        oldest = (await self.session.execute(
            select(func.min(SalesOrder.delivery_date)).where(
                *self._doc_clause(SalesOrder, DOC_OPEN),
                SalesOrder.delivery_date.is_not(None),
                SalesOrder.delivery_date < today,
            )
        )).scalar()
        if oldest:
            out["overdueDelivery"] = max(0, (today - _as_date(oldest)).days)

        oldest = (await self.session.execute(
            select(func.min(Device.next_maintenance_date)).where(
                Device.tenant_id == self.tenant_id,
                Device.is_deleted == 0,
                Device.next_maintenance_date.is_not(None),
                Device.next_maintenance_date <= today,
                Device.status != "DISABLED",
            )
        )).scalar()
        if oldest:
            out["device"] = max(0, (today - _as_date(oldest)).days)
        return out

    async def _assignee_history(self) -> dict[str, str]:
        """每个待办历史上处置最多的人（``todo_action_log`` 里数出来的，不调 LLM）。"""
        from app.models.ai import TodoActionLog

        try:
            rows = (
                await self.session.execute(
                    select(
                        TodoActionLog.todo_key,
                        TodoActionLog.operator_name,
                        func.count(TodoActionLog.id).label("hits"),
                    )
                    .where(
                        TodoActionLog.tenant_id == self.tenant_id,
                        TodoActionLog.operator_name.is_not(None),
                    )
                    .group_by(TodoActionLog.todo_key, TodoActionLog.operator_name)
                    .order_by(func.count(TodoActionLog.id).desc())
                )
            ).all()
        except Exception:  # noqa: BLE001 - 台账表未迁移时降级为空
            return {}
        out: dict[str, str] = {}
        for key, name, _hits in rows:
            out.setdefault(str(key), str(name))
        return out

    # ------------------------------------------------------ 待办处置台账（P0）
    async def todo_logs(self, params: Mapping[str, Any] | None = None) -> dict:
        """处置台账：按时间倒序，支持 ``todoKey`` / ``limit`` 过滤。"""
        from app.models.ai import TodoActionLog

        params = params or {}
        limit = get(params, "limit")
        try:
            limit = int(limit) if limit not in (None, "") else 50
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 200))
        stmt = select(TodoActionLog).where(TodoActionLog.tenant_id == self.tenant_id)
        todo_key = get(params, "todoKey")
        if todo_key:
            stmt = stmt.where(TodoActionLog.todo_key == str(todo_key))
        stmt = stmt.order_by(TodoActionLog.id.desc()).limit(limit)
        try:
            rows = (await self.session.execute(stmt)).scalars().all()
        except Exception:  # noqa: BLE001
            return {"items": [], "total": 0}
        items = [
            {
                "id": row.id,
                "todoKey": row.todo_key,
                "todoRef": row.todo_ref,
                "action": row.action,
                "operatorId": row.operator_id,
                "operatorName": row.operator_name,
                "note": row.note,
                "createdAt": row.created_at.isoformat(sep=" ", timespec="seconds")
                if row.created_at
                else None,
            }
            for row in rows
        ]
        return {"items": items, "total": len(items)}

    @transactional
    async def record_todo_action(self, payload: Mapping[str, Any]) -> dict:
        """写一条处置台账（已阅 / 已派单 / 已完成），随后清掉首页与简报缓存。"""
        from app.models.ai import TodoActionLog

        todo_key = str(required(payload, "todoKey", "待办标识"))
        action = str(get(payload, "action") or "ACK").upper()
        if action not in ("ACK", "DISPATCH", "DONE", "IGNORE"):
            raise AppError(
                ErrorCode.VALIDATION,
                "action 只能是 ACK / DISPATCH / DONE / IGNORE",
                detail={"field": "action"},
            )
        row = TodoActionLog(
            tenant_id=self.tenant_id,
            todo_key=todo_key,
            todo_ref=(str(get(payload, "todoRef")) if get(payload, "todoRef") else None),
            action=action,
            operator_id=self.user_id,
            operator_name=str(get(payload, "operatorName") or "") or None,
            note=(str(get(payload, "note"))[:255] if get(payload, "note") else None),
        )
        self.session.add(row)
        await self.session.flush()
        clear_cache()
        return {"id": row.id, "todoKey": todo_key, "action": action}

    # ---------------------------------------------------------------- 趋势
    async def trends(self, params: Mapping[str, Any] | None = None) -> dict:
        """产量趋势：薄封装 ``OUTPUT_STATS``（时间维度），返回可直接喂图表的序列。

        传 ``dateFrom/dateTo`` 时按显式区间统计（与首页快捷时间联动的关键），
        否则沿用「近 ``days`` 天」的旧口径。
        """
        params = params or {}
        granularity = str(get(params, "granularity") or "DAY").upper()
        if granularity not in ("DAY", "WEEK", "MONTH"):
            granularity = "DAY"

        raw_from = get(params, "dateFrom")
        raw_to = get(params, "dateTo")
        today = dt.date.today()
        if raw_from or raw_to:
            start_date = parse_date(raw_from) if raw_from else today - dt.timedelta(days=29)
            end_date = parse_date(raw_to) if raw_to else today
            if end_date < start_date:
                raise AppError(ErrorCode.VALIDATION, "结束日期不能早于开始日期",
                               detail={"dateFrom": str(start_date), "dateTo": str(end_date)})
            days = (end_date - start_date).days + 1
        else:
            days = get(params, "days")
            try:
                days = int(days) if days not in (None, "") else 30
            except (TypeError, ValueError):
                days = 30
            days = max(7, min(days, 90))
            start_date = today - dt.timedelta(days=days - 1)
            end_date = today

        key = f"{self.tenant_id}|trends|{start_date}|{end_date}|{granularity}"
        return await self._cached(
            key, params, lambda: self._build_trends(start_date, end_date, days, granularity)
        )

    async def _build_trends(
        self, start_date: dt.date, end_date: dt.date, days: int, granularity: str
    ) -> dict:
        payload = await ReportQueryService(self.session).query(
            "OUTPUT_STATS",
            {
                "dateFrom": start_date.isoformat(),
                "dateTo": end_date.isoformat(),
                "dimensions": ["time"],
                "granularity": granularity,
                "pageSize": 500,
            },
        )
        chart = payload.get("chart") or {}
        return {
            "asOf": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "days": days,
            "granularity": granularity,
            "dateFrom": start_date.isoformat(),
            "dateTo": end_date.isoformat(),
            "categories": list(chart.get("categories") or []),
            "series": list(chart.get("series") or []),
            "kpis": list(payload.get("kpis") or []),
            "summary": payload.get("summary") or {},
        }

    # ---------------------------------------------------------------- 工具
    async def _count(self, stmt) -> int:
        value = (await self.session.execute(stmt)).scalar()
        return int(value or 0)

    def _doc_clause(self, model, statuses: tuple[str, ...]) -> list[Any]:
        return [
            model.tenant_id == self.tenant_id,
            model.is_deleted == 0,
            model.status.in_(statuses),
        ]

    @staticmethod
    def _todo(key: str, label: str, count: int, level: str, link: str, hint: str) -> dict:
        return {
            "key": key,
            "label": label,
            "count": int(count),
            "level": level,
            "link": link,
            "hint": hint,
        }


__all__ = ["HomeService", "CACHE_TTL_SECONDS", "clear_cache"]
