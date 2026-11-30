# -*- coding: utf-8 -*-
"""例行化巡检的定时调度器 —— APScheduler 单进程后台调度。

## 为什么是 APScheduler 而不是自己写线程

巡检计划是**用户可改的 5 段 cron**（前端「巡检计划与调度」页直接编辑）。
自己写 ``time.sleep`` 轮询要么精度差，要么得重造 cron 解析。APScheduler 的
``BackgroundScheduler`` + ``CronTrigger.from_crontab`` 正好覆盖需求，且只用
默认线程池，不需要 broker（Celery 在这台机器上没有消息中间件，别用）。

## 三层保护

**1. 每条计划单独注册 job，单条失败不影响其它。**
``reload_jobs`` 里逐个 ``try/except``：一条脏 cron 曾经能让 jac 的整个调度器
哑掉（一条异常打断循环，后面所有计划都没注册上）。现在脏计划被跳过并记日志，
其余照常跑；``GET /inspect/scheduler`` 会把 ``desired != registered`` 暴露出来。

**2. ``_run_one`` 永不抛异常。**
APScheduler 的 job 抛异常只会写进自己的 logger，进程不会挂，但会把这次执行
标成 error 并不再重试。巡检本身已经在 ``inspect_service.run_task`` 里把失败
落成 ``inspect_run.status='failed'``，所以这里只需要兜住「连台账都写不进去」
（磁盘满、库被删）这种极端情况。

**3. pytest 下自动关闭。**
``is_enabled()`` 检测 ``"pytest" in sys.modules`` 就直接不启动。否则每个用
``TestClient`` 的测试都会拉起一个后台线程去查 MES，跑一遍套件要几百秒，还会
在测试之间互相干扰。要手工验证调度行为时用 ``INSPECT_SCHEDULER=1`` 也不行 ——
那是给**非 pytest 进程**用的开关。

## 一分钟一次的对账 job

APScheduler 的 job 是**注册时快照**的。用户在页面上改了 cron / 停用计划，是写进
SQLite 的，注册表并不知道。所以另起一个每 60 秒跑一次的 ``__sync__`` job，比对
``task_id+cron+enabled+revision`` 的指纹，变了才整体重载 —— 既保证「改完 60 秒内
生效」，又不至于每分钟都重建 job（重建会重置 next_run_time 的抖动）。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import sys
import threading
from typing import Any

__all__ = [
    "TZ_NAME",
    "TZ",
    "SYNC_SECONDS",
    "is_enabled",
    "start",
    "shutdown",
    "reload_jobs",
    "status",
    "next_runs",
]

LOGGER = logging.getLogger("huaxiang.inspect.scheduler")

TZ_NAME = "Asia/Shanghai"
try:  # pragma: no cover - 取决于系统 tzdata
    from zoneinfo import ZoneInfo

    TZ: dt.tzinfo = ZoneInfo(TZ_NAME)
except Exception:  # pragma: no cover
    TZ = dt.timezone(dt.timedelta(hours=8))

#: 对账周期（秒）。
SYNC_SECONDS = 60

#: 单次巡检最多容忍多少秒的 misfire（进程卡住/机器休眠后补跑窗口）。
MISFIRE_GRACE = 180

#: 默认工作线程数。巡检全是 MES 只读聚合，3 条并发足够，也不至于把正式库压满。
WORKERS = 3

_SYNC_JOB_ID = "__inspect_sync__"
_LOCK = threading.RLock()
_STATE: dict[str, Any] = {"scheduler": None, "fingerprint": "", "startedAt": None, "error": None}


# ------------------------------------------------------------------ 开关
def _kill_switch() -> bool:
    """``INSPECT_SCHEDULER=0/off/false/no`` 时整个调度器不启用。"""
    raw = str(os.getenv("INSPECT_SCHEDULER", "")).strip().lower()
    return raw in {"0", "false", "off", "no"}


def is_enabled() -> bool:
    """是否允许启动后台调度。**pytest 进程里恒为 False**。"""
    if _kill_switch():
        return False
    if "pytest" in sys.modules:
        return False
    return True


def _job_id(task_id: str) -> str:
    return f"inspect:{task_id}"


def _fmt(moment: Any) -> str | None:
    if moment is None:
        return None
    try:
        return moment.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (AttributeError, ValueError, OSError):  # pragma: no cover
        return None


# ------------------------------------------------------------------ 执行
def _run_one(task_id: str, trigger: str = "cron") -> None:
    """job 入口 —— **绝不向外抛异常**。"""
    try:
        from services import inspect_service

        result = inspect_service.run_task(task_id, trigger=trigger)
        LOGGER.info(
            "巡检完成 | %s | status=%s hits=%s new=%s resolved=%s notified=%s",
            task_id,
            result.get("status"),
            result.get("hits"),
            result.get("newHits"),
            result.get("resolved"),
            result.get("notified"),
        )
    except BaseException as exc:  # noqa: BLE001 - 调度线程的最后一道网
        LOGGER.exception("巡检任务异常退出 | %s | %s: %s", task_id, type(exc).__name__, exc)


# ------------------------------------------------------------------ 注册
def _desired_jobs() -> tuple[dict[str, dict[str, Any]], str]:
    """从 DB 读出「应该注册哪些 job」，同时算出配置指纹。"""
    from services import inspect_service

    inspect_service.seed_plans()
    plans = inspect_service.list_plans()["items"]
    desired: dict[str, dict[str, Any]] = {}
    parts: list[str] = []
    for plan in sorted(plans, key=lambda item: item["taskId"]):
        parts.append(
            f"{plan['taskId']}:{plan['cron']}:{int(plan['enabled'])}:{plan['revision']}"
        )
        if plan["enabled"] and plan["cronValid"]:
            desired[_job_id(plan["taskId"])] = plan
    return desired, hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def reload_jobs() -> dict[str, Any]:
    """把 DB 里的计划同步到调度器。返回注册结果（供 ``/scheduler`` 诊断）。"""
    with _LOCK:
        scheduler = _STATE.get("scheduler")
        if scheduler is None:
            return {"registered": 0, "added": [], "removed": [], "skipped": [], "running": False}
        try:
            from apscheduler.triggers.cron import CronTrigger
        except ImportError:  # pragma: no cover
            return {"registered": 0, "added": [], "removed": [], "skipped": [], "running": False}

        try:
            desired, fingerprint = _desired_jobs()
        except Exception as exc:  # noqa: BLE001 - 台账读不到时不动现有注册
            LOGGER.warning("巡检计划读取失败，保留现有注册 | %s: %s", type(exc).__name__, exc)
            return {"registered": 0, "added": [], "removed": [], "skipped": [], "error": str(exc)}

        existing = {job.id for job in scheduler.get_jobs() if job.id != _SYNC_JOB_ID}
        removed: list[str] = []
        for job_id in sorted(existing - set(desired)):
            try:
                scheduler.remove_job(job_id)
                removed.append(job_id)
            except Exception:  # noqa: BLE001 - JobLookupError 之类，删不到就算了
                pass

        added: list[str] = []
        skipped: list[dict[str, str]] = []
        for job_id, plan in desired.items():
            try:
                scheduler.add_job(
                    _run_one,
                    trigger=CronTrigger.from_crontab(plan["cron"], timezone=TZ),
                    id=job_id,
                    name=f"{plan['taskId']} {plan['name']}",
                    kwargs={"task_id": plan["taskId"]},
                    replace_existing=True,
                    coalesce=True,
                    max_instances=1,
                    misfire_grace_time=MISFIRE_GRACE,
                )
                added.append(job_id)
            except Exception as exc:  # noqa: BLE001 - 单条脏计划不许拖垮整体
                skipped.append({"jobId": job_id, "reason": f"{type(exc).__name__}: {exc}"})
                LOGGER.warning("巡检计划注册失败，已跳过 | %s | %s", job_id, exc)

        _STATE["fingerprint"] = fingerprint
        return {
            "registered": len(added),
            "added": added,
            "removed": removed,
            "skipped": skipped,
            "running": bool(getattr(scheduler, "running", False)),
        }


def _sync() -> None:
    """每分钟对账一次：配置没变就什么都不做。"""
    try:
        with _LOCK:
            scheduler = _STATE.get("scheduler")
            if scheduler is None:
                return
        _, fingerprint = _desired_jobs()
        if fingerprint == _STATE.get("fingerprint"):
            return
        LOGGER.info("巡检计划配置有变更，重载调度 | fingerprint=%s", fingerprint[:12])
        reload_jobs()
    except BaseException as exc:  # noqa: BLE001
        LOGGER.warning("巡检对账失败 | %s: %s", type(exc).__name__, exc)


# ------------------------------------------------------------------ 生命周期
def start() -> dict[str, Any]:
    """启动调度器（幂等）。返回 :func:`status`。"""
    if not is_enabled():
        _STATE["error"] = None
        return {
            "enabled": False,
            "running": False,
            "timezone": TZ_NAME,
            "reason": "pytest 进程或 INSPECT_SCHEDULER=0，后台调度未启用",
            "jobs": [],
        }
    with _LOCK:
        scheduler = _STATE.get("scheduler")
        if scheduler is not None and getattr(scheduler, "running", False):
            return status()
        try:
            from apscheduler.executors.pool import ThreadPoolExecutor
            from apscheduler.schedulers.background import BackgroundScheduler
        except ImportError as exc:
            _STATE["error"] = f"APScheduler 未安装：{exc}"
            LOGGER.warning("巡检调度器未启动 | %s", _STATE["error"])
            return {
                "enabled": False,
                "running": False,
                "timezone": TZ_NAME,
                "error": _STATE["error"],
                "jobs": [],
            }

        scheduler = BackgroundScheduler(
            timezone=TZ,
            executors={"default": ThreadPoolExecutor(max_workers=WORKERS)},
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": MISFIRE_GRACE,
            },
        )
        scheduler.start()
        _STATE["scheduler"] = scheduler
        _STATE["startedAt"] = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
        _STATE["error"] = None

        result = reload_jobs()
        try:
            scheduler.add_job(
                _sync,
                trigger="interval",
                seconds=SYNC_SECONDS,
                id=_SYNC_JOB_ID,
                name="巡检计划对账",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=SYNC_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 - 对账 job 加不上不影响巡检本身
            LOGGER.warning("巡检对账 job 注册失败 | %s", exc)

        LOGGER.info(
            "巡检调度器已启动 | timezone=%s workers=%d jobs=%s",
            TZ_NAME,
            WORKERS,
            result.get("registered"),
        )
    return status()


def shutdown() -> dict[str, Any]:
    """停调度器。等**不等**正在跑的 job（``wait=False``）—— 进程要退出了。"""
    with _LOCK:
        scheduler = _STATE.get("scheduler")
        _STATE["scheduler"] = None
        _STATE["fingerprint"] = ""
        if scheduler is None:
            return {"stopped": False, "reason": "未启动"}
        try:
            scheduler.shutdown(wait=False)
        except Exception as exc:  # noqa: BLE001 - 已停或线程已退
            return {"stopped": False, "error": f"{type(exc).__name__}: {exc}"}
        LOGGER.info("巡检调度器已停止")
        return {"stopped": True}


# ------------------------------------------------------------------ 观测
def status() -> dict[str, Any]:
    """调度器状态（``GET /api/v1/inspect/scheduler`` 与 overview 都读它）。"""
    scheduler = _STATE.get("scheduler")
    enabled = is_enabled()
    if scheduler is None:
        return {
            "enabled": enabled,
            "running": False,
            "timezone": TZ_NAME,
            "workers": WORKERS,
            "syncSeconds": SYNC_SECONDS,
            "startedAt": _STATE.get("startedAt"),
            "error": _STATE.get("error") or ("" if enabled else "后台调度未启用（pytest / 开关关闭）"),
            "jobCount": 0,
            "jobs": [],
            "nextRunAt": None,
        }
    jobs: list[dict[str, Any]] = []
    for job in scheduler.get_jobs():
        if job.id == _SYNC_JOB_ID:
            continue
        jobs.append(
            {
                "jobId": job.id,
                "taskId": (job.kwargs or {}).get("task_id", ""),
                "name": job.name,
                "nextRunAt": _fmt(getattr(job, "next_run_time", None)),
            }
        )
    jobs.sort(key=lambda item: (item["nextRunAt"] or "9999", item["taskId"]))
    return {
        "enabled": enabled,
        "running": bool(getattr(scheduler, "running", False)),
        "timezone": TZ_NAME,
        "workers": WORKERS,
        "syncSeconds": SYNC_SECONDS,
        "startedAt": _STATE.get("startedAt"),
        "error": _STATE.get("error"),
        "jobCount": len(jobs),
        "jobs": jobs,
        "nextRunAt": jobs[0]["nextRunAt"] if jobs else None,
    }


def next_runs() -> dict[str, str | None]:
    """``{task_id: nextRunAt}``。计划列表用它给每一行补「下次执行」。"""
    mapping: dict[str, str | None] = {}
    for item in status()["jobs"]:
        mapping[item["taskId"]] = item["nextRunAt"]
    return mapping
