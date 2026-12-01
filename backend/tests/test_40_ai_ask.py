"""AI 智能问数（P0：report 工具 + schema 卡片）。

不变量：

1. 卡片指纹必须与源码/语义层一致，否则 ``tools.build_schema_card --check`` 失败；
2. 自定义字段只影响**本租户**的卡片，租户 B 看不到租户 A 的 ``cf_*``；
3. 未配置 / 已关闭大模型时返回 ``40307`` 的友好提示，**绝不能是 500**；
4. ``report`` 工具的数字必须与 ``GET /reports/{code}/query`` **逐字节一致**
   —— 模型只负责选题，不负责算数；
5. P0 尚未开放 ``sql`` 工具时，模型即使返回 ``tool=sql`` 也只能得到
   ``UNSUPPORTED``，不能执行；
6. SSE 走 ``text/event-stream``，不能被 ``EnvelopeRoute`` 包成 JSON 信封。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from tests import factories as fx
from tests.conftest import api_by_role, api_of, api_second_tenant, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

AI_BASE = "/api/v1/ai"
CFG_BASE = "/api/v1/ai-config"
FAKE_KEY = "sk-blacklake-ai-ask-0000-wxyz"

UNIQUE = uuid.uuid4().hex[:6]
PASSWORD = "Tmp@123456"

TODAY = dt.date.today()
DATE_FROM = (TODAY - dt.timedelta(days=7)).isoformat()
DATE_TO = TODAY.isoformat()


# --------------------------------------------------------------------------- 桩
class _Recorder:
    """记录模型收到的请求体，供断言「租户差异真的进了提示词」。"""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def planner_text(self) -> str:
        return "\n".join(
            str(item.get("content") or "")
            for body in self.bodies
            if body.get("response_format")
            for item in body.get("messages") or []
        )

    def clear(self) -> None:
        self.bodies.clear()


def _chunk(text: str) -> str:
    payload = {"choices": [{"delta": {"content": text}}]}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def mock_llm(
    plan: dict[str, Any],
    *,
    narrative: str = "本期共产出 5 件，其中良品 5 件。",
    pieces: tuple[str, ...] = ("本期", "共产出", "5", "件。"),
    recorder: _Recorder | None = None,
) -> contextlib.AbstractContextManager[None]:
    """返回一个上下文管理器工厂，把出站 HTTP 换成假大模型。

    分流规则与真实客户端一致：带 ``response_format`` 的是规划调用、
    带 ``stream`` 的是叙述调用。
    """
    recorder = recorder or _Recorder()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        recorder.bodies.append(body)
        if body.get("response_format"):
            content = json.dumps(plan, ensure_ascii=False)
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1200, "completion_tokens": 60},
                },
            )
        if body.get("stream"):
            text = "".join(_chunk(piece) for piece in pieces) + "data: [DONE]\n\n"
            return httpx.Response(
                200,
                content=text.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": narrative}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1500, "completion_tokens": 80},
            },
        )

    @contextlib.contextmanager
    def _ctx() -> Iterator[None]:
        from app.services import llm_client as module

        previous = module.HTTP_TRANSPORT
        module.HTTP_TRANSPORT = httpx.MockTransport(handler)
        try:
            yield
        finally:
            module.HTTP_TRANSPORT = previous

    manager = _ctx()
    manager.recorder = recorder  # type: ignore[attr-defined]
    return manager


def configure_llm(*, enabled: bool = True) -> None:
    """直接写库把大模型配好（避免每个用例都走一遍审计与加密接口）。"""
    from app.core.secrets import encrypt_secret

    tid = int(tdb.scalar("SELECT id FROM tenant ORDER BY id LIMIT 1") or 1)
    cipher = encrypt_secret(FAKE_KEY)
    existing = tdb.scalar("SELECT id FROM ai_model_config WHERE tenant_id = ?", (tid,))
    if existing is None:
        tdb.fixture_write(
            "INSERT INTO ai_model_config (tenant_id, provider, base_url, model,"
            " api_key_cipher, api_key_hint, enabled, temperature, max_tokens,"
            " timeout_sec, created_at, updated_at)"
            " VALUES (?, 'custom', 'https://llm.example.com/v1', 'demo-model',"
            " ?, 'wxyz', ?, 0.3, 1024, 30, datetime('now'), datetime('now'))",
            (tid, cipher, 1 if enabled else 0),
        )
    else:
        tdb.fixture_write(
            "UPDATE ai_model_config SET base_url = ?, model = ?, provider = 'custom',"
            " api_key_cipher = ?, enabled = ? WHERE id = ?",
            ("https://llm.example.com/v1", "demo-model", cipher,
             1 if enabled else 0, existing),
        )


def reset_llm_config() -> None:
    """把大模型配置清空，用于验证「未配置」分支（不依赖文件执行顺序）。"""
    tdb.fixture_write("DELETE FROM ai_model_config")


async def make_custom_field(
    api: Any,
    *,
    entity: str = "work_order",
    field_type: str = "TEXT",
    key: str | None = None,
    label: str = "客户单号",
) -> dict[str, Any]:
    field_key = key or f"ai_{UNIQUE}_{uuid.uuid4().hex[:4]}"
    return await api.ok(
        "POST",
        "/api/v1/config/custom-fields",
        json={"entity": entity, "fieldKey": field_key, "label": label,
              "fieldType": field_type},
    )


# --------------------------------------------------------------------------- 用例
def test_status_reports_missing_config(seeded):
    """没配置大模型时，入口应显示「不可用」并给出原因，而不是报错。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            reset_llm_config()
            data = await api.ok("GET", f"{AI_BASE}/status")
            assert data["allowed"] is True
            assert data["cardVersion"], "服务端应已生成 schema 卡片"
            assert data["tableCount"] >= 20
            assert data["available"] is False
            assert "大模型未配置" in data["reasons"]

    run(scenario())


