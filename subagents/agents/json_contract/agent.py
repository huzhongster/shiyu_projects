# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：JSON 契约与键漂移分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-json-contract",
    "description": '剖析 TestDetail、MessageJson、接口报文和打印 data_json 的键出现率、类型、空值和设备/程序差异，输出可验证的 JSON_VALUE 路径。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
