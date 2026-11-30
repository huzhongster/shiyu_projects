# -*- coding: utf-8 -*-
"""subagents — DeepAgents 子 Agent 注册表。

8 个子 Agent 分成两类：

* **轻量子 Agent（无工具，纯文本 in / 纯文本 out）**
  - ``query-rewriter``：多轮改写，输出 JSON
  - ``query-complexity-classifier``：复杂度分类，输出 JSON
* **执行型子 Agent（注入 :data:`tools.server_tools.CUSTOM_TOOLS`）**
  - ``ts-query``：取数 + 描述统计
  - ``capability-analysis``：过程能力
  - ``rca-analysis``：异常扫描 + 归因
  - ``oee-analysis``：OEE 就绪度 + 停机口径（永不输出整值）
  - ``process-spec-analysis``：工艺规范与文档证据（文档规范≠规范限）
  - ``report-builder``：报告编排

工具注入在这里统一完成，而不是写在各子 Agent 模块里，原因有两点：

1. 避免 ``subagents.*`` 反向依赖 ``tools.server_tools``（后者会连带导入
   ``core.ts_source`` / ``quality_control.*``，导入成本高且容易形成环）；
2. ``CUSTOM_TOOLS`` 是同一批工具对象，DeepAgents 允许主 Agent 与子 Agent 共享，
   共享实例可以复用 LangChain 的 tool schema 缓存。
"""
from __future__ import annotations

from typing import Dict, List

from prompts import SUBAGENT_CONCLUSION_PROTOCOL
from tools.server_tools import CUSTOM_TOOLS

from .capability_analysis import CAPABILITY_ANALYSIS_SUBAGENT
from .oee_analysis import OEE_ANALYSIS_SUBAGENT
from .process_spec_analysis import PROCESS_SPEC_ANALYSIS_SUBAGENT
from .query_complexity_classifier import QUERY_COMPLEXITY_SUBAGENT
from .query_rewriter import QUERY_REWRITER_SUBAGENT
from .rca_analysis import RCA_ANALYSIS_SUBAGENT
from .report_builder import REPORT_BUILDER_SUBAGENT
from .ts_query import TS_QUERY_SUBAGENT

#: 无工具子 Agent（只做文本变换）
TEXT_ONLY_SUBAGENTS: List[dict] = [
    QUERY_REWRITER_SUBAGENT,
    QUERY_COMPLEXITY_SUBAGENT,
]

#: 执行型子 Agent（需要工具完成多步分析）
EXECUTOR_SUBAGENTS: List[dict] = [
    TS_QUERY_SUBAGENT,
    CAPABILITY_ANALYSIS_SUBAGENT,
    RCA_ANALYSIS_SUBAGENT,
    OEE_ANALYSIS_SUBAGENT,
    PROCESS_SPEC_ANALYSIS_SUBAGENT,
    REPORT_BUILDER_SUBAGENT,
]

# 多步分析子 Agent 注入工具（ts-query 也需要，它是取数执行器）
# 同时追加极简「子 Agent 结论状态协议」：执行型子 Agent 把结论状态与
# 数据不足原因交回主 Agent，供后端 conclusion_status 诊断；不输出任何
# 来源声明、免责声明或标记块。
# 两个纯文本子 Agent（改写 / 分类）不涉及数据结论，故不追加。
for _sub in EXECUTOR_SUBAGENTS:
    _sub["tools"] = list(CUSTOM_TOOLS)
    _sub["system_prompt"] = (
        _sub["system_prompt"].rstrip() + "\n" + SUBAGENT_CONCLUSION_PROTOCOL
    )
del _sub

#: 传给 ``create_deep_agent(subagents=...)`` 的完整列表
ALL_SUBAGENTS: List[dict] = TEXT_ONLY_SUBAGENTS + EXECUTOR_SUBAGENTS

#: 子 Agent 名 → SSE ``status`` 事件里展示的中文进度描述
SUBAGENT_LABELS: Dict[str, str] = {
    "query-rewriter": "正在进行多轮对话改写...",
    "query-complexity-classifier": "正在判断查询复杂度...",
    "ts-query": "正在查询时序数据并做统计...",
    "capability-analysis": "正在计算过程能力指数（含规范限与口径检查）...",
    "rca-analysis": "正在做异常扫描与根因归因...",
    "oee-analysis": "正在核对 OEE 三要素就绪度与停机口径...",
    "process-spec-analysis": "正在查工艺文档的规范值与文档缺陷...",
    "report-builder": "正在编排分析报告...",
}

__all__ = [
    "ALL_SUBAGENTS",
    "CAPABILITY_ANALYSIS_SUBAGENT",
    "EXECUTOR_SUBAGENTS",
    "OEE_ANALYSIS_SUBAGENT",
    "PROCESS_SPEC_ANALYSIS_SUBAGENT",
    "QUERY_COMPLEXITY_SUBAGENT",
    "QUERY_REWRITER_SUBAGENT",
    "RCA_ANALYSIS_SUBAGENT",
    "REPORT_BUILDER_SUBAGENT",
    "SUBAGENT_LABELS",
    "TEXT_ONLY_SUBAGENTS",
    "TS_QUERY_SUBAGENT",
]
