"""Agent 市场：卡片 / 配置 / 权限 / 员工技能 / 预警 / 建议。

不变量：

1. ``/agents/status`` 是**探测**接口 —— 没有 ``agent:*`` 权限的人也应拿到
   ``available`` + ``reasons``（前端据此把入口渲染成「去配置」），而不是 403；
2. 卡片固定来自 registry 的 6 个 Agent，``ensure_catalog`` 幂等：反复访问
   不会把 ``agent_catalog`` 越插越多；
3. 配置是「默认值 + 本租户覆盖」，没覆盖的键必须回落到默认值，且不影响别的租户；
4. 权限分层：R3 车间工人没有 ``agent:*`` → 40302；R2 有 view/run/dispatch
   但没有 config → 保存配置 40302；
5. 员工技能是整体覆盖（先删后建）：重复工序 / 等级越界 / 效率越界都报参数错误，
   不能静默丢弃；
6. 预警按 ``(agent, finding_key, 日期)`` 去重，人已处理过的状态不会被同日巡检重置；
7. 建议只能从 ``PENDING`` 决策一次；非派工类建议不能「一键下发」。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from tests.conftest import api_by_role, api_second_tenant, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

BASE = "/api/v1/agents"

#: 本文件造的数据都带这个前缀，结束时按前缀清干净
PREFIX = f"t93-{uuid.uuid4().hex[:8]}"

TODAY = dt.date.today()
NOW_TEXT = TODAY.isoformat()


# --------------------------------------------------------------------------- 辅助
@contextlib.asynccontextmanager
async def tenant_session(tenant_id: int = 1) -> AsyncIterator[Any]:
    """以指定租户身份开一个会提交的会话，用于直接调用服务层造数。"""
    from app.core.context import RequestContext, reset_ctx, set_ctx
    from app.infra.db import session_scope

    token = set_ctx(
        RequestContext(tenant_id=tenant_id, user_id=None, is_admin=True,
                       trace_id="test:t93")
    )
    try:
        async with session_scope() as session:
            yield session
            await session.commit()
    finally:
        reset_ctx(token)


def cleanup() -> None:
    """删掉本用例造出来的预警与建议，避免污染卡片的计数断言。"""
    tdb.fixture_write("DELETE FROM agent_finding WHERE finding_key LIKE ?",
                      (f"{PREFIX}%",))
    tdb.fixture_write("DELETE FROM agent_suggestion WHERE title LIKE ?",
                      (f"{PREFIX}%",))


def finding_item(key: str, *, level: str = "HIGH") -> dict[str, Any]:
    return {
        "key": f"{PREFIX}-{key}",
        "level": level,
        "category": "DELIVERY",
        "title": f"{PREFIX} 工单逾期",
        "detail": {"note": "测试用预警"},
        "entityType": "work_order",
        "entityNo": "WO-T93",
    }


async def add_findings(items: list[dict[str, Any]], *,
                       agent: str = "risk_patrol") -> int:
    from app.services.agent_service import AgentService

    async with tenant_session() as session:
        return await AgentService(session).upsert_findings(
            code=agent, brief_date=TODAY, run_id=None, items=items
        )


async def add_suggestion(*, kind: str = "DISPATCH", payload: Any = None) -> int:
    from app.services.agent_service import AgentService

    async with tenant_session() as session:
        before = tdb.scalar("SELECT MAX(id) FROM agent_suggestion", default=0) or 0
        await AgentService(session).upsert_suggestions(
            code="dispatch", run_id=None,
            items=[{
                "kind": kind,
                "title": f"{PREFIX} 建议 {kind}",
                "summary": "测试用建议",
                "payload": payload or {"items": []},
                "confidence": 0.8,
                "refType": "work_order",
            }],
        )
    created = tdb.scalar("SELECT id FROM agent_suggestion WHERE title LIKE ?"
                         " ORDER BY id DESC LIMIT 1", (f"{PREFIX}%",))
    assert created is not None and int(created) > int(before), "建议没有落库"
    return int(created)


# --------------------------------------------------------------------------- 探测
def test_status_shape(seeded):
    """可用性探测：字段齐全，配额与开关如实反映系统设置。"""

    async def scenario() -> None:
        from app.core.config import get_settings

        settings = get_settings()
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            data = await admin.ok("GET", f"{BASE}/status")
            assert isinstance(data["available"], bool)
            assert isinstance(data["reasons"], list)
            assert data["enabled"] is settings.agent_enabled
            assert data["patrolEnabled"] is settings.agent_patrol_enabled
            assert data["dailyLimit"] == int(settings.agent_daily_run_limit)
            assert data["todayRuns"] >= 0 and data["todayTokens"] >= 0
            # 不可用时必须说清原因，否则前端只能显示一个空白页
            if not data["available"]:
                assert data["reasons"]

    run(scenario())


def test_status_visible_without_agent_permission(seeded):
    """探测接口不能被权限挡住 —— 否则工人连「本租户有没有开 Agent」都不知道。"""

    async def scenario() -> None:
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            data = await worker.ok("GET", f"{BASE}/status")
            assert "available" in data

    run(scenario())


# --------------------------------------------------------------------------- 卡片
def test_catalog_lists_registry_agents(seeded):
    """卡片 = registry 的 6 个 Agent，字段足够前端直接渲染。"""

    async def scenario() -> None:
        from app.agents.registry import AGENT_LIST

        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            cards = await admin.ok("GET", f"{BASE}/catalog")
            assert isinstance(cards, list)
            assert {card["code"] for card in cards} == {spec.code for spec in AGENT_LIST}
            assert len(cards) == len(AGENT_LIST) == 6
            for card in cards:
                for key in ("code", "pageId", "name", "category", "scene",
                            "capability", "value", "priority", "permission",
                            "renderer", "config", "enabled", "runCount",
                            "openFindings", "pendingSuggestions"):
                    assert key in card, f"卡片缺少 {key}: {card['code']}"
                assert card["pageId"].startswith("AGENT-")
                assert card["renderer"] in ("findings", "briefing", "chat",
                                            "suggestions", "rca")

    run(scenario())


def test_ensure_catalog_is_idempotent(seeded):
    """反复访问不会把 agent_catalog 插成 12 行。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            await admin.ok("GET", f"{BASE}/catalog")
            await admin.ok("GET", f"{BASE}/catalog")
            count = tdb.count("agent_catalog", "tenant_id = ?", (1,))
            assert count == 6, f"agent_catalog 应只有 6 行，实际 {count}"

    run(scenario())


