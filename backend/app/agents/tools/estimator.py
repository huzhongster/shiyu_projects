"""完工时间预估（确定性算法）。

Agent 只负责**解释**这个结果，不参与计算 —— 否则同一张单两次询问会给出
两个答案，班组长立刻不信了。

算法：

```
remainingMin = Σ(剩余数量 × 工序标准工时)          # 未完工工序
effRatio     = 近 7 天同工序「实际分钟/件 ÷ 标准工时」   # >1 表示比标准慢
workers      = 该工单剩余工序的已派工人数（下限 1）
etaMinutes   = remainingMin × effRatio / workers
eta          = max(now, 最早可开工时刻) + etaMinutes
```

置信区间按 `effRatio` 的样本量收缩：样本 < 3 时给 ±25%，否则 ±12%。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, select

from app.models.base import now
from app.models.master import Process
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport

#: 对齐 app.core.constants.TaskStatus
TASK_DONE = ("DONE", "SKIPPED")
DEFAULT_STD_MINUTES = 30.0


class FinishEstimator:
    def __init__(self, session: Any, tenant_id: int) -> None:
        self.session = session
        self.tenant_id = int(tenant_id)

    async def _std_minutes(self, process_ids: list[int]) -> dict[int, float]:
        if not process_ids:
            return {}
        stmt = select(Process.id, Process.standard_minutes).where(
            Process.tenant_id == self.tenant_id, Process.id.in_(process_ids))
        out: dict[int, float] = {}
        for pid, minutes in (await self.session.execute(stmt)).all():
            value = float(minutes or 0)
            out[int(pid)] = value if value > 0 else DEFAULT_STD_MINUTES
        return out

    async def _efficiency(self, process_ids: list[int], days: int = 7) -> tuple[dict[int, float], dict[int, int]]:
        """返回 ``({processId: 实际/标准}, {processId: 样本数})``。"""
        if not process_ids:
            return {}, {}
        std = await self._std_minutes(process_ids)
        since = (now() - dt.timedelta(days=days)).date()
        stmt = (
            select(
                WorkReport.process_id,
                func.coalesce(func.sum(WorkReport.duration_min), 0),
                func.coalesce(func.sum(WorkReport.good_qty), 0),
                func.count(WorkReport.id),
            )
            .where(
                WorkReport.tenant_id == self.tenant_id,
                WorkReport.is_reverse.is_(False),
                WorkReport.process_id.in_(process_ids),
                WorkReport.report_date >= since,
                WorkReport.duration_min.is_not(None),
            )
            .group_by(WorkReport.process_id)
        )
        ratios: dict[int, float] = {}
        samples: dict[int, int] = {}
        for pid, minutes, good, count in (await self.session.execute(stmt)).all():
            pid = int(pid or 0)
            minutes = float(minutes or 0)
            good = float(good or 0)
            samples[pid] = int(count or 0)
            base = std.get(pid, DEFAULT_STD_MINUTES) * good
            if base <= 0:
                continue
            ratios[pid] = max(0.2, min(4.0, minutes / base))
        return ratios, samples

    async def estimate(self, wo_id: int) -> dict:
        order = await self.session.get(WorkOrder, int(wo_id))
        if order is None or int(order.tenant_id or 0) != self.tenant_id:
            return {"found": False, "woId": int(wo_id), "note": "工单不存在或无权限"}

        stmt = (
            select(WorkOrderTask)
            .where(WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.wo_id == int(wo_id))
            .order_by(WorkOrderTask.seq.asc())
        )
        tasks = list((await self.session.execute(stmt)).scalars().all())
        if not tasks:
            return {"found": True, "woId": int(wo_id), "woNo": order.wo_no,
                    "note": "该工单没有工序任务，无法预估"}

        process_ids = sorted({int(t.process_id) for t in tasks if t.process_id})
        std = await self._std_minutes(process_ids)
        ratios, samples = await self._efficiency(process_ids)

        remaining = [t for t in tasks if t.status not in TASK_DONE]
        remaining_min = 0.0
        step_detail: list[dict] = []
        for task in remaining:
            qty = max(0.0, float(task.plan_qty or 0) - float(task.good_qty or 0))
            pid = int(task.process_id or 0)
            base = std.get(pid, DEFAULT_STD_MINUTES)
            ratio = ratios.get(pid, 1.0)
            minutes = qty * base * ratio
            remaining_min += minutes
            step_detail.append({
                "processName": task.process_name_snapshot,
                "remainingQty": round(qty, 2),
                "standardMinutes": round(base, 2),
                "efficiencyRatio": round(ratio, 2),
                "estimateMinutes": round(minutes, 1),
            })

        workers = {t.assignee_id for t in remaining if t.assignee_id}
        worker_count = max(1, len(workers))
        # 未派工的工序按 1 人串行，已派工的多工序按并行折半（保守）
        if not workers:
            worker_count = 1
        eta_minutes = remaining_min / worker_count
        if len(remaining) > 1 and workers:
            eta_minutes = remaining_min / min(worker_count, len(remaining))

        started = any(t.status in ("DISPATCHED", "RUNNING", "DONE", "SKIPPED") for t in tasks)
        start_point = now() if started else max(
            now(),
            min((t.plan_start_at for t in remaining if t.plan_start_at), default=now()),
        )
        eta_end = start_point + dt.timedelta(minutes=eta_minutes)
        if order.plan_end_at:
            eta_end = max(eta_end, start_point + dt.timedelta(minutes=1))

        total_samples = sum(samples.get(int(t.process_id or 0), 0) for t in remaining)
        spread = 0.25 if total_samples < 3 else 0.12

        slack_hours = None
        verdict = "UNKNOWN"
        if order.plan_end_at:
            slack_hours = round((order.plan_end_at - eta_end).total_seconds() / 3600, 1)
            if slack_hours >= 0:
                verdict = "ON_TIME"
            elif slack_hours >= -8:
                verdict = "TIGHT"
            else:
                verdict = "LATE"

        return {
            "found": True,
            "woId": order.id,
            "woNo": order.wo_no,
            "remainingTaskCount": len(remaining),
            "remainingMinutes": round(remaining_min, 1),
            "workerCount": worker_count,
            "sampleCount": total_samples,
            "etaAt": eta_end.isoformat(timespec="minutes"),
            "etaEarliestAt": (eta_end - dt.timedelta(minutes=eta_minutes * spread)).isoformat(timespec="minutes"),
            "etaLatestAt": (eta_end + dt.timedelta(minutes=eta_minutes * spread)).isoformat(timespec="minutes"),
            "planEndAt": order.plan_end_at.isoformat() if order.plan_end_at else None,
            "slackHours": slack_hours,
            "verdict": verdict,
            "steps": step_detail,
            "assumptions": [
                "标准工时取工序维护值，缺失按 30 分钟/件",
                "效率系数取近 7 天同工序「实际分钟 ÷ 标准分钟」均值",
                "同一工人不并行，未派工工序按 1 人串行",
            ],
        }


__all__ = ["DEFAULT_STD_MINUTES", "FinishEstimator"]
