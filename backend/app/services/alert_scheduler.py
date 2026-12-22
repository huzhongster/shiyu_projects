"""告警扫描调度器（内置 asyncio 定时任务，零外部依赖）。

启动时立刻扫描一次（保证看板数据新鲜），之后按配置周期运行：

- ``alert_scan_interval_hours == 24``：每天在本地时间 ``alert_scan_hour`` 整点执行
- 其它值：每 ``alert_scan_interval_hours`` 小时执行一次

扫描本身是同步 SQLAlchemy 逻辑，通过 ``asyncio.to_thread`` 放到线程池执行，
避免阻塞事件循环（SSE / HTTP 不受影响）。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import SessionLocal
from app.realtime.broker import broker
from app.repositories.repositories import AuditRepository
from app.services.alert_service import AlertScanService

log = get_logger("app.alert_scheduler")


def _scan_once_sync() -> dict:
    """在线程里跑一次全项目扫描，并广播结果。"""
    with SessionLocal() as db:
        svc = AlertScanService(db)
        result = svc.scan(project_id=None, actor="system")
        AuditRepository(db).log(
            actor="system",
            action="alert.scan",
            target=",".join(str(i) for i in result.project_ids),
            detail=(
                f"created={result.created} updated={result.updated} "
                f"resolved={result.resolved} reopened={result.reopened} "
                f"cleaned={result.cleaned}"
            ),
        )
        db.commit()
        payload = result.as_dict()
    broker.publish_sync("alerts.scanned", payload)
    return payload


def seconds_until_next_run(now: datetime, interval_hours: int, hour: int) -> float:
    """计算距下一次扫描的秒数。"""
    if interval_hours == 24:
        target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds()
    return float(interval_hours * 3600)


async def run_daily_scan_loop() -> None:
    """后台常驻任务：启动即扫一次，随后按周期循环。"""
    settings = get_settings()
    if not settings.alert_scan_enabled:
        log.info("告警自动扫描已关闭（ALERT_SCAN_ENABLED=false）")
        return

    try:
        payload = await asyncio.to_thread(_scan_once_sync)
        log.info("告警启动扫描完成", extra={"scan": payload})
    except Exception as exc:  # noqa: BLE001 - 调度任务不可因单次失败退出
        log.warning("告警启动扫描失败", extra={"error": str(exc)})

    while True:
        delay = seconds_until_next_run(
            datetime.now(), settings.alert_scan_interval_hours, settings.alert_scan_hour
        )
        log.info(
            "告警扫描进入等待",
            extra={"next_run_in_seconds": round(delay), "interval_hours": settings.alert_scan_interval_hours},
        )
        await asyncio.sleep(delay)
        try:
            payload = await asyncio.to_thread(_scan_once_sync)
            log.info("告警定时扫描完成", extra={"scan": payload})
        except Exception as exc:  # noqa: BLE001
            log.warning("告警定时扫描失败", extra={"error": str(exc)})
