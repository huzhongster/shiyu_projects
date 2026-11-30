# -*- coding: utf-8 -*-
"""tools.intent — 轻量意图预判（关键词门控，非强制路由）。

说明：真正的路由由主 Agent 依据技能描述完成（没有独立的意图识别步骤）。
本函数的用途只有两个：

1. 填充 ``ChatResponse.intent`` / SSE ``done.intent``，便于前端展示与追溯；
2. 作为 **AI 人效乘数** 的选择依据（``config/ai_efficiency_config.json`` →
   ``multipliers.by_intent``）。

因此它**不改变** Agent 的实际执行路径，判断粗糙一点也不会影响正确性，
但取值必须严格落在配置里出现过的键上，否则乘数会掉到 ``default``。
"""
from __future__ import annotations

import logging

logger = logging.getLogger("changcheng_agent")

#: 本项目的意图取值（与 ``config/ai_efficiency_config.json`` 的 by_intent 对齐）
INTENTS = (
    "general_chat",         # 一般问答 / 闲聊 / 概念解释
    "ts_query",             # 时序取数与基础统计
    "capability_analysis",  # 过程能力 Cp/Cpk/Cm/Cmk
    "rca_analysis",         # 根因 / 异常归因
    "report_generation",    # 报告 / 巡检 / 体检
    "spc_control",          # 控制限 / 判异
    "shift_analysis",       # 白班夜班对比
    "data_quality",         # 数据质量闸门
    "influxdb_operation",   # 时序库读写删
)


def detect_intent(text: str) -> str:
    """按关键词预判意图，返回 :data:`INTENTS` 中的一个值。

    顺序即优先级：**具体**意图在前，泛词（"分析/查询"）在最后，
    避免「根因分析」被「分析」抢先判成 ``ts_query``。
    """
    q = (text or "").strip()
    if not q:
        return "general_chat"

    low = q.lower()

    # ── 1. 数据质量闸门（最高优先级：判定 FAIL 时下游必须拒绝出结论）──
    if any(k in q for k in ("数据质量", "质量闸门", "连通性", "拒收", "覆盖诊断",
                            "不变量", "data quality")):
        return "data_quality"

    # ── 2. 根因 / 异常归因 ──
    if any(k in q for k in ("根因", "根本原因", "为什么", "导致", "传导", "拖坏",
                            "哪个参数", "归因", "可疑参数", "rca")):
        return "rca_analysis"

    # ── 3. 过程能力 ──
    if any(k in low for k in ("cpk", "cmk", "cp ", "过程能力", "能力指数",
                              "能不能判合格", "capability")):
        return "capability_analysis"

    # ── 4. 控制图 / 判异 ──
    if any(k in q for k in ("控制限", "失控", "判异", "超3σ", "超 3σ", "3sigma",
                            "西格玛", "spc", "SPC", "we1", "WE1")):
        return "spc_control"

    # ── 5. 班次对比 ──
    if any(k in q for k in ("白班", "夜班", "班次", "shift")):
        return "shift_analysis"

    # ── 6. 报告 / 巡检 / 体检 ──
    if any(k in q for k in ("生成报告", "出报告", "报告", "巡检", "体检",
                            "综合评估", "运行概况", "整体运行")):
        return "report_generation"

    # ── 7. 时序库运维操作 ──
    if any(k in low for k in ("influxdb", "flux", "bucket", "series", "时序库")):
        return "influxdb_operation"

    # ── 8. 异常检测（归到 rca 之外的独立扫描；放在泛词之前）──
    if any(k in q for k in ("异常", "离群", "偏离", "突变", "漂移", "阶跃")):
        return "rca_analysis"

    # ── 9. 取数 / 统计（泛词，放最后）──
    if any(k in q for k in ("查询", "查一下", "统计", "中位数", "均值", "平均值",
                            "标准差", "最大值", "最小值", "多少", "几条", "多少行",
                            "聚合", "汇总", "趋势", "分析", "节拍", "循环时间",
                            "点位", "设备")):
        return "ts_query"

    return "general_chat"


__all__ = ["INTENTS", "detect_intent"]
