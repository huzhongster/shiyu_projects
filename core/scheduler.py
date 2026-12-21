# -*- coding: utf-8 -*-
"""core.scheduler —— 巡检后台调度器（APScheduler 3.x）。

为什么必须有一个真调度器
    ``services/inspect.py`` 只是"执行一次"的能力。**没有触发器，它仍然是
    一次性的**：谁去按时调用它？这个模块就是答案 —— 按
    ``jac_inspect_task.cron`` 建 Job，到点调 ``inspect.run_task(task_id, cron)``，
    每次留下一条 ``jac_inspect_run`` 台账。

为什么用 APScheduler 而不是 ``asyncio.create_task`` 循环
    * cron 语义（``*/5 * * * *``）自己写解析器容易出边界 bug；
    * ``coalesce=True`` + ``max_instances=1`` 天然解决"上一轮没跑完又到点"；
    * 任务本身是**同步阻塞**的 DB 查询，放在 ``BackgroundScheduler`` 的线程池里
      不会堵塞 FastAPI 的事件循环（``AsyncIOScheduler`` 反而会）。

与 DB 的关系
    DB 是唯一真源。进程内只缓存 ``taskId -> cron`` 的指纹；每 60 秒对账一次，
    前端改过 cron/启停后**无需重启**即可生效。

关闭开关
    ``JAC_INSPECT_ENABLED=0`` 或 ``JAC_ENV=test`` 或检测到 pytest 时整个调度器
    不启动 —— 回归测试不该被后台线程写库干扰（这是本项目踩过的坑）。
"""
from __future__ import annotations

import logging
import os
import sys
import time
from typing import Any

from core.logging_setup import log_context

logger = logging.getLogger("jac_s800.scheduler")

TZ = "Asia/Shanghai"

#: 进程内单例（``BackgroundScheduler`` 只能在 start 之后 bind 线程，重复 start 会抛错）
_scheduler: Any = None
#: ``taskId -> (cron, enabled)`` 的调度指纹，用于增量对账
_fingerprint: dict[str, tuple[str, int]] = {}
#: 对账 Job 的 id
_SYNC_JOB_ID = "inspect:__sync__"


# ============================================================
# 开关
# ============================================================
def is_enabled() -> bool:
    """是否允许启动调度器。

    优先级（高 → 低）：

    1. pytest 进程内 → **永远关闭**（回归不该被后台线程写库干扰）；
    2. ``JAC_INSPECT_ENABLED`` 显式给值 → 听它的（``1`` 可让测试环境也能开，
       用于演练巡检与手工验证；``0`` 用来临时关掉）；
    3. 未显式设置 → 测试环境（``JAC_ENV=test``）默认关闭，生产默认开启。
    """
    if "pytest" in sys.modules:  # 被测试直接 import 进来的场景
        return False

    raw = os.environ.get("JAC_INSPECT_ENABLED")
    flag = (raw if raw is not None else "1").strip().lower()
    if raw is not None and flag in ("1", "true", "yes", "on"):
        return True  # 显式开启：连测试环境也放行
    if flag in ("0", "false", "no", "off"):
        return False
    if (os.environ.get("JAC_ENV") or "").strip().lower() == "test":
        return False
    return True


