"""Agent 运行时：落库、SSE 帧、降级与配额。

不变量：

1. 一次成功运行必须落 **运行行 + 可读的消息轨迹**（``工具名 · 成功 · 摘要``），
   用户刷新页面还能复盘「它到底做了什么」，而不是只看到一句结论；
2. 模型结果里的 ``findings`` / ``suggestions`` 要写进对应表，并且模型给出
   结构化 ``detail`` 时不能把整个落库阶段炸掉（否则一次成功的运行会被记成
   「结果保存失败」）；
3. SSE 的 ``data:`` 载荷必须是**扁平**的字段对象 —— 前端按扁平解析，多包一层
   ``{"data": ...}`` 会让所有卡片变成空白（历史 BUG #4）；
4. 关闭开关 / 超配额时先给一帧 ``error``（40307 / 42901）再 ``done(FAILED)``，
   绝不能 500，也不该真的去调模型；
5. ``_finalize`` 对模型输出的异常形态要降级而不是崩：空回答、非 JSON、被
   ``max_tokens`` 截断都要给出可执行的提示，并保留原文。
"""

from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.conftest import api_by_role, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

BASE = "/api/v1/agents"

#: 本文件造的数据都带这个前缀，结束时按前缀清干净
PREFIX = f"t94-{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- 辅助
def cleanup() -> None:
    """删掉本文件造出来的运行记录、消息、预警与建议。"""
    tdb.fixture_write(
        "DELETE FROM agent_message WHERE run_id IN"
        " (SELECT id FROM agent_run WHERE thread_id LIKE ?)",
        (f"%{PREFIX}%",),
    )
    tdb.fixture_write("DELETE FROM agent_run WHERE thread_id LIKE ?",
                      (f"%{PREFIX}%",))
    tdb.fixture_write("DELETE FROM agent_finding WHERE finding_key LIKE ?",
                      (f"{PREFIX}%",))
    tdb.fixture_write("DELETE FROM agent_suggestion WHERE title LIKE ?",
                      (f"{PREFIX}%",))


@pytest.fixture(autouse=True)
def _clean_after() -> Any:
    yield
    cleanup()


def payload_for(tag: str) -> dict[str, Any]:
    """一次运行的业务结果：一条预警 + 一条建议。"""
    return {
        "conclusion": f"{PREFIX} 2 张工单逾期",
        "findings": [{
            "key": f"{PREFIX}-{tag}",
            "level": "HIGH",
            "category": "DELIVERY",
            "title": f"{PREFIX} 工单逾期 {tag}",
            # 模型经常直接给对象而不是字符串，落库阶段必须能兜住
            "detail": {"overdueDays": 3, "note": "测试用预警"},
            "entityType": "work_order",
            "entityNo": "WO-T94",
            "metrics": {"overdueDays": 3},
        }],
        "suggestions": [{
            "kind": "DISPATCH",
            "title": f"{PREFIX} 建议 {tag}",
            "summary": "把焊接任务转给空闲班组",
            "payload": {"items": [{"taskId": 1, "employeeId": 1}]},
            "confidence": 0.72,
            "refType": "work_order",
        }],
    }


def answer_for(tag: str) -> str:
    return f"{PREFIX} 结论：{tag} 有 2 张工单逾期，建议先安排焊接工序。"


class _FakeExecutor:
    """脚本化的执行器：不碰大模型，按真实帧顺序吐事件。"""

    def __init__(self, run_ctx: Any, tag: str = "t1") -> None:
        self.run_ctx = run_ctx
        self.tag = tag

    async def astream(self, text: str) -> Any:
        from app.agents.runtime import events

        # 工具台账：``_persist`` 就是靠它生成可读的消息轨迹
        # 与真实执行器一致：``note("TOOL", "tool", 工具名, 耗时)``
        self.run_ctx.tool_context().note("TOOL", "tool", "list_wo_tasks", 8)
        yield events.status("正在读取工单…")
        yield events.tool_start("list_wo_tasks", {"woNo": "WO-T94"})
        yield events.tool_end("list_wo_tasks", ok=True, preview="3 个任务",
                              elapsed_ms=8)
        yield events.result(payload_for(self.tag), answer=answer_for(self.tag))
        yield events.done(None, status_text="SUCCESS", elapsed_ms=42, steps=1,
                          tokenIn=120, tokenOut=30)


