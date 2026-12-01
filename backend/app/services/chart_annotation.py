"""图表拐点检测与确定性归因（P2 后端）。

为什么放在后端且**不调大模型**：

* 拐点位置必须稳定 —— 同一条序列每刷新一次就打在不同位置，用户会失去信任；
* 归因要能点开看证据（哪几张工单、哪个产品、哪道工序），所以必须是真 SQL；
* 大模型只在下游把这些结构化结果写成一句话（见 ``AiBriefingService``）。

检测用两个互补信号，同时满足才算「拐点」，避免把正常波动报成异常：

1. **z-score**：偏离该序列均值超过 ``z_threshold`` 个标准差；
2. **环比突变**：与前一段均值相比变化超过 ``pct_threshold``。

归因口径与首页一致：只统计**计入报工**（``is_reverse = 0`` 且
``approve_status in COUNTED_STATUSES``），按 ``end_at`` 落库日期分组。
"""

from __future__ import annotations

import datetime as dt
import statistics
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.models.master import Process
from app.models.work_order import WorkOrder
from app.models.work_report import WorkReport
from app.repositories.production_repo import COUNTED_STATUSES
from app.services.base import BaseService, dec, get, q4

#: 判定阈值（写死便于单测钉边界）
Z_THRESHOLD = 2.0
PCT_THRESHOLD = 30.0
#: 少于这么多点不做统计（样本太少，z-score 没有意义）
MIN_POINTS = 5


def detect_turning_points(
    values: Sequence[float],
    *,
    labels: Sequence[str] | None = None,
    z_threshold: float = Z_THRESHOLD,
    pct_threshold: float = PCT_THRESHOLD,
    min_points: int = MIN_POINTS,
) -> list[dict[str, Any]]:
    """在一条数值序列上找拐点，返回带证据的列表（按严重度降序）。

    每项 ``{index, label, value, kind, z, pct, severity, reason}``：

    * ``kind``：``"drop"`` 断崖下跌 / ``"peak"`` 异常冲高 / ``"bounce"`` 低位回升；
    * ``severity``：``0~1``，用于前端决定打点大小与颜色，**不是概率**；
    * ``reason``：可直接展示给用户的一句中文解释。
    """
    series = [float(v or 0) for v in values]
    if len(series) < max(min_points, 3):
        return []
    mean = statistics.fmean(series)
    stdev = statistics.pstdev(series)
    if stdev <= 1e-9:
        return []
    out: list[dict[str, Any]] = []
    for index, value in enumerate(series):
        z = (value - mean) / stdev
        # 前一段均值（至少取 2 个点，避免首个点无法评价）
        window = series[max(0, index - 3) : index]
        if not window:
            continue
        base = statistics.fmean(window)
        pct = ((value - base) / base * 100) if base > 0 else (0.0 if value == 0 else 100.0)
        if abs(z) < z_threshold or abs(pct) < pct_threshold:
            continue
        if pct <= 0:
            kind = "drop"
        elif z > 0:
            kind = "peak"
        else:
            kind = "bounce"
        severity = round(min(1.0, max(abs(z) / (z_threshold * 2), abs(pct) / (pct_threshold * 3))), 3)
        label = (labels[index] if labels and index < len(labels) else str(index))
        if kind == "drop":
            reason = f"{label} 产量 {value:g}，比前几日日均 {base:g} 下降 {abs(pct):.0f}%"
        elif kind == "peak":
            reason = f"{label} 产量 {value:g}，比前几日日均 {base:g} 高出 {pct:.0f}%"
        else:
            reason = f"{label} 产量 {value:g}，比前几日日均 {base:g} 变化 {pct:.0f}%"
        out.append(
            {
                "index": index,
                "label": label,
                "value": round(value, 4),
                "kind": kind,
                "z": round(z, 2),
                "pct": round(pct, 1),
                "severity": severity,
                "reason": reason,
            }
        )
    out.sort(key=lambda item: item["severity"], reverse=True)
    return out


