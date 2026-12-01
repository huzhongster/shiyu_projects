"""只读取数：生产 / 质量 / 库存的基础事实。

所有函数返回**已脱敏、已裁剪**的 dict / list[dict]，字段名统一 camelCase，
直接可以进提示词或 SSE 帧。原则：

* 单次调用最多返回 50 行，避免把大表塞进上下文；
* 金额、工资、成本一律不返回（Agent 不碰钱）；
* 取不到数据返回空集合 + ``note``，**不抛异常** —— 工具挂了不能连带
  Agent 整体失败，模型看到空数据还能继续推理。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import now
from app.models.master import Device, Employee, Process
from app.models.quality import DefectRecord
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport

#: 视为「还在生产线上」的工单状态（对齐 app.core.constants.WorkOrderStatus）
WO_ACTIVE = ("DRAFT", "RUNNING")
#: 视为「任务已结束」的状态（对齐 app.core.constants.TaskStatus）
TASK_DONE = ("DONE", "SKIPPED")
#: 视为「任务已开工或即将开工」
TASK_STARTED = ("DISPATCHED", "RUNNING", "DONE", "SKIPPED")

MAX_ROWS = 50


def _rows(result: Any) -> list[Any]:
    return list(result.scalars().all()) if hasattr(result, "scalars") else list(result)


def _days_ago(days: int) -> dt.datetime:
    return now() - dt.timedelta(days=max(0, int(days)))


class AgentFacts:
    """绑定一个会话与租户的只读取数器。"""

    def __init__(self, session: AsyncSession, tenant_id: int) -> None:
        self.session = session
        self.tenant_id = int(tenant_id)

    # ------------------------------------------------------------ 首页口径
    async def todo_signals(self) -> dict:
        """复用首页待办，保证 Agent 与首页看到的是同一个数字。"""
        from app.services.home_service import HomeService

        try:
            data = await HomeService(self.session).todos()
        except Exception as exc:  # noqa: BLE001 - 降级不抛
            return {"items": [], "total": 0, "note": f"待办取数失败：{exc}"}
        items = [
            {
                "key": row.get("key"),
                "label": row.get("label"),
                "count": row.get("count"),
                "level": row.get("level"),
                "link": row.get("link"),
                "hint": row.get("hint"),
                "priority": row.get("priority"),
                "overdueDays": row.get("overdueDays"),
                "slaDueAt": row.get("slaDueAt"),
                "estDelayRisk": row.get("estDelayRisk"),
            }
            for row in (data.get("items") or [])
        ]
        return {
            "asOf": data.get("asOf"),
            "total": data.get("total"),
            "items": items,
        }

    async def home_overview(self, scope: str = "TODAY") -> dict:
        from app.services.home_service import HomeService

        try:
            return await HomeService(self.session).overview({"scope": scope})
        except Exception as exc:  # noqa: BLE001
            return {"note": f"总览取数失败：{exc}"}

    async def trend_summary(self, days: int = 7) -> dict:
        from app.services.home_service import HomeService

        days = max(1, min(int(days or 7), 31))
        try:
            data = await HomeService(self.session).trends({"days": days,
                                                          "granularity": "DAY"})
        except Exception as exc:  # noqa: BLE001
            return {"items": [], "note": f"趋势取数失败：{exc}"}
        series = data.get("points") or data.get("items") or []
        series = series[-days:]
        if not series:
            return {"days": days, "items": [], "note": "区间内无报工数据"}
        qty = [float(row.get("outputQty") or row.get("qty") or 0) for row in series]
        good = [float(row.get("goodQty") or 0) for row in series]
        defect = [float(row.get("defectQty") or 0) for row in series]
        half = max(1, len(series) // 2)
        prev, cur = sum(qty[:half]), sum(qty[half:])
        return {
            "days": days,
            "items": series,
            "totalQty": round(cur, 2),
            "prevQty": round(prev, 2),
            "deltaPct": round((cur - prev) / prev * 100, 1) if prev else None,
            "goodQty": round(sum(good), 2),
            "defectQty": round(sum(defect), 2),
            "defectRate": round(sum(defect) / sum(qty) * 100, 2) if sum(qty) else None,
        }

    # -------------------------------------------------------------- 工单
    async def overdue_work_orders(self, limit: int = 20) -> list[dict]:
        today = dt.datetime.combine(dt.date.today(), dt.time())
        stmt = (
            select(WorkOrder)
            .where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.status.in_(WO_ACTIVE),
                WorkOrder.plan_end_at.is_not(None),
                WorkOrder.plan_end_at < today,
            )
            .order_by(WorkOrder.plan_end_at.asc())
            .limit(max(1, min(int(limit or 20), MAX_ROWS)))
        )
        orders = _rows(await self.session.execute(stmt))
        out: list[dict] = []
        for order in orders:
            late = (now() - order.plan_end_at).total_seconds() / 86400 if order.plan_end_at else 0
            out.append({
                "woId": order.id,
                "woNo": order.wo_no,
                "productName": order.product_name,
                "status": order.status,
                "priority": order.priority,
                "planQty": float(order.plan_qty or 0),
                "goodQty": float(order.good_qty_total or 0),
                "defectQty": float(order.defect_qty_total or 0),
                "planEndAt": order.plan_end_at.isoformat() if order.plan_end_at else None,
                "overdueDays": round(max(0.0, late), 1),
                "customerName": order.customer_name,
            })
        return out

    async def find_work_order(self, keyword: str, limit: int = 5) -> dict:
        """把用户嘴里的「工单号 / 产品名」换成工单内部 id。

        车间用户只会报单号（``WO202610300001``），而其它工具都要 ``woId``。
        没有这一步，模型只能回一句「请提供内部 id」，现场根本没人知道那是什么。
        """
        text = str(keyword or "").strip()
        if not text:
            return {"found": False, "items": [],
                    "note": "请提供工单号（如 WO202610300001）或产品名称"}
        like = f"%{text}%"
        stmt = (
            select(WorkOrder)
            .where(
                WorkOrder.tenant_id == self.tenant_id,
                or_(
                    WorkOrder.wo_no.like(like),
                    WorkOrder.product_code.like(like),
                    WorkOrder.product_name.like(like),
                    WorkOrder.customer_name.like(like),
                ),
            )
            .order_by(WorkOrder.id.desc())
            .limit(max(1, min(int(limit or 5), 10)))
        )
        orders = _rows(await self.session.execute(stmt))
        items = [{
            "woId": order.id,
            "woNo": order.wo_no,
            "productCode": order.product_code,
            "productName": order.product_name,
            "status": order.status,
            "planQty": float(order.plan_qty or 0),
            "goodQty": float(order.good_qty_total or 0),
            "planEndAt": order.plan_end_at.isoformat() if order.plan_end_at else None,
            "customerName": order.customer_name,
            "exact": bool(order.wo_no and order.wo_no.upper() == text.upper()),
        } for order in orders]
        if not items:
            return {"found": False, "items": [],
                    "note": f"没有匹配「{text}」的工单，可让用户换个单号或产品名"}
        exact = [item for item in items if item["exact"]]
        best = (exact or items)[0]
        return {
            "found": True,
            "keyword": text,
            "woId": best["woId"],
            "woNo": best["woNo"],
            "items": items,
            "note": "唯一命中，直接用它做后续查询" if len(items) == 1
                    else "命中多张单，请让用户确认是哪一张",
        }

    async def work_order(self, wo_id: int) -> dict:
        order = await self.session.get(WorkOrder, int(wo_id))
        if order is None or int(order.tenant_id or 0) != self.tenant_id:
            return {"found": False, "woId": int(wo_id), "note": "工单不存在或无权限"}
        return {
            "found": True,
            "woId": order.id,
            "woNo": order.wo_no,
            "productCode": order.product_code,
            "productName": order.product_name,
            "productSpec": order.product_spec,
            "status": order.status,
            "priority": order.priority,
            "planQty": float(order.plan_qty or 0),
            "goodQty": float(order.good_qty_total or 0),
            "defectQty": float(order.defect_qty_total or 0),
            "planStartAt": order.plan_start_at.isoformat() if order.plan_start_at else None,
            "planEndAt": order.plan_end_at.isoformat() if order.plan_end_at else None,
            "actualStartAt": order.actual_start_at.isoformat() if order.actual_start_at else None,
            "actualEndAt": order.actual_end_at.isoformat() if order.actual_end_at else None,
            "isDelayed": bool(order.is_delayed),
            "customerName": order.customer_name,
            "pauseReason": order.pause_reason,
        }

    async def open_work_order_ids(self, limit: int = 15, *, only_urgent: bool = True) -> list[int]:
        stmt = select(WorkOrder.id).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.status.in_(WO_ACTIVE),
        )
        if only_urgent:
            stmt = stmt.where(WorkOrder.plan_end_at.is_not(None))
        stmt = stmt.order_by(WorkOrder.plan_end_at.asc()).limit(max(1, int(limit)))
        return [int(x) for x in (await self.session.execute(stmt)).scalars().all()]

    async def wo_tasks(self, wo_id: int) -> dict:
        stmt = (
            select(WorkOrderTask)
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.wo_id == int(wo_id),
            )
            .order_by(WorkOrderTask.seq.asc())
        )
        tasks = _rows(await self.session.execute(stmt))
        if not tasks:
            return {"woId": int(wo_id), "items": [], "note": "该工单没有工序任务"}
        device_ids = [t.device_id for t in tasks if t.device_id]
        devices: dict[int, str] = {}
        if device_ids:
            stmt = select(Device.id, Device.name).where(
                Device.tenant_id == self.tenant_id, Device.id.in_(device_ids))
            devices = {int(i): n for i, n in (await self.session.execute(stmt)).all()}
        items = []
        for task in tasks:
            items.append({
                "taskId": task.id,
                "seq": task.seq,
                "processName": task.process_name_snapshot,
                "status": task.status,
                "planQty": float(task.plan_qty or 0),
                "goodQty": float(task.good_qty or 0),
                "defectQty": float(task.defect_qty or 0),
                "remainingQty": round(max(0.0, float(task.plan_qty or 0) - float(task.good_qty or 0)), 2),
                "assigneeName": task.assignee_name,
                "assigneeId": task.assignee_id,
                "deviceName": devices.get(int(task.device_id)) if task.device_id else None,
                "planEndAt": task.plan_end_at.isoformat() if task.plan_end_at else None,
                "actualStartAt": task.actual_start_at.isoformat() if task.actual_start_at else None,
                "isLast": bool(task.is_last),
            })
        done = sum(1 for t in tasks if t.status in TASK_DONE)
        current = next((t for t in tasks if t.status in ("RUNNING", "DISPATCHED")), None)
        if current is None:
            current = next((t for t in tasks if t.status in ("READY", "PENDING")), None)
        nxt = None
        if current is not None:
            following = [t for t in tasks if int(t.seq or 0) > int(current.seq or 0)]
            nxt = following[0].process_name_snapshot if following else None
        return {
            "woId": int(wo_id),
            "doneCount": done,
            "totalCount": len(tasks),
            "currentProcess": current.process_name_snapshot if current else None,
            "currentAssignee": current.assignee_name if current else None,
            "nextProcess": nxt,
            "items": items,
        }

    async def wo_materials(self, wo_id: int) -> dict:
        from app.services.stock_service import StockService

        try:
            data = await StockService(self.session).kitting(int(wo_id))
        except Exception as exc:  # noqa: BLE001
            return {"woId": int(wo_id), "items": [], "note": f"齐套取数失败：{exc}"}
        items = [
            {
                "materialCode": row.get("materialCode"),
                "materialName": row.get("materialName"),
                "requireQty": row.get("requireQty"),
                "stockQty": row.get("stockQty"),
                "shortageQty": row.get("shortageQty"),
            }
            for row in (data.get("items") or [])
            if float(row.get("shortageQty") or 0) > 0
        ]
        total = data.get("items") or []
        ready = sum(1 for row in total if float(row.get("shortageQty") or 0) <= 0)
        return {
            "woId": int(wo_id),
            "woNo": data.get("woNo"),
            "ready": bool(data.get("ready")),
            "kittingRate": round(ready / len(total) * 100, 1) if total else None,
            "shortageCount": len(items),
            "items": items[:MAX_ROWS],
        }

    async def shortage_materials(self, wo_limit: int = 12) -> dict:
        """跨工单汇总缺料。只算最紧急的一批工单，避免全表扫。"""
        wo_ids = await self.open_work_order_ids(limit=wo_limit)
        buckets: dict[str, dict] = {}
        for wo_id in wo_ids:
            data = await self.wo_materials(wo_id)
            for row in data.get("items") or []:
                key = str(row.get("materialCode") or row.get("materialName") or "")
                if not key:
                    continue
                hit = buckets.setdefault(key, {
                    "materialCode": row.get("materialCode"),
                    "materialName": row.get("materialName"),
                    "shortageQty": 0.0,
                    "woNos": [],
                })
                hit["shortageQty"] = round(hit["shortageQty"] + float(row.get("shortageQty") or 0), 2)
                if data.get("woNo"):
                    hit["woNos"].append(data["woNo"])
        items = sorted(buckets.values(), key=lambda r: -r["shortageQty"])[:20]
        return {"scannedWoCount": len(wo_ids), "items": items}

    # -------------------------------------------------------------- 质量
    async def wo_defects(self, wo_id: int) -> dict:
        stmt = (
            select(DefectRecord)
            .where(
                DefectRecord.tenant_id == self.tenant_id,
                DefectRecord.wo_id == int(wo_id),
                DefectRecord.voided_at.is_(None),
            )
            .order_by(DefectRecord.occurred_at.desc())
            .limit(MAX_ROWS)
        )
        rows = _rows(await self.session.execute(stmt))
        total = sum(float(r.qty or 0) for r in rows)
        by_item: dict[str, float] = {}
        by_process: dict[str, float] = {}
        open_count = 0
        reworked = 0
        for row in rows:
            key = row.defect_item_name or "未分类"
            by_item[key] = round(by_item.get(key, 0.0) + float(row.qty or 0), 2)
            proc = row.process_name or "未指定工序"
            by_process[proc] = round(by_process.get(proc, 0.0) + float(row.qty or 0), 2)
            if row.status in ("OPEN", "HANDLING"):
                open_count += 1
            if row.handling in ("REWORK", "REPAIR"):
                reworked += 1
        items = [
            {
                "defectId": row.id,
                "defectItemName": row.defect_item_name,
                "processName": row.process_name,
                "qty": float(row.qty or 0),
                "status": row.status,
                "handling": row.handling,
                "responsibility": row.responsibility,
                "occurredAt": row.occurred_at.isoformat() if row.occurred_at else None,
                "handlerName": row.handler_name,
            }
            for row in rows
        ]
        return {
            "woId": int(wo_id),
            "totalQty": round(total, 2),
            "openCount": open_count,
            "reworkCount": reworked,
            "byItem": by_item,
            "byProcess": by_process,
            "items": items,
        }

    async def defect_trend(self, days: int = 14) -> dict:
        days = max(1, min(int(days or 14), 60))
        since = _days_ago(days)
        stmt = (
            select(
                func.date(DefectRecord.occurred_at).label("d"),
                func.coalesce(func.sum(DefectRecord.qty), 0).label("qty"),
                func.count(DefectRecord.id).label("cnt"),
            )
            .where(
                DefectRecord.tenant_id == self.tenant_id,
                DefectRecord.voided_at.is_(None),
                DefectRecord.occurred_at >= since,
            )
            .group_by("d")
            .order_by("d")
        )
        series = [
            {"date": str(d), "qty": round(float(q or 0), 2), "count": int(c or 0)}
            for d, q, c in (await self.session.execute(stmt)).all()
        ]
        stmt = (
            select(DefectRecord.defect_item_name,
                   func.coalesce(func.sum(DefectRecord.qty), 0))
            .where(
                DefectRecord.tenant_id == self.tenant_id,
                DefectRecord.voided_at.is_(None),
                DefectRecord.occurred_at >= since,
            )
            .group_by(DefectRecord.defect_item_name)
            .order_by(func.sum(DefectRecord.qty).desc())
            .limit(8)
        )
        top = [{"name": n or "未分类", "qty": round(float(q or 0), 2)}
               for n, q in (await self.session.execute(stmt)).all()]
        half = max(1, len(series) // 2)
        prev = sum(r["qty"] for r in series[:half])
        cur = sum(r["qty"] for r in series[half:])
        # 不良率需要产量做分母，取同期报工良品数
        stmt = select(func.coalesce(func.sum(WorkReport.good_qty), 0)).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_reverse.is_(False),
            WorkReport.report_date >= since.date(),
        )
        good = float((await self.session.execute(stmt)).scalar() or 0)
        rate = round(cur / (cur + good) * 100, 2) if (cur + good) else None
        prev_rate = round(prev / (prev + good) * 100, 2) if (prev + good) else None
        return {
            "days": days,
            "series": series,
            "topItems": top,
            "curQty": round(cur, 2),
            "prevQty": round(prev, 2),
            "deltaPct": round((cur - prev) / prev * 100, 1) if prev else None,
            "defectRate": rate,
            "prevDefectRate": prev_rate,
            "deltaPp": round(rate - prev_rate, 2) if rate is not None and prev_rate is not None else None,
        }

    # -------------------------------------------------------------- 产能
    async def capacity_load(self, target_date: str | None = None) -> dict:
        day = dt.date.fromisoformat(target_date) if target_date else dt.date.today()
        start = dt.datetime.combine(day, dt.time())
        end = start + dt.timedelta(days=1)
        stmt = (
            select(
                WorkOrderTask.process_id,
                func.count(WorkOrderTask.id),
                func.coalesce(func.sum(WorkOrderTask.plan_qty), 0),
                func.coalesce(func.sum(WorkOrderTask.good_qty), 0),
            )
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.plan_end_at >= start,
                WorkOrderTask.plan_end_at < end,
            )
            .group_by(WorkOrderTask.process_id)
        )
        rows = (await self.session.execute(stmt)).all()
        proc_ids = [int(r[0]) for r in rows if r[0]]
        names: dict[int, str] = {}
        if proc_ids:
            stmt = select(Process.id, Process.name).where(
                Process.tenant_id == self.tenant_id, Process.id.in_(proc_ids))
            names = {int(i): n for i, n in (await self.session.execute(stmt)).all()}
        stmt = select(Device.process_id, func.count(Device.id)).where(
            Device.tenant_id == self.tenant_id, Device.status == "ACTIVE",
        ).group_by(Device.process_id)
        device_cap = {int(p): int(c) for p, c in (await self.session.execute(stmt)).all() if p}
        items = []
        for proc_id, count, plan_qty, good_qty in rows:
            plan_qty = float(plan_qty or 0)
            good_qty = float(good_qty or 0)
            cap = device_cap.get(int(proc_id or 0), 0)
            progress = round(good_qty / plan_qty * 100, 1) if plan_qty else None
            items.append({
                "processId": int(proc_id) if proc_id else None,
                "processName": names.get(int(proc_id)) if proc_id else "未指定工序",
                "taskCount": int(count or 0),
                "planQty": round(plan_qty, 2),
                "goodQty": round(good_qty, 2),
                "progressPct": progress,
                "deviceCount": cap,
                "bottleneck": bool(progress is not None and progress < 30 and plan_qty > 0),
            })
        items.sort(key=lambda r: (r["progressPct"] if r["progressPct"] is not None else 100))
        stmt = select(func.count(Employee.id)).where(
            Employee.tenant_id == self.tenant_id, Employee.status == "ACTIVE")
        active_staff = int((await self.session.execute(stmt)).scalar() or 0)
        return {
            "date": day.isoformat(),
            "activeEmployees": active_staff,
            "processes": items,
            "bottlenecks": [r for r in items if r["bottleneck"]][:5],
        }

    # -------------------------------------------------------------- 安灯
    async def andon_backlog(self, limit: int = 30) -> list[dict]:
        from app.models.andon import AndonCall

        stmt = (
            select(AndonCall)
            .where(
                AndonCall.tenant_id == self.tenant_id,
                AndonCall.status.notin_(("CLOSED", "CANCELED", "CANCELLED")),
            )
            .order_by(AndonCall.reported_at.asc())
            .limit(max(1, min(int(limit or 30), MAX_ROWS)))
        )
        rows = _rows(await self.session.execute(stmt))
        current = now()
        out = []
        for row in rows:
            overdue_min = None
            if row.response_due_at and row.acked_at is None:
                overdue_min = int((current - row.response_due_at).total_seconds() // 60)
            out.append({
                "andonId": row.id,
                "andonNo": row.andon_no,
                "title": row.title,
                "type": row.type,
                "level": row.level,
                "status": row.status,
                "category5m1e": row.category_5m1e,
                "deviceName": row.device_name,
                "processName": row.process_name,
                "reporterName": row.reporter_name,
                "assigneeName": row.assignee_name,
                "reportedAt": row.reported_at.isoformat() if row.reported_at else None,
                "responseDueAt": row.response_due_at.isoformat() if row.response_due_at else None,
                "ackedAt": row.acked_at.isoformat() if row.acked_at else None,
                "responseOverdueMinutes": overdue_min,
                "escalated": bool(row.escalated),
                "isLineStop": bool(row.is_line_stop),
            })
        return out

    async def andon_detail(self, andon_id: int) -> dict:
        from app.models.andon import AndonAction, AndonCall

        row = await self.session.get(AndonCall, int(andon_id))
        if row is None or int(row.tenant_id or 0) != self.tenant_id:
            return {"found": False, "andonId": int(andon_id), "note": "安灯单不存在或无权限"}
        stmt = (
            select(AndonAction)
            .where(AndonAction.tenant_id == self.tenant_id, AndonAction.call_id == row.id)
            .order_by(AndonAction.id.asc())
            .limit(20)
        )
        actions = []
        try:
            for act in (await self.session.execute(stmt)).scalars().all():
                actions.append({
                    "action": getattr(act, "action", None),
                    "operatorName": getattr(act, "operator_name", None),
                    "note": getattr(act, "note", None),
                    "createdAt": act.created_at.isoformat() if getattr(act, "created_at", None) else None,
                })
        except Exception:  # noqa: BLE001 - 表结构变动不应影响主流程
            actions = []
        current = now()
        response_overdue = None
        if row.response_due_at and row.acked_at is None:
            response_overdue = int((current - row.response_due_at).total_seconds() // 60)
        resolve_overdue = None
        if row.resolve_due_at and row.status not in ("CLOSED", "CANCELLED"):
            resolve_overdue = int((current - row.resolve_due_at).total_seconds() // 60)
        return {
            "found": True,
            "andonId": row.id,
            "andonNo": row.andon_no,
            "title": row.title,
            "description": row.description,
            "type": row.type,
            "level": row.level,
            "status": row.status,
            "category5m1e": row.category_5m1e,
            "woId": row.wo_id,
            "woNo": row.wo_no,
            "processName": row.process_name,
            "deviceName": row.device_name,
            "teamName": row.team_name,
            "reporterName": row.reporter_name,
            "assigneeName": row.assignee_name,
            "reportedAt": row.reported_at.isoformat() if row.reported_at else None,
            "responseDueAt": row.response_due_at.isoformat() if row.response_due_at else None,
            "resolveDueAt": row.resolve_due_at.isoformat() if row.resolve_due_at else None,
            "ackedAt": row.acked_at.isoformat() if row.acked_at else None,
            "escalated": bool(row.escalated),
            "escalateTo": row.escalate_to,
            "isLineStop": bool(row.is_line_stop),
            "downtimeMinutes": row.downtime_minutes,
            "responseOverdueMinutes": response_overdue,
            "resolveOverdueMinutes": resolve_overdue,
            "rootCause": row.root_cause,
            "actions": actions,
        }

    async def exception_route(self, andon_id: int | None = None, *,
                              category_5m1e: str = "", call_type: str = "",
                              level: str = "L1", process_id: int | None = None,
                              device_id: int | None = None) -> dict:
        """复用 ``AnomalyAssignService`` 的责任人规则，不另建一套。"""
        from app.services.anomaly_service import AnomalyAssignService

        payload: dict[str, Any] = {}
        if andon_id:
            detail = await self.andon_detail(int(andon_id))
            if not detail.get("found"):
                return {"found": False, "note": detail.get("note")}
            payload = {
                "category_5m1e": detail.get("category5m1e") or "",
                "call_type": detail.get("type") or "",
                "level": detail.get("level") or "L1",
                "device_id": None,
            }
        else:
            payload = {
                "category_5m1e": category_5m1e,
                "call_type": call_type,
                "level": level,
                "process_id": process_id,
                "device_id": device_id,
            }
        try:
            hit = await AnomalyAssignService(self.session).resolve(**payload)
        except Exception as exc:  # noqa: BLE001
            return {"found": False, "note": f"责任人路由失败：{exc}"}
        chain = {"R3": "R2", "R2": "R1", "R1": None}
        current_role = str(hit.get("role") or "R2")
        return {
            "found": True,
            "andonId": andon_id,
            "userId": hit.get("userId"),
            "name": hit.get("name"),
            "role": current_role,
            "source": hit.get("source"),
            "ruleName": hit.get("ruleName"),
            "reason": hit.get("reason"),
            "escalateRole": chain.get(current_role, "R1"),
            "canEscalate": chain.get(current_role) is not None,
        }

    # ------------------------------------------------------ 晨会快照
    async def briefing_snapshot(self, brief_date: str | None = None) -> dict:
        from app.models.ai import AiBriefing

        day = dt.date.fromisoformat(brief_date) if brief_date else dt.date.today()
        stmt = (
            select(AiBriefing)
            .where(AiBriefing.tenant_id == self.tenant_id, AiBriefing.brief_date == day)
            .order_by(AiBriefing.id.desc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).scalars().first()
        if row is None:
            return {"briefDate": day.isoformat(), "found": False,
                    "note": "当天还没有生成过晨会简报"}
        return {
            "briefDate": day.isoformat(),
            "found": True,
            "payload": row.payload,
            "degraded": bool(row.degraded),
            "degradeReason": row.degrade_reason,
            "generatedAt": row.created_at.isoformat() if row.created_at else None,
        }


def _seq(values: Sequence[Any]) -> list[Any]:
    return list(values or [])


__all__ = ["AgentFacts", "TASK_DONE", "TASK_STARTED", "WO_ACTIVE"]
