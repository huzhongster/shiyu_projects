# -*- coding: utf-8 -*-
"""subagents.blockchain_analyst —— 涂装区块链存证台账分析子 Agent。

定位：涂装业务存证台账（``jac_evidence``）的只读统计、筛选与单条明细解释。
不提交存证、不触发回链校验、不补链，不返回 payload 全文，不把本地哈希一致
说成链上校验通过。数据入口只有 ``run_skill('jac-blockchain-query', ...)``。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 该子 Agent 可见的自定义工具名。
TOOL_NAMES = ("run_skill",)

BLOCKCHAIN_ANALYST_TOOLS = [
    t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES
]

BLOCKCHAIN_ANALYST = {
    "name": "blockchain_analyst",
    "description": (
        "涂装区块链存证台账分析（归档库 jac_evidence，只读）：按状态/类型/上链模式统计"
        "数量与成功率，按登记时间/业务发生时间/上链时间做时间区间筛选，按 ref_id/summary/"
        "data_id/sha256 搜索存证，按 kind+ref_id 或主键查单条明细并复算本地哈希，"
        "输出近 N 天趋势、类型/状态字典与只读口径自检。"
        "工作顺序：先用 run_skill('jac-blockchain-query', ['check']) 确认归档库可用，"
        "再用 run_skill('jac-blockchain-query', ['summary', ...]) 拿分布与成功率，"
        "需要名单用 list，需要单条证据链用 detail，趋势用 trend。"
        "硬性禁止：不提交存证、不触发回链校验、不补链、不删改台账；"
        "不把 hashConsistent 说成链上校验通过（链上结论只看 verifyResult）；"
        "不把 occurred_at 与 chained_at 混用而不说明时间口径；默认不输出 payload 全文。"
        "不适用：SPC/Cpk 分析、视觉检测历史、设备时序、供应商六维画像。"
    ),
    "system_prompt": load("blockchain_analyst"),
    "tools": BLOCKCHAIN_ANALYST_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["BLOCKCHAIN_ANALYST", "BLOCKCHAIN_ANALYST_TOOLS", "TOOL_NAMES"]
