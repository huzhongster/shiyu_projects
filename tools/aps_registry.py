#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
APS 客户配置注册表 (L4 编排/复用层 — 跨客户复用核心)
========================================================
镜像 tools/company_analysis.py 的 COMPANY_REGISTRY 模式：
  「加客户 = 加一行配置 + 填充数据」，引擎层 (L2) 与技能层 (L3) 零改动。

每个客户提供：
  label            : 展示名称
  keyword          : 触发该客户的中文门控关键词 (供 resolve_customer 解析)
  db_config_name   : 命名 DB 配置名 (对应 core.config_manager 注册的独立数据源)；
                     None 表示使用默认库 + customer_id 列隔离。
  categories       : 该客户的产品品类清单 (需求预测/产能仿真按品类聚合)
  priority_weights : 计划优化的多目标权重 (交期/成本/产能/物料齐套)
  bom_rules        : 该客户 BOM/工艺特有规则 (如最小批量、换型时间)
  forecast_horizon : 中长期需求预测的默认展望月数
  reschedule_cycle : 动态重排的默认滚动周期 (daily / weekly)

跨客户复用机制：
  - 引擎 (L2) 接收 config 字典作为参数，不感知具体客户；
  - 数据访问 (L1) 用 config['db_config_name'] + customer_id 定位数据源；
  - 技能 (L3) 通过 tool wrapper 传入 customer，wrapper 查表拿 config。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


# 多目标默认权重 (交期优先，兼顾成本与产能利用)
_DEFAULT_PRIORITY_WEIGHTS = {
    "due_date": 0.45,     # 交期达成
    "cost": 0.25,         # 综合成本
    "capacity": 0.20,     # 产能利用率
    "material": 0.10,     # 物料齐套
}


APS_REGISTRY: dict[str, dict] = {
    # ── 示例客户 A：座椅/内饰类 (多品类、大客户锁单多) ──
    "demo_seating": {
        "label": "示例-座椅事业部",
        "keyword": "座椅",
        "db_config_name": None,
        "categories": ["前排座椅", "后排座椅", "头枕", "扶手"],
        "priority_weights": dict(_DEFAULT_PRIORITY_WEIGHTS),
        "bom_rules": {"min_batch": 50, "changeover_min": 30},
        "forecast_horizon": 6,
        "reschedule_cycle": "weekly",
    },
    # ── 示例客户 B：精密结构件 (试验塔瓶颈、外协多) ──
    "demo_precision": {
        "label": "示例-精密结构件",
        "keyword": "结构件",
        "db_config_name": None,
        "categories": ["支架", "连接件", "壳体"],
        "priority_weights": {
            "due_date": 0.40,
            "cost": 0.30,
            "capacity": 0.20,
            "material": 0.10,
        },
        "bom_rules": {"min_batch": 100, "changeover_min": 45},
        "forecast_horizon": 12,
        "reschedule_cycle": "daily",
    },
    # ── 理想汽车 L9 车型项目组 ──
    "lixiang_l9": {
        "label": "理想汽车-L9车型项目组",
        "keyword": "理想",
        "db_config_name": None,
        "categories": [
            "主驾驶座椅", "副驾驶座椅",
            "主驾驶座椅-真皮-带电动按摩", "主驾驶座椅-真皮-无按摩",
            "主驾驶座椅-织布-带电动按摩", "主驾驶座椅-织布-无按摩",
            "副驾驶座椅-真皮-带电动按摩", "副驾驶座椅-真皮-无按摩",
            "副驾驶座椅-织布-带电动按摩", "副驾驶座椅-织布-无按摩",
        ],
        "priority_weights": {
            "due_date": 0.45,
            "cost": 0.25,
            "capacity": 0.20,
            "material": 0.10,
        },
        "bom_rules": {"min_batch": 50, "changeover_min": 30},
        "forecast_horizon": 6,
        "reschedule_cycle": "weekly",
        # 停线风险监控 (downtime-monitor) 配置：
        #   enabled          : 调度器是否对该客户每分钟巡检
        #   machine_line_map : OEE 体系 machine_id → APS 产线 line_id (节拍映射)
        #   shift_planned_runtime_min : 班次理论生产时间 (分钟)，累计占比分母
        "monitor": {
            "enabled": True,
            "machine_line_map": {
                "ASM-01": "PRD001",
                "CNC-01": "PRD002",
                "CNC-02": "PRD003",
                "INJ-01": "PRD004",
                "STP-01": "PRD005",
            },
            "shift_planned_runtime_min": 480,
        },
    },
}

# 中文关键词 → 客户标识
KEYWORD_TO_CUSTOMER = {cfg["keyword"]: name for name, cfg in APS_REGISTRY.items()}


def resolve_customer(text: str) -> str | None:
    """根据文本中的门控关键词解析客户标识，未命中返回 None。"""
    if not text:
        return None
    for keyword, customer in KEYWORD_TO_CUSTOMER.items():
        if keyword in text:
            return customer
    return None


def get_customer_config(customer: str) -> dict | None:
    """获取客户配置。接受客户标识或中文关键词；未知返回 None。"""
    key = (customer or "").strip().lower()
    if key in APS_REGISTRY:
        return APS_REGISTRY[key]
    resolved = resolve_customer(customer or "")
    if resolved:
        return APS_REGISTRY[resolved]
    return None


def normalize_customer(customer: str) -> str | None:
    """把传入的客户标识/关键词归一化为注册表 key，未知返回 None。"""
    key = (customer or "").strip().lower()
    if key in APS_REGISTRY:
        return key
    return resolve_customer(customer or "")


def list_customers() -> list[str]:
    """列出所有已注册客户标识。"""
    return list(APS_REGISTRY.keys())


def supported_hint() -> str:
    """生成「当前支持客户」提示串，用于错误信息。"""
    return "、".join(f"{cfg['label']}={name}" for name, cfg in APS_REGISTRY.items())