def install_fake_executor(monkeypatch: Any, tag: str = "t1") -> None:
    """把真实 LangGraph 执行器换成脚本流（``_build_executor`` 是唯一接缝）。"""

    def factory(run_ctx: Any) -> _FakeExecutor:
        return _FakeExecutor(run_ctx, tag)

    monkeypatch.setattr("app.services.agent_service._build_executor", factory)


def parse_sse(text: str) -> list[dict[str, Any]]:
    """把 SSE 文本还原成帧列表。"""
    frames: list[dict[str, Any]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        event = ""
        data: Any = {}
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        frames.append({"event": event, "data": data})
    return frames


async def run_sync(api: Any, *, code: str = "risk_patrol", tag: str = "t1",
                   text: str = "请巡检风险") -> dict[str, Any]:
    frame = await api.ok(
        "POST", f"{BASE}/{code}/run/sync",
        json={"text": text, "thread": f"{PREFIX}-{tag}"},
    )
    return frame


# --------------------------------------------------------------------------- 落库
def test_run_sync_persists_run_and_messages(seeded, monkeypatch):
    """成功运行要落运行行、可读的工具轨迹与最终结论。"""
    install_fake_executor(monkeypatch, "persist")

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            before = await admin.ok("GET", f"{BASE}/catalog")
            before_count = next(c for c in before if c["code"] == "risk_patrol")["runCount"]

            frame = await run_sync(admin, tag="persist", text="请巡检今日逾期工单")
            assert frame["event"] == "done", frame
            run_id = int(frame["data"]["runId"])
            assert frame["data"]["status"] == "SUCCESS"
            assert frame["data"]["steps"] == 1
            assert frame["data"]["tokenIn"] == 120
            assert frame["data"]["tokenOut"] == 30

            detail = await admin.ok("GET", f"{BASE}/runs/{run_id}")
            assert detail["id"] == run_id
            assert detail["agentCode"] == "risk_patrol"
            assert detail["trigger"] == "API"
            assert detail["status"] == "SUCCESS"
            assert detail["summary"] == answer_for("persist")[:500]
            assert detail["input"]["text"] == "请巡检今日逾期工单"
            assert detail["finishedAt"], "运行结束时间必须落库"

            roles = [m["role"] for m in detail["messages"]]
            assert roles.count("user") == 1 and roles.count("assistant") == 1
            tool_msgs = [m for m in detail["messages"] if m["role"] == "tool"]
            assert len(tool_msgs) == 1
            # 轨迹必须是「人话」而不是内部动作代号
            assert tool_msgs[0]["content"] == "list_wo_tasks · 成功"
            assert tool_msgs[0]["toolName"] == "list_wo_tasks"

            after = await admin.ok("GET", f"{BASE}/catalog")
            after_count = next(c for c in after if c["code"] == "risk_patrol")["runCount"]
            assert after_count == before_count + 1, "运行后卡片计数应 +1"

    run(scenario())


def test_run_persists_findings_and_suggestions(seeded, monkeypatch):
    """结果里的预警 / 建议要落表，结构化 ``detail`` 不能炸掉落库。"""
    install_fake_executor(monkeypatch, "persist2")

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            frame = await run_sync(admin, tag="persist2")
            run_id = int(frame["data"]["runId"])
            assert frame["data"]["status"] == "SUCCESS", frame

            findings = await admin.ok("GET", f"{BASE}/findings", params={"status": "OPEN"})
            mine = [f for f in findings if f["findingKey"] == f"{PREFIX}-persist2"]
            assert len(mine) == 1, "预警没有落库"
            assert mine[0]["runId"] == run_id
            assert mine[0]["level"] == "HIGH"
            # Text 列里存的是序列化后的文本，不是「[object Object]」
            assert isinstance(mine[0]["detail"], str)
            assert "测试用预警" in mine[0]["detail"]
            assert mine[0]["metrics"] == {"overdueDays": 3}

            suggestions = await admin.ok(
                "GET", f"{BASE}/suggestions", params={"status": "PENDING"}
            )
            mine2 = [s for s in suggestions if s["title"] == f"{PREFIX} 建议 persist2"]
            assert len(mine2) == 1, "建议没有落库"
            assert mine2[0]["runId"] == run_id
            assert mine2[0]["kind"] == "DISPATCH"
            assert mine2[0]["confidence"] == pytest.approx(0.72)

    run(scenario())


# --------------------------------------------------------------------------- SSE
def test_sse_frames_are_flat_and_ordered(seeded, monkeypatch):
    """SSE：``text/event-stream`` + 帧顺序 + **扁平** data 载荷。"""
    install_fake_executor(monkeypatch, "sse")

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            resp = await admin.raw(
                "POST", f"{BASE}/risk_patrol/run",
                json={"text": "请巡检风险", "thread": f"{PREFIX}-sse"},
            )
            assert resp.status_code == 200, resp.text
            assert resp.headers["content-type"].startswith("text/event-stream")
            frames = parse_sse(resp.text)
            names = [f["event"] for f in frames]
            assert names == [
                "status", "tool_start", "tool_end", "result", "done",
            ], names

            for item in frames:
                # 前端 agentApi.ts 直接读 item.payload / item.text，多包一层就全空
                assert "data" not in item["data"], f"{item['event']} 帧多包了一层"

            assert frames[1]["data"]["name"] == "list_wo_tasks"
            assert frames[2]["data"]["ok"] is True
            assert frames[2]["data"]["elapsedMs"] == 8

            result = frames[3]["data"]
            assert result["answer"] == answer_for("sse")
            assert result["payload"]["conclusion"] == f"{PREFIX} 2 张工单逾期"

            done = frames[4]["data"]
            assert done["status"] == "SUCCESS"
            assert done["steps"] == 1
            assert done["tokenIn"] == 120 and done["tokenOut"] == 30
            assert int(done["runId"] or 0) > 0

            detail = await admin.ok("GET", f"{BASE}/runs/{int(done['runId'])}")
            assert detail["status"] == "SUCCESS"

    run(scenario())


def test_disabled_switch_emits_error_frame(seeded, monkeypatch):
    """关闭 Agent 市场：SSE 先 error(40307) 再 done(FAILED)，不调执行器。"""
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "agent_enabled", False)

    def forbidden(_run_ctx: Any) -> Any:  # pragma: no cover - 不应被调用
        raise AssertionError("关闭后不应构造执行器")

    monkeypatch.setattr("app.services.agent_service._build_executor", forbidden)

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            resp = await admin.raw(
                "POST", f"{BASE}/risk_patrol/run",
                json={"text": "请巡检风险", "thread": f"{PREFIX}-off"},
            )
            frames = parse_sse(resp.text)
            assert [f["event"] for f in frames] == ["error", "done"]
            assert frames[0]["data"]["code"] == 40307
            assert frames[1]["data"]["status"] == "FAILED"
            assert frames[1]["data"]["runId"] is None
            # 被开关挡住不该产生运行记录
            assert tdb.count("agent_run", "thread_id LIKE ?", (f"%{PREFIX}%",)) == 0

    run(scenario())


