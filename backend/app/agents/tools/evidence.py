"""5M1E 证据与派工取数。

证据函数统一返回 ``{"dimension": "MAN", "signals": [...], "missing": [...]}``：
* ``signals`` 每项必须能被人工核对（带单据 id / 时间 / 数值）；
* ``missing`` 明确写出「哪类数据本系统没有」，避免模型编造。

派工函数只做**取数与确定性打分**，不做落库；落库走 ``actions.py``。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, select

from app.models.andon import AndonCall
from app.models.base import now
from app.models.equipment import DeviceDailyReport, DeviceSpotCheck
from app.models.master import Device, Employee, Process
from app.models.quality import DefectRecord
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport

#: 对齐 app.core.constants.TaskStatus
TASK_DONE = ("DONE", "SKIPPED")
TASK_OPEN = ("PENDING", "READY", "DISPATCHED", "RUNNING")
#: 派工默认权重（与 skills/dispatch 的公式一致，改这里要同步改技能文档）
DISPATCH_WEIGHTS = {"skill": 0.35, "load": 0.25, "urgency": 0.25, "device": 0.15}
DEFAULT_CAPACITY_PER_DAY = 5


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


class AgentEvidence:
    def __init__(self, session: Any, tenant_id: int) -> None:
        self.session = session
        self.tenant_id = int(tenant_id)

    # ---------------------------------------------------------- 公共
    async def _tasks(self, wo_id: int) -> list[WorkOrderTask]:
        stmt = (
            select(WorkOrderTask)
            .where(WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.wo_id == int(wo_id))
            .order_by(WorkOrderTask.seq.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _skill_map(self, employee_ids: list[int], process_ids: list[int]) -> dict[tuple[int, int], dict]:
        """``{(employeeId, processId): level/efficiency}``；表未建时返回空。"""
        if not employee_ids or not process_ids:
            return {}
        try:
            from app.models.agent import EmployeeSkill
        except Exception:  # noqa: BLE001
            return {}
        stmt = select(EmployeeSkill).where(
            EmployeeSkill.tenant_id == self.tenant_id,
            EmployeeSkill.employee_id.in_(employee_ids),
            EmployeeSkill.process_id.in_(process_ids),
        )
        out: dict[tuple[int, int], dict] = {}
        for row in (await self.session.execute(stmt)).scalars().all():
            out[(int(row.employee_id), int(row.process_id))] = {
                "level": int(row.level or 0),
                "efficiency": _num(row.efficiency) or 1.0,
                "expireDate": row.expire_date.isoformat() if row.expire_date else None,
            }
        return out

    # ------------------------------------------------------ 人 Man
    async def people_evidence(self, wo_id: int, days: int = 30) -> dict:
        tasks = await self._tasks(wo_id)
        if not tasks:
            return {"dimension": "MAN", "signals": [], "missing": ["该工单没有工序任务"]}
        task_ids = [t.id for t in tasks]
        process_ids = sorted({int(t.process_id) for t in tasks if t.process_id})

        stmt = select(
            WorkReport.reporter_id, WorkReport.reporter_name,
            func.count(WorkReport.id), func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
            func.min(WorkReport.start_at), func.max(WorkReport.end_at),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.task_id.in_(task_ids),
            WorkReport.is_reverse.is_(False),
        ).group_by(WorkReport.reporter_id, WorkReport.reporter_name)
        rows = (await self.session.execute(stmt)).all()
        employee_ids = [int(r[0]) for r in rows if r[0]]
        skills = await self._skill_map(employee_ids, process_ids)

        # 该员工在某工序的历史（是否第一次做）
        history: dict[tuple[int, int], int] = {}
        if employee_ids and process_ids:
            stmt = select(WorkReport.reporter_id, WorkReport.process_id, func.count(WorkReport.id)).where(
                WorkReport.tenant_id == self.tenant_id,
                WorkReport.is_reverse.is_(False),
                WorkReport.reporter_id.in_(employee_ids),
                WorkReport.process_id.in_(process_ids),
            ).group_by(WorkReport.reporter_id, WorkReport.process_id)
            history = {(int(a), int(b)): int(c or 0) for a, b, c in (await self.session.execute(stmt)).all()}

        # 近 N 天个人不良率
        since = (now() - dt.timedelta(days=days)).date()
        stmt = select(
            WorkReport.reporter_id,
            func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_reverse.is_(False),
            WorkReport.report_date >= since,
            WorkReport.reporter_id.in_(employee_ids or [0]),
        ).group_by(WorkReport.reporter_id)
        rates = {int(a): (round(_num(c) / (_num(b) + _num(c)) * 100, 2) if (_num(b) + _num(c)) else None)
                 for a, b, c in (await self.session.execute(stmt)).all()}

        signals: list[dict] = []
        for reporter_id, name, count, good, defect, first_at, last_at in rows:
            eid = int(reporter_id or 0)
            span_hours = None
            if first_at and last_at:
                span_hours = round((last_at - first_at).total_seconds() / 3600, 1)
            levels = {pid: skills.get((eid, pid), {}).get("level") for pid in process_ids}
            no_history = [pid for pid in process_ids
                          if history.get((eid, pid), 0) == 0]
            signals.append({
                "type": "OPERATOR_PROFILE",
                "employeeId": eid,
                "name": name,
                "reportCount": int(count or 0),
                "goodQty": round(_num(good), 2),
                "defectQty": round(_num(defect), 2),
                "defectRate30d": rates.get(eid),
                "firstReportAt": first_at.isoformat() if first_at else None,
                "lastReportAt": last_at.isoformat() if last_at else None,
                "continuousHours": span_hours,
                "skillLevels": {int(k): v for k, v in levels.items() if k},
                "firstTimeProcesses": no_history,
                "fatigueFlag": bool(span_hours and span_hours > 10),
                "newcomerFlag": bool(no_history) or any((lv or 0) <= 1 for lv in levels.values() if lv is not None),
            })
        missing = []
        if not skills:
            missing.append("员工技能矩阵无记录（employee_skill 为空），无法判断技能匹配")
        return {"dimension": "MAN", "signals": signals, "missing": missing}

    # ------------------------------------------------------ 机 Machine
    async def machine_evidence(self, wo_id: int, days: int = 7) -> dict:
        tasks = await self._tasks(wo_id)
        device_ids = sorted({int(t.device_id) for t in tasks if t.device_id})
        if not device_ids:
            return {"dimension": "MACHINE", "signals": [],
                    "missing": ["该工单工序未绑定设备，无法取设备证据"]}
        signals: list[dict] = []
        stmt = select(Device).where(Device.tenant_id == self.tenant_id, Device.id.in_(device_ids))
        today = dt.date.today()
        for device in (await self.session.execute(stmt)).scalars().all():
            overdue_days = None
            if device.next_maintenance_date:
                overdue_days = (today - device.next_maintenance_date).days
            signals.append({
                "type": "DEVICE_STATUS",
                "deviceId": device.id,
                "deviceCode": device.code,
                "deviceName": device.name,
                "status": device.status,
                "nextMaintenanceDate": device.next_maintenance_date.isoformat()
                if device.next_maintenance_date else None,
                "maintenanceOverdueDays": overdue_days,
                "maintenanceDue": bool(overdue_days is not None and overdue_days >= 0),
            })
        since = (now() - dt.timedelta(days=days)).date()
        stmt = select(
            DeviceDailyReport.device_id,
            func.coalesce(func.sum(DeviceDailyReport.down_minutes), 0),
            func.coalesce(func.sum(DeviceDailyReport.run_minutes), 0),
        ).where(
            DeviceDailyReport.tenant_id == self.tenant_id,
            DeviceDailyReport.device_id.in_(device_ids),
            DeviceDailyReport.report_date >= since,
        ).group_by(DeviceDailyReport.device_id)
        for device_id, down, run in (await self.session.execute(stmt)).all():
            signals.append({
                "type": "DEVICE_DOWNTIME",
                "deviceId": int(device_id),
                "windowDays": days,
                "downMinutes": round(_num(down), 1),
                "runMinutes": round(_num(run), 1),
                "downRatio": round(_num(down) / (_num(down) + _num(run)), 3)
                if (_num(down) + _num(run)) else None,
            })
        stmt = select(DeviceDailyReport.down_reason,
                      func.coalesce(func.sum(DeviceDailyReport.down_minutes), 0)).where(
            DeviceDailyReport.tenant_id == self.tenant_id,
            DeviceDailyReport.device_id.in_(device_ids),
            DeviceDailyReport.report_date >= since,
            DeviceDailyReport.down_reason.is_not(None),
        ).group_by(DeviceDailyReport.down_reason).order_by(
            func.sum(DeviceDailyReport.down_minutes).desc()).limit(5)
        reasons = [{"reason": r, "minutes": round(_num(m), 1)}
                   for r, m in (await self.session.execute(stmt)).all() if r]
        if reasons:
            signals.append({"type": "DOWN_REASONS", "items": reasons})
        stmt = select(DeviceSpotCheck).where(
            DeviceSpotCheck.tenant_id == self.tenant_id,
            DeviceSpotCheck.device_id.in_(device_ids),
            DeviceSpotCheck.check_date >= since,
            DeviceSpotCheck.result.in_(("NG", "ABNORMAL", "FAIL")),
        ).limit(10)
        for check in (await self.session.execute(stmt)).scalars().all():
            signals.append({
                "type": "SPOT_CHECK_NG",
                "deviceId": int(check.device_id),
                "checkDate": check.check_date.isoformat() if check.check_date else None,
                "abnormalDesc": check.abnormal_desc,
                "checker": check.checker_name,
            })
        return {"dimension": "MACHINE", "signals": signals, "missing": []}

    # ------------------------------------------------------ 料 Material
    async def material_evidence(self, wo_id: int) -> dict:
        from app.agents.tools.facts import AgentFacts
        from app.models.stock import InventoryAlert

        facts = AgentFacts(self.session, self.tenant_id)
        kitting = await facts.wo_materials(int(wo_id))
        signals: list[dict] = []
        if kitting.get("shortageCount"):
            signals.append({
                "type": "MATERIAL_SHORTAGE",
                "kittingRate": kitting.get("kittingRate"),
                "items": kitting.get("items"),
            })
        stmt = select(InventoryAlert).where(
            InventoryAlert.tenant_id == self.tenant_id,
        ).limit(10)
        alerts = []
        for row in (await self.session.execute(stmt)).scalars().all():
            alerts.append({
                "productId": getattr(row, "product_id", None),
                "productName": getattr(row, "product_name", None),
                "status": getattr(row, "status", None),
                "alertType": getattr(row, "alert_type", None),
            })
        if alerts:
            signals.append({"type": "INVENTORY_ALERT", "items": alerts})
        missing = ["来料批次检验结论（batch.qc_status）尚未在本工具中展开，如需请查质量模块"]
        return {"dimension": "MATERIAL", "signals": signals, "missing": missing}

    # ------------------------------------------------------ 法 Method
    async def method_evidence(self, wo_id: int) -> dict:
        tasks = await self._tasks(wo_id)
        if not tasks:
            return {"dimension": "METHOD", "signals": [], "missing": ["无工序任务"]}
        process_ids = sorted({int(t.process_id) for t in tasks if t.process_id})
        stmt = select(Process).where(Process.tenant_id == self.tenant_id,
                                     Process.id.in_(process_ids or [0]))
        processes = {int(p.id): p for p in (await self.session.execute(stmt)).scalars().all()}
        signals: list[dict] = []
        for task in tasks:
            proc = processes.get(int(task.process_id or 0))
            if proc is None:
                continue
            signals.append({
                "type": "PROCESS_SPEC",
                "processId": proc.id,
                "processName": proc.name,
                "standardMinutes": _num(proc.standard_minutes) or None,
                "requireFirstInspection": bool(proc.require_first_inspection),
                "requireSop": bool(proc.require_sop),
                "requireApprove": bool(proc.require_approve),
            })
        # SOP 未看即报工 —— 强证据
        stmt = select(func.count(WorkReport.id)).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.wo_id == int(wo_id),
            WorkReport.is_reverse.is_(False),
            WorkReport.sop_viewed_at.is_(None),
        )
        sop_missing = int((await self.session.execute(stmt)).scalar() or 0)
        if sop_missing:
            signals.append({
                "type": "SOP_NOT_VIEWED",
                "count": sop_missing,
                "note": "存在未查看 SOP 即报工的记录（工序要求查看 SOP 时属强证据）",
            })
        # 首检漏做：报工已审批但无 Inspection 记录
        try:
            from app.models.quality import Inspection

            stmt = select(func.count(Inspection.id)).where(
                Inspection.tenant_id == self.tenant_id,
                Inspection.wo_id == int(wo_id),
            )
            inspection_count = int((await self.session.execute(stmt)).scalar() or 0)
            required = sum(1 for p in processes.values() if p.require_first_inspection)
            if required and inspection_count == 0:
                signals.append({"type": "MISSING_FIRST_INSPECTION", "count": required})
        except Exception:  # noqa: BLE001
            pass
        return {"dimension": "METHOD", "signals": signals, "missing": []}

    # ------------------------------------------------------ 环 Environment
    async def environment_evidence(self, wo_id: int, days: int = 14) -> dict:
        since = now() - dt.timedelta(days=days)
        stmt = select(AndonCall).where(
            AndonCall.tenant_id == self.tenant_id,
            AndonCall.wo_id == int(wo_id),
            AndonCall.reported_at >= since,
        ).order_by(AndonCall.reported_at.desc()).limit(20)
        calls = list((await self.session.execute(stmt)).scalars().all())
        signals: list[dict] = []
        for call in calls:
            signals.append({
                "type": "ANDON_ON_WO",
                "andonId": call.id,
                "title": call.title,
                "level": call.level,
                "category5m1e": call.category_5m1e,
                "isLineStop": bool(call.is_line_stop),
                "downtimeMinutes": call.downtime_minutes,
                "reportedAt": call.reported_at.isoformat() if call.reported_at else None,
                "rootCause": call.root_cause,
            })
        missing = []
        if not calls:
            missing.append("该工单近 %d 天没有异常上报记录" % days)
        return {"dimension": "ENVIRONMENT", "signals": signals, "missing": missing}

    # ------------------------------------------------------ 派工
    async def pending_tasks(self, limit: int = 20) -> list[dict]:
        stmt = (
            select(WorkOrderTask)
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.status.in_(("PENDING", "READY")),
            )
            .order_by(WorkOrderTask.plan_end_at.asc().nulls_last(), WorkOrderTask.id.asc())
            .limit(max(1, min(int(limit or 20), 50)))
        )
        tasks = list((await self.session.execute(stmt)).scalars().all())
        if not tasks:
            return []
        wo_ids = sorted({int(t.wo_id) for t in tasks})
        stmt = select(WorkOrder.id, WorkOrder.wo_no, WorkOrder.priority, WorkOrder.plan_end_at).where(
            WorkOrder.tenant_id == self.tenant_id, WorkOrder.id.in_(wo_ids))
        wos = {int(i): (no, pri, end) for i, no, pri, end in (await self.session.execute(stmt)).all()}
        out = []
        for task in tasks:
            wo_no, pri, wo_end = wos.get(int(task.wo_id), (None, None, None))
            due = task.plan_end_at or wo_end
            out.append({
                "taskId": task.id,
                "woId": task.wo_id,
                "woNo": wo_no,
                "priority": pri,
                "seq": task.seq,
                "processId": task.process_id,
                "processName": task.process_name_snapshot,
                "planQty": _num(task.plan_qty),
                "deviceId": task.device_id,
                "dueAt": due.isoformat() if due else None,
                "slackHours": round((due - now()).total_seconds() / 3600, 1) if due else None,
                "status": task.status,
            })
        return out

    async def task_candidates(self, task_id: int, limit: int = 3,
                              min_level: int = 1) -> dict:
        task = await self.session.get(WorkOrderTask, int(task_id))
        if task is None or int(task.tenant_id or 0) != self.tenant_id:
            return {"found": False, "taskId": int(task_id), "candidates": []}
        process_id = int(task.process_id or 0)
        stmt = select(Employee).where(
            Employee.tenant_id == self.tenant_id, Employee.status == "ACTIVE")
        employees = list((await self.session.execute(stmt)).scalars().all())
        employee_ids = [int(e.id) for e in employees]
        skills = await self._skill_map(employee_ids, [process_id])

        load = await self._load_map(employee_ids)
        device_score = 0.5
        if task.device_id:
            device_score = await self._device_free_score(int(task.device_id))

        due = task.plan_end_at
        slack = (due - now()).total_seconds() / 3600 if due else 72.0
        if slack <= 8:
            urgency = 1.0
        elif slack <= 72:
            urgency = max(0.1, 0.7 - (slack - 8) / 100)
        else:
            urgency = 0.1

        scored = []
        excluded = []
        for employee in employees:
            eid = int(employee.id)
            skill = skills.get((eid, process_id))
            level = int(skill["level"]) if skill else 0
            if level < max(1, int(min_level)):
                excluded.append({"employeeId": eid, "name": employee.name,
                                 "reason": f"技能等级 {level} < 要求 {min_level}"})
                continue
            efficiency = float(skill["efficiency"]) if skill else 1.0
            skill_score = (level / 5) * 0.7 + (efficiency / 1.5) * 0.3
            task_count = load.get(eid, 0)
            load_score = max(0.0, 1 - task_count / DEFAULT_CAPACITY_PER_DAY)
            score = 100 * (
                DISPATCH_WEIGHTS["skill"] * min(1.0, skill_score)
                + DISPATCH_WEIGHTS["load"] * load_score
                + DISPATCH_WEIGHTS["urgency"] * urgency
                + DISPATCH_WEIGHTS["device"] * device_score
            )
            reasons = [
                f"技能 L{level}，效率系数 {efficiency:.2f}",
                f"今日在办 {task_count} 单",
                f"距交期 {round(slack, 1)} 小时",
            ]
            if task.device_id:
                reasons.append(f"设备空闲度 {device_score:.0%}")
            scored.append({
                "employeeId": eid,
                "name": employee.name,
                "teamId": employee.team_id,
                "position": employee.position,
                "skillLevel": level,
                "efficiency": round(efficiency, 2),
                "todayTaskCount": task_count,
                "score": round(score, 1),
                "reasons": reasons,
            })
        scored.sort(key=lambda r: -r["score"])
        return {
            "found": True,
            "taskId": int(task_id),
            "processId": process_id,
            "processName": task.process_name_snapshot,
            "weights": DISPATCH_WEIGHTS,
            "candidates": scored[:max(1, int(limit or 3))],
            "excluded": excluded[:10],
        }

    async def _load_map(self, employee_ids: list[int]) -> dict[int, int]:
        if not employee_ids:
            return {}
        stmt = select(WorkOrderTask.assignee_id, func.count(WorkOrderTask.id)).where(
            WorkOrderTask.tenant_id == self.tenant_id,
            WorkOrderTask.assignee_id.in_(employee_ids),
            WorkOrderTask.status.in_(TASK_OPEN),
        ).group_by(WorkOrderTask.assignee_id)
        return {int(a): int(c or 0) for a, c in (await self.session.execute(stmt)).all() if a}

    async def employee_workload(self, employee_ids: list[int]) -> dict:
        load = await self._load_map([int(i) for i in employee_ids])
        return {"capacityPerDay": DEFAULT_CAPACITY_PER_DAY,
                "items": [{"employeeId": eid, "openTaskCount": load.get(eid, 0),
                           "loadRatio": round(load.get(eid, 0) / DEFAULT_CAPACITY_PER_DAY, 2)}
                          for eid in (int(i) for i in employee_ids)]}

    async def _device_free_score(self, device_id: int) -> float:
        device = await self.session.get(Device, int(device_id))
        if device is None:
            return 0.5
        if device.status not in ("ACTIVE", "RUNNING", "IDLE"):
            return 0.0
        stmt = select(func.count(WorkOrderTask.id)).where(
            WorkOrderTask.tenant_id == self.tenant_id,
            WorkOrderTask.device_id == int(device_id),
            WorkOrderTask.status.in_(("DISPATCHED", "RUNNING")),
        )
        running = int((await self.session.execute(stmt)).scalar() or 0)
        return 0.0 if running else 1.0

    async def device_occupancy(self, device_ids: list[int] | None = None) -> dict:
        stmt = select(Device).where(Device.tenant_id == self.tenant_id)
        if device_ids:
            stmt = stmt.where(Device.id.in_([int(i) for i in device_ids]))
        devices = list((await self.session.execute(stmt)).scalars().all())
        ids = [int(d.id) for d in devices]
        if not ids:
            return {"items": []}
        stmt = select(WorkOrderTask.device_id, func.count(WorkOrderTask.id)).where(
            WorkOrderTask.tenant_id == self.tenant_id,
            WorkOrderTask.device_id.in_(ids),
            WorkOrderTask.status.in_(("DISPATCHED", "RUNNING")),
        ).group_by(WorkOrderTask.device_id)
        busy = {int(a): int(c or 0) for a, c in (await self.session.execute(stmt)).all() if a}
        items = []
        for device in devices:
            running = busy.get(int(device.id), 0)
            items.append({
                "deviceId": device.id,
                "deviceCode": device.code,
                "deviceName": device.name,
                "status": device.status,
                "runningTaskCount": running,
                "utilization": 1.0 if running else 0.0,
            })
        return {"items": items}


__all__ = ["AgentEvidence", "DEFAULT_CAPACITY_PER_DAY", "DISPATCH_WEIGHTS"]
