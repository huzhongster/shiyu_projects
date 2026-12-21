# -*- coding: utf-8 -*-
"""subagents.paint_diagnose —— 涂装设备时序异常诊断子 Agent。

定位：单条 ``ts_limit`` / ``ts_anomaly`` 告警或单条设备曲线的**解释与根因候选**。
不做全量扫描（交给 ``paint-anomaly-scan`` 技能/巡检），不写工单、不改阈值。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

TOOL_NAMES = (
    "ts_query",
    "ts_profile",
    "run_skill",
    "mes_sql",
    "graph_trace",
    "list_points",
    "describe_point",
)

PAINT_DIAGNOSE_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES]

PAINT_DIAGNOSE = {
    "name": "paint-diagnose",
    "description": (
        "涂装设备时序异常诊断：对一条设备时序告警（越限/抖动/异常抖动/野值/漂移/卡滞）"
        "或用户指定的设备+测点+时间窗，取检测证据、同设备相关测点、设备健康快照与 FMEA，"
        "判断异常类别（OOL/JIT/AJIT/OUT/CHR）、给出四维根因候选与建议动作。"
        "工作顺序：先用 run_skill('paint-anomaly-scan','scan') 取目标窗口证据，"
        "再用 ts_query/ts_profile 看 VIB+UNB、VIB+BRG、CUR+TMP、CUR+SPD 等相关测点，"
        "最后用 mes_sql 查 mes_equipment_health / mes_fmea_failure_mode 交叉验证。"
        "硬性禁止：不做全厂扫描、不按 quality=0 过滤、不把 temp_c 全厂均值当基线、"
        "不用 bearing_index 套轴承温度阈值、不写告警池/工单/阈值。"
        "不适用：全量异常扫描（用 paint-anomaly-scan）、供应商/批次追溯、OEE 就绪度。"
    ),
    "system_prompt": load("paint-diagnose"),
    "tools": PAINT_DIAGNOSE_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["PAINT_DIAGNOSE", "PAINT_DIAGNOSE_TOOLS", "TOOL_NAMES"]