def test_quota_limit_emits_error_frame(seeded, monkeypatch):
    """今日配额用尽：error(42901)，且不再新建运行行。"""
    from app.core.config import get_settings

    settings = get_settings()
    install_fake_executor(monkeypatch, "quota")

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            await run_sync(admin, tag="quota", text="先正常跑一次")
            used = (await admin.ok("GET", f"{BASE}/status"))["todayRuns"]
            assert used >= 1

            monkeypatch.setattr(settings, "agent_daily_run_limit", int(used))
            before = tdb.count("agent_run", "thread_id LIKE ?", (f"%{PREFIX}%",))
            resp = await admin.raw(
                "POST", f"{BASE}/risk_patrol/run",
                json={"text": "再来一次", "thread": f"{PREFIX}-quota2"},
            )
            frames = parse_sse(resp.text)
            assert [f["event"] for f in frames] == ["error", "done"]
            assert frames[0]["data"]["code"] == 42901
            assert "上限" in frames[0]["data"]["message"]
            assert frames[1]["data"]["status"] == "FAILED"
            after = tdb.count("agent_run", "thread_id LIKE ?", (f"%{PREFIX}%",))
            assert after == before, "超配额不应再建运行行"

    run(scenario())


# --------------------------------------------------------------------------- 权限
def test_run_requires_permission(seeded):
    """车间工人（R3）没有任何 ``agent:*`` 权限，跑 Agent 直接 40302。"""

    async def scenario() -> None:
        async with make_client() as client:
            staff = await api_by_role(client, "R3")
            body = await staff.fail("POST", f"{BASE}/risk_patrol/run/sync", 40302,
                                    json={"text": "看下工单进度"})
            assert body["message"], "403 也要有可读文案"

    run(scenario())


