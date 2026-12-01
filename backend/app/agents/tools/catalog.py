"""Agent 工具清单（LangChain ``StructuredTool``）。

约定：
* 全部是 **async** 函数 —— 同步函数会被 LangGraph 丢到线程池执行，
  ContextVar 不会传播，租户上下文就丢了；
* 工具只调 ``app.agents.tools`` 里的取数/动作层，不写 SQL、不写业务表；
* 名称与 ``registry.AgentSpec.tools`` 严格一致，``build_tools`` 按名字过滤；
* docstring 就是给模型看的说明书，**必须**写清「什么时候调」和「返回什么」。
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from langchain_core.tools import BaseTool, tool

from app.agents.tools.actions import AgentActions
from app.agents.tools.context import get_tool_ctx, tool_session, tool_write_session
from app.agents.tools.evidence import AgentEvidence
from app.agents.tools.estimator import FinishEstimator
from app.agents.tools.facts import AgentFacts


def _ctx() -> Any:
    ctx = get_tool_ctx()
    assert ctx is not None
    return ctx


async def _read(fn: Callable[[Any], Awaitable[Any]]) -> Any:
    """在一次只读会话里执行 ``fn``（参数是取数器）。"""
    ctx = _ctx()
    async with tool_session() as session:
        holder = _Holder(session, ctx.tenant_id)
        return await fn(holder)


class _Holder:
    """惰性提供 facts / evidence / estimator，避免每个工具都写一遍。"""

    def __init__(self, session: Any, tenant_id: int) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self._facts: AgentFacts | None = None
        self._evidence: AgentEvidence | None = None

    @property
    def facts(self) -> AgentFacts:
        if self._facts is None:
            self._facts = AgentFacts(self.session, self.tenant_id)
        return self._facts

    @property
    def evidence(self) -> AgentEvidence:
        if self._evidence is None:
            self._evidence = AgentEvidence(self.session, self.tenant_id)
        return self._evidence

    @property
    def estimator(self) -> FinishEstimator:
        return FinishEstimator(self.session, self.tenant_id)


# ===================================================================== 风险
@tool
async def get_todo_signals() -> dict:
    """取首页待办信号（12 类经营指标的数量、等级、深链）。

    这是**巡检的第一站**：所有风险判断都应从这里出发，不要凭记忆猜数字。
    返回 `{asOf, total, items[]}`，每条含 key/label/count/level/link/priority。
    当 items 为空时说明当前确实无待办，不要继续编造风险。
    """
    return await _read(lambda h: h.facts.todo_signals())


@tool
async def list_overdue_work_orders(limit: int = 20) -> list[dict]:
    """列出已过计划完工时间但仍在生产中的工单（按逾期最久排序）。

    Args:
        limit: 返回条数上限，默认 20，最大 50。
    """
    return await _read(lambda h: h.facts.overdue_work_orders(limit))


@tool
async def list_shortage_materials(wo_limit: int = 12) -> dict:
    """汇总最近一批工单的缺料情况（按缺口数量降序）。

    Args:
        wo_limit: 参与扫描的工单数，默认 12。越大越慢，通常 10 左右足够。
    """
    return await _read(lambda h: h.facts.shortage_materials(wo_limit))


@tool
async def get_defect_trend(days: int = 14) -> dict:
    """取近 N 天不良数量趋势、TOP 不良项、以及不良率环比（百分点）。

    Args:
        days: 回看天数，默认 14，最大 60。
    """
    return await _read(lambda h: h.facts.defect_trend(days))


@tool
async def get_capacity_load(target_date: str = "") -> dict:
    """取某天各工序的产能负荷（计划量、已完成量、进度、是否瓶颈）。

    Args:
        target_date: ``YYYY-MM-DD``，留空表示今天。
    """
    return await _read(lambda h: h.facts.capacity_load(target_date or None))


@tool
async def get_andon_backlog(limit: int = 30) -> list[dict]:
    """列出未闭环的安灯异常，含首响超时分钟数。

    Args:
        limit: 返回条数，默认 30。
    """
    return await _read(lambda h: h.facts.andon_backlog(limit))


# ===================================================================== 简报
@tool
async def get_home_overview(scope: str = "TODAY") -> dict:
    """取首页经营总览（产量/库存/采购/销售/质量/工资 六块汇总）。

    Args:
        scope: 时间范围，``TODAY`` / ``WEEK`` / ``MONTH``。
    """
    return await _read(lambda h: h.facts.home_overview(scope or "TODAY"))


@tool
async def get_trend_summary(days: int = 7) -> dict:
    """取近 N 天产量趋势与环比、不良率。

    Args:
        days: 回看天数，默认 7，最大 31。
    """
    return await _read(lambda h: h.facts.trend_summary(days))


@tool
async def get_briefing_snapshot(brief_date: str = "") -> dict:
    """取当天（或指定日期）已生成的晨会简报快照，用于对比或复用。

    Args:
        brief_date: ``YYYY-MM-DD``，留空表示今天。
    """
    return await _read(lambda h: h.facts.briefing_snapshot(brief_date or None))


# =================================================================== 工单对话
@tool
async def find_work_order(keyword: str) -> dict:
    """把用户说的工单号（或产品名）换成工单内部 id（woId）。

    **只要用户提到具体哪张工单，先调这个**：现场只报单号（形如
    ``WO202610300001``），不要向用户索要内部 id，也不要自己拆数字猜。
    返回 ``{found, woId, woNo, items[], note}``；``found=false`` 时把 note
    里的原因告诉用户，请他换个单号或产品名。
    """
    return await _read(lambda h: h.facts.find_work_order(keyword))


@tool
async def get_work_order(wo_id: int) -> dict:
    """取单张工单的表头信息（产品、数量、状态、计划与实际时间）。

    Args:
        wo_id: 工单内部 id（不是单号）。
    """
    return await _read(lambda h: h.facts.work_order(wo_id))


@tool
async def list_wo_tasks(wo_id: int) -> dict:
    """取工单的全部工序任务及当前进度、操作人、设备。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.facts.wo_tasks(wo_id))


