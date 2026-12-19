# -*- coding: utf-8 -*-
"""core.app_lifecycle — 建表初始化与后台调度器生命周期注册。

原为 server.py 模块尾部的 DB 初始化 + 5 个调度器注册（P1-4 抽取）。
init_databases() 幂等；数据库未就绪时静默失败，下次启动重试。
"""
from __future__ import annotations

import logging

from fastapi import FastAPI

from core.llm_runtime import _llm_instance

logger = logging.getLogger("deepagent_plc")

# ── 停线风险监控调度器（每分钟 cron 式后台任务，DOWNTIME_MONITOR_ENABLED=1 启用）──
from tools.downtime_monitor_scheduler import start_monitor_scheduler, stop_monitor_scheduler

# ── 设备指标阈值告警调度器（轮询 InfluxDB 时序值，METRIC_THRESHOLD_MONITOR_ENABLED=1 启用）──
from tools.metric_threshold_scheduler import (
    start_metric_threshold_scheduler,
    stop_metric_threshold_scheduler,
)

# ── 质量指标调度器（SPC 控制限/CPK/CMK 批量 + 判异，QUALITY_MONITOR_ENABLED=1 启用）──
from tools.quality_scheduler import (
    start_quality_scheduler,
    stop_quality_scheduler,
)

# ── 供应链调度器（预测重算每日 02:30 + 交付风险巡检每 10 分钟，SCM_MONITOR_ENABLED=1 启用）──
from tools.scm_scheduler import start_scm_scheduler, stop_scm_scheduler

# ── LLM 用量统计调度器（日聚合重算每日 00:30 + 明细保留期清理，USAGE_STATS_SCHEDULER_ENABLED=1 启用）──
from tools.usage_stats_scheduler import (
    start_usage_stats_scheduler,
    stop_usage_stats_scheduler,
)



def init_databases() -> None:
    """初始化各业务库表（幂等，失败静默，不阻塞服务启动）。"""
    from device_alarm.threshold_models import init_threshold_tables
    init_threshold_tables()
    logger.info("设备指标阈值告警表初始化完成")

    # 初始化质量指标表（六张表，幂等；数据库未就绪时静默失败，下次启动重试）
    from quality_control.quality_models import init_quality_tables
    init_quality_tables()
    logger.info("质量指标表初始化完成")

    # 初始化本体知识层表（五张表，幂等；数据库未就绪时静默失败，下次启动重试）
    from ontology_control.ontology_models import init_ontology_tables
    init_ontology_tables()
    logger.info("本体知识层表初始化完成")

    # 初始化生产+供应链新表（13 张，幂等；数据库未就绪时静默失败，下次启动重试）
    from production_scm.models import init_production_scm_tables
    init_production_scm_tables()
    logger.info("生产+供应链数据表初始化完成")

    # 初始化 LLM 用量表（llm_usage_log 明细 + llm_usage_daily 日聚合，幂等；
    # 数据库未就绪时静默失败，下次启动重试）
    from core.usage_store import init_usage_tables
    init_usage_tables()
    logger.info("LLM 用量统计表初始化完成")

    # 初始化 AI 人效价值分析表（ai_efficiency_record 明细 + ai_efficiency_daily 日聚合，
    # 幂等；数据库未就绪时静默失败，下次启动重试）
    from ai_efficiency.models import init_ai_efficiency_tables
    init_ai_efficiency_tables()
    logger.info("AI 人效价值分析表初始化完成")

    # 存量本体知识种子（pfmea_knowledge.json → 实体/规则/关系，幂等 upsert；
    # 数据库未就绪时静默跳过，待手动 POST /api/ontology/seed 或下次启动重试）
    try:
        from ontology_control import ontology_service as _ontology_service
        _seed = _ontology_service.seed_from_json()
        if _seed.get("success"):
            logger.info(
                "本体存量种子导入完成: entities=%s rules=%s relationships=%s",
                _seed.get("entities"), _seed.get("rules"), _seed.get("relationships"),
            )
        else:
            logger.warning("本体存量种子导入跳过: %s", _seed.get("error"))
    except Exception as _e:  # noqa: BLE001
        logger.warning("本体存量种子导入失败（可稍后 POST /api/ontology/seed 重试）: %s", _e)

    # 将 LLM 实例注入 DocumentParser，用于摘要生成和向量嵌入
    from device_management.document_parser import get_parser
    get_parser(llm_instance=_llm_instance)
    logger.info("DocumentParser LLM 实例注入完成")


def register_lifecycle(app: FastAPI) -> None:
    """把后台调度器的启停挂到 FastAPI 生命周期事件上。"""
    @app.on_event("startup")
    async def _startup_downtime_monitor():
        if start_monitor_scheduler():
            logger.info("停线风险监控调度器已随服务启动")
        if start_metric_threshold_scheduler():
            logger.info("设备指标阈值监控调度器已随服务启动")
        if start_quality_scheduler():
            logger.info("质量指标调度器已随服务启动")
        if start_scm_scheduler():
            logger.info("供应链调度器已随服务启动")
        if start_usage_stats_scheduler():
            logger.info("LLM 用量统计调度器已随服务启动")


    @app.on_event("shutdown")
    async def _shutdown_downtime_monitor():
        stop_monitor_scheduler()
        stop_metric_threshold_scheduler()
        stop_quality_scheduler()
        stop_scm_scheduler()
        stop_usage_stats_scheduler()

    # ── 请求/响应模型 ──