def test_ask_without_config_is_friendly_403(seeded):
    """未配置时是 40307 + 引导文案，绝不能被当成 500。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            reset_llm_config()
            body = await api.fail("POST", f"{AI_BASE}/ask/sync", 40307,
                                  json={"question": "本月产量是多少"})
            assert body["message"].startswith("智能问数暂不可用")
            assert body["data"]["detail"]["hint"].startswith("请在")

    run(scenario())


def test_question_validation(seeded):
    """空问题 / 超长问题都按参数错误处理。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", f"{AI_BASE}/ask/sync", 40001, json={"question": "  "})
            await api.fail("POST", f"{AI_BASE}/ask/sync", 40001,
                           json={"question": "查" * 501})

    run(scenario())


def test_schema_only_exposes_own_tenant_custom_fields(seeded, second_tenant):
    """自定义字段进卡片，但只进本租户的卡片。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            field = await make_custom_field(admin, key=f"cust_no_{UNIQUE}", label="客户单号")
            logical = f"cf_{field['fieldKey']}"
            try:
                data = await admin.ok("GET", f"{AI_BASE}/schema")
                tables = {item["name"]: item for item in data["tables"]}
                assert "work_order" in tables
                names = {item["name"]: item for item in tables["work_order"]["fields"]}
                assert logical in names, f"卡片应包含 {logical}"
                card = names[logical]
                assert card["custom"] is True
                assert card["label"] == "客户单号"
                # 未声明用途的字段按分层兜底（WARM → 可聚合可筛选）
                assert card["layer"] == "WARM"
                assert card["aggregatable"] is True
                assert card["filterable"] is True

                # 租户 B 用同名编码的独立卡片，绝不能出现租户 A 的字段
                other = await api_second_tenant(client)
                other_data = await other.ok("GET", f"{AI_BASE}/schema")
                other_names = {
                    item["name"]
                    for table in other_data["tables"]
                    for item in table["fields"]
                }
                assert logical not in other_names
                assert data["scopeKey"] != other_data["scopeKey"]
            finally:
                await admin.ok("DELETE", f"/api/v1/config/custom-fields/{field['id']}")

    run(scenario())


def test_cold_field_is_filter_only(seeded):
    """降到冷层的字段只能筛，不能聚合 —— 与 field_storage_service 口径一致。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            field = await make_custom_field(admin, key=f"cold_{UNIQUE}", label="备注栗")
            logical = f"cf_{field['fieldKey']}"
            try:
                await admin.ok("POST", f"/api/v1/config/custom-fields/{field['id']}/demote",
                               json={"layer": "COLD"})
                data = await admin.ok("GET", f"{AI_BASE}/schema")
                tables = {item["name"]: item for item in data["tables"]}
                card = {item["name"]: item for item in tables["work_order"]["fields"]}[logical]
                assert card["layer"] == "COLD"
                assert card["aggregatable"] is False
                assert card["filterable"] is True
            finally:
                await admin.ok("DELETE", f"/api/v1/config/custom-fields/{field['id']}")

    run(scenario())


