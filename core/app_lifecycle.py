# -*- coding: utf-8 -*-
"""core.app_lifecycle —— 归档库初始化与 FastAPI 生命周期注册。

与 changcheng_project/core/app_lifecycle.py 同构，差异：

  changcheng_project                    jac_mock_project
  ----------------------------------    ----------------------------------------------
  仅初始化 1 个库（changcheng_plc）      初始化**归档库** jac_agent（MES 库永不建表）
  可选钩子 3 个（用量/人效/质量）          可选钩子 3 个（用量/指标缓存/巡检计划）
  无后台调度器                          有巡检调度器 core.scheduler（APScheduler）

**关键约束**：MES 业务库 ``jac_poc_mes`` 的表结构由
``poc_demo_data/sql/01_mysql_ddl.sql`` 独有，本服务**只读**，绝不建表、
绝不 DROP —— 否则重灌数据或启动服务会互相破坏。

设计取舍：建表失败**不阻断启动**。服务应能带病启动，由 ``/health`` 暴露 DB 状态；
这样没有归档库权限的环境也能跑只读分析接口。
"""
from __future__ import annotations

import contextlib
import os
import time
from typing import Any, Callable

from core.logging_setup import (
    get_logger,
    install_asyncio_exception_handler,
)
from core.startup_diagnostics import get_startup_report, run_startup_probes

logger = get_logger("jac_s800.app_lifecycle")

# 可选补丁钩子：(模块路径, 函数名, 中文描述)
_OPTIONAL_HOOKS: tuple[tuple[str, str, str], ...] = (
    ("core.usage_store", "init_usage_tables", "LLM 用量表"),
    ("core.quality_store", "init_quality_tables", "质量指标缓存表"),
    ("services.inspect", "init_inspect_tables", "巡检计划种子"),
    ("services.graph_sync", "start_worker", "PFMEA 图同步重试线程"),
    ("services.tightening_rootcause_worker", "start_worker", "拧紧根因分析后台生成线程"),
    ("services.nonprod_learning", "start_worker", "非生产候选影子扫描线程"),
    ("services.auth", "ensure_bootstrap_admin", "引导管理员账号"),
)


def _masked(cfg: Any) -> str:
    """配置的脱敏 DSN（优先 dsn()，不含密码）。"""
    try:
        return str(cfg.dsn())
    except Exception:  # noqa: BLE001
        return "<unavailable>"


