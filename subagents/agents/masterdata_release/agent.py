# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：产品主数据发布校验员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-masterdata-release",
    "description": '新产品或换型上线前检查产品→客户零件号→BOM→路线→工步→参数→PLC 配方链，以及 ERP/MES 双物料编码和单位映射。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
