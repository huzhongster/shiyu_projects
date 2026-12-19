#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
供应链数据定时任务调度器（APScheduler）
==========================================
内嵌在 server.py (FastAPI) 同进程中运行，随服务启停：

    from tools.scm_scheduler import (
        start_scm_scheduler, stop_scm_scheduler,
    )
    # startup:  start_scm_scheduler()   (SCM_MONITOR_ENABLED=1 门控)
    # shutdown: stop_scm_scheduler()

行为（AsyncIOScheduler）：
  - 每日 02:30  需求预测重算 → forecast_result（每次插入新批次，保留历史快照）
  - 每 10 分钟   交付风险巡检 → delivery_risk（先清空旧快照再重算，避免重复行）

数据源：
  - aps_sales_orders + engine_forecast（预测引擎）
  - 只写 production_scm 新表，不触碰任何现有表。

环境变量：
  SCM_MONITOR_ENABLED    1 启用（默认 0）
  SCM_JOB_MAX_WORKERS    线程池上限（默认 2）
  SCM_DEFAULT_CUSTOMER   客户键（默认 lixiang_l9）
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger("deepagent_plc.scm_scheduler")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 技能层依赖统一经 core.skill_bridge（P1-5），此处只需项目根/后端包目录
for _p in [
    str(_PROJECT_ROOT),
    str(_PROJECT_ROOT / "production_scm"),
]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_CUSTOMER = "lixiang_l9"

_scheduler: Any = None
_executor: ThreadPoolExecutor | None = None


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _get_customer() -> str:
    return os.environ.get("SCM_DEFAULT_CUSTOMER", DEFAULT_CUSTOMER)


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        max_workers = max(1, min(int(os.environ.get("SCM_JOB_MAX_WORKERS", "2")), 8))
        _executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="scm")
    return _executor


def _run_in_executor(fn, *args):
    """在后台线程池中同步执行一个批量任务（避免阻塞事件循环）。"""
    loop = asyncio.get_running_loop()
    return loop.run_in_executor(_get_executor(), fn, *args)


# ──────────────────────────────────────────────────────────────
# 定时任务
# ──────────────────────────────────────────────────────────────

def _job_forecast_recalc() -> Dict[str, Any]:
    """每日 02:30：重算需求预测并落库（每次插入新批次，保留历史快照）。"""
    from production_scm import repo as scm_repo
    from core.skill_bridge import fetch_sales_orders
    from core.skill_bridge import forecast_demand

    customer = _get_customer()
    t0 = time.monotonic()
    start = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
    end = datetime.now().strftime("%Y-%m-%d")
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("销售订单读取失败: %s", e)
        return {"task": "forecast_recalc", "customer": customer, "error": str(e)}

    if not orders:
        logger.info("供应链调度：无销售订单，跳过预测重算")
        return {"task": "forecast_recalc", "customer": customer, "n_categories": 0}

    locked = [o for o in orders if o.get("is_locked")]
    result = forecast_demand(orders, horizon=6, locked_orders=locked)
    calc_at = _now_str()
    n = 0
    for cat in result["categories"]:
        scm_repo.save_forecast_result({
            "customer": customer,
            "category": cat["category"],
            "horizon": cat["forecast_horizon"],
            "history_months": cat["history_months"],
            "history_values": cat["history_values"],
            "forecast_values": cat["forecast_values"],
            "forecast_total": cat["forecast_total"],
            "locked_floor": cat["locked_floor"],
            "method": cat["method"],
            "calculated_at": calc_at,
        })
        n += 1
    duration_ms = int((time.monotonic() - t0) * 1000)
    logger.info(
        "需求预测重算完成 | customer=%s categories=%d duration_ms=%d",
        customer, n, duration_ms,
    )
    return {"task": "forecast_recalc", "customer": customer,
            "n_categories": n, "duration_ms": duration_ms}