def test_meta_matches_registry(seeded):
    """``/agents/meta`` 供前端注册页面标题，必须与 registry 完全一致。"""

    async def scenario() -> None:
        from app.agents.registry import AGENT_LIST

        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            items = await admin.ok("GET", f"{BASE}/meta")
            by_code = {item["code"]: item for item in items}
            assert set(by_code) == {spec.code for spec in AGENT_LIST}
            for spec in AGENT_LIST:
                item = by_code[spec.code]
                assert item["pageId"] == spec.page_id
                assert item["name"] == spec.name
                assert item["permission"] == spec.permission
                assert item["chat"] is bool(spec.chat)
                assert item["patrol"] is bool(spec.patrol)

    run(scenario())


# --------------------------------------------------------------------------- 配置
def test_config_roundtrip_keeps_defaults(seeded):
    """覆盖一个键，其余键仍是默认值；关掉开关后卡片立刻不可用。"""

    async def scenario() -> None:
        from app.agents.registry import AGENT_LIST

        spec = next(item for item in AGENT_LIST if item.code == "risk_patrol")
        default_high = int(spec.default_config["overdueHighDays"])
        default_medium = int(spec.default_config["overdueMediumDays"])

        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            try:
                saved = await admin.ok(
                    "PUT", f"{BASE}/catalog/{spec.code}/config",
                    json={"overdueHighDays": default_high + 5},
                )
                assert saved["overdueHighDays"] == default_high + 5
                assert saved["overdueMediumDays"] == default_medium

                cards = await admin.ok("GET", f"{BASE}/catalog")
                card = next(item for item in cards if item["code"] == spec.code)
                assert card["config"]["overdueHighDays"] == default_high + 5
                assert card["config"]["overdueMediumDays"] == default_medium
            finally:
                await admin.ok("PUT", f"{BASE}/catalog/{spec.code}/config",
                               json={"overdueHighDays": default_high})

    run(scenario())


