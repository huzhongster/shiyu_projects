#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 用量统计定时任务调度器（APScheduler）
==========================================
内嵌在 server.py (FastAPI) 同进程中运行，随服务启停：

    from tools.usage_stats_scheduler import (
        start_usage_stats_scheduler, stop_usage_stats_scheduler,
    )
    # startup:  start_usage_stats_scheduler()   (USAGE_STATS_SCHEDULER_ENABLED=1 门控)
    # shutdown: stop_usage_stats_scheduler()

行为（AsyncIOScheduler）：
  - 每日 00:30  重算昨日日聚合 llm_usage_daily（增量 upsert 之外的兜底，
                可修复当日遗漏/手工改数；rebuild 为删除重建，幂等）
  - 每日 03:10  明细日志保留期清理 llm_usage_log（可选，仅当
                USAGE_LOG_RETENTION_DAYS > 0 时注册；日聚合表永久保留）

数据表：
  - llm_usage_log    请求明细（保留期可配）
  - llm_usage_daily  日聚合（不清理）

环境变量：
  USAGE_STATS_SCHEDULER_ENABLED   1 启用（默认 0）
  USAGE_LOG_RETENTION_DAYS        明细保留天数（默认 0 = 永久保留）

CLI 手动触发：
  python tools/usage_stats_scheduler.py rebuild [YYYY-MM-DD]   # 缺省=昨天
  python tools/usage_stats_scheduler.py cleanup                # 按保留期清理
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Union

logger = logging.getLogger("deepagent_plc.usage_stats_scheduler")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

_scheduler: Any = None

StatDate = Union[date, str, None]


def _coerce_stat_date(stat_date: StatDate) -> date:
    """接受 date / 'YYYY-MM-DD' / None(=昨天)。"""
    if stat_date is None:
        return date.today() - timedelta(days=1)
    if isinstance(stat_date, str):
        return datetime.strptime(stat_date, "%Y-%m-%d").date()
    return stat_date


# ──────────────────────────────────────────────────────────────
# 定时任务
# ──────────────────────────────────────────────────────────────

def _job_rebuild_daily(stat_date: StatDate = None) -> Dict[str, Any]:
    """每日 00:30：重算指定日期（缺省昨天）的 llm_usage_daily 聚合。

    删除该日现有聚合行后，按明细表 GROUP BY 重建（幂等兜底，
    可修复崩溃丢写、手工改数等造成的不一致）。
    """
    from core.usage_store import rebuild_daily

    target = _coerce_stat_date(stat_date)
    try:
        result = rebuild_daily(target)
        if result.get("success"):
            logger.info("用量日聚合重算完成 | stat_date=%s rows=%s", target, result.get("rows"))
        else:
            logger.warning("用量日聚合重算失败 | stat_date=%s error=%s", target, result.get("error"))
        return {"task": "rebuild_daily", "stat_date": str(target), **result}
    except Exception as e:  # noqa: BLE001
        logger.exception("用量日聚合重算失败 | stat_date=%s error=%s", target, e)
        return {"task": "rebuild_daily", "stat_date": str(target), "error": str(e)}


def _job_cleanup_logs() -> Dict[str, Any]:
    """每日 03:10：按保留期清理 llm_usage_log 明细（0 = 永久保留）。"""
    from core.usage_store import cleanup_old_logs

    try:
        days = int(os.environ.get("USAGE_LOG_RETENTION_DAYS", "0"))
    except ValueError:
        days = 0
    if days <= 0:
        return {"task": "cleanup_logs", "deleted": 0, "retention_days": 0,
                "note": "USAGE_LOG_RETENTION_DAYS<=0，明细永久保留"}
    try:
        deleted = cleanup_old_logs(days)
        logger.info("用量明细保留期清理完成 | retention_days=%d deleted=%d", days, deleted)
        return {"task": "cleanup_logs", "deleted": deleted, "retention_days": days}
    except Exception as e:  # noqa: BLE001
        logger.exception("用量明细清理失败: %s", e)
        return {"task": "cleanup_logs", "error": str(e), "retention_days": days}


# ──────────────────────────────────────────────────────────────
# 调度器启停
# ──────────────────────────────────────────────────────────────

def start_usage_stats_scheduler() -> bool:
    """启动用量统计调度器。返回是否实际启动。

    门控：环境变量 USAGE_STATS_SCHEDULER_ENABLED=1 才启动（默认关闭）。
    """
    global _scheduler
    if os.environ.get("USAGE_STATS_SCHEDULER_ENABLED", "0") != "1":
        logger.info("用量统计调度器未启用 (USAGE_STATS_SCHEDULER_ENABLED != 1)")
        return False
    if _scheduler is not None:
        return True

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
    except ImportError:
        logger.error("未安装 apscheduler，请执行: pip install 'apscheduler>=3.10,<4'")
        return False

    _scheduler = AsyncIOScheduler()
    # 每日 00:30 重算昨日日聚合（兜底修正增量 upsert）
    _scheduler.add_job(
        _job_rebuild_daily,
        trigger="cron", hour=0, minute=30,
        id="usage_rebuild_daily",
        max_instances=1, misfire_grace_time=3600, coalesce=True,
    )
    # 每日 03:10 明细保留期清理（可选）
    try:
        _retention = int(os.environ.get("USAGE_LOG_RETENTION_DAYS", "0"))
    except ValueError:
        _retention = 0
    if _retention > 0:
        _scheduler.add_job(
            _job_cleanup_logs,
            trigger="cron", hour=3, minute=10,
            id="usage_cleanup_logs",
            max_instances=1, misfire_grace_time=3600, coalesce=True,
        )
    _scheduler.start()
    logger.info(
        "用量统计调度器已启动（日聚合重算 每日 00:30%s）",
        f" / 明细清理 每日 03:10（保留 {_retention} 天）" if _retention > 0 else "",
    )
    return True


def stop_usage_stats_scheduler() -> None:
    """停止调度器（server shutdown 时调用）。"""
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
            logger.info("用量统计调度器已停止")
        except Exception as e:  # noqa: BLE001
            logger.warning("用量统计调度器停止异常: %s", e)
        _scheduler = None


def run_once(task: str = "rebuild", stat_date: StatDate = None) -> Dict[str, Any]:
    """同步执行一次指定任务（供 CLI / 手动测试调用）。

    task: rebuild | cleanup
    """
    jobs = {
        "rebuild": lambda: _job_rebuild_daily(stat_date),
        "cleanup": _job_cleanup_logs,
    }
    fn = jobs.get(task)
    if fn is None:
        raise ValueError(f"未知任务: {task}，可选 {sorted(jobs)}")
    return fn()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    task = sys.argv[1] if len(sys.argv) > 1 else "rebuild"
    arg_date: StatDate = None
    if task == "rebuild" and len(sys.argv) > 2:
        arg_date = sys.argv[2]  # YYYY-MM-DD，缺省=昨天
    result = run_once(task, arg_date)
    print(f"任务 {task} 完成: {result}")
