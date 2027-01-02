# -*- coding: utf-8 -*-
"""subagents.tightening_analyst —— 拧紧质量领域子 Agent（ToolsNet / ACDC）。

## 定位

把「拧紧机（Atlas Copco / PowerFocus）原始记录」这类问题单独收敛，与涂装
56 参数点（MySQL）彻底分开。两者共用「Cpk」这个词，但数据源、时间锚点、
规格限来源、状态判定方式全都不同，混在一个子 Agent 里必然互相污染。

带 2 个技能 + 1 个专属工具：

- ``toolsnet_sql`` —— ACDC 库只读 SQL（schema/表白名单，返回 ≤200 行）
- ``jac-tightening-spc`` —— 单枪曲线 / Cpk / 控制图 / 明细
- ``jac-tightening-tool`` —— 多枪对比 / Program 限值覆盖 / 短板排序

## 为什么单独成一个子 Agent

三条口径陷阱只有在这里集中写才压得住（写在主提示词里会被别的域稀释）：

1. 时间锚点是 ``MAX(ResultDateTime)``，不是本机当前时间；
2. 合格判定只认 ``ResultStatusType.LanguageConstant``，数字 ID 无业务语义；
3. 规格限按 Program → 指标配置 → ``Tool.MaxTorque`` 四级回落，永不 ±3σ 反推。

## 工具边界

不给 ``mes_sql``（涂装参数库不是它的活）、不给 ``ts_query``（TDengine 测点
与拧紧结果不同源）、不给 ``graph_trace``（无供应商/来料链路，供应商 BOM 穿透 ``GET /rootcause`` 仍为 501；异步根因缓存已交付，由技能子命令只读查询）、不给 ``finalize_report``（落盘归主 Agent）。
"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from core.tool_guard import ToolBudgetMiddleware
from subagents.general_purpose import SUBAGENT_MAX_CALLS
from subagents._loader import load
from tools.server_tools import CUSTOM_TOOLS

#: 该子 Agent 可见的自定义工具名（顺序即提示词里的建议顺序）。
TOOL_NAMES = (
    "toolsnet_sql",
    "run_skill",
)

TIGHTENING_TOOLS = [t for t in CUSTOM_TOOLS if getattr(t, "name", "") in TOOL_NAMES]

TIGHTENING_ANALYST = {
    "name": "tightening_analyst",
    # domain 让 ``subagents/selftest.py`` 按拧紧域校验锚点与禁词，
    # 而不是拿涂装域的规则误杀（loader 允许额外键，不需要改校验器）。
    "domain": "tightening",
    "description": (
        "拧紧质量分析（Atlas Copco ToolsNet，SQL Server schema ACDC）："
        "单枪的终拧扭矩 FinalTorque / 终拧角度 FinalAngle / 拧入角度 RundownAngle "
        "实时曲线与 SPC、Cpk/Ppk 与超差率、I-MR 控制图与 Nelson 判异、原始结果明细、"
        "多枪横向对比、Program 规格限覆盖率与合理性、Tool.MaxTorque 量程余量；并可只读查询拧紧异常事件、异步根因分析缓存与拧紧预警工单（jac-tightening-spc 的 alerts/rootcause/correlations）。"
        "工作顺序：先用 run_skill('jac-tightening-spc','check'/'filters') 确认枪清单与"
        "数据时间锚点 → 再用 series/capability/chart 或 jac-tightening-tool 的 "
        "stats/compare/gap 出结论 → 需要原始行才用 detail 或 toolsnet_sql。"
        "硬性禁止：时间锚点必须用 MAX(ResultDateTime) 而不是当前时间；"
        "OK/NOK 只按 ResultStatusType.LanguageConstant 判断，不认数字 ID；"
        "规格限只认 Program 限值与 conf/tightening_limits.json 的四级回落，绝不 ±3σ 反推；"
        "采样被 maxRawRows 截断时必须写明「样本截断、请收窄时间区间」，"
        "不得把截断样本当成整个时间窗的结论。"
        "不适用：涂装 56 参数点、设备时序测点、供应商与来料批次追溯（供应商 BOM 穿透 GET /rootcause 仍为 501，未交付）。"
    ),
    "system_prompt": load("tightening_analyst"),
    "tools": TIGHTENING_TOOLS,
    "skills": ["skills"],
    "middleware": [
        _deepseek_text_middleware,
        ToolBudgetMiddleware(max_calls=SUBAGENT_MAX_CALLS),
    ],
}

__all__ = ["TIGHTENING_ANALYST", "TIGHTENING_TOOLS", "TOOL_NAMES"]
