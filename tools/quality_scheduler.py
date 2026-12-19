#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
质量指标（SPC / CPK / CMK）定时任务调度器
==========================================
内嵌在 server.py (FastAPI) 同进程中运行，随服务启停：

    from tools.quality_scheduler import (
        start_quality_scheduler, stop_quality_scheduler,
    )
    # startup:  start_quality_scheduler()   (QUALITY_MONITOR_ENABLED=1 门控)
    # shutdown: stop_quality_scheduler()

行为（APScheduler AsyncIOScheduler）：
  - 每日 02:00  批量计算 SPC 控制限（对启用规格限的参数，窗口 -30d）
  - 每日 03:00  批量计算 CPK（量产期能力指数，窗口 -30d）
  - 每周日 04:00 批量计算 CMK（验收期设备能力指数，窗口 -24h 最近 50 点）
  - 每分钟       对启用规格限且已有控制限的参数执行 SPC 判异（西部电气 8 准则）

每个批量任务写入 quality_calculation_log 统计执行情况；
单参数失败不影响整批（错误隔离）。

环境变量：
  QUALITY_MONITOR_ENABLED    1 启用（默认 0）
  QUALITY_JOB_MAX_WORKERS    线程池上限（默认 4）
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("deepagent_plc.quality_scheduler")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_PROJECT_ROOT),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_scheduler: Any = None
_executor: ThreadPoolExecutor | None = None


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        max_workers = max(1, min(int(os.environ.get("QUALITY_JOB_MAX_WORKERS", "4")), 16))
        _executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="quality")
    return _executor


def _enabled_specs() -> List[Dict[str, Any]]:
    """拉取启用状态的规格限参数（全部 bucket）。"""
    from quality_control import quality_repo

    return quality_repo.list_enabled_specs()


def _log_calculation(
    task_type: str,
    status: str,
    duration_ms: int,
    item_count: int,
    error_msg: Optional[str] = None,
) -> None:
    from quality_control import quality_repo

    try:
        quality_repo.create_calculation_log({
            "task_type": task_type,
            "device_id": None,
            "metric_field": None,
            "status": status,
            "duration_ms": duration_ms,
            "item_count": item_count,
            "error_msg": error_msg,
            "executed_at": _now_str(),
        })
    except Exception as e:  # noqa: BLE001
        logger.warning("质量计算日志写入失败: %s", e)


def _run_in_executor(fn, *args):
    """在后台线程池中同步执行一个批量任务（避免阻塞事件循环）。"""
    loop = asyncio.get_running_loop()
    return loop.run_in_executor(_get_executor(), fn, *args)


# ──────────────────────────────────────────────────────────────
# 定时任务
# ──────────────────────────────────────────────────────────────

def _job_spc_control_limits() -> Dict[str, Any]:
    """每日 02:00：批量计算 SPC 控制限。"""
    from quality_control.spc_calculator import batch_calculate_control_limits

    t0 = time.monotonic()
    specs = _enabled_specs()
    if not specs:
        logger.info("质量调度：无启用规格限，跳过 SPC 控制限批量计算")
        _log_calculation("spc_control_limit", "success", 0, 0)
        return {"task": "spc_control_limit", "skipped": True}

    result = batch_calculate_control_limits(specs, window="-30d")
    duration_ms = int((time.monotonic() - t0) * 1000)
    status = "success" if result["failed"] == 0 else "partial"
    _log_calculation(
        "spc_control_limit", status, duration_ms,
        result["total"], f"失败 {len(result['failed'])} 项" if result["failed"] else None,
    )
    logger.info(
        "SPC 控制限批量计算完成 | total=%d success=%d failed=%d",
        result["total"], result["success"], len(result["failed"]),
    )
    return result


def _job_spc_xbar_r_limits() -> Dict[str, Any]:
    """每日 02:05：批量计算 Xbar-R 子组控制限（n=5，窗口 -30d）。"""
    from quality_control.spc_calculator import batch_calculate_xbar_r_limits

    t0 = time.monotonic()
    specs = _enabled_specs()
    if not specs:
        logger.info("质量调度：无启用规格限，跳过 Xbar-R 控制限批量计算")
        _log_calculation("spc_xbar_r_limits", "success", 0, 0)
        return {"task": "spc_xbar_r_limits", "skipped": True}

    result = batch_calculate_xbar_r_limits(specs, window="-30d", subgroup_size=5)
    duration_ms = int((time.monotonic() - t0) * 1000)
    status = "success" if result["failed"] == 0 else "partial"
    _log_calculation(
        "spc_xbar_r_limits", status, duration_ms,
        result["total"], f"失败 {len(result['failed'])} 项" if result["failed"] else None,
    )
    logger.info(
        "Xbar-R 控制限批量计算完成 | total=%d success=%d failed=%d",
        result["total"], result["success"], len(result["failed"]),
    )
    return result


def _job_cpk() -> Dict[str, Any]:
    """每日 03:00：批量计算 CPK（量产期）。"""
    from quality_control.capability_calculator import batch_calculate_cpk

    t0 = time.monotonic()
    specs = _enabled_specs()
    if not specs:
        logger.info("质量调度：无启用规格限，跳过 CPK 批量计算")
        _log_calculation("cpk", "success", 0, 0)
        return {"task": "cpk", "skipped": True}

    result = batch_calculate_cpk(specs, window="-30d")
    duration_ms = int((time.monotonic() - t0) * 1000)
    status = "success" if result["failed"] == 0 else "partial"
    _log_calculation(
        "cpk", status, duration_ms,
        result["total"], f"失败 {len(result['failed'])} 项" if result["failed"] else None,
    )
    logger.info(
        "CPK 批量计算完成 | total=%d success=%d failed=%d",
        result["total"], result["success"], len(result["failed"]),
    )
    return result


