# -*- coding: utf-8 -*-
"""subagents.asset_supply_analyst —— 设备/供应商/追溯领域子 Agent。

## 定位

处理"资产与供应链"三件事：设备健康与预警、供应商画像与来料风险、全链路追溯
与影响面。带 6 个技能：

- ``jac-predictive-maintenance`` —— 健康分、退化指标、提前预警天数
- ``jac-oee-readiness`` —— OEE 三要素就绪度（永不给整值）
- ``jac-supplier-quality`` —— 供应商评分卡、风险等级、IQC 激增
- ``jac-traceability`` —— VIN → 批次 → 供应商 → BOM → 工位 → 缺陷
- ``jac-neo4j-skill`` —— 图谱直查
- ``jac-data-quality`` —— 表级完整性体检

## 为什么把它们放一个 Agent

四者的数据源高度重叠（`mes_equipment_health`、`mes_supplier_profile`、
`mes_material_bom`、Neo4j 的 `PRODUCED_BY` / `OF_MATERIAL` / `INSTALLED_AT`），
且共用两条硬口径：

1. 快照表必须按业务键取最新 `snapshot_date` 去重；
2. 5 个涂料批次在图上各挂对应物料号，**不能用批次号判断工序归属**。

放在一个 Agent 里可以只写一遍这两条，也避免三个 Agent 各查一遍同一张快照。

## 工具

给 ``graph_trace`` / ``graph_overview`` 查图，给 ``mes_sql`` 查事实库，给
``ts_query`` 查设备测点时序（健康分析要看 `temp_c` / `vib_mm_s` 漂移）。不给 ``point_capability``
（规格限能力不是它的活）。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 该子 Agent 可见的自定义工具名。
TOOL_NAMES = (
    "mes_sql",
    "ts_query",
    "ts_profile",
    "graph_trace",
    "graph_overview",
    "run_skill",
)

ASSET_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES]

ASSET_SUPPLY_ANALYST = {
    "name": "asset_supply_analyst",
    "description": (
        "涂装设备与供应链分析：算 100 台涂装设备的健康分与六测点（温度/振动/电流/转速/不平衡/轴承）"
        "退化趋势、给预警提前量，做涂料/化工供应商评分卡与来料风险分级（IQC 合格率/批次 NG/SPC 关联），"
        "做 VIN→涂料批次→T1/T2/T3 供应商→BOM→工位→涂装缺陷的全链路追溯与影响面评估，"
        "以及 OEE 三要素（可用性/性能/质量）的数据就绪度体检；并可只读查询预警工单闭环、责任人、通知 outbox、区域静默、运行期告警、生产日历手动覆盖、非生产候选/窗口与健康快照掩码（jac-warning-ops / jac-predictive-maintenance）。"
        "工作顺序：先用 run_skill 跑对应技能的 check 子命令确认口径 → 再用 mes_sql / graph_trace "
        "取具体对象 → 最后给结论、影响面数量与缺失项。"
        "硬性禁止：快照表（mes_equipment_health / mes_supplier_profile）必须按业务键取最新 snapshot_date "
        "去重；设备主键用 区域/系统/设备 的 uid，不能用跨区域复用的 device_code；涂装参数记录只在 MySQL、"
        "设备六测点只在 TDengine，两者不可相加；temp_c 含烘箱/前处理/后处理三种语义，不能报全库均值；"
        "T1 过程能力维无样本时是中性分而非表现良好；永远不给 OEE 整数值（性能要素完全无数据）。"
        "不适用：算 Cpk/判异（找 spc_analyst）、涂装缺陷根因打分（找 rca_investigator）。"
    ),
    "system_prompt": load("asset_supply_analyst"),
    "tools": ASSET_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["ASSET_SUPPLY_ANALYST", "ASSET_TOOLS", "TOOL_NAMES"]
