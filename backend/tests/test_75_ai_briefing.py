"""AI 生产简报引擎与图表拐点标注（AI 原生重构 P0 / P2）。

不变量：

1. **大模型只做叙述，不做算术**：事实包里的数字必须能追溯到
   ``HomeService`` 的聚合结果；提示词里只有数字与既有分级；
2. **输出必须过白名单**：模型返回的事实包之外的 ``key`` 一律丢弃，
   前端不可能因为幻觉而点进一个不存在的指标；
3. **降级不能白屏**：未配置 / 已关闭 / 上游报错 / 输出不合规，都要落到
   规则文案，``degraded = true`` 但页面照常可用；
4. **同一 ``fact_hash`` 只生成一次**：看板、大屏、晨会打印看到同一份结论；
5. **风险分级是确定性公式**，阈值边界可单测，同一时刻结论一致；
6. 拐点检测只依赖序列本身（z-score + 环比），归因走真 SQL，不调大模型。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.conftest import api_by_role, make_client, run
from tests.support import db as tdb
from tests.test_40_ai_ask import configure_llm, reset_llm_config

pytestmark = pytest.mark.contract

AI_BASE = "/api/v1/ai"
HOME = "/api/v1/reports/home"


# --------------------------------------------------------------------------- 桩
def mock_json_llm(payload: dict[str, Any]) -> Any:
    """把出站 HTTP 换成「直接返回一个 JSON 对象」的假大模型。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": json.dumps(payload, ensure_ascii=False)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 120},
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

    return _ctx()


def reset_briefing() -> None:
    """清空快照，保证每个用例都从「今天还没生成」开始。"""
    tdb.fixture_write("DELETE FROM ai_briefing")


@contextlib.asynccontextmanager
async def overdue_work_order(api: Any) -> Any:
    """造一张「已开工但计划完工在 10 天前」的工单，用完取消，不留脏数据。"""
    import httpx as _httpx  # noqa: F401  （仅为类型提示可读性）

    past = (dt.datetime.now() - dt.timedelta(days=10)).isoformat(
        sep=" ", timespec="seconds"
    )
    order = await api.ok(
        "POST",
        "/api/v1/work-orders",
        json={
            "productId": tdb.scalar(
                "SELECT id FROM product WHERE is_deleted = 0 AND code = 'P001'"
            ),
            "planQty": 20,
            "planEndAt": past,
        },
    )
    wo_id = order["id"]
    try:
        await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
        yield wo_id
    finally:
        with contextlib.suppress(Exception):
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/cancel", json={})


# --------------------------------------------------------------------------- 单测
def test_fact_hash_is_stable_and_ignores_asof():
    """指纹只看 key/value/level：``asOf`` 秒级变化不能让简报天天重算。"""
    from app.services.ai_briefing_service import fact_hash

    base = [
        {"key": "prod.woDelayed", "value": 2, "level": "high", "label": "逾期"},
        {"key": "prod.woOpen", "value": 5, "level": "low", "label": "在制"},
    ]
    assert fact_hash(base) == fact_hash([dict(item) for item in base])
    changed = [dict(item) for item in base]
    changed[0]["value"] = 3
    assert fact_hash(base) != fact_hash(changed)
    # 展示用字段不同不影响指纹
    renamed = [dict(item) for item in base]
    renamed[0]["label"] = "换个名字"
    assert fact_hash(base) == fact_hash(renamed)


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("prod.woDelayed", 0, "low"),
        ("prod.woDelayed", 1, "high"),
        ("prod.woDueSoon", 1, "medium"),
        ("prod.todayDefectRate", 2.9, "low"),
        ("prod.todayDefectRate", 3.0, "medium"),
        ("prod.todayDefectRate", 5.0, "high"),
        ("qc.openDefects", 4, "medium"),
        ("qc.openDefects", 5, "high"),
        ("inv.belowSafety", 9, "medium"),
        ("inv.belowSafety", 10, "high"),
        ("pur.overdueLines", 3, "high"),
        ("pur.overdueLines", 2, "medium"),
        ("unknow.key", 999, "low"),
    ],
)
def test_grade_thresholds(key: str, value: float, expected: str):
    """分级阈值写死在 ``_grade``，边界必须逐个钉住。"""
    from app.services.ai_briefing_service import _grade

    level, reason = _grade(key, float(value), {})
    assert level == expected
    assert isinstance(reason, str)


