# -*- coding: utf-8 -*-
"""subagents.vision_analyst —— 涂装视觉检测历史分析子 Agent。

定位：视觉检测任务、图片明细、样本库的只读统计与筛选。
不触发检测、不上传/修改/删除样本、不导出文件、不读取 ``jac_vision_blob`` 或
图片二进制。数据入口只有 ``run_skill('jac-vision-query', ...)``。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

TOOL_NAMES = ("run_skill",)

VISION_ANALYST_TOOLS = [
    t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES
]

VISION_ANALYST = {
    "name": "vision_analyst",
    "description": (
        "涂装视觉检测历史分析（归档库 jac_vision_task / jac_vision_image / "
        "jac_vision_sample，只读）：任务状态与累计检测量/OK/NG/失败/NG 率统计，"
        "单任务图片明细与图片级状态/判定/标签/置信度查询，跨任务图片筛选"
        "（task_id/image_id/文件名/状态/OK|NG/标签/最低分/时间区间），正常与异常样本库"
        "分页、标签与批次分布、软删除过滤，近 N 天趋势、字典与口径自检。"
        "工作顺序：先用 run_skill('jac-vision-query', ['check']) 与 ['summary'] 确认数据与"
        "整体分布，再按需 tasks/task/images/samples/sample/samples-summary/trend 下钻。"
        "硬性禁止：不触发检测、不上传或删除样本、不导出文件、不读取图片二进制或 blob 表；"
        "NG 率分母是 OK+NG（不含失败图片）；样本默认排除软删除并必须说明；"
        "标签是逗号分隔字符串；默认不返回检测框与标注 JSON 全文。"
        "不适用：视觉模型推理、区块链存证、SPC/Cpk、设备时序、供应商画像。"
    ),
    "system_prompt": load("vision_analyst"),
    "tools": VISION_ANALYST_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["VISION_ANALYST", "VISION_ANALYST_TOOLS", "TOOL_NAMES"]