def test_config_toggle_enabled(seeded):
    """``enabled`` 是卡片的开关，写进 agent_catalog.enabled。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            try:
                await admin.ok("PUT", f"{BASE}/catalog/exception_flow/config",
                               json={"enabled": False})
                row = tdb.fetch_one(
                    "SELECT enabled FROM agent_catalog WHERE tenant_id = ? AND code = ?",
                    (1, "exception_flow"),
                )
                assert row is not None and int(row["enabled"]) == 0
                cards = await admin.ok("GET", f"{BASE}/catalog")
                card = next(c for c in cards if c["code"] == "exception_flow")
                assert card["enabled"] is False
            finally:
                await admin.ok("PUT", f"{BASE}/catalog/exception_flow/config",
                               json={"enabled": True})

    run(scenario())


def test_config_unknown_agent_is_404(seeded):
    """不存在的 code 明确 404，不能静默落库。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            await admin.fail("PUT", f"{BASE}/catalog/not_an_agent/config", 40401,
                             json={"enabled": False})

    run(scenario())


def test_config_requires_config_permission(seeded):
    """R2 有 view/run/dispatch，但没有 config —— 保存配置必须 40302。"""

    async def scenario() -> None:
        async with make_client() as client:
            planner = await api_by_role(client, "R2")
            await planner.fail("PUT", f"{BASE}/catalog/risk_patrol/config", 40302,
                               json={"overdueHighDays": 3})

    run(scenario())


def test_staff_cannot_open_market(seeded):
    """R3 车间工人没有 agent:* —— 列表按 40302 拒绝。"""

    async def scenario() -> None:
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", f"{BASE}/catalog", 40302)
            await worker.fail("GET", f"{BASE}/findings", 40302)

    run(scenario())