def test_detect_turning_points_finds_drop_and_peak():
    """构造一条「平稳 → 断崖」的序列，必须只打在一个点上。"""
    from app.services.chart_annotation import detect_turning_points

    values = [100, 100, 100, 100, 100, 100, 100, 20]
    labels = [f"d{i}" for i in range(len(values))]
    points = detect_turning_points(values, labels=labels)
    assert points, "断崖下跌必须被识别"
    assert points[0]["kind"] == "drop"
    assert points[0]["label"] == "d7"
    assert points[0]["pct"] < -50
    assert 0.0 <= points[0]["severity"] <= 1.0

    spike = [10, 10, 10, 10, 10, 10, 10, 90]
    peak = detect_turning_points(spike, labels=[f"e{i}" for i in range(len(spike))])
    assert peak and peak[0]["kind"] == "peak"


def test_detect_turning_points_ignores_noise_and_short_series():
    """正常波动、样本过少、常数序列都不该报拐点。"""
    from app.services.chart_annotation import detect_turning_points

    assert detect_turning_points([1, 2]) == []
    assert detect_turning_points([7, 7, 7, 7, 7, 7]) == []
    assert detect_turning_points([100, 101, 99, 100, 102, 98, 101]) == []


# --------------------------------------------------------------------------- 接口
def test_briefing_degrades_when_llm_missing(seeded):
    """没配大模型时必须是「规则摘要」，而不是 500 或空白。"""

    async def scenario() -> None:
        reset_llm_config()
        reset_briefing()
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"{AI_BASE}/briefing", params={"refresh": 1})
            assert data["degraded"] is True
            assert data["headline"], "降级也必须有一句结论"
            assert data["narrative"]
            assert isinstance(data["risks"], list)
            assert isinstance(data["actions"], list)
            assert data["factHash"]
            keys = [item["key"] for item in data["facts"]]
            assert "prod.woDelayed" in keys
            assert len(keys) == len(set(keys)), "事实包 key 不能重复"

    run(scenario())


def test_briefing_drops_hallucinated_keys(seeded):
    """模型编出来的 key 必须被白名单砍掉，剩下的仍然是事实包里的项。"""

    async def scenario() -> None:
        configure_llm()
        reset_briefing()
        payload = {
            "headline": "今天先盯逾期工单",
            "risks": [
                {"key": "prod.woDelayed", "reason": "3 张工单已超期"},
                {"key": "made.up.metric", "reason": "模型编的"},
            ],
            "actions": [
                {"text": "催办逾期工单", "key": "prod.woDelayed"},
                {"text": "做点别的事", "key": "totally.fake"},
                {"text": "", "key": "prod.woDelayed"},
            ],
            "narrative": "逾期工单数已经超过预期，建议今天安排专人跟进。",
        }
        with mock_json_llm(payload):
            async with make_client() as client:
                api = await api_by_role(client, "R1")
                data = await api.ok("GET", f"{AI_BASE}/briefing", params={"refresh": 1})
        assert data["degraded"] is False
        assert data["headline"] == "今天先盯逾期工单"
        risk_keys = [item["key"] for item in data["risks"]]
        assert "made.up.metric" not in risk_keys
        assert all(key in {f["key"] for f in data["facts"]} for key in risk_keys)
        action_texts = [item["text"] for item in data["actions"]]
        assert "做点别的事" not in action_texts
        assert "" not in action_texts

    run(scenario())


def test_briefing_snapshot_reused_until_facts_change(seeded):
    """同一 ``fact_hash`` 第二次访问必须走快照，不再调大模型。"""

    async def scenario() -> None:
        configure_llm()
        reset_briefing()
        calls: list[int] = []
        payload = {
            "headline": "整体平稳",
            "risks": [],
            "actions": [],
            "narrative": "各项指标未触发阈值，保持当前节奏即可。",
        }

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": json.dumps(payload, ensure_ascii=False)}}
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        from app.services import llm_client as module

        previous = module.HTTP_TRANSPORT
        module.HTTP_TRANSPORT = httpx.MockTransport(handler)
        try:
            async with make_client() as client:
                api = await api_by_role(client, "R1")
                first = await api.ok("GET", f"{AI_BASE}/briefing", params={"refresh": 1})
                second = await api.ok("GET", f"{AI_BASE}/briefing")
                third = await api.ok("POST", f"{AI_BASE}/briefing/refresh")
        finally:
            module.HTTP_TRANSPORT = previous
        assert first["cached"] is False
        assert second["cached"] is True
        assert second["factHash"] == first["factHash"]
        assert third["cached"] is False
        assert len(calls) == 2, "快照命中时不应再调模型，强制刷新才重算"

    run(scenario())


