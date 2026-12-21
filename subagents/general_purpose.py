# -*- coding: utf-8 -*-
"""subagents.general_purpose —— 通用取数子 Agent（显式接管内置同名子 Agent）。

## 为什么要显式声明

``deepagents 0.6.x`` 的 ``create_deep_agent`` 会**自动**注入一份内置的
``general-purpose`` 子 Agent（``deepagents/middleware/subagents.py`` 里的
``GENERAL_PURPOSE_SUBAGENT``），条件是::

    if gp_profile.enabled is not False and not any(
        spec["name"] == GENERAL_PURPOSE_SUBAGENT["name"] for spec in inline_subagents
    ):
        ...

也就是说：**传入同名 spec 会抑制内置那一份，不会产生两个**。内置那份的问题是本项目的
特有情境——它拿到全部 10 个自定义工具，却只有一句通用兜底提示词（
``DEFAULT_SUBAGENT_PROMPT``），完全不知道本库的 12 条铁律与口径坑（设备测点只在 TDengine、
涂装参数结果只在 MySQL、OEE 不给整值……）。结果就是主 Agent 把"跨库汇总"派给它，
它开开心心把行数当测点读数。所以这里用同名 spec 把它替换掉。

## 与文本子 Agent 的区别

- ``tools`` 是**真实工具**，不是 ``[]``；
- 挂 ``ToolBudgetMiddleware`` 的**独立实例**（预算 10，比主 Agent 的 20 更紧，
  因为派发它的场景本来就是"主 Agent 已经想好了要什么"）；
- ``skills=["skills"]``：复用父级的 backend 对象，把 16 个技能目录注入它的系统提示词，
  它才能判断"这个分析该调哪个技能脚本"。
  **注意**：自定义子 Agent **不继承**父级的 ``skills=`` 参数，必须在这里显式写。

## 不授予 ``finalize_report``

落盘报告由主 Agent 统一负责：子 Agent 也写文件会产生主 Agent 不知道的孤儿文件，
而且主 Agent 才是"最后一段输出"的责任人。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 子 Agent 的单轮工具预算。比主 Agent（20）更紧——派发它时主 Agent 已经定好取数目标。
SUBAGENT_MAX_CALLS = 10

#: 下发给子 Agent 的自定义工具（去掉 ``finalize_report``，落盘归主 Agent）。
DELEGATED_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") != "finalize_report"]

GENERAL_PURPOSE = {
    "name": "general-purpose",
    "description": (
        "涂装域通用取数执行器：当主 Agent 已经把问题拆清楚、知道要查哪几张表，但需要多次工具调用"
        "（跨 MySQL jac_paint_mes / TDengine paint_ts / Neo4j Paint* 两三个库）或需要跑一个技能脚本"
        "才能拿到结果时派发到这里。面向 56 个涂装工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）、"
        "4,108 台车、230,048 条参数记录、100 台涂装设备六测点、5 个涂料批次（含 LOT-MQ-2610-B）。"
        "工作顺序：先按 description 里给的条件取数 → 用 run_skill 跑既定算法 → "
        "按四段式（结论/口径/支撑数据/置信度）回报。"
        "硬性禁止：拿 TDengine 的行数当六测点读数；把 MySQL 参数记录数与 TDengine 读数相加；"
        "给 OEE 整数值；把测点列名写成函数；用 ±3σ 反推规格限；数据取不到就写「数据不可得」"
        "而不用相近表凑数。"
        "不适用：**业务域已明确**的问题（SPC 判异、涂装缺陷根因、设备/供应商/追溯分析）应优先派"
        "给对应的领域子 Agent，它们带专属口径；也不需要它做问题改写或报告排版。"
    ),
    "system_prompt": load("general_purpose"),
    "tools": DELEGATED_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["GENERAL_PURPOSE", "DELEGATED_TOOLS", "SUBAGENT_MAX_CALLS"]
