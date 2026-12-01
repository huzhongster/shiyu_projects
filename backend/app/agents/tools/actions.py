"""写操作工具：派工采纳、异常升级。

三个硬约束：

1. **必须经过 ``interrupt_on`` 人工确认**后才可能被调用（builder 保证）；
2. **幂等**：同一个 ``idempotencyKey`` 只会生效一次，重复调用返回首次结果，
   防止用户连点两次产生两条派工记录；
3. **只调 Service**：不直接写业务表，状态机校验交给既有 Service，
   这样才能复用它们的权限/状态流转/审计逻辑。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode


class AgentActions:
    def __init__(self, session: Any, tenant_id: int, *, agent_code: str = "",
                 run_id: int | None = None, operator_id: int | None = None,
                 operator_name: str | None = None) -> None:
        self.session = session
        self.tenant_id = int(tenant_id)
        self.agent_code = agent_code
        self.run_id = run_id
        self.operator_id = operator_id
        self.operator_name = operator_name

    async def _already_done(self, key: str) -> dict | None:
        from app.models.agent import AgentActionLog

        if not key:
            return None
        stmt = select(AgentActionLog).where(
            AgentActionLog.tenant_id == self.tenant_id,
            AgentActionLog.idempotency_key == key,
            AgentActionLog.ok.is_(True),
        ).limit(1)
        row = (await self.session.execute(stmt)).scalars().first()
        if row is None:
            return None
        return {"duplicate": True, "key": key, "result": row.result}

    async def _log(self, action: str, target_type: str, target_id: Any, key: str,
                   result: Any, ok: bool) -> None:
        from app.models.agent import AgentActionLog

        self.session.add(AgentActionLog(
            tenant_id=self.tenant_id,
            action=action,
            target_type=target_type,
            target_id=int(target_id) if target_id else None,
            result=result,
            ok=bool(ok),
            idempotency_key=key or None,
            operator_id=self.operator_id,
            operator_name=self.operator_name,
            run_id=self.run_id,
            agent_code=self.agent_code,
        ))
        await self.session.flush()

    # -------------------------------------------------------------- 派工
    async def apply_dispatch_plan(self, items: list[dict], *,
                                  idempotency_key: str = "",
                                  note: str = "") -> dict:
        from app.services.task_service import TaskService

        if not items:
            return {"ok": False, "applied": [], "skipped": [],
                    "message": "没有可执行的派工项"}
        cache = await self._already_done(idempotency_key)
        if cache is not None:
            return {**cache, "ok": True, "applied": [], "skipped": []}

        service = TaskService(self.session)
        applied: list[dict] = []
        skipped: list[dict] = []
        for raw in items[:50]:
            task_id = int(raw.get("taskId") or 0)
            employee_id = int(raw.get("employeeId") or 0)
            if not task_id or not employee_id:
                skipped.append({"taskId": task_id, "reason": "缺少 taskId/employeeId"})
                continue
            try:
                data = await service.dispatch(task_id, {
                    "assigneeType": "EMPLOYEE",
                    "assigneeId": employee_id,
                    "qty": raw.get("qty"),
                })
            except AppError as exc:
                skipped.append({"taskId": task_id, "reason": exc.message,
                                "code": int(exc.code)})
                continue
            except Exception as exc:  # noqa: BLE001
                skipped.append({"taskId": task_id, "reason": f"派工失败：{exc}"})
                continue
            applied.append({
                "taskId": task_id,
                "assigneeName": data.get("assigneeName"),
                "status": data.get("status"),
            })

        result = {
            "ok": bool(applied),
            "appliedCount": len(applied),
            "skippedCount": len(skipped),
            "applied": applied,
            "skipped": skipped,
            "note": note or None,
        }
        await self._log("DISPATCH_APPLY", "task",
                        applied[0]["taskId"] if applied else None,
                        idempotency_key, result, bool(applied))
        return result

    # -------------------------------------------------------------- 升级
    async def escalate_exception(self, andon_id: int, *, escalate_to: str = "",
                                 note: str = "",
                                 idempotency_key: str = "") -> dict:
        from app.services.andon_service import AndonService

        key = idempotency_key or f"escalate:{andon_id}"
        cache = await self._already_done(key)
        if cache is not None:
            return {**cache, "ok": True}
        service = AndonService(self.session)
        try:
            data = await service.escalate(int(andon_id),
                                          {"note": note or "Agent 建议升级",
                                           "escalateTo": escalate_to or None})
        except AppError as exc:
            result = {"ok": False, "andonId": int(andon_id), "message": exc.message,
                      "code": int(exc.code)}
            await self._log("ANDON_ESCALATE", "andon", andon_id, key, result, False)
            return result
        result = {
            "ok": True,
            "andonId": int(andon_id),
            "andonNo": data.get("andonNo"),
            "level": data.get("level"),
            "escalateTo": data.get("escalateTo"),
            "message": "已升级",
        }
        await self._log("ANDON_ESCALATE", "andon", andon_id, key, result, True)
        return result


__all__ = ["AgentActions"]