# ============================================================
# 生命周期
# ============================================================
def start() -> dict[str, Any]:
    """启动调度器并按 DB 里的计划装载 Job（幂等）。"""
    global _scheduler
    enabled = is_enabled()
    logger.info(
        "巡检调度器启用判断 | enabled=%s pytest=%s JAC_INSPECT_ENABLED=%s JAC_ENV=%s",
        enabled, "pytest" in sys.modules,
        os.environ.get("JAC_INSPECT_ENABLED", "-"),
        os.environ.get("JAC_ENV", "-"),
    )
    if not enabled:
        logger.info("巡检调度器未启用（JAC_INSPECT_ENABLED/JAC_ENV/pytest）")
        return {"started": False, "reason": "disabled", "jobs": []}

    if _scheduler is not None and getattr(_scheduler, "running", False):
        logger.info("巡检调度器已在运行，跳过重复启动")
        return status()

    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.executors.pool import ThreadPoolExecutor
    except Exception as exc:  # noqa: BLE001 - 没装依赖时服务仍要能起来
        logger.exception("APScheduler 不可用，巡检退化为手动触发")
        return {"started": False, "reason": f"apscheduler missing: {exc}", "jobs": []}

    started = time.monotonic()
    scheduler = BackgroundScheduler(
        timezone=TZ,
        executors={"default": ThreadPoolExecutor(max_workers=3)},
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 180},
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "APScheduler 已启动 | timezone=%s executor=ThreadPool(3) coalesce=True "
        "max_instances=1 misfire_grace=180s",
        TZ,
    )

    jobs = reload_jobs()
    # 每 60 秒对账一次：前端改了 cron/enabled 不用重启服务
    scheduler.add_job(
        reload_jobs,
        "interval",
        seconds=60,
        id=_SYNC_JOB_ID,
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    for job in jobs:
        logger.info(
            "巡检 Job 已装载 | task_id=%s cron=%s next_run=%s",
            job.get("taskId"), (job.get("cron") or "-"), job.get("nextRunAt"),
        )
    logger.info(
        "巡检调度器已启动 | 装载 %d 个任务 elapsed_ms=%.1f",
        len(jobs), (time.monotonic() - started) * 1000,
    )
    return {"started": True, "jobs": jobs}


def shutdown() -> None:
    """停止调度器（进程退出时调用）。"""
    global _scheduler
    if _scheduler is None:
        logger.debug("巡检调度器未运行，无需停止")
        return
    started = time.monotonic()
    try:
        _scheduler.shutdown(wait=False)
        logger.info(
            "巡检调度器已停止 | elapsed_ms=%.1f",
            (time.monotonic() - started) * 1000,
        )
    except Exception:  # noqa: BLE001
        logger.exception("巡检调度器停止失败")
    finally:
        _scheduler = None
        _fingerprint.clear()


def status() -> dict[str, Any]:
    """调度器现状（``/health`` 与巡检中心用）。"""
    running = bool(_scheduler is not None and getattr(_scheduler, "running", False))
    jobs: list[dict[str, Any]] = []
    if running:
        for job in _scheduler.get_jobs():
            if job.id == _SYNC_JOB_ID:
                continue
            jobs.append({
                "taskId": job.id.split(":", 1)[-1],
                "nextRunAt": job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
                if job.next_run_time else None,
            })
    return {
        "enabled": is_enabled(),
        "running": running,
        "timezone": TZ,
        "jobs": sorted(jobs, key=lambda x: x["nextRunAt"] or ""),
    }


# ============================================================
# Job 对账
# ============================================================
def _desired() -> dict[str, tuple[str, int]]:
    """DB 里的期望状态 ``{taskId: (cron, enabled)}``。"""
    from services import inspect as inspect_service

    out: dict[str, tuple[str, int]] = {}
    for task in inspect_service.list_tasks():
        out[task["taskId"]] = (task["cron"], 1 if task["enabled"] else 0)
    return out


def reload_jobs() -> list[dict[str, Any]]:
    """把 DB 的启停/cron 同步到调度器（只增删改有变化的部分）。"""
    global _fingerprint
    if _scheduler is None:
        return []
    try:
        desired = _desired()
    except Exception as exc:  # noqa: BLE001 - DB 抖动时保留现有 Job，别清空
        logger.exception("巡检计划读取失败，保留现有调度")
        return []

    from apscheduler.triggers.cron import CronTrigger

    added, removed, changed = [], [], []
    for task_id, (cron, enabled) in desired.items():
        job_id = f"inspect:{task_id}"
        prev = _fingerprint.get(task_id)
        if not enabled or not cron:
            if prev is not None:
                _remove(job_id)
                removed.append(task_id)
                _fingerprint.pop(task_id, None)
            continue
        if prev == (cron, enabled):
            continue
        try:
            trigger = CronTrigger.from_crontab(cron, timezone=TZ)
        except Exception:  # noqa: BLE001 - 写错的 cron 只跳过该任务
            logger.exception("巡检计划 cron 非法 | task=%s cron=%s", task_id, cron)
            continue
        _scheduler.add_job(
            _run_one,
            trigger,
            args=[task_id],
            id=job_id,
            replace_existing=True,
            name=f"巡检 {task_id}",
        )
        _fingerprint[task_id] = (cron, enabled)
        (changed if prev is not None else added).append(task_id)

    for task_id in list(_fingerprint):
        if task_id not in desired:
            _remove(f"inspect:{task_id}")
            removed.append(task_id)
            _fingerprint.pop(task_id, None)

    if added or changed or removed:
        logger.info("巡检调度已更新 | 新增 %s 变更 %s 移除 %s", added, changed, removed)
    else:
        logger.debug("巡检调度对账完成（无变化）| tasks=%d", len(desired))
    return list_tasks_jobs()


def list_tasks_jobs() -> list[dict[str, Any]]:
    return status()["jobs"]


def _remove(job_id: str) -> None:
    if _scheduler is None:
        return
    try:
        _scheduler.remove_job(job_id)
    except Exception:  # noqa: BLE001 - Job 不存在时忽略
        logger.warning("移除巡检 Job 失败（可能已不存在）| job_id=%s", job_id, exc_info=True)


# ============================================================
# 触发
# ============================================================
def _run_one(task_id: str) -> None:
    """Job 实体：跑一个巡检计划（异常只记日志，绝不抛出到调度线程）。"""
    from services import inspect as inspect_service

    started = time.monotonic()
    logger.info("巡检任务开始 | task=%s trigger=cron", task_id)
    try:
        with log_context(task_id=task_id, trigger="cron"):
            result = inspect_service.run_task(task_id, trigger_mode="cron")
        logger.info(
            "巡检执行完成 | %s | %s | 扫描 %s / 命中 %s / 新增 %s / %sms",
            task_id, result.get("status"), result.get("scanned"),
            result.get("hits"), result.get("newHits"), result.get("durationMs"),
        )
        logger.info(
            "巡检任务结束 | task=%s status=%s run_id=%s elapsed_ms=%.1f",
            task_id, result.get("status"), result.get("runId"),
            (time.monotonic() - started) * 1000,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "巡检执行失败 | task=%s elapsed_ms=%.1f",
            task_id, (time.monotonic() - started) * 1000,
        )


__all__ = ["start", "shutdown", "status", "reload_jobs", "is_enabled", "TZ"]
