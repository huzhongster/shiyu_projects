"""人事类报表：员工绩效。

效率口径（PRD-05 §3.2）：``效率 = Σ(良品数 × 工序标准工时) ÷ Σ实际工时``；
标准工时来自 :class:`Process.standard_minutes`（分钟/件）。缺失标准工时的工序
计入 ``coverageRate`` 缺口提示，避免效率被人为抬高。
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.models.master import Process
from app.models.work_report import WorkReport
from app.services.base import dec
from app.services.reports.common import (
    Column,
    ReportContext,
    ReportResult,
    pct,
    safe_div,
)

EFFICIENCY_WARN_HIGH = 200.0
EFFICIENCY_WARN_LOW = 20.0


class EmployeePerfReport:
    code = "EMPLOYEE_PERF"
    name = "员工绩效"
    group = "人事"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        clause = ctx.report_clause()

        employee_ids = req.ids("employeeIds") or req.ids("employeeId")
        if employee_ids:
            clause.append(WorkReport.reporter_id.in_(employee_ids))
        team_ids = req.ids("teamIds")
        if team_ids:
            member_ids = [
                eid for eid, meta in lookups.employees.items() if meta.get("teamId") in team_ids
            ] or [0]
            clause.append(WorkReport.reporter_id.in_(member_ids))

        allowed = await ctx.allowed_user_ids()
        if allowed is not None:
            clause.append(WorkReport.reporter_user_id.in_(allowed))

        agg_rows = (
            await ctx.session.execute(
                select(
                    WorkReport.reporter_id,
                    WorkReport.process_id,
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                    func.coalesce(func.sum(WorkReport.duration_min), 0),
                    func.coalesce(func.sum(WorkReport.wage_amount), 0),
                    func.count(WorkReport.id),
                    func.count(func.distinct(func.date(WorkReport.end_at))),
                    func.max(WorkReport.reporter_name),
                )
                .where(*clause, WorkReport.reporter_id.isnot(None))
                .group_by(WorkReport.reporter_id, WorkReport.process_id)
            )
        ).all()

        standard = {
            pid: float(dec(minutes))
            for pid, minutes in (
                await ctx.session.execute(
                    select(Process.id, Process.standard_minutes).where(
                        Process.tenant_id == ctx.tenant_id
                    )
                )
            ).all()
        }

        buckets: dict[int, dict] = {}
        for row in agg_rows:
            employee_id = int(row[0])
            slot = buckets.setdefault(employee_id, {
                "name": row[8] or lookups.employee_name(employee_id),
                "good": 0.0, "defect": 0.0, "minutes": 0.0, "wage": 0.0,
                "reports": 0, "days": 0, "standardMinutes": 0.0,
                "coveredGood": 0.0, "processes": set(),
            })
            good = float(dec(row[2]))
            slot["good"] += good
            slot["defect"] += float(dec(row[3]))
            slot["minutes"] += float(dec(row[4]))
            slot["wage"] += float(dec(row[5]))
            slot["reports"] += int(row[6] or 0)
            slot["days"] = max(slot["days"], int(row[7] or 0))
            slot["processes"].add(row[1])
            unit_minutes = standard.get(int(row[1] or 0), 0.0)
            if unit_minutes > 0:
                slot["standardMinutes"] += good * unit_minutes
                slot["coveredGood"] += good

        rows: list[dict] = []
        for employee_id, slot in buckets.items():
            meta = lookups.employees.get(employee_id, {})
            actual_minutes = slot["minutes"]
            std_minutes = slot["standardMinutes"]
            efficiency = pct(std_minutes, actual_minutes, 1) if actual_minutes else 0.0
            total_qty = slot["good"] + slot["defect"]
            warn = ""
            if efficiency > EFFICIENCY_WARN_HIGH:
                warn = "效率异常偏高"
            elif efficiency and efficiency < EFFICIENCY_WARN_LOW:
                warn = "效率偏低"
            rows.append({
                "employeeId": employee_id,
                "employeeNo": meta.get("no") or "-",
                "employeeName": slot["name"],
                "deptName": lookups.depts.get(meta.get("deptId") or 0, "-"),
                "teamName": lookups.teams.get(meta.get("teamId") or 0, "-"),
                "position": meta.get("position") or "-",
                "goodQty": round(slot["good"], 4),
                "defectQty": round(slot["defect"], 4),
                "totalQty": round(total_qty, 4),
                "defectRate": pct(slot["defect"], total_qty, 2),
                "reportCount": slot["reports"],
                "attendDays": slot["days"],
                "actualHours": round(actual_minutes / 60, 2),
                "standardHours": round(std_minutes / 60, 2),
                "efficiency": efficiency,
                "qtyPerDay": round(safe_div(slot["good"], slot["days"], 2), 2),
                "qtyPerHour": round(safe_div(slot["good"], actual_minutes / 60, 2), 2) if actual_minutes else 0.0,
                "coverageRate": pct(slot["coveredGood"], slot["good"], 2) if slot["good"] else 0.0,
                "pieceWage": round(slot["wage"], 2),
                "processCount": len([p for p in slot["processes"] if p]),
                "warning": warn,
            })
        rows.sort(key=lambda r: r["goodQty"], reverse=True)

        if str(req.get("sort") or "").startswith("efficiency") or req.sort_field == "efficiency":
            rows.sort(key=lambda r: r["efficiency"], reverse=req.sort_dir == "desc")

        total_good = sum(r["goodQty"] for r in rows)
        total_defect = sum(r["defectQty"] for r in rows)
        total_hours = sum(r["actualHours"] for r in rows)
        avg_efficiency = pct(sum(r["standardHours"] for r in rows), total_hours, 1) if total_hours else 0.0
        kpis = [
            {"key": "employeeCount", "label": "参与人数", "value": len(rows), "unit": "人", "tone": "brand"},
            {"key": "goodQty", "label": "良品总数", "value": round(total_good, 2), "unit": "件"},
            {"key": "avgEfficiency", "label": "平均效率", "value": avg_efficiency, "unit": "%",
             "tone": "warn" if avg_efficiency > EFFICIENCY_WARN_HIGH else "default"},
            {"key": "totalHours", "label": "总工时", "value": round(total_hours, 2), "unit": "h"},
        ]
        coverage = round(sum(r["coverageRate"] for r in rows) / len(rows), 2) if rows else 0.0
        chart = {
            "type": "line",
            "categories": [r["employeeName"] for r in rows[:15]],
            "series": [
                {"name": "良品数", "type": "bar", "data": [r["goodQty"] for r in rows[:15]], "unit": "件", "axis": 0},
                {"name": "效率", "type": "line", "data": [r["efficiency"] for r in rows[:15]], "unit": "%", "axis": 1},
            ],
        }
        columns = [
            Column("employeeNo", "工号", width=90),
            Column("employeeName", "姓名", width=100, fixed=True),
            Column("deptName", "部门", width=120),
            Column("teamName", "班组", width=110),
            Column("position", "岗位", width=110),
            Column("goodQty", "良品数", "number", width=100, align="right", summable=True),
            Column("defectQty", "不良数", "number", width=90, align="right", summable=True),
            Column("defectRate", "不良率", "percent", width=90, align="right"),
            Column("reportCount", "报工次数", "number", width=90, align="right", summable=True),
            Column("attendDays", "出勤天数", "number", width=90, align="right"),
            Column("actualHours", "实际工时(h)", "number", width=110, align="right", summable=True),
            Column("standardHours", "标准工时(h)", "number", width=110, align="right", summable=True),
            Column("efficiency", "效率", "percent", width=90, align="right"),
            Column("qtyPerDay", "日均产量", "number", width=100, align="right"),
            Column("pieceWage", "计件工资", "money", width=110, align="right", summable=True),
        ]
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "goodQty": round(total_good, 4),
                "defectQty": round(total_defect, 4),
                "avgEfficiency": avg_efficiency,
                "coverageRate": coverage,
                "employeeCount": len(rows),
            },
            meta={"coverageRate": coverage, "warnHigh": EFFICIENCY_WARN_HIGH,
                  "warnLow": EFFICIENCY_WARN_LOW},
        )


__all__ = ["EmployeePerfReport"]
