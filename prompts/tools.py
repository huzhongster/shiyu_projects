# -*- coding: utf-8 -*-
"""prompts.tools —— 工具进度文案（SSE 前端进度条用）。

工具名 → 中文进度文案。``routes/chat_routes.py`` 在 ``on_tool_start`` 时用它
生成 ``status`` 事件，在 ``on_tool_end`` 时用它生成完成提示。

新增工具时必须同步登记，否则前端只会显示「正在执行 xxx...」的兜底文案
（不会报错，但可读性差）。``tests/`` 里有一条断言保证
``set(TOOL_LABELS) == set(实际注册的工具名)``。
"""
from __future__ import annotations

from core.locale import is_english

# 工具名 → 运行中提示
TOOL_LABELS: dict[str, str] = {
    "mes_sql": "正在查询 MES 事实库（MySQL）...",
    "toolsnet_sql": "正在查询 ToolsNet 拧紧库（Atlas Copco / SQL Server）...",
    "list_points": "正在读取 56 个涂装参数点目录...",
    "describe_point": "正在读取参数点定义与规格限...",
    "point_capability": "正在计算涂装参数能力指数（Cpk/Cpl/Cpu）...",
    "ts_query": "正在查询时序库（TDengine）...",
    "ts_profile": "正在做时序统计画像（均值/极值/趋势）...",
    "render_ts_chart": "正在注册趋势图（曲线 + 异常段）...",
    "graph_trace": "正在做全链路追溯（Neo4j 图谱）...",
    "graph_overview": "正在读取图谱规模与标签分布...",
    "run_skill": "正在调用技能脚本...",
    "finalize_report": "正在落盘分析报告...",
    # 附件：本轮上传文件的正文已内联在提问里（表头 + 前若干行），
    # 只有需要看更靠后的数据时才会调用本工具按行区间精读。
    "attachment_read": "正在精读附件正文（按行区间）...",
    "supplier_t1_profile": "正在读取 T1 供应商质量画像（六维）...",
}

# 子 Agent 名 → 运行中提示
# 这是进度文案的**唯一来源**（``routes/chat_routes.py`` 从这里 import）。
# 键必须覆盖 ``subagents.SUBAGENT_NAMES`` 的每一项，否则前端只显示生硬的英文名；
# ``subagents/selftest.py`` 会断言覆盖关系。
SUBAGENT_LABELS: dict[str, str] = {
    "query_rewriter": "正在改写问题（多轮消解 / 口径澄清）...",
    "query_router": "正在判定业务域与取数路径...",
    "report_builder": "正在组织报告结构与结论...",
    "general-purpose": "正在跳库取数（MySQL / TDengine / Neo4j）...",
    "spc_analyst": "正在做 SPC 与过程能力分析...",
    "rca_investigator": "正在排查异常根因与闭环...",
    "asset_supply_analyst": "正在分析设备/供应商/追溯...",
    "paint-diagnose": "正在诊断设备时序异常（越限/抖动/野值）...",
    "tightening_analyst": "正在分析拧紧质量（扭矩/角度/程序限值/多枪对比）...",
    "blockchain_analyst": "正在查询区块链存证台账（状态/类型/时间/明细）...",
    "vision_analyst": "正在查询视觉检测历史（任务/图片/样本/趋势）...",
}

#: 工具名 → 英文进度文案。键集必须与 ``TOOL_LABELS`` 完全一致
#: （``tests/`` 里有一条断言会逐项对比两个字典的键）。
TOOL_LABELS_EN: dict[str, str] = {
    "mes_sql": "Querying the MES fact database (MySQL)...",
    "toolsnet_sql": "Querying the ToolsNet tightening store (Atlas Copco / SQL Server)...",
    "list_points": "Reading the directory of 56 paint parameters...",
    "describe_point": "Reading parameter definitions and spec limits...",
    "point_capability": "Computing paint parameter capability indices (Cpk/Cpl/Cpu)...",
    "ts_query": "Querying the time-series store (TDengine)...",
    "ts_profile": "Profiling the time series (mean / extremes / trend)...",
    "render_ts_chart": "Registering a trend chart (series + anomaly segments)...",
    "graph_trace": "Running end-to-end traceability (Neo4j graph)...",
    "graph_overview": "Reading graph size and label distribution...",
    "run_skill": "Running a skill script...",
    "finalize_report": "Saving the analysis report...",
    "attachment_read": "Reading the attachment body in detail (by line range)...",
    "supplier_t1_profile": "Reading the T1 supplier quality profile (6 dimensions)...",
}

#: 子 Agent 名 → 英文进度文案
SUBAGENT_LABELS_EN: dict[str, str] = {
    "query_rewriter": "Rewriting the question (multi-turn resolution / scope clarification)...",
    "query_router": "Deciding the business domain and data path...",
    "report_builder": "Structuring the report and conclusions...",
    "general-purpose": "Querying across stores (MySQL / TDengine / Neo4j)...",
    "spc_analyst": "Analysing SPC and process capability...",
    "rca_investigator": "Investigating anomaly root causes and closure...",
    "asset_supply_analyst": "Analysing equipment / suppliers / traceability...",
    "paint-diagnose": "Diagnosing equipment time-series anomalies (limit / jitter / outlier)...",
    "tightening_analyst": "Analysing tightening quality (torque / angle / program limits / multi-tool)...",
    "blockchain_analyst": "Querying the blockchain evidence ledger (status / kinds / time / details)...",
    "vision_analyst": "Querying vision inspection history (tasks / images / samples / trend)...",
}


def tool_label(name: str) -> str:
    """工具运行中提示（按当前请求语言）。"""
    if is_english():
        return TOOL_LABELS_EN.get(name, f"Running {name}...")
    return TOOL_LABELS.get(name, f"正在执行 {name}...")


def subagent_label(name: str) -> str:
    """子 Agent 运行中提示（按当前请求语言）。"""
    if is_english():
        return SUBAGENT_LABELS_EN.get(name, f"Delegating to {name}...")
    return SUBAGENT_LABELS.get(name, f"正在委派 {name}...")


__all__ = [
    "TOOL_LABELS",
    "SUBAGENT_LABELS",
    "TOOL_LABELS_EN",
    "SUBAGENT_LABELS_EN",
    "tool_label",
    "subagent_label",
]