@tool
async def list_wo_materials(wo_id: int) -> dict:
    """取工单齐套情况，只返回缺料行，并给齐套率。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.facts.wo_materials(wo_id))


@tool
async def list_wo_defects(wo_id: int) -> dict:
    """取工单的历史不良记录，按不良项与工序分组统计。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.facts.wo_defects(wo_id))


@tool
async def estimate_wo_finish(wo_id: int) -> dict:
    """按标准工时与历史效率预估工单完工时间，并给出相对交期的富余小时数。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.estimator.estimate(wo_id))


# ===================================================================== 派工
@tool
async def list_pending_tasks(limit: int = 20) -> list[dict]:
    """列出待派工的任务（状态 PENDING/READY），按交期紧迫度排序。

    Args:
        limit: 返回条数，默认 20。
    """
    return await _read(lambda h: h.evidence.pending_tasks(limit))


@tool
async def list_task_candidates(task_id: int, limit: int = 3, min_level: int = 1) -> dict:
    """给某个任务打分列出候选工人（技能/负载/紧迫度/设备四维加权），并给排除名单。

    Args:
        task_id: 任务 id。
        limit: 返回候选人数，默认 3。
        min_level: 技能等级硬门槛，默认 1（即必须有技能记录）。
    """
    return await _read(lambda h: h.evidence.task_candidates(task_id, limit, min_level))


@tool
async def get_employee_workload(employee_ids: list[int]) -> dict:
    """取指定员工当前在办任务数与负载率。

    Args:
        employee_ids: 员工 id 列表。
    """
    return await _read(lambda h: h.evidence.employee_workload(employee_ids))


@tool
async def get_device_occupancy(device_ids: list[int] | None = None) -> dict:
    """取设备占用情况（是否有在制任务、利用率）。

    Args:
        device_ids: 设备 id 列表，留空表示全部设备。
    """
    return await _read(lambda h: h.evidence.device_occupancy(device_ids))


@tool
async def apply_dispatch_plan(items: list[dict], idempotency_key: str = "",
                              note: str = "") -> dict:
    """执行派工方案（**写操作，需要人工确认**）。

    只有在用户明确同意方案后才能调用。逐条校验任务状态与技能，失败的条目
    会出现在 `skipped` 里，不会中断其他条目。

    Args:
        items: 派工项列表，每项 `{"taskId": 1, "employeeId": 2}`，可带 `qty`。
        idempotency_key: 幂等键，建议用 `runId:suggestionId`，重复调用只生效一次。
        note: 备注，会写入审计日志。
    """
    ctx = _ctx()
    async with tool_write_session() as session:
        actions = AgentActions(session, ctx.tenant_id, agent_code=ctx.agent_code,
                               run_id=ctx.run_id, operator_id=ctx.user_id)
        return await actions.apply_dispatch_plan(items, idempotency_key=idempotency_key,
                                                 note=note)


# ===================================================================== 根因
@tool
async def get_people_evidence(wo_id: int) -> dict:
    """取「人」维度证据：操作人技能等级、连续作业时长、首次做该工序、个人不良率。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.evidence.people_evidence(wo_id))


