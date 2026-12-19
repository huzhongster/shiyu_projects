# -*- coding: utf-8 -*-
"""
本体知识层管理 — 数据模型（表结构与初始化）
=============================================
五张表：
  ontology_entities      本体实体（步骤/变体/失效模式/原因/后果/设备/缺陷/参数）
  ontology_rules         PFMEA 因果规则（cause → failureMode → effect，含 S/O/D/RPN）
  ontology_relationships 实体间关系（predicate 白名单 + UNIQUE(source,target,predicate)）
  ontology_documents     导入的原始文档（.xls/.xlsx）与解析/建模结果（draft/ai_modeling JSON）
  ontology_import_jobs   导入流水线任务（parse/llm_model/confirm 状态跟踪）

初始化沿用 quality_models / threshold_models 的模式：模块内幂等执行，
数据库未就绪时静默失败（仅 warning），后续由 server 启动钩子再次调用。
"""

from __future__ import annotations

import logging

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.ontology_models")

# ── 1. 本体实体表 ──
# DDL 真相源已迁移至 skills/mysql-skill/schema/*.json（改表结构 → 改本文件后
# 运行 extract_mysql_ddl.py 重新提取；运行时通过 db_schema.get_table_ddl 取用）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "db_schema").is_dir():
        if str(_d) not in _sys.path:
            _sys.path.insert(0, str(_d))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402


CREATE_ENTITIES_TABLE = _gtd("ontology_entities")
# ── 2. PFMEA 因果规则表 ──
CREATE_RULES_TABLE = _gtd("ontology_rules")
# ── 3. 实体关系表 ──
CREATE_RELATIONSHIPS_TABLE = _gtd("ontology_relationships")
# ── 4. 导入文档表 ──
CREATE_DOCUMENTS_TABLE = _gtd("ontology_documents")
# ── 5. 导入任务表 ──
CREATE_JOBS_TABLE = _gtd("ontology_import_jobs")
_ALL_TABLES = (
    CREATE_ENTITIES_TABLE,
    CREATE_RULES_TABLE,
    CREATE_RELATIONSHIPS_TABLE,
    CREATE_DOCUMENTS_TABLE,
    CREATE_JOBS_TABLE,
)


def init_ontology_tables() -> None:
    """初始化本体知识层五张表（幂等，可重复调用）。

    失败时仅记录 warning，不阻断服务启动（数据库可能尚未就绪，
    与 quality_models.init_quality_tables 行为一致）。
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for sql in _ALL_TABLES:
                cur.execute(sql)
        conn.commit()
        logger.info("本体知识层五表初始化完成")
    except Exception as e:  # noqa: BLE001
        logger.warning("本体知识层表初始化失败（稍后重试）: %s", e)
    finally:
        conn.close()
