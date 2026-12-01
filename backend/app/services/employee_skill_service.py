"""员工技能矩阵：派工 Agent 的「技能」维度的唯一数据来源。

口径（与 ``skills/dispatch/SKILL.md`` 一致）：

* ``level`` 1–5 级，默认 2；
* ``efficiency`` 是**相对标准工时的效率系数**，1.0 = 刚好达到标准，
  取 7 日实测 ``actual/standard`` 的中位数的倒数，手工可覆盖；
* 一个人对同一工序只有一条记录（``uq_employee_skill``）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.models.agent import EmployeeSkill
from app.models.master import Employee, Process
from app.services.base import BaseService, as_int

MIN_LEVEL = 1
MAX_LEVEL = 5
MIN_EFFICIENCY = 0.2
MAX_EFFICIENCY = 3.0


class EmployeeSkillService(BaseService):
    """维护 ``employee_skill``。"""

    async def processes(self) -> list[dict[str, Any]]:
        rows = (
            await self.session.scalars(
                select(Process).where(
                    Process.tenant_id == self.tenant_id,
                    Process.is_deleted.is_(False),
                ).order_by(Process.code)
                .limit(500)
            )
        ).all()
        return [
            {
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "category": row.category,
                "standardMinutes": float(row.standard_minutes or 0),
            }
            for row in rows
        ]

    async def employees(self, keyword: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        stmt = select(Employee).where(
            Employee.tenant_id == self.tenant_id,
            Employee.is_deleted.is_(False),
        )
        text = (keyword or "").strip()
        if text:
            stmt = stmt.where(
                (Employee.name.like(f"%{text}%")) | (Employee.employee_no.like(f"%{text}%"))
            )
        rows = (
            await self.session.scalars(
                stmt.order_by(Employee.employee_no).limit(max(1, min(500, limit)))
            )
        ).all()
        if not rows:
            return []
        ids = [row.id for row in rows]
        skills = (
            await self.session.scalars(
                select(EmployeeSkill).where(
                    EmployeeSkill.tenant_id == self.tenant_id,
                    EmployeeSkill.employee_id.in_(ids),
                )
            )
        ).all()
        grouped: dict[int, list[dict[str, Any]]] = {}
        for item in skills:
            grouped.setdefault(item.employee_id, []).append(_skill_payload(item))
        return [
            {
                "id": row.id,
                "employeeNo": row.employee_no,
                "name": row.name,
                "deptId": row.dept_id,
                "position": row.position,
                "status": row.status,
                "skills": grouped.get(row.id, []),
            }
            for row in rows
        ]

    async def of_employee(self, employee_id: int) -> dict[str, Any]:
        employee = await self._employee(employee_id)
        rows = (
            await self.session.scalars(
                select(EmployeeSkill).where(
                    EmployeeSkill.tenant_id == self.tenant_id,
                    EmployeeSkill.employee_id == employee.id,
                ).order_by(EmployeeSkill.process_id)
            )
        ).all()
        return {
            "employeeId": employee.id,
            "employeeNo": employee.employee_no,
            "name": employee.name,
            "skills": [_skill_payload(row) for row in rows],
        }

    async def replace(self, employee_id: int, items: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """整体覆盖 —— 前端一张表提交，全删全建最简单也最不容易出错。"""
        employee = await self._employee(employee_id)
        seen: set[int] = set()
        existing = {
            row.process_id: row
            for row in (
                await self.session.scalars(
                    select(EmployeeSkill).where(
                        EmployeeSkill.tenant_id == self.tenant_id,
                        EmployeeSkill.employee_id == employee.id,
                    )
                )
            ).all()
        }
        kept: list[EmployeeSkill] = []
        for raw in items:
            process_id = as_int(raw.get("processId"), "工序")
            if process_id in seen:
                raise AppError(ErrorCode.VALIDATION, "同一工序不能重复维护技能")
            seen.add(process_id)
            level = int(raw.get("level") or 2)
            if not MIN_LEVEL <= level <= MAX_LEVEL:
                raise AppError(ErrorCode.VALIDATION, f"技能等级应在 {MIN_LEVEL}–{MAX_LEVEL} 之间")
            efficiency = float(raw.get("efficiency") or 1.0)
            if not MIN_EFFICIENCY <= efficiency <= MAX_EFFICIENCY:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"效率系数应在 {MIN_EFFICIENCY}–{MAX_EFFICIENCY} 之间",
                )
            row = existing.get(process_id)
            if row is None:
                row = EmployeeSkill(
                    tenant_id=self.tenant_id, employee_id=employee.id,
                    process_id=process_id, level=level, efficiency=efficiency,
                )
                self.session.add(row)
            row.level = level
            row.efficiency = efficiency
            row.cert_no = (raw.get("certNo") or None)
            row.cert_date = _date(raw.get("certDate"))
            row.expire_date = _date(raw.get("expireDate"))
            row.remark = (raw.get("remark") or None)
            kept.append(row)
        for process_id, row in existing.items():
            if process_id not in seen:
                await self.session.delete(row)
                await self.session.flush()
                continue
        await self.session.flush()
        return await self.of_employee(employee.id)

    async def _employee(self, employee_id: int) -> Employee:
        row = await self.session.scalar(
            select(Employee).where(
                Employee.tenant_id == self.tenant_id,
                Employee.id == int(employee_id),
                Employee.is_deleted.is_(False),
            )
        )
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "员工不存在")
        return row


def _skill_payload(row: EmployeeSkill) -> dict[str, Any]:
    return {
        "processId": row.process_id,
        "level": row.level,
        "efficiency": float(row.efficiency or 1.0),
        "certNo": row.cert_no,
        "certDate": row.cert_date.isoformat() if row.cert_date else None,
        "expireDate": row.expire_date.isoformat() if row.expire_date else None,
        "remark": row.remark,
        "expired": bool(row.expire_date and row.expire_date < dt.date.today()),
    }


def _date(value: Any) -> dt.date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return dt.date.fromisoformat(text[:10])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, f"日期格式不正确：{text}") from exc


__all__ = ["EmployeeSkillService", "MAX_LEVEL", "MIN_LEVEL"]