def test_report_tool_reuses_report_engine(seeded):
    """智能问数的数字必须与报表接口完全一致，且提示词里带上租户自定义字段。"""

    plan = {
        "tool": "report",
        "code": "OUTPUT_STATS",
        "params": {
            "dateFrom": DATE_FROM,
            "dateTo": DATE_TO,
            "granularity": "DAY",
            "dimensions": ["time"],
            "pageSize": 200,
            "refresh": 1,
        },
        "chartHint": "line",
        "why": "问产量，走产量统计报表",
    }

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            configure_llm()
            field = await make_custom_field(admin, key=f"plan_wo_{UNIQUE}", label="客户单号")
            logical = f"cf_{field['fieldKey']}"
            # 造一张真实报工，保证报表非空
            _, task = await fx.make_running_task(admin)
            await fx.make_approved_report(admin, task["id"], goodQty=5)
            try:
                ctx = mock_llm(plan)
                with ctx:
                    data = await admin.ok("POST", f"{AI_BASE}/ask/sync",
                                          json={"question": "最近一周每天的产量是多少"})
                assert data["status"] == "OK"
                assert data["plan"]["code"] == "OUTPUT_STATS"
                assert data["rowCount"] >= 1
                assert data["narrative"]
                assert data["tokenIn"] > 0 and data["tokenOut"] > 0
                assert data["cardVersion"]
                assert data["tables"], "应记录召回的表"

                report = await admin.ok("GET", "/api/v1/reports/OUTPUT_STATS/query",
                                        params=plan["params"])
                assert data["columns"] == report["columns"]
                assert data["rows"] == report["rows"]
                assert data["rowCount"] == report["total"]
                assert data["totals"] == report["totals"]

                # 租户自定义字段必须出现在规划提示词里（否则模型不知道怎么用）
                prompt = ctx.recorder.planner_text()  # type: ignore[attr-defined]
                assert logical in prompt
                assert "客户单号" in prompt
            finally:
                await admin.ok("DELETE", f"/api/v1/config/custom-fields/{field['id']}")

    run(scenario())


def test_unknown_report_code_is_404(seeded):
    """模型编了个不存在的报表 code，要明确报 404 而不是静默返回空。"""

    plan = {"tool": "report", "code": "NOT_A_REPORT", "params": {}}

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            configure_llm()
            with mock_llm(plan):
                body = await admin.fail("POST", f"{AI_BASE}/ask/sync", 40401,
                                        json={"question": "最近一周每天的产量是多少"})
            assert body["data"]["detail"]["code"] == "NOT_A_REPORT"

    run(scenario())