def _job_cmk() -> Dict[str, Any]:
    """每周日 04:00：批量计算 CMK（验收期设备能力）。"""
    from quality_control.capability_calculator import batch_calculate_cmk

    t0 = time.monotonic()
    specs = _enabled_specs()
    if not specs:
        logger.info("质量调度：无启用规格限，跳过 CMK 批量计算")
        _log_calculation("cmk", "success", 0, 0)
        return {"task": "cmk", "skipped": True}

    result = batch_calculate_cmk(specs, window="-24h")
    duration_ms = int((time.monotonic() - t0) * 1000)
    status = "success" if result["failed"] == 0 else "partial"
    _log_calculation(
        "cmk", status, duration_ms,
        result["total"], f"失败 {len(result['failed'])} 项" if result["failed"] else None,
    )
    logger.info(
        "CMK 批量计算完成 | total=%d success=%d failed=%d",
        result["total"], result["success"], len(result["failed"]),
    )
    return result


def _job_spc_rule_eval() -> Dict[str, Any]:
    """每分钟：对启用规格限的参数执行 SPC 判异（西部电气 8 准则）。"""
    from quality_control.spc_rule_engine import batch_evaluate

    specs = _enabled_specs()
    if not specs:
        return {"task": "spc_rule_eval", "skipped": True, "total": 0}

    result = batch_evaluate(specs)
    if result.get("alarm_count"):
        logger.warning(
            "SPC 判异本轮命中 %d 条告警 | total=%d evaluated=%d",
            result["alarm_count"], result["total"], result["evaluated"],
        )
    return result


# ──────────────────────────────────────────────────────────────
# 调度器启停
# ──────────────────────────────────────────────────────────────

def start_quality_scheduler() -> bool:
    """启动质量指标调度器。返回是否实际启动。

    门控：环境变量 QUALITY_MONITOR_ENABLED=1 才启动（默认关闭）。
    """
    global _scheduler
    if os.environ.get("QUALITY_MONITOR_ENABLED", "0") != "1":
        logger.info("质量指标调度器未启用 (QUALITY_MONITOR_ENABLED != 1)")
        return False
    if _scheduler is not None:
        return True

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
    except ImportError:
        logger.error("未安装 apscheduler，请执行: pip install 'apscheduler>=3.10,<4'")
        return False

    _scheduler = AsyncIOScheduler()
    # 每日 02:00 SPC 控制限批量
    _scheduler.add_job(
        _job_spc_control_limits,
        trigger="cron", hour=2, minute=0,
        id="quality_spc_control_limits_daily",
        max_instances=1, misfire_grace_time=3600, coalesce=True,
    )
    # 每日 02:05 Xbar-R 子组控制限批量（错峰，避免与 02:00 同时拉取）
    _scheduler.add_job(
        _job_spc_xbar_r_limits,
        trigger="cron", hour=2, minute=5,
        id="quality_spc_xbar_r_daily",
        max_instances=1, misfire_grace_time=3600, coalesce=True,
    )
    # 每日 03:00 CPK 批量
    _scheduler.add_job(
        _job_cpk,
        trigger="cron", hour=3, minute=0,
        id="quality_cpk_daily",
        max_instances=1, misfire_grace_time=3600, coalesce=True,
    )
    # 每周日 04:00 CMK 批量
    _scheduler.add_job(
        _job_cmk,
        trigger="cron", day_of_week="sun", hour=4, minute=0,
        id="quality_cmk_weekly",
        max_instances=1, misfire_grace_time=7200, coalesce=True,
    )
    # 每分钟 SPC 判异评估
    _scheduler.add_job(
        _job_spc_rule_eval,
        trigger="interval", seconds=60,
        id="quality_spc_rule_eval",
        max_instances=1, misfire_grace_time=30, coalesce=True,
    )
    _scheduler.start()
    logger.info("质量指标调度器已启动（SPC 控制限 02:00 / Xbar-R 02:05 / CPK 03:00 / CMK 每周日 04:00 / 判异每分钟）")
    return True


def stop_quality_scheduler() -> None:
    """停止调度器与线程池（server shutdown 时调用）。"""
    global _scheduler, _executor
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
            logger.info("质量指标调度器已停止")
        except Exception as e:  # noqa: BLE001
            logger.warning("质量指标调度器停止异常: %s", e)
        _scheduler = None
    if _executor is not None:
        try:
            _executor.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _executor = None


def run_once(task: str = "spc_rule_eval") -> Dict[str, Any]:
    """同步执行一次指定任务（供 CLI / 手动测试调用）。

    task: spc_control_limits | spc_xbar_r_limits | cpk | cmk | spc_rule_eval
    """
    jobs = {
        "spc_control_limits": _job_spc_control_limits,
        "spc_xbar_r_limits": _job_spc_xbar_r_limits,
        "cpk": _job_cpk,
        "cmk": _job_cmk,
        "spc_rule_eval": _job_spc_rule_eval,
    }
    fn = jobs.get(task)
    if fn is None:
        raise ValueError(f"未知任务: {task}，可选 {sorted(jobs)}")
    return asyncio.run(fn())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import sys as _sys

    task = _sys.argv[1] if len(_sys.argv) > 1 else "spc_rule_eval"
    result = run_once(task)
    print(f"任务 {task} 完成: {result}")
