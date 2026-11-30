# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：NG 分层根因分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-ng-rootcause-analyst",
    "description": '对批量 NG 或良率突降做时间、工站、设备、人员、物料批次、程序/参数六层下钻；先复用拧紧/焊接/涂胶质量结论，再用同包对照和返修前后对比收敛根因。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
