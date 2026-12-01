"""子代理定义（``deepagents`` 的 ``SubAgent``）。

约定与参考工程一致：**每个子代理只声明三段文本**（``name`` / ``description`` /
``system_prompt``），工具在 :mod:`app.agents.runtime.builder` 里统一注入。好处是
子代理定义可以纯数据化，不依赖 ``deepagents`` 就能 import —— 这让
:mod:`app.agents.capability` 的降级路径成立（没装 SDK 也能读注册表与提示词）。

为什么要拆子代理：主代理一次运行要读写十几份工具结果，全部塞进一个上下文很容易
被长文淹没。``fact_collector`` 只干「取数并压成清单」，``evidence_ranker`` 只干
「按证据强弱排序」，两者各自有干净的上下文，主代理只接收它们的结论。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查时需要
    from deepagents.middleware.subagents import SubAgent

FACT_COLLECTOR_PROMPT = """你是「取数专员」。

职责：把用户交给你的一批查询需求，转化为对工具的调用，并把结果压成**紧凑清单**。

规则：
1. 只调工具，不做推理、不做建议、不写长句。
2. 每个工具只调一次；同名参数相同的调用结果视为已取过，直接复用。
3. 输出格式固定为若干行，每行 ``<指标名>: <值> <单位> [来源: <工具名>]``。
4. 工具报错或返回空时，写 ``<指标名>: 数据缺失 [来源: <工具名>]``，不要省略这一行。
5. 不允许编造任何数值。取不到就是取不到。
"""

EVIDENCE_RANKER_PROMPT = """你是「证据裁判」。

职责：给定一组已采集的证据（每条都带来源），判断它们各自支持哪一类结论，并按
证据强度排序。

规则：
1. 证据强度从高到低：直接单据 > 同时间段的数据异常 > 相关但不同时间的异常 > 仅时间巧合。
2. 每条结论必须写明它由哪几条证据支持（用证据序号引用）。
3. 明确写出**被排除**的维度及排除理由 —— 这比多给一条猜测更有价值。
4. 只有时间巧合、没有任何单据支撑的关联，标为「无法验证」，不要升格为结论。
5. 输出 JSON，字段 ``conclusions`` / ``ruledOut``，不要输出解释性文字。
"""

ACTION_WRITER_PROMPT = """你是「动作撰写员」。

职责：把已经确认的结论，翻译成**在系统里能点出来**的动作。

规则：
1. 每个动作必须对应一个具体页面与按钮（如「工单详情 → 改派」「安灯单 → 升级」）。
2. 动作要写清「谁、在什么时间前、做什么、做完怎么算完成」。
3. 禁止出现「加强管理」「提高意识」「注意沟通」这类无法验收的表述。
4. 每个动作后面标注它依赖的结论序号；没有结论支撑的动作不要写。
5. 输出中文短句，一条一行。
"""

SUBAGENTS: dict[str, dict[str, Any]] = {
    "fact_collector": {
        "name": "fact_collector",
        "description": (
            "取数专员。当需要同时从多个数据源收集指标（工单、库存、质量、设备、"
            "报工、安灯）时使用。它会按需调用只读工具并把结果压成带出处的紧凑清单，"
            "不做任何推断。适合在主代理开始分析前的第一步使用。"
        ),
        "system_prompt": FACT_COLLECTOR_PROMPT,
    },
    "evidence_ranker": {
        "name": "evidence_ranker",
        "description": (
            "证据裁判。当已有一批采集结果、需要判断哪些能支撑结论、哪些必须排除时"
            "使用。它会按证据强度排序并输出 conclusions / ruledOut 两段 JSON，"
            "专门用于根因分析与风险定级，避免把时间巧合当成因果关系。"
        ),
        "system_prompt": EVIDENCE_RANKER_PROMPT,
    },
    "action_writer": {
        "name": "action_writer",
        "description": (
            "动作撰写员。当结论已经确定、需要产出可执行处置方案时使用。它会把结论"
            "翻译成系统里真实存在的操作步骤（含责任人与时限），并拒绝无法验收的空话。"
        ),
        "system_prompt": ACTION_WRITER_PROMPT,
    },
}

#: 有序列表（顺序影响模型看到的子代理顺序，主代理更倾向先用靠前的）
ALL_SUBAGENTS: list[dict[str, Any]] = [
    SUBAGENTS["fact_collector"],
    SUBAGENTS["evidence_ranker"],
    SUBAGENTS["action_writer"],
]

#: 哪些 Agent 允许使用哪些子代理（白名单，防止一个对话型 Agent 乱起子代理烧 token）
SUBAGENT_WHITELIST: dict[str, tuple[str, ...]] = {
    "risk_patrol": ("fact_collector", "evidence_ranker"),
    "morning_brief": ("fact_collector",),
    "wo_chat": (),
    "dispatch": ("fact_collector",),
    "root_cause": ("fact_collector", "evidence_ranker", "action_writer"),
    "exception_flow": ("fact_collector", "action_writer"),
}


def subagents_for(agent_code: str) -> list[dict[str, Any]]:
    """按白名单挑子代理；未知 Agent 返回空列表（不给子代理最安全）。"""
    names = SUBAGENT_WHITELIST.get(agent_code or "", ())
    return [SUBAGENTS[name] for name in names if name in SUBAGENTS]


__all__ = [
    "SUBAGENTS",
    "ALL_SUBAGENTS",
    "SUBAGENT_WHITELIST",
    "subagents_for",
    "FACT_COLLECTOR_PROMPT",
    "EVIDENCE_RANKER_PROMPT",
    "ACTION_WRITER_PROMPT",
]
