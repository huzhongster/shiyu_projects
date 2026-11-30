# -*- coding: utf-8 -*-
"""core.app_lifecycle — 数据库初始化与 FastAPI 生命周期注册。

与 deepagent_plc/core/app_lifecycle.py 同构，**裁剪**如下：

  源项目                         本项目
  ---------------------------    -------------------------------------------
  device_alarm.threshold_*       —  （未迁移）
  quality_control.quality_models  db_schema（7 张表的 DDL 即真相源）
  ontology_control.*             —
  production_scm.models          —
  core.usage_store               ✅ core.usage_store.init_usage_tables
  ai_efficiency.models           ✅ ai_efficiency.models.init_ai_efficiency_tables
  ontology 种子数据               —
  5 个后台调度器                  —  （本项目无调度；阈值/巡检走 API 触发）
  DocumentParser 注入 LLM        —

设计取舍：建表以 ``db_schema.init_all_tables()`` 为**唯一执行入口**（DDL 手写在
``db_schema/sql/*.sql``），各模块的 ``init_*_tables()`` 作为可选补丁注入点保留
（用于未来加种子数据 / 二次迁移），缺失时静默跳过而不是让启动失败。
这样 P0 阶段即使 ``core/usage_store.py`` 等尚未落地，服务也能正常启动。

幂等性：全部 DDL 均 ``CREATE TABLE IF NOT EXISTS``，``init_databases()`` 可重复调用。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger("changcheng_plc.app_lifecycle")

# 可选补丁钩子：(模块路径, 函数名, 中文描述)
_OPTIONAL_HOOKS: tuple[tuple[str, str, str], ...] = (
    ("core.usage_store", "init_usage_tables", "LLM 用量表"),
    ("ai_efficiency.models", "init_ai_efficiency_tables", "AI 人效表"),
    ("quality_control.quality_repo", "init_quality_tables", "质量指标表"),
)


def init_databases() -> dict[str, Any]:
    """初始化全部 MySQL 表结构（幂等）。

    Returns:
        {"ok": bool, "tables": [...], "failed": {...}, "hooks": {...}}
        任何异常都被捕获并记录，**不向上抛**——服务应能带病启动，
        由 ``/health`` 暴露 DB 状态。
    """
    result: dict[str, Any] = {"ok": False, "tables": [], "failed": {},
                              "pruned_indexes": [], "hooks": {}}

    # ── 1. 统一建表（DDL 真相源） ──
    try:
        from core.config_manager import get_connection
        from db_schema import init_all_tables, prune_redundant_indexes

        conn = get_connection()
        try:
            created = init_all_tables(conn)
            # 建表只对「新表」生效；已有表上的历史冗余索引需要显式清理。
            result["pruned_indexes"] = prune_redundant_indexes(conn)
            conn.commit()
        finally:
            conn.close()
        result["tables"] = created["executed"]
        result["failed"] = created["failed"]
        result["ok"] = not created["failed"]
        logger.info(
            "数据库初始化完成 | 建表 %d 张，失败 %d 张，清理冗余索引 %d 个",
            len(created["executed"]),
            len(created["failed"]),
            len(result["pruned_indexes"]),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("数据库初始化失败（服务继续启动，由 /health 暴露）: %s", exc)
        result["failed"]["_connection"] = f"{type(exc).__name__}: {exc}"
        return result

    # ── 2. 可选补丁钩子（模块缺失 → 跳过） ──
    for module_path, func_name, label in _OPTIONAL_HOOKS:
        try:
            import importlib

            mod = importlib.import_module(module_path)
        except Exception:  # noqa: BLE001 —— 模块尚未实现
            result["hooks"][f"{module_path}.{func_name}"] = "skipped(module missing)"
            continue
        func: Callable[..., Any] | None = getattr(mod, func_name, None)
        if not callable(func):
            result["hooks"][f"{module_path}.{func_name}"] = "skipped(no hook)"
            continue
        try:
            func()
            result["hooks"][f"{module_path}.{func_name}"] = "ok"
        except Exception as exc:  # noqa: BLE001
            logger.error("%s 初始化钩子失败 | %s: %s", label, module_path, exc)
            result["hooks"][f"{module_path}.{func_name}"] = f"error: {exc}"

    return result


def register_lifecycle(app: Any) -> None:
    """把启动/关闭钩子挂到 FastAPI 实例上。

    本项目无后台调度器，因此 shutdown 只做日志；保留钩子以便未来加
    连接池 / 线程池回收时无需改 server.py。
    """

    @app.on_event("startup")
    async def _on_startup() -> None:  # pragma: no cover - 依赖框架调度
        info = init_databases()
        from core import app_runtime

        app_runtime.bind("db_init_result", info)

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:  # pragma: no cover
        logger.info("服务关闭：无后台调度器需要停止")


__all__ = ["init_databases", "register_lifecycle"]
