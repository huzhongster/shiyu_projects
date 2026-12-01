"""进程内定时任务（``asyncio`` 循环，无外部依赖）。

为什么不用 Celery：仓库里虽声明了 ``celery``，但没有任何 broker 配置与 worker
启动方式，生产上等于不存在。进程内 ``asyncio`` 任务对「每天跑几次的清理与提醒」
足够，且不需要新部署单元。多副本部署时应把 ``APP_BILLING_SCHEDULER_ENABLED``
只在一个副本上打开，或改用外置调度器。

当前任务：

- ``close_expired_orders``：关闭超时未支付订单（每 5 分钟）；
- ``expiry_notices``：到期预警站内信（每天 ``APP_BILLING_NOTICE_HOUR`` 点后一次）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from app.core.config import get_settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import session_scope

logger = logging.getLogger("app.tasks")

#: 订单关单巡检间隔（秒）
CLOSE_INTERVAL = 300
#: 提醒任务巡检间隔（秒）
NOTICE_INTERVAL = 3600


def _ctx(tenant_id: int) -> RequestContext:
    """任务使用的上下文：系统身份、租户隔离、无用户权限。"""
    return RequestContext(tenant_id=tenant_id, user_id=None, trace_id="scheduler")


async def _tenants() -> list[int]:
    from sqlalchemy import select

    from app.models.org import User

    async with session_scope() as session:
        rows = (
            await session.execute(
                select(User.tenant_id).where(User.is_deleted == 0).distinct()
            )
        ).scalars().all()
    return sorted({int(row) for row in rows if row is not None}) or [1]


async def close_expired_orders() -> dict:
    from app.services.billing_service import OrderService

    total = 0
    if not get_settings().billing_enabled:
        return {"closed": 0, "skipped": "billing_disabled"}
    for tenant_id in await _tenants():
        token = set_ctx(_ctx(tenant_id))
        try:
            async with session_scope() as session:
                result = await OrderService(session).close_expired()
                await session.commit()
                total += int(result.get("closed") or 0)
        except Exception:  # pragma: no cover - 单租户失败不影响其它租户
            logger.exception("close_expired_orders failed", extra={"tenant": tenant_id})
        finally:
            reset_ctx(token)
    return {"closed": total}


async def expiry_notices(*, at: dt.datetime | None = None) -> dict:
    from app.services.billing_service import ExpiryNoticeService

    settings = get_settings()
    if not settings.billing_enabled:
        return {"scanned": 0, "sent": 0, "skipped": 0, "reason": "billing_disabled"}
    scanned = sent = skipped = 0
    for tenant_id in await _tenants():
        token = set_ctx(_ctx(tenant_id))
        try:
            async with session_scope() as session:
                result = await ExpiryNoticeService(session).run(at=at, tenant_id=tenant_id)
                await session.commit()
                scanned += int(result.get("scanned") or 0)
                sent += int(result.get("sent") or 0)
                skipped += int(result.get("skipped") or 0)
        except Exception:  # pragma: no cover
            logger.exception("expiry_notices failed", extra={"tenant": tenant_id})
        finally:
            reset_ctx(token)
    return {"scanned": scanned, "sent": sent, "skipped": skipped}


async def _loop(name: str, interval: int, func) -> None:
    while True:
        try:
            await func()
        except asyncio.CancelledError:  # pragma: no cover
            raise
        except Exception:  # pragma: no cover
            logger.exception("scheduled task crashed", extra={"task": name})
        await asyncio.sleep(interval)


def _notice_due(moment: dt.datetime) -> bool:
    settings = get_settings()
    return moment.hour >= int(settings.billing_notice_hour or 8)


async def _notice_loop() -> None:
    """每小时醒一次；当天已过提醒时刻且尚未写记录时才真正执行。"""
    from app.models.billing import AccountExpiryNotice
    from sqlalchemy import func as sa_func, select

    while True:
        try:
            moment = dt.datetime.now()
            if not _notice_due(moment):
                await asyncio.sleep(NOTICE_INTERVAL)
                continue
            today = moment.date()
            async with session_scope() as session:
                done = (
                    await session.execute(
                        select(sa_func.count(AccountExpiryNotice.id)).where(
                            AccountExpiryNotice.created_at >= dt.datetime.combine(today, dt.time.min)
                        )
                    )
                ).scalar()
            if not done:
                await expiry_notices()
        except asyncio.CancelledError:  # pragma: no cover
            raise
        except Exception:  # pragma: no cover
            logger.exception("notice loop crashed")
        await asyncio.sleep(NOTICE_INTERVAL)


async def start_scheduler() -> list[asyncio.Task]:
    """启动后台任务；返回任务句柄，供 lifespan 关闭时取消。"""
    settings = get_settings()
    if not settings.billing_enabled or not settings.billing_scheduler_enabled:
        logger.info("billing scheduler disabled")
        return []
    tasks = [
        asyncio.create_task(_loop("close_expired_orders", CLOSE_INTERVAL, close_expired_orders)),
        asyncio.create_task(_notice_loop()),
    ]
    logger.info("billing scheduler started", extra={"tasks": len(tasks)})
    return tasks


async def stop_scheduler(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except (asyncio.CancelledError, Exception):  # pragma: no cover
            pass


__all__ = [
    "CLOSE_INTERVAL",
    "NOTICE_INTERVAL",
    "close_expired_orders",
    "expiry_notices",
    "start_scheduler",
    "stop_scheduler",
]