def test_briefing_falls_back_when_output_is_junk(seeded):
    """模型返回空壳 / 废话时用模板兜底，页面仍有结论与动作。"""

    async def scenario() -> None:
        configure_llm()
        reset_briefing()
        junk = {"headline": "", "risks": [], "actions": [], "narrative": ""}
        with mock_json_llm(junk):
            async with make_client() as client:
                api = await api_by_role(client, "R1")
                data = await api.ok("GET", f"{AI_BASE}/briefing", params={"refresh": 1})
        assert data["degraded"] is True
        assert data["headline"]
        assert data["actions"], "降级也必须给出可点击的动作"

    run(scenario())


def test_annotations_endpoint_attributes_with_real_sql(seeded):
    """前端直接传序列时，后端只做检测；归因必须是真数据或明确为空。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            today = dt.date.today()
            categories = [
                (today - dt.timedelta(days=6 - i)).isoformat() for i in range(7)
            ]
            series = [
                {"name": "良品数", "data": [50, 52, 49, 51, 50, 51, 5]},
                {"name": "不良数", "data": [1, 0, 2, 1, 0, 1, 1]},
            ]
            data = await api.ok(
                "POST",
                f"{AI_BASE}/annotations",
                json={"metric": "goodQty", "categories": categories, "series": series},
            )
            assert data["metric"] == "goodQty"
            assert data["points"], "断崖必须被抓到"
            point = data["points"][0]
            assert point["kind"] == "drop"
            # 归因要么为空（当天没有计入报工），要么必然是真实单据
            attribution = point["attribution"]
            assert attribution is None or attribution["topWorkOrders"]

    run(scenario())


def test_todo_priority_is_deterministic_and_sorted(seeded):
    """待办必须带优先级、SLA、延期风险，并按优先级倒序。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            async with overdue_work_order(api):
                data = await api.ok("GET", f"{HOME}/todos", params={"refresh": 1})
                repeat = await api.ok("GET", f"{HOME}/todos", params={"refresh": 1})
        items = data["items"]
        assert items, "逾期工单必须出现在待办里"
        assert any(item["key"] == "overdueWo" for item in items)
        overdue = next(item for item in items if item["key"] == "overdueWo")
        assert overdue["level"] == "danger"
        assert overdue["overdueDays"] >= 9
        assert overdue["priority"] > 60
        priorities = [item["priority"] for item in items]
        assert priorities == sorted(priorities, reverse=True)
        for item in items:
            assert 0 <= item["priority"] <= 100
            assert item["overdueDays"] >= 0
            assert 0.0 <= item["estDelayRisk"] <= 0.95
            assert item["slaDueAt"]
            assert "recommendAssignee" in item
        # 同一批数据重复请求，优先级必须逐项一致（确定性公式）
        assert [(i["key"], i["priority"]) for i in items] == [
            (i["key"], i["priority"]) for i in repeat["items"]
        ]

    run(scenario())


def test_todo_action_ledger_roundtrip(seeded):
    """处置台账：写一条 → 查得到；非法 action 被拒。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            created = await api.ok(
                "POST",
                f"{HOME}/todo-actions",
                json={"todoKey": "overdueWo", "todoRef": "WO-TEST-1",
                      "action": "ACK", "note": "已电话催办"},
            )
            assert created["todoKey"] == "overdueWo"
            assert created["action"] == "ACK"
            logs = await api.ok("GET", f"{HOME}/todo-logs", params={"limit": 20})
            assert logs["total"] >= 1
            assert logs["items"][0]["todoKey"] == "overdueWo"
            assert logs["items"][0]["note"] == "已电话催办"
            filtered = await api.ok(
                "GET", f"{HOME}/todo-logs", params={"todoKey": "overdueWo"}
            )
            assert all(item["todoKey"] == "overdueWo" for item in filtered["items"])
            await api.fail(
                "POST",
                f"{HOME}/todo-actions",
                40001,
                json={"todoKey": "overdueWo", "action": "NOPE"},
            )

    run(scenario())


def test_mine_tasks_carry_derived_fields(seeded):
    """工人端「我的任务」必须带工单号/产品/工序/剩余量，否则卡片没法渲染。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R2")
            data = await api.ok("GET", "/api/v1/tasks/mine")
            for item in data["list"]:
                assert "statusLabel" in item
                assert "remainingQty" in item
                assert "processName" in item
                assert "woNo" in item

    run(scenario())


def test_briefing_availability_without_config(seeded):
    """可用性探测不要求 ai:briefing 权限，且未配置时给出原因。"""

    async def scenario() -> None:
        reset_llm_config()
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            data = await api.ok("GET", f"{AI_BASE}/briefing/availability")
            assert data["available"] is False
            assert data["reasons"]

    run(scenario())
