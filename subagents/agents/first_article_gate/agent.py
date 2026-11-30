# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：首检覆盖与放行证据员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-first-article-gate",
    "description": '检查气密首检、模组首检条码和 OCV 首检是否发生、是否匹配工站/产品/台车、是否重复或超期，输出放行证据缺口。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
