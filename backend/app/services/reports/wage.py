"""人事类报表：工资报表。

口径（PRD-05 §4.1）：``应发合计 = 计件 + 计时 + 点数 − 扣款 + 调整``，
数据来自工资核算结果 :class:`WageDetail`，锁定状态取 :class:`WagePeriod`。
"""

from __future__ import annotations

from sqlalchemy import select

from app.models.wage import WageDetail, WagePeriod
from app.services.base import dec, month_of
from app.services.reports.common import (
    Column,
    ReportContext,
    ReportResult,
    safe_div,
)

PAY_LABELS = {"PIECE": "计件", "TIME": "计时", "POINT": "点数"}


class WageSheetReport:
    code = "WAGE_SHEET"
    name = "工资报表"
    group = "人事"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        month = month_of(req.month) if req.month else month_of(req.date_to)

        clause = [
            WageDetail.tenant_id == ctx.tenant_id,
            WageDetail.is_deleted == 0,
            WageDetail.period_month == month,
        ]
        employee_ids = req.ids("employeeIds") or req.ids("employeeId")
        if employee_ids:
            clause.append(WageDetail.employee_id.in_(employee_ids))
        dept_ids = req.ids("deptIds")
        if dept_ids:
            member_ids = [eid for eid, meta in lookups.employees.items() if meta.get("deptId") in dept_ids] or [0]
            clause.append(WageDetail.employee_id.in_(member_ids))

        rows_raw = (
            await ctx.session.execute(
                select(WageDetail).where(*clause).order_by(WageDetail.employee_id.asc())
            )
        ).scalars().all()

        period = (
            await ctx.session.execute(
                select(WagePeriod).where(
                    WagePeriod.tenant_id == ctx.tenant_id, WagePeriod.period_month == month
                ).limit(1)
            )
        ).scalars().first()
        locked = bool(period and period.status == "LOCKED")

        buckets: dict[int, dict] = {}
        for item in rows_raw:
            slot = buckets.setdefault(int(item.employee_id), {
                "employeeNo": item.employee_no or "-",
                "employeeName": item.employee_name or lookups.employee_name(item.employee_id),
                "pieceQty": 0.0, "pieceAmount": 0.0,
                "timeMinutes": 0.0, "timeAmount": 0.0,
                "pointQty": 0.0, "pointAmount": 0.0,
                "adjustAmount": 0.0, "deductAmount": 0.0, "roundAdjust": 0.0,
                "totalAmount": 0.0, "reportCount": 0, "days": 0,
            })
            slot["pieceQty"] += float(dec(item.piece_qty))
            slot["pieceAmount"] += float(dec(item.piece_amount))
            slot["timeMinutes"] += float(dec(item.time_minutes))
            slot["timeAmount"] += float(dec(item.time_amount))
            slot["pointQty"] += float(dec(item.point_qty))
            slot["pointAmount"] += float(dec(item.point_amount))
            slot["adjustAmount"] += float(dec(item.adjust_amount))
            slot["deductAmount"] += float(dec(item.deduct_amount))
            slot["roundAdjust"] += float(dec(item.round_adjust))
            slot["totalAmount"] += float(dec(item.total_amount))
            slot["reportCount"] += int(item.report_count or 0)
            if item.work_date:
                slot["days"] += 1

        rows: list[dict] = []
        for employee_id, slot in buckets.items():
            meta = lookups.employees.get(employee_id, {})
            payable = round(
                slot["pieceAmount"] + slot["timeAmount"] + slot["pointAmount"]
                - slot["deductAmount"] + slot["adjustAmount"] + slot["roundAdjust"], 2
            )
            rows.append({
                "employeeId": employee_id,
                "employeeNo": slot["employeeNo"],
                "employeeName": slot["employeeName"],
                "deptName": lookups.depts.get(meta.get("deptId") or 0, "-"),
                "teamName": lookups.teams.get(meta.get("teamId") or 0, "-"),
                "periodMonth": month,
                "pieceQty": round(slot["pieceQty"], 4),
                "pieceAmount": round(slot["pieceAmount"], 2),
                "timeHours": round(slot["timeMinutes"] / 60, 2),
                "timeAmount": round(slot["timeAmount"], 2),
                "pointQty": round(slot["pointQty"], 4),
                "pointAmount": round(slot["pointAmount"], 2),
                "adjustAmount": round(slot["adjustAmount"], 2),
                "deductAmount": round(slot["deductAmount"], 2),
                "payableAmount": payable,
                "reportCount": slot["reportCount"],
                "attendDays": slot["days"],
                "avgDaily": round(safe_div(payable, slot["days"], 2), 2),
                "locked": locked,
                "lockedAt": period.locked_at.isoformat(sep=" ") if (period and period.locked_at) else None,
            })
        rows.sort(key=lambda r: r["payableAmount"], reverse=True)

        total_payable = sum(r["payableAmount"] for r in rows)
        difference = round(total_payable - sum(r["pieceAmount"] + r["timeAmount"] + r["pointAmount"]
                                               - r["deductAmount"] + r["adjustAmount"] for r in rows), 2)
        kpis = [
            {"key": "payableAmount", "label": "应发合计", "value": round(total_payable, 2), "unit": "元",
             "tone": "brand"},
            {"key": "pieceAmount", "label": "计件工资", "value": round(sum(r["pieceAmount"] for r in rows), 2),
             "unit": "元"},
            {"key": "employeeCount", "label": "核算人数", "value": len(rows), "unit": "人"},
            {"key": "periodMonth", "label": "核算月份", "value": month,
             "unit": "已锁定" if locked else "未锁定", "tone": "warn" if not locked else "default"},
        ]
        chart = {
            "type": "bar",
            "categories": [r["employeeName"] for r in rows[:15]],
            "series": [
                {"name": "计件", "type": "bar", "data": [r["pieceAmount"] for r in rows[:15]], "unit": "元", "axis": 0, "stack": "wage"},
                {"name": "计时", "type": "bar", "data": [r["timeAmount"] for r in rows[:15]], "unit": "元", "axis": 0, "stack": "wage"},
                {"name": "点数", "type": "bar", "data": [r["pointAmount"] for r in rows[:15]], "unit": "元", "axis": 0, "stack": "wage"},
                {"name": "应发", "type": "line", "data": [r["payableAmount"] for r in rows[:15]], "unit": "元", "axis": 1},
            ],
        }
        columns = [
            Column("employeeNo", "工号", width=90),
            Column("employeeName", "姓名", width=100, fixed=True),
            Column("deptName", "部门", width=130),
            Column("teamName", "班组", width=110),
            Column("periodMonth", "核算月份", width=100),
            Column("pieceQty", "计件数量", "number", width=100, align="right", summable=True),
            Column("pieceAmount", "计件工资", "money", width=110, align="right", summable=True),
            Column("timeHours", "计时工时(h)", "number", width=110, align="right", summable=True),
            Column("timeAmount", "计时工资", "money", width=110, align="right", summable=True),
            Column("pointQty", "点数", "number", width=90, align="right", summable=True),
            Column("pointAmount", "点数工资", "money", width=110, align="right", summable=True),
            Column("adjustAmount", "调整", "money", width=100, align="right", summable=True),
            Column("deductAmount", "扣款", "money", width=100, align="right", summable=True),
            Column("payableAmount", "应发合计", "money", width=120, align="right", summable=True),
            Column("attendDays", "出勤天数", "number", width=90, align="right"),
            Column("avgDaily", "日均工资", "money", width=110, align="right"),
        ]
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "periodMonth": month,
                "payableAmount": round(total_payable, 2),
                "employeeCount": len(rows),
                "locked": locked,
                "checkDifference": difference,
            },
            meta={"locked": locked, "periodMonth": month,
                  "lockedAt": period.locked_at.isoformat(sep=" ") if (period and period.locked_at) else None,
                  "lockedBy": period.locked_by if period else None},
        )


__all__ = ["WageSheetReport"]