def init_databases() -> dict[str, Any]:
    """初始化归档库 ``jac_agent`` 的表结构（幂等）。

    Returns:
        ``{"ok": bool, "database": str, "tables": [...], "failed": {...},
           "created_database": bool, "pruned_indexes": [...], "hooks": {...}}``

    任何异常都被捕获并记录，**不向上抛**。
    """
    result: dict[str, Any] = {
        "ok": False,
        "dialect": None,
        "database": None,
        "tables": [],
        "failed": {},
        "created_database": False,
        "pruned_indexes": [],
        "hooks": {},
    }

    # ── 1. 归档库存在性（连系统库检查，不选业务库）──
    #     MySQL: 不指定 database；GaussDB: 连 postgres 管理员库
    step_started = time.monotonic()
    try:
        from core import db_driver
        from core.config_manager import get_db_config
        from db_schema import ensure_database

        cfg = get_db_config("archive_mysql")
        result["dialect"] = cfg.dialect
        bootstrap_database = "postgres" if db_driver.is_gauss(cfg.dialect) else "-"
        logger.info(
            "[startup][archive-db] Step1 检查数据库存在性 | dialect=%s",
            cfg.dialect,
        )
        bootstrap = db_driver.connect(
            cfg,
            autocommit=True,
            database="postgres" if db_driver.is_gauss(cfg.dialect) else None,
        )
        logger.info(
            "[startup][archive-db] Step1 bootstrap 连接成功 | elapsed_ms=%.1f",
            (time.monotonic() - step_started) * 1000,
        )
        try:
            result["created_database"] = ensure_database(bootstrap, cfg.database)
            logger.info(
                "[startup][archive-db] 数据库检查完成 | database=%s created=%s",
                cfg.database, result["created_database"],
            )
        finally:
            with contextlib.suppress(Exception):
                bootstrap.close()
        result["database"] = cfg.database
        logger.info(
            "[startup][archive-db] Step1 完成 | database=%s elapsed_ms=%.1f",
            cfg.database, (time.monotonic() - step_started) * 1000,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "[startup][archive-db] Step1 失败：归档库检查/创建失败；继续尝试直接连目标库建表"
            "（例如 GaussDB 禁止连接 postgres 管理库时，目标库本身仍可能可用）",
        )
        result["bootstrap_error"] = "见上方完整堆栈"
        logger.warning(
            "[startup][archive-db] Step1 失败后继续 Step2 | database=%s elapsed_ms=%.1f",
            result.get("database"), (time.monotonic() - step_started) * 1000,
        )

    # ── 2. 建表 ──
    step_started = time.monotonic()
    try:
        from core import db_driver
        from db_schema import init_all_tables, prune_redundant_indexes

        logger.info(
            "[startup][archive-db] Step2 连接归档库准备建表 | timeout=%ss",
            getattr(cfg, "connect_timeout", "?"),
        )
        conn = db_driver.connect(cfg, autocommit=False, database=cfg.database)
        logger.info(
            "[startup][archive-db] Step2 连接成功 | elapsed_ms=%.1f",
            (time.monotonic() - step_started) * 1000,
        )
        try:
            created = init_all_tables(conn)
            executed = created.get("executed") or []
            failed = created.get("failed") or {}
            logger.info(
                "[startup][archive-db] DDL 完成 | executed=%d failed=%d "
                "failed_items=%s elapsed_ms=%.1f",
                len(executed), len(failed), list(failed)[:10],
                (time.monotonic() - step_started) * 1000,
            )
            result["pruned_indexes"] = prune_redundant_indexes(
                conn, namespace=created.get("namespace") or None,
            )
            logger.info(
                "[startup][archive-db] 冗余索引清理完成 | pruned=%d",
                len(result["pruned_indexes"]),
            )
        finally:
            with contextlib.suppress(Exception):
                conn.close()
        result["namespace"] = created.get("namespace") or cfg.database
        result["tables"] = created["executed"]
        result["failed"].update(created["failed"])
        result["ok"] = not created["failed"]
        logger.info(
            "[startup][archive-db] 归档库初始化完成 | db=%s 建表 %d 张，失败 %d 张，"
            "清理冗余索引 %d 个 elapsed_ms=%.1f",
            result["database"],
            len(created["executed"]),
            len(created["failed"]),
            len(result["pruned_indexes"]),
            (time.monotonic() - step_started) * 1000,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "[startup][archive-db] Step2 失败：归档库建表失败（服务继续启动，由 /health 暴露）",
        )
        result["failed"]["_connection"] = "见上方完整堆栈"
        return result

    # ── 3. 可选补丁钩子（模块缺失 → 跳过）──
    for module_path, func_name, label in _OPTIONAL_HOOKS:
        key = f"{module_path}.{func_name}"
        hook_started = time.monotonic()
        try:
            import importlib

            mod = importlib.import_module(module_path)
        except ModuleNotFoundError as exc:
            # 这两个模块在当前项目尚未实现，属于预期跳过；用 DEBUG 避免噪声
            logger.debug(
                "[startup][archive-db] 钩子模块不存在，跳过 | hook=%s | %s",
                key, exc,
            )
            result["hooks"][key] = "skipped(module missing)"
            continue
        except Exception:
            logger.exception(
                "[startup][archive-db] 钩子模块导入失败 | hook=%s", key,
            )
            result["hooks"][key] = "error: import failed"
            continue
        func: Callable[..., Any] | None = getattr(mod, func_name, None)
        if not callable(func):
            logger.debug(
                "[startup][archive-db] 钩子函数不存在，跳过 | hook=%s", key,
            )
            result["hooks"][key] = "skipped(no hook)"
            continue
        logger.info("[startup][archive-db] 钩子开始 | hook=%s label=%s", key, label)
        try:
            func()
            result["hooks"][key] = "ok"
            logger.info(
                "[startup][archive-db] 钩子完成 | hook=%s label=%s elapsed_ms=%.1f",
                key, label, (time.monotonic() - hook_started) * 1000,
            )
        except Exception:  # noqa: BLE001
            logger.exception(
                "[startup][archive-db] 钩子失败 | hook=%s label=%s", key, label,
            )
            result["hooks"][key] = "error: 见日志"

    logger.info(
        "[startup][archive-db] 初始化汇总 | ok=%s database=%s tables=%d failed=%d hooks=%s",
        result["ok"], result["database"], len(result["tables"]),
        len(result["failed"]), result["hooks"],
    )
    return result


