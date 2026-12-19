# -*- coding: utf-8 -*-
"""
SPC / CPK / CMK 质量指标 — 数据模型（表结构与初始化）
=====================================================
六张表：
  device_parameter_specifications  规格限配置主表（USL/LSL/目标值，人工配置或历史推导）
  spc_control_limits               SPC 控制限计算结果（CL/UCL/LCL = μ ± 3σ）
  process_capability_index         CPK/CMK 过程能力指数计算结果（index_type + phase 区分）
  spc_alarm_events                 SPC 判异告警事件历史（西部电气 8 判异准则）
  device_status_log                设备状态变更日志（验收/大修/新设备 → 自动触发 CMK）
  quality_calculation_log          计算任务执行日志（任务监控与排障）

初始化沿用 db_archive.init_tables / threshold_models 的模式：模块内幂等执行，
数据库未就绪时静默失败（仅 warning），后续由 server 启动钩子再次调用。
"""

from __future__ import annotations

import logging

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.quality_models")

# ── 1. 规格限配置主表 ──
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


CREATE_SPECIFICATIONS_TABLE = _gtd("device_parameter_specifications")
# ── 2. SPC 控制限计算结果表 ──
CREATE_SPC_LIMITS_TABLE = _gtd("spc_control_limits")
# ── 2.5 Xbar-R 子组控制限计算结果表 ──
CREATE_SPC_XBAR_R_TABLE = _gtd("spc_xbar_r_limits")
# ── 3. CPK / CMK 过程能力指数结果表 ──
CREATE_CAPABILITY_TABLE = _gtd("process_capability_index")
# ── 4. SPC 判异告警事件表 ──
CREATE_SPC_ALARMS_TABLE = _gtd("spc_alarm_events")
# ── 5. 设备状态变更日志（CMK 自动触发依据）──
CREATE_STATUS_LOG_TABLE = _gtd("device_status_log")
# ── 6. 计算任务执行日志 ──
CREATE_CALC_LOG_TABLE = _gtd("quality_calculation_log")
def init_quality_tables() -> None:
    """初始化七张质量指标表（幂等，可重复调用）。

    失败时仅记录 warning，不阻断服务启动（数据库可能尚未就绪，
    与 db_archive.init_tables / threshold_models 行为一致）。
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_SPECIFICATIONS_TABLE)
            cur.execute(CREATE_SPC_LIMITS_TABLE)
            cur.execute(CREATE_SPC_XBAR_R_TABLE)
            cur.execute(CREATE_CAPABILITY_TABLE)
            cur.execute(CREATE_SPC_ALARMS_TABLE)
            cur.execute(CREATE_STATUS_LOG_TABLE)
            cur.execute(CREATE_CALC_LOG_TABLE)
        conn.commit()
        logger.info("质量指标七表初始化完成")
    except Exception as e:  # noqa: BLE001
        logger.warning("质量指标表初始化失败（稍后重试）: %s", e)
    finally:
        conn.close()
