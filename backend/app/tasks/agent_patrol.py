"""巡检 Agent 的定时任务。

与 ``scheduler.py`` 的区别：这套任务有**自己的总开关**（``agent_patrol_enabled``），
默认关闭 —— 主动预警会真的调大模型花钱，必须显式打开。

去重有两层：

1. **运行级**：同一租户、同一 Agent、同一天已经跑过就不再跑（``--force`` 可越过）；
2. **数据级**：``agent_finding`` 上有 ``(tenant, agent, finding_key, brief_date)``
   唯一索引，重复巡检只会刷新内容，不会刷出重复预警。

用法::

    python -m app.tasks.agent_patrol --once            # 跑一轮就退出
    python -m app.tasks.agent_patrol --once --force    # 忽略当天已跑过
    python -m app.tasks.agent_patrol --once --agent risk_patrol
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import session_scope

logger = logging.getLogger("app.tasks.agent_patrol")

#: 巡检循环间隔（秒），实际以 ``settings.agent_patrol_interval`` 为准
DEFAULT_INTERVAL = 900
#: 首次启动延迟：等应用跑完冷启动再开始，避免抢占连接池
START_DELAY = 60


def _ctx(tenant_id: int, agent_code: str) -> RequestContext:
    return RequestContext(tenant_id=tenant_id, user_id=None, is_admin=True,
                          device="AGENT", trace_id=f"patrol:{agent_code}")


async def _tenants() -> list[int]:
    from app.models.org import User

    async with session_scope() as session:
        rows = (
            await session.execute(
                select(User.tenant_id).where(User.is_deleted == 0).distinct()
            )
        ).scalars().all()
    return sorted({int(row) for row in rows if row is not None}) or [1]


async def _already_ran(tenant_id: int, agent_code: str) -> bool:
    from app.models.agent import AgentRun

    start = dt.datetime.combine(dt.date.today(), dt.time.min)
    async with session_scope() as session:
        count = await session.scalar(
            select(func.count(AgentRun.id)).where(
                AgentRun.tenant_id == tenant_id,
                AgentRun.agent_code == agent_code,
                AgentRun.trigger == "PATROL",
                AgentRun.created_at >= start,
            )
        )
    return bool(count)


async def _enabled_agents(tenant_id: int) -> list[str]:
    """库里 ``patrol=1`` 且 ``enabled=1`` 的 Agent（默认值来自 registry）。

    没有卡片行（新租户还没打开过 Agent 市场）时按 registry 默认值处理；
    但**卡片存在却全被关掉**时必须是真的不跑 —— 不能用 ``or`` 兜底，否则
    用户关掉巡检开关后第二天又被自动打开。
    """
    from app.agents.registry import PATROL_AGENTS
    from app.models.agent import AgentCatalog

    async with session_scope() as session:
        rows = (
            await session.execute(
                select(AgentCatalog.code, AgentCatalog.patrol, AgentCatalog.enabled)
                .where(AgentCatalog.tenant_id == tenant_id)
            )
        ).all()
    if not rows:
        return list(PATROL_AGENTS)
    return [
        str(code) for code, patrol, enabled in rows
        if code in PATROL_AGENTS and int(patrol or 0) and int(enabled or 0)
    ]


async def patrol_once(*, agent_code: str | None = None, force: bool = False) -> dict:
    """跑一轮巡检。返回统计，便于测试与手工执行时观察。"""
    from app.agents.registry import PATROL_AGENTS
    from app.services.agent_service import run_once

    settings = get_settings()
    if not settings.agent_enabled:
        return {"skipped": "agent_disabled", "agents": []}
    targets = [agent_code] if agent_code else list(PATROL_AGENTS)
    summary: list[dict] = []
    for tenant_id in await _tenants():
        enabled = set(await _enabled_agents(tenant_id))
        for code in targets:
            if code not in enabled:
                continue
            if not force and await _already_ran(tenant_id, code):
                summary.append({"tenant": tenant_id, "agent": code,
                                "skipped": "already_ran_today"})
                continue
            token = set_ctx(_ctx(tenant_id, code))
            try:
                result = await run_once(code=code, ctx=_ctx(tenant_id, code),
                                        trigger="PATROL")
            except Exception as exc:  # noqa: BLE001
                logger.exception("patrol failed: tenant=%s agent=%s", tenant_id, code)
                summary.append({"tenant": tenant_id, "agent": code,
                                "error": type(exc).__name__})
                continue
            finally:
                reset_ctx(token)
            data = result.get("data") or {}
            summary.append({
                "tenant": tenant_id,
                "agent": code,
                "event": result.get("event"),
                "status": data.get("status"),
                "runId": data.get("runId"),
                "elapsedMs": data.get("elapsedMs"),
            })
    return {"agents": summary}


async def _loop(interval: int) -> None:
    await asyncio.sleep(START_DELAY)
    while True:
        try:
            await patrol_once()
        except asyncio.CancelledError:  # pragma: no cover
            raise
        except Exception:  # pragma: no cover
            logger.exception("agent patrol loop crashed")
        await asyncio.sleep(interval)


async def start_patrol() -> list[asyncio.Task]:
    settings = get_settings()
    if not settings.agent_patrol_enabled or not settings.agent_enabled:
        logger.info("agent patrol disabled")
        return []
    interval = max(60, int(settings.agent_patrol_interval or DEFAULT_INTERVAL))
    task = asyncio.create_task(_loop(interval))
    logger.info("agent patrol started", extra={"interval": interval})
    return [task]


async def stop_patrol(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except (asyncio.CancelledError, Exception):  # pragma: no cover
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent 巡检任务")
    parser.add_argument("--once", action="store_true", help="只跑一轮")
    parser.add_argument("--force", action="store_true", help="忽略当天已跑过")
    parser.add_argument("--agent", default=None, help="只跑指定 Agent")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")

    async def _run() -> dict:
        from app.infra.db import dispose_engine, get_engine

        get_engine()
        try:
            return await patrol_once(agent_code=args.agent, force=args.force)
        finally:
            await dispose_engine()

    result = asyncio.run(_run())
    for item in result["agents"]:
        print(item)
    return 0


__all__ = ["main", "patrol_once", "start_patrol", "stop_patrol"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
