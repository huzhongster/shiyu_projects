# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：通用兜底分析员（元技能链路）。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-general-analyst",
    "description": (
        "兜底通用分析师：当既有领域技能/子代理都覆盖不了某个取数与分析需求时，"
        "用元技能链路（问句定位表 → 只读取数落 CSV → 按字段元信息生成并执行分析代码）"
        "拿到可复核的分布、合格率、Cp/Cpk 与分组对比，并明确标注剔除列与样本口径。"
    ),
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
