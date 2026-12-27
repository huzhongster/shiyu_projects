# -*- coding: utf-8 -*-
"""prompts.tools —— 工具进度文案（SSE 前端进度条用）。

工具名 → 中文进度文案。``routes/chat_routes.py`` 在 ``on_tool_start`` 时用它
生成 ``status`` 事件，在 ``on_tool_end`` 时用它生成完成提示。

新增工具时必须同步登记，否则前端只会显示「正在处理…」的兜底文案
（不会报错，但可读性差）。``tests/`` 里有一条断言保证
``set(TOOL_LABELS) == set(实际注册的工具名)``。
"""
from __future__ import annotations

from core.locale import is_english

# 工具名 → 运行中提示
TOOL_LABELS: dict[str, str] = {
    "mes_sql": "正在查询数据…",
    "toolsnet_sql": "正在查询拧紧数据…",
    "list_points": "正在读取基础数据…",
    "describe_point": "正在读取数据定义…",
    "point_capability": "正在分析过程能力…",
    "ts_query": "正在查询数据…",
    "ts_profile": "正在分析数据趋势…",
    "render_ts_chart": "正在整理图表…",
    "graph_trace": "正在追溯关联关系…",
    "graph_overview": "正在读取数据概况…",
    "run_skill": "正在分析数据…",
    "finalize_report": "正在整理结论…",
    # 附件：本轮上传文件的正文已内联在提问里（表头 + 前若干行），
    # 只有需要看更靠后的数据时才会调用本工具按行区间精读。
    "attachment_read": "正在读取附件…",
    "supplier_t1_profile": "正在分析供应商质量…",
}

# 子 Agent 名 → 运行中提示
# 这是进度文案的**唯一来源**（``routes/chat_routes.py`` 从这里 import）。
# 键必须覆盖 ``subagents.SUBAGENT_NAMES`` 的每一项，否则前端只显示生硬的英文名；
# ``subagents/selftest.py`` 会断言覆盖关系。
SUBAGENT_LABELS: dict[str, str] = {
    "query_rewriter": "正在理解问题…",
    "query_router": "正在规划分析路径…",
    "report_builder": "正在整理结论…",
    "general-purpose": "正在查询数据…",
    "spc_analyst": "正在分析质量数据…",
    "rca_investigator": "正在分析问题原因…",
    "asset_supply_analyst": "正在分析设备与供应数据…",
    "paint-diagnose": "正在分析设备异常…",
    "tightening_analyst": "正在分析拧紧质量…",
    "blockchain_analyst": "正在核验存证数据…",
    "vision_analyst": "正在分析检测数据…",
}

#: 工具名 → 英文进度文案。键集必须与 ``TOOL_LABELS`` 完全一致
#: （``tests/`` 里有一条断言会逐项对比两个字典的键）。
TOOL_LABELS_EN: dict[str, str] = {
    "mes_sql": "Querying data…",
    "toolsnet_sql": "Querying tightening data…",
    "list_points": "Reading basic data…",
    "describe_point": "Reading data definitions…",
    "point_capability": "Analysing process capability…",
    "ts_query": "Querying data…",
    "ts_profile": "Analysing data trends…",
    "render_ts_chart": "Preparing charts…",
    "graph_trace": "Tracing relationships…",
    "graph_overview": "Reading data overview…",
    "run_skill": "Analysing data…",
    "finalize_report": "Preparing conclusions…",
    "attachment_read": "Reading attachment…",
    "supplier_t1_profile": "Analysing supplier quality…",
}

#: 子 Agent 名 → 英文进度文案
SUBAGENT_LABELS_EN: dict[str, str] = {
    "query_rewriter": "Understanding the question…",
    "query_router": "Planning the analysis…",
    "report_builder": "Preparing conclusions…",
    "general-purpose": "Querying data…",
    "spc_analyst": "Analysing quality data…",
    "rca_investigator": "Analysing root causes…",
    "asset_supply_analyst": "Analysing asset and supply data…",
    "paint-diagnose": "Analysing equipment anomalies…",
    "tightening_analyst": "Analysing tightening quality…",
    "blockchain_analyst": "Verifying evidence data…",
    "vision_analyst": "Analysing inspection data…",
}


def tool_label(name: str) -> str:
    """工具运行中提示（按当前请求语言）。"""
    if is_english():
        return TOOL_LABELS_EN.get(name, "Processing...")
    return TOOL_LABELS.get(name, "正在处理…")


def subagent_label(name: str) -> str:
    """子 Agent 运行中提示（按当前请求语言）。"""
    if is_english():
        return SUBAGENT_LABELS_EN.get(name, "Analysing...")
    return SUBAGENT_LABELS.get(name, "正在分析…")


__all__ = [
    "TOOL_LABELS",
    "SUBAGENT_LABELS",
    "TOOL_LABELS_EN",
    "SUBAGENT_LABELS_EN",
    "tool_label",
    "subagent_label",
]