# --------------------------------------------------------------------------- 技能矩阵
def test_employee_skill_matrix_replace(seeded):
    """技能是整体覆盖：改完能读回来，多余的工序会被删掉。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            processes = await admin.ok("GET", f"{BASE}/skills/processes")
            assert processes, "基础数据里应当有工序"
            first, second = processes[0], processes[-1]

            employees = await admin.ok("GET", f"{BASE}/skills/employees")
            assert employees, "基础数据里应当有员工"
            employee = employees[0]
            employee_id = int(employee["id"])
            original = await admin.ok("GET", f"{BASE}/skills/employees/{employee_id}")
            restore = [
                {key: item.get(key) for key in
                 ("processId", "level", "efficiency", "certNo", "remark")}
                for item in original["skills"]
            ]
            try:
                saved = await admin.ok(
                    "PUT", f"{BASE}/skills/employees/{employee_id}",
                    json={"skills": [{"processId": first["id"], "level": 4,
                                      "efficiency": 1.2, "remark": "t93"}]},
                )
                assert [item["processId"] for item in saved["skills"]] == [first["id"]]
                assert saved["skills"][0]["level"] == 4
                assert float(saved["skills"][0]["efficiency"]) == pytest.approx(1.2)

                saved = await admin.ok(
                    "PUT", f"{BASE}/skills/employees/{employee_id}",
                    json={"skills": [
                        {"processId": first["id"], "level": 3},
                        {"processId": second["id"], "level": 5},
                    ]},
                )
                assert len(saved["skills"]) == 2
            finally:
                await admin.ok("PUT", f"{BASE}/skills/employees/{employee_id}",
                               json={"skills": restore})

    run(scenario())


def test_employee_skill_validation(seeded):
    """重复工序 / 等级越界 / 缺字段都是参数错误，不是静默忽略。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            processes = await admin.ok("GET", f"{BASE}/skills/processes")
            employee_id = int((await admin.ok("GET", f"{BASE}/skills/employees"))[0]["id"])
            process_id = processes[0]["id"]
            original = await admin.ok("GET", f"{BASE}/skills/employees/{employee_id}")
            restore = [
                {key: item.get(key) for key in
                 ("processId", "level", "efficiency", "certNo", "remark")}
                for item in original["skills"]
            ]
            try:
                await admin.fail(
                    "PUT", f"{BASE}/skills/employees/{employee_id}", 40001,
                    json={"skills": [{"processId": process_id, "level": 3},
                                     {"processId": process_id, "level": 4}]},
                )
                await admin.fail(
                    "PUT", f"{BASE}/skills/employees/{employee_id}", 40001,
                    json={"skills": [{"processId": process_id, "level": 99}]},
                )
                await admin.fail(
                    "PUT", f"{BASE}/skills/employees/{employee_id}", 40001,
                    json={"skills": [{"processId": process_id, "efficiency": 99}]},
                )
                await admin.fail(
                    "PUT", f"{BASE}/skills/employees/{employee_id}", 40001,
                    json={},
                )
                await admin.fail(
                    "PUT", f"{BASE}/skills/employees/99999999", 40401,
                    json={"skills": []},
                )
            finally:
                await admin.ok("PUT", f"{BASE}/skills/employees/{employee_id}",
                               json={"skills": restore})

    run(scenario())


# --------------------------------------------------------------------------- 预警
def test_finding_dedupe_by_key_and_date(seeded):
    """同一天同 key 的巡检只刷新内容，不刷出第二行；处理过的状态不被重置。"""

    async def scenario() -> None:
        from app.services.agent_service import AgentService

        cleanup()
        try:
            assert await add_findings([finding_item("WO-1")]) == 1
            assert await add_findings([finding_item("WO-1")]) == 1
            rows = tdb.fetch_all(
                "SELECT id, status FROM agent_finding WHERE finding_key = ?",
                (f"{PREFIX}-WO-1",),
            )
            assert len(rows) == 1, f"同一天同 key 只能有一行，实际 {len(rows)}"

            async with make_client() as client:
                admin = await api_by_role(client, "R1")
                handled = await admin.ok(
                    "POST", f"{BASE}/findings/{int(rows[0]['id'])}/handle",
                    json={"status": "CLOSED", "note": "已处理"},
                )
                assert handled["status"] == "CLOSED"
                assert handled["handledNote"] == "已处理"

            # 再巡检一次：内容刷新，但人已经关掉的状态必须保留
            assert await add_findings([finding_item("WO-1")]) == 1
            row = tdb.fetch_one("SELECT status FROM agent_finding WHERE finding_key = ?",
                                (f"{PREFIX}-WO-1",))
            assert row is not None and row["status"] == "CLOSED"

            async with tenant_session() as session:
                count = await AgentService(session).upsert_findings(
                    code="risk_patrol", brief_date=TODAY - dt.timedelta(days=1),
                    run_id=None, items=[finding_item("WO-1")],
                )
            assert count == 1
            assert tdb.count("agent_finding", "finding_key = ?",
                             (f"{PREFIX}-WO-1",)) == 2, "跨日期应各留一行"
        finally:
            cleanup()

    run(scenario())


