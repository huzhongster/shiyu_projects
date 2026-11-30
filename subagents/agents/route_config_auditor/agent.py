# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：工艺路线配置体检员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-route-config-auditor",
    "description": '检查路线、工序、参数上下限、拧紧点位、工站参数和版本一致性，发现限值倒挂、缺点位、版本漂移和产品路线断链。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
