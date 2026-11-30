# -*- coding: utf-8 -*-
"""prompts.conclusion_protocol — 子 Agent 结论状态协议（内部诊断用）。

本模块只保留运行时诊断所需的结论状态字面量，不再包含任何旧版来源声明/
免责声明提示词。最终回答不会出现这些状态行：
``core.answer_policy.clean_answer()`` 会在返回前清理。

执行型子 Agent 仍需要在输出前两行报告状态与数据不足原因，供
:mod:`core.conclusion_guard` 汇总为 ``conclusion_status``；这只是服务端
诊断信息，不面向最终用户展示。
"""
from __future__ import annotations

#: 结论状态协议（子 Agent 与后端解析共用同一套字面量）
CONCLUSION_STATUS_VALID = "可下结论"
CONCLUSION_STATUS_PARTIAL = "部分可下结论"
CONCLUSION_STATUS_NONE = "无有效结论"
CONCLUSION_STATUS_PREFIX = "【结论状态："
CONCLUSION_STATUS_SUFFIX = "】"
CONCLUSION_REASON_PREFIX = "【数据不足原因："


#: 执行型子 Agent 专用的轻量协议：只报状态/原因，不输出任何来源声明。
SUBAGENT_CONCLUSION_PROTOCOL = f"""
## 子 Agent 结论状态协议（内部诊断用）

1. 回答的**前两行**固定写：
   - `【结论状态：{CONCLUSION_STATUS_VALID}｜{CONCLUSION_STATUS_PARTIAL}｜{CONCLUSION_STATUS_NONE}】`
   - `【数据不足原因：<一句话；可下结论时写“无”>】`
2. 数据不足时如实说明缺什么、下一步要补什么；不要编造数据或出处。
3. 不要输出任何来源声明、免责声明或 HTML 注释标记块；这些内容不会面向用户展示。
"""

__all__ = [
    "CONCLUSION_REASON_PREFIX",
    "CONCLUSION_STATUS_NONE",
    "CONCLUSION_STATUS_PARTIAL",
    "CONCLUSION_STATUS_PREFIX",
    "CONCLUSION_STATUS_SUFFIX",
    "CONCLUSION_STATUS_VALID",
    "SUBAGENT_CONCLUSION_PROTOCOL",
]
