# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：电芯上传批次三段对账员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-cell-ingest-recon",
    "description": '对账原始上传任务日志、正式来料数据和 MES 上传调用，定位失败步骤、批次数量差异、重复导入和已入库未上传。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
