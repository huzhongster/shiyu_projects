# -*- coding: utf-8 -*-
"""subagents.query_rewriter — 多轮对话查询改写子 Agent。

只在「用户历史（最近 N 轮）」非空时由主 Agent 调度，用来把省略式追问补全成
可独立理解的完整问题。输出严格 JSON，主 Agent 解析后把改写结果当作新查询继续走。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("query_rewriter_prompt.md")

QUERY_REWRITER_SUBAGENT: SubAgent = {
    "name": "query-rewriter",
    "description": (
        "多轮对话查询改写专家。只在当前请求携带「用户历史（最近 N 轮）」且当前输入"
        "存在指代（如「它」「这个」「那台」「上面那个」）、省略式追问"
        "（如「那夜班呢？」）、同类切换（换设备 / 换点位 / 换班次 / 换时段）、"
        "指标切换（如「那 Cpk 呢」）或后续动作（「画个图」「导出」）时使用。"
        "输入形态为一段含用户历史与当前输入的文本；"
        "输出只返回 JSON，不要 Markdown 代码块、不要解释：\n"
        '需要改写时返回 JSON：{"rewrite": true, "query": "改写后的完整句子"}；\n'
        '无需改写时返回 JSON：{"rewrite": false}。\n'
        "不适用：首轮对话没有历史；当前输入本身已经完整（设备、点位、时间、动作齐全）；"
        "开启全新话题；纯闲聊或概念解释；用户明确要求不要猜测而需下游追问的情形。"
        "约束：只能出现 SP-YZ-JQ0443 / SP-YZ-JQ0648 / SP-YZ-JQ0774 / SP-YZ-JQ0796 "
        "这 4 台设备，不要臆造时间窗或点位码，改写后不超过 60 个汉字。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["QUERY_REWRITER_SUBAGENT", "SYSTEM_PROMPT"]