def test_sql_tool_is_not_executed_in_p0(seeded):
    """P0 未开放 sql 工具：模型返回 sql 也只得到 UNSUPPORTED。"""

    plan = {"tool": "sql", "sql": "SELECT 1", "chartHint": "table", "why": "自由查询"}

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            configure_llm()
            with mock_llm(plan, pieces=("暂不支持", "自由查询", "。")):
                data = await admin.ok("POST", f"{AI_BASE}/ask/sync",
                                      json={"question": "上周三车间返工率对比前一周"})
            assert data["status"] == "UNSUPPORTED"
            assert "暂不支持" in data["narrative"] or "自由组合" in data["narrative"]
            assert data["rows"] == []

    run(scenario())


def test_sse_stream_shape(seeded):
    """SSE：content-type 正确、事件有序、token 逐段到达。"""

    plan = {
        "tool": "report",
        "code": "OUTPUT_STATS",
        "params": {"dateFrom": DATE_FROM, "dateTo": DATE_TO, "dimensions": ["product"]},
        "chartHint": "bar",
        "why": "问产量",
    }

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            configure_llm()
            with mock_llm(plan, pieces=("甲", "乙", "丙")):
                resp = await admin.raw("POST", f"{AI_BASE}/ask", json={"question": "本月产量"})
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            events = [
                line[len("event: "):]
                for line in resp.text.splitlines()
                if line.startswith("event: ")
            ]
            assert events[0] == "meta"
            assert "plan" in events and "rows" in events and "done" in events
            assert events[-1] == "done"
            tokens = [
                json.loads(line[len("data: "):])["text"]
                for line in resp.text.splitlines()
                if line.startswith("data: ") and '"text"' in line
            ]
            assert tokens == ["甲", "乙", "丙"], tokens

    run(scenario())


def test_llm_disabled_message(seeded):
    """关掉开关后是 40307「已关闭」，不是 500。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            configure_llm(enabled=False)
            try:
                body = await admin.fail("POST", f"{AI_BASE}/ask/sync", 40307,
                                        json={"question": "本月产量是多少"})
                assert "关闭" in body["message"]
                status = await admin.ok("GET", f"{AI_BASE}/status")
                assert status["available"] is False
                assert "大模型已关闭" in status["reasons"]
            finally:
                configure_llm(enabled=True)

    run(scenario())


def test_permission_denied_for_unrelated_role(seeded):
    """既没有 ai:ask 也没有 report:view 的角色进不来。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            role = await admin.ok("POST", "/api/v1/roles", json={
                "code": f"AI{UNIQUE}",
                "name": "无关角色",
                "permissions": ["master:view"],
                "dataScope": {"type": "ALL"},
            })
            account = f"ai_{UNIQUE}"
            await admin.ok("POST", "/api/v1/users", json={
                "account": account,
                "name": "无关用户",
                "password": PASSWORD,
                "roleIds": [role["id"]],
            })
            limited = await api_of(client, account, PASSWORD)
            await limited.fail_any("POST", f"{AI_BASE}/ask/sync", 40302, 40301,
                                   json={"question": "本月产量是多少"})
            await limited.fail_any("GET", f"{AI_BASE}/schema", 40302, 40301)

    run(scenario())


def test_card_fingerprint_matches_sources(seeded):
    """卡片与源码/语义层同步：CI 里跑 --check 必须为 0。"""
    from tools import build_schema_card as tool

    assert tool.main(["--check"]) == 0


def test_router_prefers_semantic_tables(seeded):
    """表召回是纯规则打分，不花钱，且要能命中问题里的中文表名。"""
    from app.ai.router import SchemaRouter
    from app.ai.schema_card import load_baseline

    card = load_baseline()
    picked = SchemaRouter(card).pick("哪个不良项最多").tables
    assert any(name in picked for name in ("report_defect", "defect_item"))
    assert len(picked) >= 3

    wo = SchemaRouter(card).pick("这个月有多少工单完工了").tables
    assert "work_order" in wo