def register_lifecycle(app: Any) -> None:
    """把启动/关闭钩子挂到 FastAPI 实例上。

    启动：归档库建表 → 外部依赖探测 → 巡检调度器（``core.scheduler``）。
    关闭：停调度器 → 释放配置连接池。

    Note:
        项目仍使用 ``@app.on_event``（Starlette 已标记弃用但行为稳定）；
        迁移到 lifespan 属于独立重构，本次只加日志、不改生命周期语义。
    """

    @app.on_event("startup")
    async def _on_startup() -> None:  # pragma: no cover - 依赖框架调度
        startup = get_startup_report(os.environ.get("JAC_ENV"))
        startup_started = time.monotonic()
        logger.info("[startup] FastAPI startup 开始 | pid=%d", os.getpid())
        install_asyncio_exception_handler()

        # 1) 归档库建表（失败不阻断）
        with startup.phase("archive db init"):
            info = init_databases()
        if not info.get("ok"):
            startup.update_last(
                "DEGRADED",
                f"failed={list(info.get('failed') or {})[:5]}",
            )
        from core import app_runtime

        app_runtime.bind("db_init_result", info)
        logger.info(
            "[startup] db_init_result 已绑定 | ok=%s created_database=%s tables=%d failed=%d",
            info.get("ok"), info.get("created_database"),
            len(info.get("tables") or []), len(info.get("failed") or {}),
        )

        # 2) 外部依赖探测（MySQL MES / archive / TDengine / Neo4j）
        with startup.phase("probes"):
            probes = run_startup_probes()
        if not probes.get("ok"):
            startup.update_last("DEGRADED", f"failed={probes.get('failed')}")
        app_runtime.bind("startup_probes", probes)

        # 3) 巡检调度器依赖 jac_inspect_task 已存在，因此必须排在 init_databases 之后
        with startup.phase("scheduler"):
            from core import scheduler as inspect_scheduler

            try:
                sched = inspect_scheduler.start()
            except Exception:  # noqa: BLE001 - 调度器起不来也不能阻断 HTTP 服务
                logger.exception("[startup] 巡检调度器启动失败（可手动触发巡检）")
                sched = {"started": False, "reason": "exception: 见日志"}
        if not sched.get("started"):
            startup.update_last("DISABLED", str(sched.get("reason") or "disabled"))
        app_runtime.bind("inspect_scheduler", sched)
        logger.info(
            "[startup] 巡检调度器状态 | started=%s jobs=%d reason=%s",
            sched.get("started"), len(sched.get("jobs") or []), sched.get("reason", "-"),
        )

        # 3.1) 会话清理后台线程：回收闲置/超时会话与过期令牌（不依赖巡检调度器）
        with startup.phase("session sweep"):
            try:
                import sys
                import threading

                if "pytest" not in sys.modules:
                    from services.auth import sweep_expired_sessions

                    interval = max(15, int(os.environ.get("JAC_SESSION_SWEEP_INTERVAL_SECONDS", "60")))
                    stop_event = threading.Event()

                    def _loop() -> None:
                        while not stop_event.wait(interval):
                            try:
                                sweep_expired_sessions()
                            except Exception:  # noqa: BLE001
                                logger.debug("周期清理过期会话失败", exc_info=False)

                    t = threading.Thread(target=_loop, name="jac-session-sweep", daemon=True)
                    t.start()
                    app.state.session_sweep_stop = stop_event
                    logger.info("[startup] 会话清理线程已启动 | interval=%ss", interval)
            except Exception:  # noqa: BLE001
                logger.warning("[startup] 会话清理线程启动失败", exc_info=False)

        # 4) 启动汇总（含每个阶段耗时、探测失败项）
        startup.finish()
        logger.info(
            "[startup] FastAPI startup 完成 | total_elapsed_ms=%.1f",
            (time.monotonic() - startup_started) * 1000,
        )

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:  # pragma: no cover
        from core.config_manager import get_default_config_manager

        started = time.monotonic()
        logger.info("[shutdown] 服务关闭开始 | pid=%d", os.getpid())
        try:
            stop_event = getattr(app.state, "session_sweep_stop", None)
            if stop_event is not None:
                stop_event.set()
        except Exception:  # noqa: BLE001
            pass
        try:
            from core import scheduler as inspect_scheduler

            logger.info("[shutdown] 停止巡检调度器 ...")
            inspect_scheduler.shutdown()
            logger.info("[shutdown] 巡检调度器已停止")
        except Exception:  # noqa: BLE001
            logger.exception("[shutdown] 巡检调度器停止失败")
        try:
            from services import tightening_rootcause_worker

            tightening_rootcause_worker.stop_worker()
        except Exception:  # noqa: BLE001
            logger.exception("[shutdown] 拧紧根因分析后台线程停止失败")
        try:
            from services import nonprod_learning

            nonprod_learning.stop_worker()
        except Exception:  # noqa: BLE001
            logger.exception("[shutdown] 非生产候选影子扫描线程停止失败")
        try:
            logger.info("[shutdown] 释放 config_manager 连接池（Neo4j driver）...")
            get_default_config_manager().close()
            logger.info("[shutdown] config_manager.close() 已调用")
        except Exception:  # noqa: BLE001
            logger.exception("[shutdown] config_manager.close() 失败")
        logger.info(
            "[shutdown] 服务关闭完成 | elapsed_ms=%.1f",
            (time.monotonic() - started) * 1000,
        )


__all__ = ["init_databases", "register_lifecycle"]