@tool
async def get_machine_evidence(wo_id: int) -> dict:
    """取「机」维度证据：设备状态、停机时长与原因、点检 NG、保养逾期。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.evidence.machine_evidence(wo_id))


@tool
async def get_material_evidence(wo_id: int) -> dict:
    """取「料」维度证据：齐套缺口、库存预警。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.evidence.material_evidence(wo_id))


@tool
async def get_method_evidence(wo_id: int) -> dict:
    """取「法」维度证据：工序工艺要求、SOP 未看即报工、首检缺失。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.evidence.method_evidence(wo_id))


@tool
async def get_environment_evidence(wo_id: int) -> dict:
    """取「环」维度证据：该工单近期的异常上报（安灯）及其 5M1E 分类。

    Args:
        wo_id: 工单内部 id。
    """
    return await _read(lambda h: h.evidence.environment_evidence(wo_id))


# ================================================================= 异常协同
@tool
async def list_open_andons(limit: int = 30) -> list[dict]:
    """列出未闭环安灯（等同 get_andon_backlog，语义更贴近异常协同场景）。"""
    return await _read(lambda h: h.facts.andon_backlog(limit))


@tool
async def get_andon_detail(andon_id: int) -> dict:
    """取单条安灯的完整信息与处理轨迹，含首响/解决超时分钟。

    Args:
        andon_id: 安灯 id。
    """
    return await _read(lambda h: h.facts.andon_detail(andon_id))


@tool
async def get_exception_route(andon_id: int = 0, category_5m1e: str = "",
                              call_type: str = "", level: str = "L1") -> dict:
    """取异常的责任人与升级目标（复用既有人工配置的责任人规则，不要自己猜人）。

    Args:
        andon_id: 有安灯单时传它，其余参数可留空。
        category_5m1e: 无安灯单时用 5M1E 分类（MAN/MACHINE/MATERIAL/METHOD/ENVIRONMENT/MEASUREMENT）。
        call_type: 异常类型，如 MATERIAL/QUALITY/DEVICE。
        level: 等级 L1/L2/L3。
    """
    if andon_id:
        return await _read(lambda h: h.facts.exception_route(andon_id))
    return await _read(lambda h: h.facts.exception_route(
        None, category_5m1e=category_5m1e, call_type=call_type, level=level))


@tool
async def escalate_exception(andon_id: int, escalate_to: str = "", note: str = "",
                             idempotency_key: str = "") -> dict:
    """升级一条安灯异常（**写操作，需要人工确认**）。

    已升级过、已闭环的安灯会被拒绝；重复调用同一安灯只会生效一次。

    Args:
        andon_id: 安灯 id。
        escalate_to: 升级到的角色代码（R1/R2/R3），留空用系统配置。
        note: 备注，写入安灯处理轨迹。
        idempotency_key: 幂等键，留空则默认为该安灯一次。
    """
    ctx = _ctx()
    async with tool_write_session() as session:
        actions = AgentActions(session, ctx.tenant_id, agent_code=ctx.agent_code,
                               run_id=ctx.run_id, operator_id=ctx.user_id)
        return await actions.escalate_exception(andon_id, escalate_to=escalate_to,
                                                note=note,
                                                idempotency_key=idempotency_key)


# ===================================================================== 注册表
TOOLS: dict[str, BaseTool] = {
    item.name: item
    for item in (
        # 风险
        get_todo_signals, list_overdue_work_orders, list_shortage_materials,
        get_defect_trend, get_capacity_load, get_andon_backlog,
        # 简报
        get_home_overview, get_trend_summary, get_briefing_snapshot,
        # 工单对话
        find_work_order, get_work_order, list_wo_tasks, list_wo_materials,
        list_wo_defects, estimate_wo_finish,
        # 派工
        list_pending_tasks, list_task_candidates, get_employee_workload,
        get_device_occupancy, apply_dispatch_plan,
        # 根因
        get_people_evidence, get_machine_evidence, get_material_evidence,
        get_method_evidence, get_environment_evidence,
        # 异常协同
        list_open_andons, get_andon_detail, get_exception_route, escalate_exception,
    )
}

#: 写操作工具 —— builder 会用它们生成 ``interrupt_on`` 配置
WRITE_TOOLS = ("apply_dispatch_plan", "escalate_exception")


def tool_names() -> list[str]:
    return sorted(TOOLS)


def build_tools(agent_code: str) -> list[BaseTool]:
    """按 registry 声明挑选工具；声明了但没实现的工具会被跳过并记录。"""
    from app.agents.registry import require_spec

    spec = require_spec(agent_code)
    out: list[BaseTool] = []
    for name in spec.tools:
        bound = TOOLS.get(name)
        if bound is not None:
            out.append(bound)
    return out


__all__ = ["TOOLS", "WRITE_TOOLS", "build_tools", "tool_names"]
