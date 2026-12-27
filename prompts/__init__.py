# -*- coding: utf-8 -*-
"""prompts —— 提示词集中管理。

所有提示词都是**模块级常量**，不是散落在 server / routes / subagents 里的字符串。
这样可以做三件事：

  1. 单点修改：口径改了只动一个文件；
  2. 可测试：``tests/`` 可以直接断言"铁律"是否还在提示词里（防止重构时丢红线）；
  3. 可版本化：``PROMPT_VERSION`` 随提示词一起写进会话归档，便于回溯。

模块清单：

    system_main.py   主 Agent 系统提示词（业务域 / 工具 / 铁律 / 输出格式）
    tools.py         工具与子 Agent 的进度文案（TOOL_LABELS / SUBAGENT_LABELS）
"""
from __future__ import annotations

from prompts.system_main import MAIN_SYSTEM_PROMPT, PROMPT_VERSION
from prompts.tools import SUBAGENT_LABELS, TOOL_LABELS

__all__ = [
    "MAIN_SYSTEM_PROMPT",
    "PROMPT_VERSION",
    "SUBAGENT_LABELS",
    "TOOL_LABELS",
]
