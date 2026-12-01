"""Agent 注册表：6 个生产 Agent 的静态定义（唯一事实来源）。

为什么把元数据放在代码里而不是纯数据库：

* 卡片文案、技能目录、提示词文件名都是**随代码发布**的资产，改一次代码就该
  生效，不该要求运维再跑一次种子脚本；
* 但「租户有没有启用它」「阈值调成多少」是运行时数据，放 ``agent_catalog``。

两者在 :meth:`AgentSpec.merged_config` 里合并：数据库有值用它，没值用代码默认。

字段取值对齐 ``/root/agents_marcket_project/agents_marcket/agents.json`` 的
市场卡片结构（``name/category/scene/capability/value/priority/reuse``），
前端卡片因此可以直接照抄那套视觉。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class AgentSpec:
    """一个 Agent 的全部静态元数据。"""

    #: 与 ``agent_run.agent_code`` / ``agent_catalog.code`` 一致，snake_case
    code: str
    #: 前端页面 ID（``web/src/modules/agent/definitions.ts``）
    page_id: str
    name: str
    #: 卡片序号，决定市场页排序
    seq: int
    #: 分类编码（RISK / BRIEF / CHAT / DISPATCH / ROOT_CAUSE / EXCEPTION）
    category: str
    category_label: str
    #: 适用场景（一行）
    scene: str
    #: 能力描述（一行）
    capability: str
    #: 业务价值（一行）
    value: str
    #: P0 / P1 / P2
    priority: str
    #: 复用范围
    reuse: str
    #: 调用方必须持有的权限码
    permission: str
    #: ``CfgIconName`` 里的图标名
    icon: str
    #: 系统提示词文件名（``app/agents/prompts/<name>.md``）
    prompt: str
    #: 可用技能目录名（``app/agents/skills/<name>/SKILL.md``）
    skills: tuple[str, ...] = ()
    #: 挂载的工具函数全名（``app/agents/tools`` 里注册的名字）
    tools: tuple[str, ...] = ()
    #: 前端结果渲染器 key
    renderer: str = "markdown"
    #: 是否纳入后台巡检心跳
    patrol: bool = False
    #: 是否为多轮对话型（有 thread 概念）
    chat: bool = False
    #: 代码级默认参数，与 ``agent_catalog.config`` 逐键合并
    default_config: Mapping[str, Any] = field(default_factory=dict)

    def merged_config(self, overrides: Mapping[str, Any] | None) -> dict[str, Any]:
        merged = dict(self.default_config)
        for key, value in (overrides or {}).items():
            if value is not None:
                merged[key] = value
        return merged


#: 风险预警的默认阈值。全部是**确定性**参数：Agent 不负责「发现」，
#: 发现靠这些阈值跑规则，Agent 只负责排序、归因与叙述。
RISK_DEFAULTS: dict[str, Any] = {
    #: 工单逾期多少天算 HIGH（0 = 当天到期即算）
    "overdueHighDays": 2,
    #: 逾期多少天算 MEDIUM
    "overdueMediumDays": 1,
    #: 不良率环比上升多少个百分点算「飙升」
    "defectSpikeDeltaPp": 3.0,
    #: 单条预警最多追踪几天（超过后自动降级为 LOW，避免长期占屏）
    "maxTrackDays": 14,
    #: 是否把预警推站内信
    "notify": True,
}

DISPATCH_DEFAULTS: dict[str, Any] = {
    #: 每道工序最多给几个候选
    "candidatesPerTask": 3,
    #: 派工打分中各因子的权重（确定性排序，LLM 只写理由）
    "weights": {
        "skill": 0.35,
        "load": 0.25,
        "urgency": 0.25,
        "device": 0.15,
    },
    #: 低于该技能等级的工人不进入候选（硬过滤）
    "minSkillLevel": 1,
}

ROOT_CAUSE_DEFAULTS: dict[str, Any] = {
    #: 最多给几条根因假设
    "maxHypotheses": 3,
    #: 每条假设至少要挂几个证据
    "minEvidence": 1,
    #: 回看多少天的数据
    "lookbackDays": 14,
}

CHAT_DEFAULTS: dict[str, Any] = {
    #: 单会话最多保留几轮（超出后由检查点摘要接管）
    "maxTurns": 20,
}

EXCEPTION_DEFAULTS: dict[str, Any] = {
    #: 首响时限（分钟），未配置 SLA 时使用
    "responseMinutes": 30,
    #: 升级时限（分钟）
    "escalateMinutes": 120,
    #: 超时后升级给哪个角色
    "escalateRole": "R2",
}

BRIEF_DEFAULTS: dict[str, Any] = {
    #: 晨会材料里的「今日重点」最多几条
    "maxFocus": 5,
    #: 是否把昨日达成与上周同日对比
    "compareLastWeek": True,
}


AGENTS: dict[str, AgentSpec] = {
    "risk_patrol": AgentSpec(
        code="risk_patrol",
        page_id="AGENT-02",
        name="风险预警 Agent",
        seq=1,
        category="RISK",
        category_label="持续巡检",
        scene="逾期 / 缺料 / 不良飙升 / 产能瓶颈",
        capability="7×24 巡检 12 类经营指标，命中即产出可追溯的预警条目并推送责任人",
        value="风险从「开会才被发现」变成「发生后 15 分钟内被指派」",
        priority="P0",
        reuse="全场景复用",
        permission="agent:view",
        icon="clipboard",
        prompt="risk_patrol",
        skills=("risk-patrol",),
        tools=(
            "get_todo_signals",
            "list_overdue_work_orders",
            "list_shortage_materials",
            "get_defect_trend",
            "get_capacity_load",
            "get_andon_backlog",
        ),
        renderer="findings",
        patrol=True,
        default_config=RISK_DEFAULTS,
    ),
    "morning_brief": AgentSpec(
        code="morning_brief",
        page_id="AGENT-03",
        name="晨会简报 Agent",
        seq=2,
        category="BRIEF",
        category_label="每日汇报",
        scene="班前会 / 生产例会",
        capability="一键汇总昨日达成、今日重点、风险清单与待决策事项，可直接投屏或打印",
        value="晨会准备从 30 分钟准备变成 1 分钟生成",
        priority="P0",
        reuse="全场景复用",
        permission="agent:run",
        icon="file",
        prompt="morning_brief",
        skills=("morning-brief",),
        tools=("get_home_overview", "get_todo_signals", "get_trend_summary", "get_briefing_snapshot"),
        renderer="briefing",
        default_config=BRIEF_DEFAULTS,
    ),
    "wo_chat": AgentSpec(
        code="wo_chat",
        page_id="AGENT-04",
        name="工单对话 Agent",
        seq=3,
        category="CHAT",
        category_label="对话问答",
        scene="单条工单的进度 / 物料 / 不良 / 交期",
        capability="围绕一张工单连续追问：到哪道工序了、缺什么料、历史上出过什么不良、什么时候能完",
        value="「这张单还能不能交」不用再翻五个页面、打三个电话",
        priority="P0",
        reuse="全场景复用",
        permission="agent:run",
        icon="inbox",
        prompt="wo_chat",
        skills=("wo-chat",),
        tools=(
            "find_work_order",
            "get_work_order",
            "list_wo_tasks",
            "list_wo_materials",
            "list_wo_defects",
            "estimate_wo_finish",
        ),
        renderer="chat",
        chat=True,
        default_config=CHAT_DEFAULTS,
    ),
    "dispatch": AgentSpec(
        code="dispatch",
        page_id="AGENT-05",
        name="派工 Agent",
        seq=4,
        category="DISPATCH",
        category_label="自动决策",
        scene="待派工任务的选人与排期",
        capability="按技能等级、在岗状态、当前负载、设备占用与交期紧迫度打分，给出候选方案与理由",
        value="班组长从「翻花名册猜」变成「审一下 AI 的方案」",
        priority="P1",
        reuse="离散制造复用",
        permission="agent:dispatch",
        icon="user",
        prompt="dispatch",
        skills=("dispatch",),
        tools=(
            "list_pending_tasks",
            "list_task_candidates",
            "get_employee_workload",
            "get_device_occupancy",
            "apply_dispatch_plan",
        ),
        renderer="suggestions",
        default_config=DISPATCH_DEFAULTS,
    ),
    "root_cause": AgentSpec(
        code="root_cause",
        page_id="AGENT-06",
        name="根因分析 Agent",
        seq=5,
        category="ROOT_CAUSE",
        category_label="诊断归因",
        scene="工单逾期 / 不良率上升",
        capability="自动关联人机料法环测六类证据，给出带出处的根因假设与验证动作",
        value="从「谁的责任」变成「哪台设备哪批料的哪一步」",
        priority="P1",
        reuse="全场景复用",
        permission="agent:run",
        icon="layers",
        prompt="root_cause",
        skills=("root-cause",),
        tools=(
            "find_work_order",
            "get_work_order",
            "list_wo_defects",
            "get_people_evidence",
            "get_machine_evidence",
            "get_material_evidence",
            "get_method_evidence",
            "get_environment_evidence",
        ),
        renderer="rca",
        default_config=ROOT_CAUSE_DEFAULTS,
    ),
    "exception_flow": AgentSpec(
        code="exception_flow",
        page_id="AGENT-07",
        name="异常协同 Agent",
        seq=6,
        category="EXCEPTION",
        category_label="闭环协同",
        scene="工人上报异常后的流转与升级",
        capability="按异常类型自动找到责任人、生成首响话术与处置建议，超时未处理自动升级提醒",
        value="异常不再「报了没人管」，且升级有据可查",
        priority="P2",
        reuse="全场景复用",
        permission="agent:run",
        icon="power",
        prompt="exception_flow",
        skills=("exception-flow",),
        tools=(
            "list_open_andons",
            "get_andon_detail",
            "get_exception_route",
            "escalate_exception",
        ),
        renderer="findings",
        patrol=True,
        default_config=EXCEPTION_DEFAULTS,
    ),
}

#: 市场页顺序：按 ``seq`` 排，与业务重要度一致（P0 在前）
AGENT_LIST: tuple[AgentSpec, ...] = tuple(
    sorted(AGENTS.values(), key=lambda spec: spec.seq)
)

#: 页面 ID → Agent 编码（前端 ``?agent=`` 参数用编码，页面路由用 ID）
PAGE_TO_AGENT: dict[str, str] = {spec.page_id: spec.code for spec in AGENT_LIST}

#: 主动巡检要跑的 Agent（由 ``app/tasks/agent_patrol.py`` 消费）
PATROL_AGENTS: tuple[str, ...] = tuple(spec.code for spec in AGENT_LIST if spec.patrol)


def get_spec(code: str) -> AgentSpec | None:
    return AGENTS.get((code or "").strip().lower())


def require_spec(code: str) -> AgentSpec:
    from app.core.errors import AppError, ErrorCode

    spec = get_spec(code)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"Agent 不存在：{code}",
            detail={"available": sorted(AGENTS)},
        )
    return spec


def catalog_payload(spec: AgentSpec, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """市场卡片（前端 ``AgentMarket.vue`` 直接渲染）。"""
    return {
        "code": spec.code,
        "pageId": spec.page_id,
        "name": spec.name,
        "seq": spec.seq,
        "category": spec.category,
        "categoryLabel": spec.category_label,
        "scene": spec.scene,
        "capability": spec.capability,
        "value": spec.value,
        "priority": spec.priority,
        "reuse": spec.reuse,
        "icon": spec.icon,
        "permission": spec.permission,
        "renderer": spec.renderer,
        "patrol": spec.patrol,
        "chat": spec.chat,
        "skills": list(spec.skills),
        "config": dict(config if config is not None else spec.default_config),
        "path": f"/agent/{spec.page_id}",
    }


__all__ = [
    "AgentSpec",
    "AGENTS",
    "AGENT_LIST",
    "PAGE_TO_AGENT",
    "PATROL_AGENTS",
    "get_spec",
    "require_spec",
    "catalog_payload",
]
