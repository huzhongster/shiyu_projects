#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
停线风险监控调度器 (每分钟 cron 式后台任务)
==============================================
内嵌在 server.py (FastAPI) 同进程中运行，随服务启停：

    from tools.downtime_monitor_scheduler import start_monitor_scheduler, stop_monitor_scheduler
    # startup:  start_monitor_scheduler()   (受 DOWNTIME_MONITOR_ENABLED=1 门控)
    # shutdown: stop_monitor_scheduler()

行为：
  - APScheduler AsyncIOScheduler，interval 60s (DOWNTIME_MONITOR_INTERVAL_SEC 可调)，
    max_instances=1 防重入，misfire_grace_time=30；
  - 每轮遍历 APS_REGISTRY 中 monitor.enabled=True 的客户，直接 import 调用
    cli_monitor.run_monitor() (线程池中执行，不阻塞事件循环)；
  - 告警去重：内存记录 {customer: worst_level}，仅当风险等级**升级**时才
    推送通知 (同一进行中停机不会每分钟刷屏)；恢复 normal 后重置。
    产物 JSON 与 Markdown 日报每轮照常落盘 (由 run_monitor 内部完成)；
  - 通知走 tools/notify_service.send_alert (短信/邮件/Webhook，含 Redis 节流兜底)。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("deepagent_plc.monitor_scheduler")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 技能层依赖统一经 core.skill_bridge（P1-5），此处不再注入 skills 路径
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

LEVEL_ORDER = {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}

_scheduler = None
# 各客户最近一次的最高风险等级 (等级升级去重)
_last_levels: dict[str, str] = {}


def _monitor_one_customer(customer: str) -> None:
    """单客户巡检 (同步，在线程池中运行)。"""
    from core.skill_bridge import run_monitor  # noqa: E402

    window = int(os.environ.get("DOWNTIME_MONITOR_WINDOW_MIN", "5"))
    use_influx = os.environ.get("DOWNTIME_MONITOR_USE_INFLUX", "1") == "1"
    try:
        # notify=False：通知由本调度器按「等级升级」策略统一触发
        result = run_monitor(customer, window_min=window, notify=False, use_influx=use_influx)
    except Exception as e:
        logger.warning("[monitor] 客户 %s 巡检失败: %s", customer, e)
        return

    worst = result["summary"]["worst_level"]
    prev = _last_levels.get(customer, "normal")
    if LEVEL_ORDER.get(worst, 0) > LEVEL_ORDER.get(prev, 0):
        # 等级升级 → 推送通知
        try:
            from tools.notify_service import send_alert

            alerts = result.get("alerts", [])
            top = sorted(alerts, key=lambda a: -a.get("ratio_pct", 0))[:3]
            detail = "; ".join(
                f"{a['machine_id']} 停机{a['duration_sec']:.0f}s({a['ratio_pct']}%节拍)"
                for a in top
            ) or "详见班次累计告警"
            label = result.get("meta_input", {}).get("label", customer)
            notify_result = send_alert({
                "level": worst,
                "title": f"【停线风险升级→{worst}】{label}",
                "message": (
                    f"{label} 风险等级 {prev} → {worst}。{detail}。"
                    f"产物: {result.get('artifact', '')} 日报: {result.get('md_report', '')}"
                ),
                "dedup_key": f"downtime:{customer}:{worst}",
                "line": top[0]["machine_id"] if top else "",
            })
            logger.info("[monitor] %s 等级升级 %s→%s 已通知 sent=%s",
                        customer, prev, worst, notify_result.get("sent"))
        except Exception as e:
            logger.error("[monitor] 通知发送异常: %s", e)
    elif LEVEL_ORDER.get(worst, 0) < LEVEL_ORDER.get(prev, 0):
        logger.info("[monitor] %s 风险等级回落 %s→%s", customer, prev, worst)

    _last_levels[customer] = worst


async def _monitor_job() -> None:
    """每分钟一轮：遍历启用监控的客户，线程池并发巡检。"""
    from tools.aps_registry import APS_REGISTRY

    customers = [
        name for name, cfg in APS_REGISTRY.items()
        if (cfg.get("monitor") or {}).get("enabled")
    ]
    if not customers:
        return
    loop = asyncio.get_running_loop()
    await asyncio.gather(*[
        loop.run_in_executor(None, _monitor_one_customer, c) for c in customers
    ])


def start_monitor_scheduler() -> bool:
    """启动每分钟监控调度器。返回是否实际启动。

    门控：环境变量 DOWNTIME_MONITOR_ENABLED=1 才启动 (默认关闭)。
    """
    global _scheduler
    if os.environ.get("DOWNTIME_MONITOR_ENABLED", "0") != "1":
        logger.info("停线监控调度器未启用 (DOWNTIME_MONITOR_ENABLED != 1)")
        return False
    if _scheduler is not None:
        return True

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
    except ImportError:
        logger.error("未安装 apscheduler，请执行: pip install 'apscheduler>=3.10,<4'")
        return False

    interval = int(os.environ.get("DOWNTIME_MONITOR_INTERVAL_SEC", "60"))
    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _monitor_job,
        trigger="interval",
        seconds=interval,
        id="downtime_monitor",
        max_instances=1,
        misfire_grace_time=30,
        coalesce=True,
    )
    _scheduler.start()
    logger.info("停线监控调度器已启动 | interval=%ds", interval)
    return True


def stop_monitor_scheduler() -> None:
    """停止调度器 (server shutdown 时调用)。"""
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
            logger.info("停线监控调度器已停止")
        except Exception as e:
            logger.warning("停线监控调度器停止异常: %s", e)
        _scheduler = None