def test_run_detail_unknown_is_404(seeded):
    """不存在的运行记录是 40401，不是 500。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            await admin.fail("GET", f"{BASE}/runs/99999999", 40401)

    run(scenario())


# --------------------------------------------------------------------------- 降级
class _FakeGraph:
    """只实现 ``aget_state``：``_finalize`` 的输入就是终态消息列表。"""

    def __init__(self, messages: list[Any], *, tasks: tuple[Any, ...] = (),
                 fail: bool = False) -> None:
        self.messages = messages
        self.tasks = tasks
        self.fail = fail

    async def aget_state(self, config: dict[str, Any]) -> Any:
        if self.fail:
            raise RuntimeError("检查点丢了")
        return SimpleNamespace(values={"messages": self.messages}, tasks=self.tasks)


def make_executor(code: str = "risk_patrol") -> Any:
    from app.agents.registry import require_spec
    from app.agents.runtime.executor import AgentExecutor
    from app.agents.tools.context import ToolContext

    return AgentExecutor(require_spec(code), ToolContext(tenant_id=1))


async def finalize(executor: Any, graph: Any) -> Any:
    from app.agents.runtime.executor import RunOutcome

    outcome = RunOutcome()
    await executor._finalize(graph, {}, outcome, time.monotonic())
    return outcome


def test_finalize_parses_json_result():
    """合法 JSON → SUCCESS，payload 就是模型给的对象。"""

    async def scenario() -> None:
        body = {"conclusion": "2 张逾期", "findings": []}
        outcome = await finalize(
            make_executor(), _FakeGraph([HumanMessage(content="巡检"),
                                         AIMessage(content=json.dumps(body, ensure_ascii=False))])
        )
        assert outcome.status == "SUCCESS"
        assert outcome.payload == body
        assert outcome.answer == json.dumps(body, ensure_ascii=False)

    run(scenario())


def test_finalize_strips_code_fence():
    """模型爱在 JSON 外面套 ```json 围栏，必须照样解析成功。"""

    async def scenario() -> None:
        content = "```json\n{\"conclusion\": \"ok\"}\n```"
        outcome = await finalize(
            make_executor(), _FakeGraph([AIMessage(content=content)])
        )
        assert outcome.status == "SUCCESS"
        assert outcome.payload == {"conclusion": "ok"}

    run(scenario())


def test_finalize_keeps_raw_text_when_json_broken():
    """非 JSON：降级但保留原文，别让用户白等一次。"""

    async def scenario() -> None:
        outcome = await finalize(
            make_executor(), _FakeGraph([AIMessage(content="结论：2 张工单逾期")])
        )
        assert outcome.status == "DEGRADED"
        assert outcome.payload == {"raw": "结论：2 张工单逾期", "parseError": True}
        assert outcome.answer == "结论：2 张工单逾期"
        assert outcome.error_message

    run(scenario())


def test_finalize_chat_agent_returns_answer():
    """对话型 Agent 的产物就是一段话，不做 JSON 解析。"""

    async def scenario() -> None:
        outcome = await finalize(
            make_executor("wo_chat"),
            _FakeGraph([AIMessage(content="这张单在焊接工序，还剩 2 个任务。")]),
        )
        assert outcome.status == "SUCCESS"
        assert outcome.payload == {"answer": "这张单在焊接工序，还剩 2 个任务。"}

    run(scenario())


def test_finalize_empty_answer_points_to_max_tokens():
    """空回答且 finish_reason=length → 提示调大 max_tokens。"""

    async def scenario() -> None:
        message = AIMessage(content="", response_metadata={"finish_reason": "length"})
        outcome = await finalize(make_executor(), _FakeGraph([message]))
        assert outcome.status == "DEGRADED"
        assert outcome.payload is None
        assert "max_tokens" in outcome.error_message

    run(scenario())


def test_finalize_detects_interrupt():
    """有 HITL 中断时状态是 WAITING，交给前端确认后再写。"""

    async def scenario() -> None:
        tasks = (SimpleNamespace(interrupts=[SimpleNamespace(value={"action": "dispatch"})]),)
        outcome = await finalize(
            make_executor(),
            _FakeGraph([AIMessage(content="准备下发 2 条派工")], tasks=tasks),
        )
        assert outcome.status == "WAITING"
        assert outcome.interrupts == [{"value": {"action": "dispatch"}}]

    run(scenario())


def test_finalize_survives_missing_state():
    """读不到终态时也不能抛：降级并把原因带回去。"""

    async def scenario() -> None:
        outcome = await finalize(make_executor(), _FakeGraph([], fail=True))
        assert outcome.status == "DEGRADED"
        assert outcome.payload is None
        assert outcome.error_message

    run(scenario())