class ChartAnnotationService(BaseService):
    """给首页/报表图表打 AI 标注：拐点在哪 + 当天是什么造成的。"""

    async def annotate(self, payload: Mapping[str, Any] | None = None) -> dict:
        """``POST /ai/annotations``。

        入参（都可省略）::

            {"metric": "goodQty", "days": 30, "categories": [...], "series": [...]}

        前端已有一份图表数据时直接传进来，避免重复查库；不传则后端用
        ``OUTPUT_STATS`` 同源口径自行取 30 天良品序列。
        """
        payload = payload or {}
        metric = str(get(payload, "metric") or "goodQty")
        days = self._as_days(get(payload, "days"))
        categories = [str(item) for item in (get(payload, "categories") or [])]
        raw_series = get(payload, "series") or []

        if not categories or not raw_series:
            categories, raw_series = await self._default_series(days)

        values = self._pick_series(raw_series, metric)
        if not values:
            return {"metric": metric, "points": [], "note": "没有可分析的产量序列"}

        points = detect_turning_points(values, labels=categories)
        for point in points:
            point["attribution"] = await self._attribute(point["label"], metric)
        return {
            "metric": metric,
            "days": len(values),
            "mean": round(statistics.fmean(values), 4) if values else 0,
            "points": points,
            "note": (
                "未发现超过阈值的拐点" if not points else f"发现 {len(points)} 处值得关注的波动"
            ),
        }

    # ------------------------------------------------------------ 输入整理
    @staticmethod
    def _as_days(value: Any) -> int:
        try:
            days = int(value) if value not in (None, "") else 30
        except (TypeError, ValueError):
            days = 30
        return max(7, min(days, 90))

    @staticmethod
    def _pick_series(raw_series: Iterable[Any], metric: str) -> list[float]:
        """兼容两种形状：``[{name, data:[...]}]`` 与 ``[[...], [...]]``。"""
        items = list(raw_series)
        if not items:
            return []
        first = items[0]
        if isinstance(first, Mapping):
            for item in items:
                if str(item.get("name")) == metric or str(item.get("key")) == metric:
                    return [float(dec(v)) for v in (item.get("data") or [])]
            data = items[0].get("data") or []
            return [float(dec(v)) for v in data]
        if isinstance(first, (list, tuple)):
            return [float(dec(v)) for v in first]
        return [float(dec(v)) for v in items]

    async def _default_series(self, days: int) -> tuple[list[str], list[list[float]]]:
        """没有前端数据时的兜底：直接按计入报工口径统计日良品量。"""
        today = dt.date.today()
        start_date = today - dt.timedelta(days=days - 1)
        start = dt.datetime.combine(start_date, dt.time.min)
        end = dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min)
        column = func.date(WorkReport.end_at)
        rows = (
            await self.session.execute(
                select(column, func.coalesce(func.sum(WorkReport.good_qty), 0))
                .where(
                    WorkReport.tenant_id == self.tenant_id,
                    WorkReport.is_deleted == 0,
                    WorkReport.is_reverse == 0,
                    WorkReport.approve_status.in_(COUNTED_STATUSES),
                    WorkReport.end_at >= start,
                    WorkReport.end_at < end,
                )
                .group_by(column)
            )
        ).all()
        bucket = {str(day)[:10]: float(q4(value)) for day, value in rows}
        categories = [
            (start_date + dt.timedelta(days=index)).isoformat() for index in range(days)
        ]
        series = [bucket.get(day, 0.0) for day in categories]
        return categories, [series]

    # ------------------------------------------------------------ 归因
    async def _attribute(self, day: str, metric: str) -> dict | None:
        """找出该日产量最大/最小的几张工单，并给出产品与工序。"""
        try:
            date_value = dt.date.fromisoformat(day[:10])
        except ValueError:
            return None
        start = dt.datetime.combine(date_value, dt.time.min)
        end = dt.datetime.combine(date_value + dt.timedelta(days=1), dt.time.min)
        column = WorkReport.defect_qty if metric == "defectQty" else WorkReport.good_qty
        rows = (
            await self.session.execute(
                select(
                    WorkReport.wo_no,
                    WorkReport.process_id,
                    func.coalesce(func.sum(column), 0).label("qty"),
                    func.count(WorkReport.id).label("reports"),
                )
                .where(
                    WorkReport.tenant_id == self.tenant_id,
                    WorkReport.is_deleted == 0,
                    WorkReport.is_reverse == 0,
                    WorkReport.approve_status.in_(COUNTED_STATUSES),
                    WorkReport.end_at >= start,
                    WorkReport.end_at < end,
                )
                .group_by(WorkReport.wo_no, WorkReport.process_id)
                .order_by(func.coalesce(func.sum(column), 0).desc())
                .limit(3)
            )
        ).all()
        if not rows:
            return None
        wo_nos = [row[0] for row in rows if row[0]]
        products: dict[str, str | None] = {}
        if wo_nos:
            detail = (
                await self.session.execute(
                    select(WorkOrder.wo_no, WorkOrder.product_name).where(
                        WorkOrder.tenant_id == self.tenant_id,
                        WorkOrder.wo_no.in_(wo_nos),
                        WorkOrder.is_deleted == 0,
                    )
                )
            ).all()
            products = {str(row[0]): row[1] for row in detail}
        process_ids = {int(row[1]) for row in rows if row[1]}
        processes: dict[int, str] = {}
        if process_ids:
            proc_rows = (
                await self.session.execute(
                    select(Process.id, Process.name).where(
                        Process.tenant_id == self.tenant_id,
                        Process.id.in_(process_ids),
                    )
                )
            ).all()
            processes = {int(row[0]): str(row[1]) for row in proc_rows}
        top = [
            {
                "woNo": row[0],
                "productName": products.get(str(row[0])),
                "processName": processes.get(int(row[1])) if row[1] else None,
                "qty": float(q4(row[2])),
                "reports": int(row[3] or 0),
            }
            for row in rows
        ]
        return {"date": date_value.isoformat(), "topWorkOrders": top}
