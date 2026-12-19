# -*- coding: utf-8 -*-
"""
生产制造管理 + 供应链管理 — 数据模型（表结构与初始化）
=====================================================
13 张表（纯新增，不修改任何现有表结构）：
  生产域
    prod_order                生产工单（需求预测 → MRP-lite → 工单）
    prod_schedule             工序排程（工单 × 工位）
    employee                  人员主数据
    shift_roster              班组排班
    equip_maintain            设备保养/维修
    ecn_change                工程变更单 ★（生产 ↔ 质量共享）
    ecn_impact                变更影响面 ★（domain 区分 生产/质量/供应链）
  供应链域
    purchase_order            采购单
    supplier                  供应商主数据
    supplier_score            供应商评分（质量/交付/综合）
    forecast_result           需求预测结果落库
    delivery_risk             交付风险巡检结果落库
    scm_event_log             供应链事件日志（MQTT 模拟流落地）

设计原则（承接《座椅骨架产线_生产与供应链_全栈技术方案》）：
  - ★ 共享节点（变更/追溯/质检/不良）建独立表，两域通过外键引用，禁止各建一份；
  - 沿用 quality_models / threshold_models 模式：模块内幂等建表，
    数据库未就绪时静默失败（仅 warning），server 启动钩子再次调用。
"""

from __future__ import annotations

import logging

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.production_scm_models")

# ── 1. 生产工单 ──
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


CREATE_PROD_ORDER_TABLE = _gtd("prod_order")
# ── 2. 工序排程 ──
CREATE_PROD_SCHEDULE_TABLE = _gtd("prod_schedule")
# ── 3. 人员主数据 ──
CREATE_EMPLOYEE_TABLE = _gtd("employee")
# ── 4. 班组排班 ──
CREATE_SHIFT_ROSTER_TABLE = _gtd("shift_roster")
# ── 5. 设备保养/维修 ──
CREATE_EQUIP_MAINTAIN_TABLE = _gtd("equip_maintain")
# ── 6. 工程变更单 ★（生产 ↔ 质量共享）──
CREATE_ECN_CHANGE_TABLE = _gtd("ecn_change")
# ── 7. 变更影响面 ★（生产 ↔ 质量 ↔ 供应链共享）──
CREATE_ECN_IMPACT_TABLE = _gtd("ecn_impact")
# ── 8. 采购单 ──
CREATE_PURCHASE_ORDER_TABLE = _gtd("purchase_order")
# ── 9. 供应商主数据 ──
CREATE_SUPPLIER_TABLE = _gtd("supplier")
# ── 10. 供应商评分 ──
CREATE_SUPPLIER_SCORE_TABLE = _gtd("supplier_score")
# ── 11. 需求预测结果落库 ──
CREATE_FORECAST_RESULT_TABLE = _gtd("forecast_result")
# ── 12. 交付风险 ──
CREATE_DELIVERY_RISK_TABLE = _gtd("delivery_risk")
# ── 13. 供应链事件日志（MQTT 模拟流落地）──
CREATE_SCM_EVENT_LOG_TABLE = _gtd("scm_event_log")
# ── 全部表 DDL 注册表 ──
ALL_TABLES: dict[str, str] = {
    "prod_order": CREATE_PROD_ORDER_TABLE,
    "prod_schedule": CREATE_PROD_SCHEDULE_TABLE,
    "employee": CREATE_EMPLOYEE_TABLE,
    "shift_roster": CREATE_SHIFT_ROSTER_TABLE,
    "equip_maintain": CREATE_EQUIP_MAINTAIN_TABLE,
    "ecn_change": CREATE_ECN_CHANGE_TABLE,
    "ecn_impact": CREATE_ECN_IMPACT_TABLE,
    "purchase_order": CREATE_PURCHASE_ORDER_TABLE,
    "supplier": CREATE_SUPPLIER_TABLE,
    "supplier_score": CREATE_SUPPLIER_SCORE_TABLE,
    "forecast_result": CREATE_FORECAST_RESULT_TABLE,
    "delivery_risk": CREATE_DELIVERY_RISK_TABLE,
    "scm_event_log": CREATE_SCM_EVENT_LOG_TABLE,
}


def init_production_scm_tables() -> dict:
    """幂等建表（CREATE TABLE IF NOT EXISTS）。返回 {表名: True/False}。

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
            logger.warning("生产/供应链表 %s 初始化失败: %s", table, e)
            results[table] = False
    ok = sum(1 for v in results.values() if v)
    logger.info("生产/供应链数据表初始化完成: %d/%d", ok, len(ALL_TABLES))
    return results
