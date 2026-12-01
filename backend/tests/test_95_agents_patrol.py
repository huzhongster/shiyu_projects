"""巡检任务：总开关、当天去重、``--force``、开关关闭与预警去重。

不变量：

1. ``agent_enabled`` 关闭时整轮跳过，返回 ``{"skipped": "agent_disabled"}``；
2. 同一租户同一 Agent 当天已经跑过就跳过（``trigger='PATROL'``），
   ``force=True`` 可以越过 —— 手工补跑必须能生效；
3. 卡片上把 Agent 关掉（``enabled=false``）就不再巡检。**卡片存在但全被关掉**
   时不能用「默认值」兜底，否则用户关掉的开关第二天会自己打开；
4. 只巡检 registry 里的巡检型 Agent（``risk_patrol`` / ``exception_flow``），
   对话型 Agent 不会被定时任务拉起来；
5. 连跑两轮时预警按 ``(key, 日期)`` 去重，不会翻倍。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from tests.conftest import api_by_role, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

BASE = "/api/v1/agents"

#: 本文件造的数据都带这个前缀，结束时按前缀清干净
PREFIX = f"t95-{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- 辅助
@pytest.fixture(autouse=True)
def _clean_after() -> Any:
    """只删自己造的巡检运行（用 id 水位，别碰别的用例的行）。"""
    watermark = tdb.scalar("SELECT COALESCE(MAX(id), 0) FROM agent_run", default=0) or 0
    yield
    tdb.fixture_write(
        "DELETE FROM agent_message WHERE run_id IN"
        " (SELECT id FROM agent_run WHERE id > ? AND trigger = 'PATROL')",
        (watermark,),
    )
    tdb.fixture_write(
        "DELETE FROM agent_run WHERE id > ? AND trigger = 'PATROL'", (watermark,)
    )
    tdb.fixture_write("DELETE FROM agent_finding WHERE finding_key LIKE ?",
                      (f"{PREFIX}%",))


class _PatrolExecutor:
    """脚本化执行器：巡检 Agent 不需要真模型。"""

    def __init__(self, run_ctx: Any) -> None:
        self.run_ctx = run_ctx

    async def astream(self, text: str) -> Any:
        from app.agents.runtime import events

        payload = {
            "conclusion": f"{PREFIX} 巡检结论",
            "findings": [{
                "key": f"{PREFIX}-overdue",
                "level": "HIGH",
                "category": "OVERDUE",
                "title": f"{PREFIX} 工单逾期",
                "detail": "2 张工单超期",
                "entityType": "work_order",
                "entityNo": "WO-T95",
            }],
            "suggestions": [],
        }
        yield events.status("正在巡检…")
        yield events.result(payload, answer=json.dumps(payload, ensure_ascii=False))
        yield events.done(None, status_text="SUCCESS", elapsed_ms=10, steps=2,
                          tokenIn=100, tokenOut=40)


def install_patrol_executor(monkeypatch: Any) -> None:
    def factory(run_ctx: Any) -> _PatrolExecutor:
        return _PatrolExecutor(run_ctx)

    monkeypatch.setattr("app.services.agent_service._build_executor", factory)


def patrol_runs(agent_code: str, tenant_id: int | None = None) -> int:
    """某 Agent 的巡检运行数。

    ``tenant_id`` 不传时统计全库 —— 但回归时同一个库里有别的用例造的租户，
    「没跑」这类断言必须按租户过滤，否则会被别人的数据干扰。
    """
    if tenant_id is None:
        return tdb.count(
            "agent_run", "trigger = ? AND agent_code = ?", ("PATROL", agent_code)
        )
    return tdb.count(
        "agent_run",
        "trigger = ? AND agent_code = ? AND tenant_id = ?",
        ("PATROL", agent_code, tenant_id),
    )


def own_findings(tenant_id: int = 1) -> int:
    """本文件写入的预警条数（``patrol_once`` 会遍历库里的**所有**租户，
    计数必须按租户收窄，否则别人的预测行会被算进来）。"""
    return tdb.count(
        "agent_finding",
        "finding_key LIKE ? AND tenant_id = ?",
        (f"{PREFIX}%", tenant_id),
    )


# --------------------------------------------------------------------------- 用例
def test_patrol_skips_when_agent_disabled(seeded, monkeypatch):
    """总开关关闭时直接跳过，连执行器都不构造。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_enabled", False)

    def forbidden(_run_ctx: Any) -> Any:  # pragma: no cover - 不应被调用
        raise AssertionError("关闭后不应构造执行器")

    monkeypatch.setattr("app.services.agent_service._build_executor", forbidden)

    async def scenario() -> None:
        from app.tasks.agent_patrol import patrol_once

        result = await patrol_once(agent_code="risk_patrol")
        assert result["skipped"] == "agent_disabled"
        assert result["agents"] == []
        assert patrol_runs("risk_patrol") == 0

    run(scenario())


