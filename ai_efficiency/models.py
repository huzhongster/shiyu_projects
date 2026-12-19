# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 数据模型（表结构与初始化）
=============================================
2 张表（纯新增，不修改任何现有表结构）：

  ai_efficiency_record   人效价值明细表（每次 AI 协作一行）
  ai_efficiency_daily    人效价值日聚合表（按「日 + 用户 + 维度」，实时 UPSERT）

设计原则（沿用 production_scm / quality_models 模式）：
  - 模块内幂等初始化，数据库未就绪时静默失败（仅 warning），
    server 启动钩子再次调用，绝不中断服务启动；
  - DDL 真相源为 skills/mysql-skill/schema/ai_efficiency.json，
    运行时通过 db_schema.get_table_ddl() 取用（不在本文件内联 DDL）；
  - 明细表 user_id 为 NULL 表示匿名；聚合表用 0 哨兵保证 UNIQUE 键唯一
    （与 llm_usage_daily 约定一致，MySQL UNIQUE 键含 NULL 可重复）。

配套：
  - 计算核心：core/ai_efficiency.py（折算系数 / 工时单价 / 价值换算）
  - 存储层  ：ai_efficiency/repo.py（唯一接触 DB 的模块）
  - 配置文件：config/ai_efficiency_config.json（改后热生效）
"""

from __future__ import annotations

import logging

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.ai_efficiency_models")

# DDL 真相源为 skills/mysql-skill/schema/ai_efficiency.json
# （运行时通过 db_schema.get_table_ddl 取用；改表结构 → 改该 JSON + 本文件注释）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "db_schema").is_dir():
        if str(_d) not in _sys.path:
            _sys.path.insert(0, str(_d))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402


# ── 1. 人效价值明细表（每次 AI 协作一行）──
CREATE_AI_EFFICIENCY_RECORD_TABLE = _gtd("ai_efficiency_record")
# ── 2. 人效价值日聚合表（按 日+用户+维度）──
CREATE_AI_EFFICIENCY_DAILY_TABLE = _gtd("ai_efficiency_daily")

# ── 全部表 DDL 注册表 ──
ALL_TABLES: dict[str, str] = {
    "ai_efficiency_record": CREATE_AI_EFFICIENCY_RECORD_TABLE,
    "ai_efficiency_daily": CREATE_AI_EFFICIENCY_DAILY_TABLE,
}


def init_ai_efficiency_tables() -> dict:
    """幂等建表。返回 {表名: True/False}。

    数据库未就绪时逐表静默失败（仅 warning），不抛异常中断服务启动。
    """
    results: dict[str, bool] = {}
    for table, ddl in ALL_TABLES.items():
        try:
            conn = get_connection()
            try:
                cur = conn.cursor()
                cur.execute(ddl)
                conn.commit()
                cur.close()
                results[table] = True
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001
            logger.warning("AI 人效表 %s 初始化失败（数据库可能未就绪）: %s", table, e)
            results[table] = False
    ok = sum(1 for v in results.values() if v)
    logger.info("AI 人效价值数据表初始化完成: %d/%d", ok, len(ALL_TABLES))
    return results
