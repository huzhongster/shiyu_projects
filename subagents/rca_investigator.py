# -*- coding: utf-8 -*-
"""subagents.rca_investigator —— 异常根因与闭环领域子 Agent。

## 定位

处理"NOK 为什么发生""这批缺陷是谁的责任""整改单闭环了吗"这类**因果**问题。
它带 4 个技能：

- ``jac-rca`` —— 六因子归因（设备/工具/点位/班次/批次/物料）与打分
- ``jac-capa-closure`` —— 整改单闭环率与超期
- ``jac-yield-defect`` —— 缺陷码分布与 FTT/DPHU
- ``jac-mysql-skill`` —— 事实库直接取数（作为兜底）

## 与其他域子 Agent 的边界

- **算能力指数** → ``spc_analyst``（本 Agent 只判断"是否异常/为什么异常"）
- **供应商来料责任** → ``asset_supply_analyst``（本 Agent 只用批次/物料做归因因子）
- 本 Agent 可用 ``graph_trace`` 做"这 26 台车里哪些有缺陷"的图查询，但**不做
  供应商画像与 BOM 展开**

## 答案泄漏防线（本 Agent 最重要的一条）

``mes_trace_link.conclusion`` 与 ``poc_ground_truth.truth_cause`` 是**人工结论**，
不是数据。``jac-rca`` 的 SKILL.md 明确禁止把这两列当作证据回灌。
本 Agent 的提示词里再写一遍，并且工具层不给它 ``graph_overview`` 的写权限
（``graph_overview`` 只读）。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 该子 Agent 可见的自定义工具名。
TOOL_NAMES = (
    "mes_sql",
    "ts_profile",
    "graph_trace",
    "graph_overview",
    "run_skill",
)

RCA_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES]

RCA_INVESTIGATOR = {
    "name": "rca_investigator",
    "description": (
        "涂装异常根因排查与问题闭环：对缺陷/NOK 聚集做参数层/硬件层/运维层/工况层四维归因并打分，"
        "查 10 个涂装缺陷码分布与 FTT/DPHU，评估整改单闭环率与超期情况，"
        "涂装关系以 MySQL 为准；涂装 Paint* 图谱已下线，Neo4j 不再提供涂装节点。"
        "工作顺序：先用 run_skill('jac-rca', ...) 拿到候选因子排名 → 再用 mes_sql 验证最可疑因子的"
        "样本量与对照 → 用 MySQL 追溯关系交叉确认 → 最后给根因假设、证据与置信度。"
        "硬性禁止：不把 mes_trace_link.conclusion 或 poc_ground_truth.truth_cause 当证据（那是人工答案，"
        "会造成答案泄漏）；追溯召回数量不等于异常数量；相关系数 |r| < 0.5 不给方向结论；"
        "mes_paint_curve_feature 不能算 NOK 率。"
        "不适用：算 Cpk/判异（找 spc_analyst）、供应商风险评分（找 asset_supply_analyst）、"
        "OEE 就绪度（找 asset_supply_analyst）。"
    ),
    "system_prompt": load("rca_investigator"),
    "tools": RCA_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["RCA_INVESTIGATOR", "RCA_TOOLS", "TOOL_NAMES"]