def test_patrol_runs_then_skips_today(seeded, monkeypatch):
    """当天第一轮真跑，第二轮跳过。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_patrol_enabled", True)
    install_patrol_executor(monkeypatch)

    async def scenario() -> None:
        from app.tasks.agent_patrol import patrol_once

        before = patrol_runs("risk_patrol")
        first = await patrol_once(agent_code="risk_patrol")
        entries = [e for e in first["agents"] if e["agent"] == "risk_patrol"]
        assert entries, first
        assert all(e.get("event") == "done" for e in entries), first
        assert all(e.get("status") == "SUCCESS" for e in entries), first
        assert all(int(e.get("runId") or 0) > 0 for e in entries), first
        assert patrol_runs("risk_patrol") == before + len(entries)

        second = await patrol_once(agent_code="risk_patrol")
        assert all(e.get("skipped") == "already_ran_today"
                   for e in second["agents"] if e["agent"] == "risk_patrol")
        assert patrol_runs("risk_patrol") == before + len(entries), "去重失效"

    run(scenario())


def test_patrol_force_reruns_and_dedupes_findings(seeded, monkeypatch):
    """``force`` 能补跑；连跑两轮预警不会翻倍。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_patrol_enabled", True)
    install_patrol_executor(monkeypatch)

    async def scenario() -> None:
        from app.tasks.agent_patrol import patrol_once

        await patrol_once(agent_code="risk_patrol")
        # 只数**本租户**：patrol_once 会遍历库里所有租户逐个巡检，
        # 全库计数会把别的用例开的租户算进来（应写入 1 条 → 实际 9 条）。
        first_count = own_findings()
        assert first_count == 1, "第一轮应写入 1 条预警"

        before = patrol_runs("risk_patrol")
        again = await patrol_once(agent_code="risk_patrol", force=True)
        entries = [e for e in again["agents"] if e["agent"] == "risk_patrol"]
        assert entries and entries[0].get("event") == "done", again
        assert patrol_runs("risk_patrol") > before, "force 应真的重跑"

        after = own_findings()
        assert after == first_count, "同一 key 同一天不该刷出第二条预警"

    run(scenario())


def test_patrol_respects_disabled_agent(seeded, monkeypatch):
    """卡片上关掉巡检 Agent 后就不再巡检（不能被默认值兜底回来）。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_patrol_enabled", True)
    install_patrol_executor(monkeypatch)

    async def scenario() -> None:
        from app.tasks.agent_patrol import _enabled_agents, patrol_once

        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            # 先把卡片备齐，否则「没有卡片行」会走默认值分支
            await admin.ok("GET", f"{BASE}/catalog")
            try:
                await admin.ok(
                    "PUT", f"{BASE}/catalog/risk_patrol/config",
                    json={"enabled": False},
                )
                assert "risk_patrol" not in await _enabled_agents(1)
                result = await patrol_once(agent_code="risk_patrol", force=True)
                mine = [e for e in result["agents"] if e["tenant"] == 1]
                assert mine == [], result
                assert patrol_runs("risk_patrol", 1) == 0
            finally:
                await admin.ok(
                    "PUT", f"{BASE}/catalog/risk_patrol/config",
                    json={"enabled": True},
                )

        assert "risk_patrol" in await _enabled_agents(1)

    run(scenario())


def test_patrol_only_touches_patrol_agents(seeded, monkeypatch):
    """对话型 Agent 不会被定时任务拉起来。"""
    from app.agents.registry import PATROL_AGENTS
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_patrol_enabled", True)
    install_patrol_executor(monkeypatch)

    async def scenario() -> None:
        from app.tasks.agent_patrol import patrol_once

        assert set(PATROL_AGENTS) == {"risk_patrol", "exception_flow"}
        result = await patrol_once(agent_code="wo_chat", force=True)
        assert result["agents"] == [], "对话型 Agent 不该被巡检"
        assert patrol_runs("wo_chat") == 0

    run(scenario())


def test_patrol_run_is_marked_patrol(seeded, monkeypatch):
    """巡检产生的运行要标 ``trigger='PATROL'``，才能与人工调用区分开。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_patrol_enabled", True)
    install_patrol_executor(monkeypatch)

    async def scenario() -> None:
        from app.tasks.agent_patrol import patrol_once

        result = await patrol_once(agent_code="risk_patrol")
        run_id = next(int(e["runId"]) for e in result["agents"]
                      if e.get("runId"))
        row = tdb.fetch_one(
            "SELECT agent_code, trigger, status, steps, token_in, token_out"
            " FROM agent_run WHERE id = ?", (run_id,)
        )
        assert row is not None
        assert row["trigger"] == "PATROL"
        assert row["agent_code"] == "risk_patrol"
        assert row["status"] == "SUCCESS"
        assert row["steps"] == 2
        assert row["token_in"] == 100 and row["token_out"] == 40

    run(scenario())