def _job_delivery_risk() -> Dict[str, Any]:
    """每 10 分钟：交付风险巡检（快照式：清旧写新）。"""
    from production_scm import repo as scm_repo
    from core.skill_bridge import fetch_sales_orders

    customer = _get_customer()
    t0 = time.monotonic()
    # 注意：APS 按“订单日期”过滤，交付日期普遍晚于订单日期；
    # 取 -30d~+90d 使交付日期覆盖过去+未来，风险等级才能呈现 low/medium/high 分布
    start = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    end = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("销售订单读取失败: %s", e)
        return {"task": "delivery_risk", "customer": customer, "error": str(e)}

    today = datetime.now().date()
    # 本轮巡检时间点（先固定：写入与清理共用同一时间戳，
    # 避免"跨秒边界"时 delete 用更新的 now 误删本轮刚写入的数据）
    checked_at = _now_str()
    n = 0
    for od in orders:
        if od.get("delivery_status") == "已交付":
            continue
        due = od.get("due_date")
        if isinstance(due, datetime):
            due_dt = due.date()
        elif isinstance(due, str):
            try:
                due_dt = datetime.strptime(due, "%Y-%m-%d").date()
            except ValueError:
                continue
        else:
            continue
        days_left = (due_dt - today).days
        if days_left <= 7:
            level, score, reason = "high", 85, f"距交付仅 {days_left} 天"
        elif days_left <= 14:
            level, score, reason = "medium", 60, f"距交付 {days_left} 天"
        else:
            level, score, reason = "low", 20, f"距交付 {days_left} 天，正常"
        if od.get("is_locked") and level != "high":
            score = min(score + 15, 100)
            if score >= 60:
                level = "medium"
                reason = "大客户锁单订单，重点跟踪"
        scm_repo.save_delivery_risk({
            "order_id": od.get("order_id"),
            "customer_id": od.get("customer_id"),
            "product_code": od.get("product_code"),
            "due_date": due_dt.strftime("%Y-%m-%d"),
            "days_left": days_left,
            "risk_level": level,
            "risk_score": score,
            "reason": reason,
            "checked_at": checked_at,
        })
        n += 1

    # 快照式刷新：清理早于本轮巡检时间点的旧记录，避免历史脏数据堆叠
    # （先写后删，删除条件严格小于本轮时间点 → 本轮数据必然保留）
    try:
        scm_repo.delete_delivery_risks_before(checked_at)
    except Exception as e:  # noqa: BLE001
        logger.warning("交付风险旧快照清理失败: %s", e)

    duration_ms = int((time.monotonic() - t0) * 1000)
    if n > 0:
        logger.info(
            "交付风险巡检完成 | customer=%s rows=%d duration_ms=%d",
            customer, n, duration_ms,
        )
    return {"task": "delivery_risk", "customer": customer,
            "n_rows": n, "duration_ms": duration_ms}


# ──────────────────────────────────────────────────────────────
# 调度器启停
# ──────────────────────────────────────────────────────────────

def start_scm_scheduler() -> bool:
    """启动供应链调度器。返回是否实际启动。

    门控：环境变量 SCM_MONITOR_ENABLED=1 才启动（默认关闭）。
    """
    global _scheduler
    if os.environ.get("SCM_MONITOR_ENABLED", "0") != "1":
        logger.info("供应链调度器未启用 (SCM_MONITOR_ENABLED != 1)")
        return False
    if _scheduler is not None:
        return True

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
    except ImportError:
        logger.error("未安装 apscheduler，请执行: pip install 'apscheduler>=3.10,<4'")
        return False

    _scheduler = AsyncIOScheduler()
    # 每日 02:30 需求预测重算
    _scheduler.add_job(
        _job_forecast_recalc,
        trigger="cron", hour=2, minute=30,
        id="scm_forecast_recalc_daily",
        max_instances=1, misfire_grace_time=3600, coalesce=True,
    )
    # 每 10 分钟交付风险巡检
    _scheduler.add_job(
        _job_delivery_risk,
        trigger="interval", minutes=10,
        id="scm_delivery_risk_check",
        max_instances=1, misfire_grace_time=60, coalesce=True,
    )
    _scheduler.start()
    logger.info("供应链调度器已启动（预测重算 每日 02:30 / 交付风险巡检 每 10 分钟）")
    return True


def stop_scm_scheduler() -> None:
    """停止调度器与线程池（server shutdown 时调用）。"""
    global _scheduler, _executor
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
            logger.info("供应链调度器已停止")
        except Exception as e:  # noqa: BLE001
            logger.warning("供应链调度器停止异常: %s", e)
        _scheduler = None
    if _executor is not None:
        try:
            _executor.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _executor = None


def run_once(task: str = "delivery_risk") -> Dict[str, Any]:
    """同步执行一次指定任务（供 CLI / 手动测试调用）。

    task: forecast_recalc | delivery_risk
    """
    jobs = {
        "forecast_recalc": _job_forecast_recalc,
        "delivery_risk": _job_delivery_risk,
    }
    fn = jobs.get(task)
    if fn is None:
        raise ValueError(f"未知任务: {task}，可选 {sorted(jobs)}")
    return fn()  # 任务函数均为同步实现，直接执行


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import sys as _sys

    task = _sys.argv[1] if len(_sys.argv) > 1 else "delivery_risk"
    result = run_once(task)
    print(f"任务 {task} 完成: {result}")
