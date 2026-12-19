# -*- coding: utf-8 -*-
"""tools.intent — 用户意图识别（关键词 gating + 公司名解析）。

原为 server.py 的 detect_intent（P1-4 抽取），保留为兼容导出。
"""
from __future__ import annotations

import logging

logger = logging.getLogger("deepagent_plc")

# ============================================================
# 轻量级意图预判（关键词门控，非强制路由）
# ============================================================
# 说明：真正的路由由主 Agent 依据技能描述完成（无独立意图识别子Agent）。
# 本函数仅做确定性关键词预判，用于响应元数据 ChatResponse.intent，
# 便于前端展示/统计，不改变 Agent 的实际执行路径。
def detect_intent(text: str) -> str:
    from tools.company_analysis import resolve_company

    q = (text or "").strip()
    if not q:
        return "general_chat"

    # 客户公司故障/设备分析（关键词门控）
    company = resolve_company(q)
    if company:
        return "company_fault_analysis"

    # 根因分析（日志）—— 放在最前，避免被“分析/故障”等泛词误判
    if any(k in q for k in ("根因", "根本原因", "报警日志", "故障日志", "停线", "连锁报警", "传导")):
        return "root_cause_analysis"

    # 同比环比 / 深度对比分析
    if any(k in q for k in ("同比", "环比", "对比", "相比", "PK", "pk", "排名", "差异分析", "哪个更好", "哪台更好")):
        return "compare_analysis"

    # 设备健康巡检 / 体检
    if any(k in q for k in ("健康巡检", "巡检", "体检", "健康检测", "健康探测", "运行状态", "有没有异常", "状态评估")):
        return "health_inspection"

    # 设备整体运行报告
    if any(k in q for k in ("运行报告", "整体报告", "综合报告", "运行概况", "运行分析", "整体运行", "综合表现")):
        return "device_report"

    # 复杂算法分析（异常检测/建模/统计算法）
    if any(k in q for k in ("孤立森林", "异常检测", "聚类", "回归", "相关性", "标准差", "分位数", "变点", "频谱", "3sigma", "Z-Score", "z-score", "加权评分")):
        return "complex_analysis"

    # 产能 / OEE 分析
    if any(k in q for k in ("OEE", "oee", "产能", "综合效率", "六大损失", "稼动率", "节拍", "帕累托")):
        return "capacity_analysis"

    # InfluxDB 时序操作
    if any(k in q for k in ("InfluxDB", "influxdb", "bucket", "Bucket", "Flux", "flux", "时序")):
        return "influxdb_operation"

    # 数据分析 / 统计 / 预测
    if any(k in q for k in ("分析", "统计", "预测", "查询", "SQL", "sql", "报表", "趋势")):
        return "data_analysis"

    return "general_chat"

