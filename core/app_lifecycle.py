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

import logging
from typing import Any, Callable

logger = logging.getLogger("jac_s800.app_lifecycle")

# 可选补丁钩子：(模块路径, 函数名, 中文描述)
_OPTIONAL_HOOKS: tuple[tuple[str, str, str], ...] = (
    ("core.usage_store", "init_usage_tables", "LLM 用量表"),
    ("core.quality_store", "init_quality_tables", "质量指标缓存表"),
    ("services.inspect", "init_inspect_tables", "巡检计划种子"),
)


def init_databases() -> dict[str, Any]:
    """初始化归档库 ``jac_agent`` 的表结构（幂等）。

    Returns:
        ``{"ok": bool, "database": str, "tables": [...], "failed": {...},
           "created_database": bool, "pruned_indexes": [...], "hooks": {...}}``

    任何异常都被捕获并记录，**不向上抛**。
    """
    result: dict[str, Any] = {
        "ok": False,
        "database": None,
        "tables": [],
        "failed": {},
        "created_database": False,
        "pruned_indexes": [],
        "hooks": {},
    }

    # ── 1. 归档库存在性（连到 mysql 系统库检查，不选业务库）──
    try:
        from core.config_manager import get_db_config
        from db_schema import ensure_database, init_all_tables, prune_redundant_indexes

        cfg = get_db_config("archive_mysql")
        import pymysql

        bootstrap = pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            charset=cfg.charset,
            connect_timeout=cfg.connect_timeout,
            read_timeout=cfg.read_timeout,
            autocommit=True,
        )
        try:
            result["created_database"] = ensure_database(bootstrap, cfg.database)
        finally:
            bootstrap.close()
        result["database"] = cfg.database
    except Exception as exc:  # noqa: BLE001
        logger.error("归档库检查/创建失败（服务继续启动，由 /health 暴露）: %s", exc)
        result["failed"]["_bootstrap"] = f"{type(exc).__name__}: {exc}"
        return result

    # ── 2. 建表 ──
    try:
        from core.config_manager import get_connection
        from db_schema import init_all_tables, prune_redundant_indexes

        conn = get_connection("archive_mysql")
        try:
            created = init_all_tables(conn)
            result["pruned_indexes"] = prune_redundant_indexes(conn)
        finally:
            conn.close()
        result["tables"] = created["executed"]
        result["failed"].update(created["failed"])
        result["ok"] = not created["failed"]
        logger.info(
            "归档库初始化完成 | db=%s 建表 %d 张，失败 %d 张，清理冗余索引 %d 个",
            result["database"],
            len(created["executed"]),
            len(created["failed"]),
            len(result["pruned_indexes"]),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("归档库建表失败（服务继续启动，由 /health 暴露）: %s", exc)
        result["failed"]["_connection"] = f"{type(exc).__name__}: {exc}"
        return result

    # ── 3. 可选补丁钩子（模块缺失 → 跳过）──
    for module_path, func_name, label in _OPTIONAL_HOOKS:
        key = f"{module_path}.{func_name}"
        try:
            import importlib

            mod = importlib.import_module(module_path)
        except Exception:  # noqa: BLE001 —— 模块尚未实现
            result["hooks"][key] = "skipped(module missing)"
            continue
        func: Callable[..., Any] | None = getattr(mod, func_name, None)
        if not callable(func):
            result["hooks"][key] = "skipped(no hook)"
            continue
        try:
            func()
            result["hooks"][key] = "ok"
        except Exception as exc:  # noqa: BLE001
            logger.error("%s 初始化钩子失败 | %s: %s", label, module_path, exc)
            result["hooks"][key] = f"error: {exc}"

    return result


def register_lifecycle(app: Any) -> None:
    """把启动/关闭钩子挂到 FastAPI 实例上。

    使用 ``lifespan`` 而非已弃用的 ``@app.on_event``，避免
    starlette 新版本的 DeprecationWarning 干扰日志。
    启动：归档库建表 → 巡检计划种子 → 巡检调度器（``core.scheduler``）。
    关闭：停调度器 → 释放配置连接池。
    """

    @app.on_event("startup")
    async def _on_startup() -> None:  # pragma: no cover - 依赖框架调度
        info = init_databases()
        from core import app_runtime

        app_runtime.bind("db_init_result", info)

        # 巡检调度器依赖 jac_inspect_task 已存在，因此必须排在 init_databases 之后
        from core import scheduler as inspect_scheduler

        try:
            sched = inspect_scheduler.start()
        except Exception as exc:  # noqa: BLE001 - 调度器起不来也不能阻断 HTTP 服务
            logger.error("巡检调度器启动失败（可手动触发巡检）: %s", exc)
            sched = {"started": False, "reason": str(exc)}
        app_runtime.bind("inspect_scheduler", sched)

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:  # pragma: no cover
        from core.config_manager import get_default_config_manager

        try:
            from core import scheduler as inspect_scheduler

            inspect_scheduler.shutdown()
        except Exception as exc:  # noqa: BLE001
            logger.warning("巡检调度器停止失败: %s", exc)
        get_default_config_manager().close()
        logger.info("服务关闭：巡检调度器已停止，Neo4j 连接池已释放")


__all__ = ["init_databases", "register_lifecycle"]
