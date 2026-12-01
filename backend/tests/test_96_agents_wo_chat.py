"""工单对话 Agent：单号 → woId 的取数层与工具接线。

不变量：

1. 车间用户只会报单号，``find_work_order`` 必须能按单号 / 产品编码 / 产品名 /
   客户名模糊命中，并且优先返回**单号精确相等**的那张；命中多张时要提示确认；
2. 找不到时给可执行的建议（换单号或产品名），不能只说「没有」；
3. 租户隔离：别的租户的单号在本租户里必须查不到；
4. 工序进度的口径必须与 ``TaskStatus`` 一致：``DONE`` 才算完成，
   ``RUNNING``/``DISPATCHED`` 是「当前工序」，否则会出现「已完成 0/3，
   当前工序：无」这种自相矛盾的答复；
5. 工具必须在 ``TOOLS`` 注册表、需要的 Agent 与子 Agent 的清单、以及技能文档里
   都出现——任一处漏了，模型就会退回去向用户索要内部 id（历史 BUG #8）。
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

import pytest

from tests.conftest import run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

PREFIX = f"t96-{uuid.uuid4().hex[:8]}"
WO_NO = "WO" + PREFIX.replace("-", "").upper()
PRODUCT_CODE = f"{PREFIX}-PT"
PRODUCT_NAME = f"{PREFIX} 测试产品"
ASSIGNEE = f"{PREFIX} 张师傅"

#: 三序工单：下料已完成，焊接在做，打磨还没开始
PROCESSES = (
    ("下料", "DONE", 0),
    ("焊接", "RUNNING", 1),
    ("打磨", "PENDING", 2),
)


# --------------------------------------------------------------------------- 造数
async def create_work_order() -> dict[str, Any]:
    """直接落库造一张三序工单（走 API 会牵动排产、物料等一串副作用）。"""
    from app.core.context import RequestContext, reset_ctx, set_ctx
    from app.infra.db import session_scope
    from app.models.work_order import WorkOrder, WorkOrderTask

    token = set_ctx(RequestContext(tenant_id=1, user_id=None, is_admin=True,
                                   trace_id="test:t96"))
    try:
        async with session_scope() as session:
            order = WorkOrder(
                tenant_id=1,
                wo_no=WO_NO,
                product_id=tdb.first_id("product") or 1,
                product_code=PRODUCT_CODE,
                product_name=PRODUCT_NAME,
                customer_name=f"{PREFIX} 客户",
                plan_qty=Decimal("30"),
                good_qty_total=Decimal("30"),
                status="RUNNING",
                priority="HIGH",
                source="MANUAL",
                plan_start_at=dt.datetime.now().replace(microsecond=0),
                plan_end_at=dt.datetime.now().replace(microsecond=0) + dt.timedelta(days=3),
            )
            session.add(order)
            await session.flush()
            wo_id = int(order.id)
            for seq, (name, status, index) in enumerate(PROCESSES, start=1):
                session.add(WorkOrderTask(
                    tenant_id=1,
                    wo_id=wo_id,
                    seq=seq,
                    process_id=1000 + index,
                    process_name_snapshot=name,
                    status=status,
                    plan_qty=Decimal("30"),
                    good_qty=Decimal("30") if status == "DONE" else Decimal("0"),
                    is_last=1 if seq == len(PROCESSES) else 0,
                    assignee_type="EMPLOYEE" if status == "RUNNING" else None,
                    assignee_id=1 if status == "RUNNING" else None,
                    assignee_name=ASSIGNEE if status == "RUNNING" else None,
                ))
            await session.commit()
            return {"woId": wo_id, "woNo": WO_NO,
                    "processes": [item[0] for item in PROCESSES]}
    finally:
        reset_ctx(token)


def drop_work_order() -> None:
    tdb.fixture_write(
        "DELETE FROM work_order_task WHERE wo_id IN"
        " (SELECT id FROM work_order WHERE wo_no LIKE ?)",
        (f"{PREFIX}%",),
    )
    tdb.fixture_write("DELETE FROM work_order WHERE wo_no LIKE ?", (f"{PREFIX}%",))


@pytest.fixture(scope="module")
def wo(seeded: Any) -> Any:
    data = run(create_work_order())
    yield data
    drop_work_order()


# --------------------------------------------------------------------------- 辅助
def facts_call(fn: str, *args: Any, tenant_id: int = 1, **kwargs: Any) -> Any:
    """在只读会话里直接调 ``AgentFacts``（工具层的取数实现）。"""
    from app.agents.tools.facts import AgentFacts
    from app.infra.db import session_scope

    async def scenario() -> Any:
        async with session_scope() as session:
            return await getattr(AgentFacts(session, tenant_id), fn)(*args, **kwargs)

    return run(scenario())


# --------------------------------------------------------------------------- 单号 → id
def test_find_work_order_exact(wo: Any):
    """单号精确命中：直接给出 woId，并告诉模型「唯一命中，别再问用户」。"""
    data = facts_call("find_work_order", wo["woNo"])
    assert data["found"] is True, data
    assert data["woId"] == wo["woId"]
    assert data["woNo"] == wo["woNo"]
    assert data["keyword"] == wo["woNo"]
    assert data["items"][0]["exact"] is True
    assert data["items"][0]["productCode"] == PRODUCT_CODE
    assert data["note"] == "唯一命中，直接用它做后续查询"


def test_find_work_order_matches_product_name(wo: Any):
    """用户说产品名也能找到，但不算单号精确命中。"""
    data = facts_call("find_work_order", PRODUCT_NAME)
    assert data["found"] is True, data
    assert data["woId"] == wo["woId"]
    assert data["items"][0]["exact"] is False


def test_find_work_order_matches_partial_no(wo: Any):
    """单号尾号也能命中（现场经常只报后几位）。"""
    data = facts_call("find_work_order", wo["woNo"][-6:])
    assert data["found"] is True, data
    assert any(item["woId"] == wo["woId"] for item in data["items"])


def test_find_work_order_prefers_exact_over_fuzzy(wo: Any):
    """模糊命中的单号里必须优先取精确相等的那张。"""
    data = facts_call("find_work_order", wo["woNo"].lower())
    assert data["found"] is True
    assert data["woNo"] == wo["woNo"]
    assert data["items"][0]["exact"] is True


def test_find_work_order_not_found_is_actionable():
    """查不到要给下一步建议，不能只说「没有」。"""
    data = facts_call("find_work_order", "NO-SUCH-WO-9999")
    assert data["found"] is False
    assert data["items"] == []
    assert "没有匹配" in data["note"]

    empty = facts_call("find_work_order", "   ")
    assert empty["found"] is False
    assert "请提供工单号" in empty["note"]


def test_find_work_order_is_tenant_scoped(wo: Any):
    """别的租户不能靠查单号摸到本租户的工单。"""
    data = facts_call("find_work_order", wo["woNo"], tenant_id=2)
    assert data["found"] is False, data
    assert data["items"] == []


# --------------------------------------------------------------------------- 进度口径
def test_wo_tasks_progress_uses_task_status(wo: Any):
    """已完成数、当前工序、下一道工序都要与任务状态一致。"""
    data = facts_call("wo_tasks", wo["woId"])
    assert data["totalCount"] == len(PROCESSES)
    assert data["doneCount"] == 1, "只有 DONE 才算完成"
    assert data["currentProcess"] == "焊接", "RUNNING 的任务才是当前工序"
    assert data["currentAssignee"] == ASSIGNEE
    assert data["nextProcess"] == "打磨"
    assert [item["status"] for item in data["items"]] == ["DONE", "RUNNING", "PENDING"]
    assert [item["processName"] for item in data["items"]] == ["下料", "焊接", "打磨"]


def test_wo_tasks_without_tasks_hints(wo: Any):
    """没有任务的工单要给提示而不是空对象。"""
    data = facts_call("wo_tasks", 9_999_999)
    assert data["items"] == []
    assert "没有工序任务" in data["note"]


def test_work_order_is_tenant_scoped(wo: Any):
    """另一租户按 id 也读不到本租户工单。"""
    data = facts_call("work_order", wo["woId"], tenant_id=2)
    assert data["found"] is False
    assert "不存在" in data["note"]


# --------------------------------------------------------------------------- 接线
def test_find_work_order_tool_is_registered(wo: Any):
    """工具能通过 ``TOOLS`` 注册表执行，并读到租户上下文。"""
    from app.agents.tools.catalog import TOOLS
    from app.agents.tools.context import ToolContext, reset_tool_ctx, set_tool_ctx

    assert "find_work_order" in TOOLS

    async def scenario() -> Any:
        token = set_tool_ctx(ToolContext(tenant_id=1, agent_code="wo_chat"))
        try:
            return await TOOLS["find_work_order"].ainvoke({"keyword": wo["woNo"]})
        finally:
            reset_tool_ctx(token)

    result = run(scenario())
    assert result["found"] is True
    assert result["woId"] == wo["woId"]


def test_all_declared_tools_exist():
    """每个 Agent 声明的工具都必须在注册表里，否则运行期才会 500。"""
    from app.agents.registry import AGENT_LIST
    from app.agents.tools.catalog import TOOLS

    for spec in AGENT_LIST:
        missing = [name for name in spec.tools if name not in TOOLS]
        assert not missing, f"{spec.code} 声明了未注册的工具：{missing}"


def test_find_work_order_is_wired_for_chat_agents():
    """对话 / 根因 Agent 与取数子 Agent 都要能用这个工具。"""
    from app.agents.registry import AGENT_LIST, require_spec
    from app.agents.runtime.builder import _SUBAGENT_TOOLS  # noqa: PLC0415

    for code in ("wo_chat", "root_cause"):
        spec = require_spec(code)
        assert "find_work_order" in spec.tools, f"{spec.code} 缺少 find_work_order"

    collectors = [tools for name, tools in _SUBAGENT_TOOLS.items()
                  if "fact" in name or "collect" in name]
    assert collectors, f"没有取数子 Agent：{sorted(_SUBAGENT_TOOLS)}"
    assert all("find_work_order" in tools for tools in collectors)

    # 派工 / 巡检 Agent 不需要它（它们按 id 批量取数）
    for spec in AGENT_LIST:
        if spec.code in ("dispatch", "risk_patrol"):
            assert "find_work_order" not in spec.tools


def test_skill_and_prompt_mention_find_work_order():
    """技能文档与提示词都必须写清「先换 id」，否则模型又会去问用户。"""
    from pathlib import Path

    from app.agents import prompts  # noqa: F401 - 确保包可导入

    root = Path(__file__).resolve().parents[1] / "app" / "agents"
    skill = (root / "skills" / "wo-chat" / "SKILL.md").read_text(encoding="utf-8")
    assert "find_work_order" in skill
    assert "allowed-tools:" in skill

    for name in ("wo_chat", "root_cause"):
        text = (root / "prompts" / f"{name}.md").read_text(encoding="utf-8")
        assert "find_work_order" in text, f"{name} 提示词没提 find_work_order"
