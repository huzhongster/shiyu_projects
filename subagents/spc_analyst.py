# -*- coding: utf-8 -*-
"""subagents.spc_analyst —— SPC 与过程能力领域子 Agent。

## 定位

把"统计与量程"类问题收敛到一个子 Agent 里：Cpk/Ppk、控制图判异、参数台账、
异常检测。它带 4 个技能：

- ``jac-spc`` —— 过程能力与 8 条判异规则
- ``jac-point-catalog`` —— 56 个点位的规格限与工程等级
- ``jac-anomaly-detection`` —— 漂移/突变/周期异常
- ``jac-process-param`` —— TDengine 测点列台账、单位与窗口分布

## 为什么不分给 general-purpose

这四件事共用同一套口径陷阱（规格限只来自 `conf/jac_spec_limits.json`、
`temp_c` 一列含烘箱与轴端两类设备、TDengine 宽表测点是列名、`mes_paint_curve_feature`
只有 20% OK 曲线），放在一个带专属提示词与专属技能的 Agent 里，比每次在
general-purpose 的通用提示词后面临时补充要稳。

## 工具

``mes_sql`` / ``ts_query`` / ``ts_profile`` / ``list_points`` / ``describe_point``
/ ``point_capability`` / ``run_skill`` —— 只给统计与台账需要的，不给图数据库
（追溯不是它的活），也不给 ``finalize_report``（落盘归主 Agent）。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 该子 Agent 可见的自定义工具名（顺序即提示词里的建议顺序）。
TOOL_NAMES = (
    "list_points",
    "describe_point",
    "point_capability",
    "mes_sql",
    "ts_query",
    "ts_profile",
    "run_skill",
)

SPC_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES]

SPC_ANALYST = {
    "name": "spc_analyst",
    "description": (
        "涂装 SPC 与过程能力分析：算 Cpk/Ppk、判控制图 8 条判异规则、比较参数点/设备/班次的过程能力、"
        "查 56 个涂装工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的规格限与工程等级、"
        "做设备六测点列的漂移与突变检测、给测点台账（单位/量程/设备覆盖/缺失列）。"
        "工作顺序：先用 list_points、run_skill('jac-process-param','profile') 或 "
        "run_skill('jac-tdengine-skill',['devices','--code',...]) 确认参数点/测点列/子表名 → "
        "再用 mes_sql 取参数分布或 run_skill('jac-spc', ...) 跑能力指数 → 最后给判异结论与样本量。"
        "硬性禁止：规格限只认 conf/jac_spec_limits.json，绝不用 ±3σ 或历史极值反推；"
        "temp_c 一列含烘箱/前处理/后处理三种语义，不分组算出的均值是混合伪值；"
        "mes_paint_curve_feature 不能算 NOK 率；|r| < 0.5 不给方向结论。"
        "不适用：根因归因、供应商/批次追溯、OEE 就绪度、设备预警——这些各有专属子 Agent。"
    ),
    "system_prompt": load("spc_analyst"),
    "tools": SPC_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["SPC_ANALYST", "SPC_TOOLS", "TOOL_NAMES"]