def test_finding_handle_validation(seeded):
    """处理动作只允许 ACK/CLOSED/IGNORED/OPEN，其它值 40001。"""

    async def scenario() -> None:
        cleanup()
        try:
            await add_findings([finding_item("WO-2")])
            finding_id = int(tdb.scalar(
                "SELECT id FROM agent_finding WHERE finding_key = ?",
                (f"{PREFIX}-WO-2",),
            ))
            async with make_client() as client:
                admin = await api_by_role(client, "R1")
                await admin.fail("POST", f"{BASE}/findings/{finding_id}/handle", 40001,
                                 json={"status": "WHATEVER"})
                acked = await admin.ok("POST", f"{BASE}/findings/{finding_id}/handle",
                                       json={"status": "ACK"})
                assert acked["status"] == "ACK"
                assert acked["handledAt"] is not None
                await admin.fail("POST", f"{BASE}/findings/99999999/handle", 40401,
                                 json={"status": "ACK"})
        finally:
            cleanup()

    run(scenario())


# --------------------------------------------------------------------------- 建议
def test_suggestion_can_only_be_decided_once(seeded):
    """建议是「决策」：PENDING → ACCEPTED/REJECTED，不允许反复改。"""

    async def scenario() -> None:
        cleanup()
        try:
            suggestion_id = await add_suggestion(kind="ROOT_CAUSE")
            async with make_client() as client:
                admin = await api_by_role(client, "R1")
                accepted = await admin.ok(
                    "POST", f"{BASE}/suggestions/{suggestion_id}/decide",
                    json={"accept": True, "note": "同意"},
                )
                assert accepted["status"] == "ACCEPTED"
                assert accepted["decidedAt"] is not None
                await admin.fail(
                    "POST", f"{BASE}/suggestions/{suggestion_id}/decide", 40013,
                    json={"accept": False},
                )
                await admin.fail(
                    "POST", f"{BASE}/suggestions/99999999/decide", 40401,
                    json={"accept": True},
                )
                pending = await admin.ok("GET", f"{BASE}/suggestions")
                assert all(item["id"] != suggestion_id for item in pending)
        finally:
            cleanup()

    run(scenario())


def test_apply_non_dispatch_suggestion_is_manual(seeded):
    """只有派工类建议能真下发；其它类型采纳后交给人执行。"""

    async def scenario() -> None:
        cleanup()
        try:
            suggestion_id = await add_suggestion(kind="ROOT_CAUSE")
            async with make_client() as client:
                admin = await api_by_role(client, "R1")
                data = await admin.ok(
                    "POST", f"{BASE}/suggestions/{suggestion_id}/apply",
                    json={"note": "一键采纳"},
                )
                assert data["status"] == "ACCEPTED"
                assert data["applied"] == []
                assert "人工执行" in data["note"]
        finally:
            cleanup()

    run(scenario())


# --------------------------------------------------------------------------- 租户隔离
def test_market_is_tenant_scoped(seeded, second_tenant):
    """租户 B 看自己的卡片与预警，看不到租户 A 的。"""

    async def scenario() -> None:
        cleanup()
        try:
            await add_findings([finding_item("WO-3")])
            async with make_client() as client:
                admin = await api_by_role(client, "R1")
                mine = await admin.ok("GET", f"{BASE}/findings")
                assert any(item["findingKey"] == f"{PREFIX}-WO-3" for item in mine)

                other = await api_second_tenant(client)
                cards = await other.ok("GET", f"{BASE}/catalog")
                assert len(cards) == 6
                rows = await other.ok("GET", f"{BASE}/findings")
                assert all(item["findingKey"] != f"{PREFIX}-WO-3" for item in rows)
                # 租户 B 的配置改动不影响租户 A
                await other.ok("PUT", f"{BASE}/catalog/risk_patrol/config",
                               json={"overdueHighDays": 11})
                mine_cards = await admin.ok("GET", f"{BASE}/catalog")
                card = next(c for c in mine_cards if c["code"] == "risk_patrol")
                assert card["config"]["overdueHighDays"] != 11
        finally:
            cleanup()

    run(scenario())
