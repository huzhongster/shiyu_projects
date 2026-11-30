# -*- coding: utf-8 -*-
"""AI 人效 —— 折算口径、去重口径、以及 ``/api/ai-efficiency/*`` 的返回形状。

这个模块的数字会被人拿去汇报，所以测试的重点不是「跑得通」，而是：

1. **口径可复算**：``saved_hours = 耗时/3.6e6 * 系数``、``saved_value = 工时 * 单价``，
   任何人拿计算器按一遍都得对得上；
2. **不该算的不算**：禁用、低于最低耗时、技能黑名单 —— 是「不落库」而不是「记 0」，
   否则总量会被 0 值记录灌水；
3. **去重要真去重**：技能调用是主记录的下钻维度，不能被二次计入总量；
4. **记账不阻塞对话**：库坏了也只是少一行数据，``save_record`` 必须返回 0 而不是抛。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterator

import pytest

from ai_efficiency import models, repo, service
from core import ai_efficiency_config as config_module
from core import datewin
from core import intent as intent_module
from core import sqlite_store

CONFIG: dict[str, Any] = {
    "enabled": True,
    "currency": "CNY",
    "default_multiplier": 10,
    "min_elapsed_ms": 3000,
    "max_saved_hours": 40,
    "multipliers": {
        "default": 10,
        "by_intent": {"data_query": 12},
        "by_skill": {"fmg-mes-oee": 35},
        "by_endpoint": {"/chat/stream": 8},
    },
    "skill_whitelist": [],
    "skill_blacklist": ["bad-skill"],
    "labor_rate": {"default_hourly_rate": 80, "rates": {"data_query": 100}},
    "aggregation": {"dedupe_tool_under_conversation": True},
}


@pytest.fixture()
def store(tmp_path: Any, monkeypatch: Any) -> Iterator[Any]:
    """临时库 + 临时配置，绝不碰 ``data/store/service.sqlite3``。"""
    config_file = tmp_path / "ai_efficiency_config.json"
    import json

    config_file.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    monkeypatch.setattr(config_module, "CONFIG_PATH", config_file)
    config_module.reset_cache()
    yield tmp_path
    config_module.reset_cache()


def _record(**kwargs: Any) -> int:
    """插一条人效记录，默认值取「今天 + 能折算」的安全组合。"""
    payload = {
        "event_id": kwargs.pop("event_id", ""),
        "ai_elapsed_ms": 600_000,
        "intent": "data_query",
        "endpoint": "/chat/stream",
        "thread_id": "t-1",
        "created_at": f"{datewin.today().isoformat()} 10:00:00",
        **kwargs,
    }
    return service.save_record(**payload)


# --------------------------------------------------------------------------- #
# 意图分类
# --------------------------------------------------------------------------- #
def test_detect_intent_covers_every_label() -> None:
    assert intent_module.detect_intent("你好，你能做什么") == "general_chat"
    assert intent_module.detect_intent("查一下昨天的一号线产量") == "data_query"
    assert intent_module.detect_intent("工单表有哪些字段") == "dict_lookup"
    assert intent_module.detect_intent("算一下这个工序的 CPK 过程能力") == "capability_analysis"
    assert intent_module.detect_intent("控制图的 UCL 怎么定") == "spc_control"
    assert intent_module.detect_intent("为什么这批不良率高，帮我做根因分析") == "rca_analysis"
    assert intent_module.detect_intent("生成一份本周质量报告") == "report_generation"
    assert intent_module.detect_intent("帮我评审这条 SQL 有没有全表扫描") == "sql_review"
    assert intent_module.detect_intent("检查数据质量，有没有空值") == "data_quality"


def test_detect_intent_never_raises_and_defaults() -> None:
    assert intent_module.detect_intent("") == intent_module.DEFAULT_INTENT
    assert intent_module.detect_intent(None) == intent_module.DEFAULT_INTENT
    assert intent_module.detect_intent("x" * 5000) == intent_module.DEFAULT_INTENT


# --------------------------------------------------------------------------- #
# 折算口径
# --------------------------------------------------------------------------- #
def test_multiplier_precedence_skill_then_intent_then_default() -> None:
    assert config_module.multiplier_for("data_query", "fmg-mes-oee", "/chat", CONFIG) == (35.0, "skill:fmg-mes-oee")
    assert config_module.multiplier_for("data_query", "", "/chat", CONFIG) == (12.0, "intent:data_query")
    assert config_module.multiplier_for("general_chat", "", "/chat", CONFIG) == (10.0, "default")


def test_hourly_rate_falls_back_to_default() -> None:
    assert config_module.hourly_rate_for("data_query", "", CONFIG) == (100.0, "intent:data_query")
    assert config_module.hourly_rate_for("general_chat", "", CONFIG) == (80.0, "default")


def test_savings_math_is_reproducible() -> None:
    result = service.compute_savings(ai_elapsed_ms=42_000, intent="data_query", cfg=CONFIG)
    assert result is not None
    # 42000ms = 0.011666…h × 12 倍 = 0.14h；× 100/h = 14 元
    assert result["multiplier"] == 12.0
    assert result["saved_hours"] == 0.14
    assert result["hourly_rate"] == 100.0
    assert result["saved_value"] == 14.0
    assert result["capped"] is False
    assert result["currency"] == "CNY"


def test_savings_filters_return_none() -> None:
    disabled = {**CONFIG, "enabled": False}
    assert service.compute_savings(ai_elapsed_ms=60_000, cfg=disabled) is None
    # 秒回不算省工时
    assert service.compute_savings(ai_elapsed_ms=2_999, cfg=CONFIG) is None
    assert service.compute_savings(ai_elapsed_ms=0, cfg=CONFIG) is None
    # 黑名单技能
    assert service.compute_savings(ai_elapsed_ms=60_000, skill_name="bad-skill", cfg=CONFIG) is None


def test_savings_cap_clamps_hours() -> None:
    result = service.compute_savings(ai_elapsed_ms=36_000_000, intent="data_query", cfg=CONFIG)
    assert result is not None
    assert result["capped"] is True
    assert result["saved_hours"] == 40.0


# --------------------------------------------------------------------------- #
# 落库
# --------------------------------------------------------------------------- #
def test_save_record_is_idempotent(store: Any) -> None:
    assert _record(event_id="usage:1") > 0
    assert _record(event_id="usage:1") == 0
    assert repo.count() == 1


def test_save_record_never_raises_when_store_is_broken(store: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(sqlite_store, "DB_PATH", store)  # 目录当库文件 → sqlite 必挂
    assert service.save_record(event_id="boom", ai_elapsed_ms=60_000, cfg=CONFIG) == 0


def test_save_record_skips_below_threshold(store: Any) -> None:
    assert _record(ai_elapsed_ms=10) == 0
    assert repo.count() == 0


def test_metadata_records_hourly_rate_key(store: Any) -> None:
    _record(event_id="usage:9")
    row = repo.records(datewin.today(), datewin.today())["items"][0]
    assert row["metadata"]["hourly_rate_key"] == "intent:data_query"
    assert row["is_anonymous"] is True
    assert row["username"] == models.ANONYMOUS_USERNAME


# --------------------------------------------------------------------------- #
# 聚合与去重
# --------------------------------------------------------------------------- #
def _seed() -> None:
    _record(event_id="c1", source_type=models.SOURCE_CONVERSATION, intent="data_query", thread_id="t-1")
    _record(event_id="c2", source_type=models.SOURCE_CONVERSATION, intent="spc_control", thread_id="t-2")
    _record(
        event_id="k1",
        source_type=models.SOURCE_TOOL,
        intent="spc_control",
        skill_name="fmg-mes-oee",
        thread_id="t-2",
    )


def test_totals_exclude_tool_when_dedupe_on(store: Any) -> None:
    _seed()
    totals = repo.totals(datewin.today(), datewin.today())
    assert totals["event_count"] == 2  # 技能调用不计入总量
    assert totals["total_saved_hours"] > 0
    # 平均系数是「节省工时 / AI 耗时」，不是 AVG(multiplier)
    derived = totals["total_saved_hours"] / (totals["total_elapsed_ms"] / 3_600_000)
    assert totals["avg_multiplier"] == pytest.approx(derived, abs=0.01)


def test_by_dimension_labels(store: Any) -> None:
    _seed()
    start = end = datewin.today()
    intents = {row["key"]: row for row in repo.by_dimension(start, end, "intent")}
    assert intents["data_query"]["label"] == intent_module.INTENT_LABELS["data_query"]
    sources = {row["key"] for row in repo.by_dimension(start, end, "source")}
    assert sources == {models.SOURCE_CONVERSATION}  # 去重后不再出现 tool
    skills = {row["key"] for row in repo.by_dimension(start, end, "skill")}
    assert "fmg-mes-oee" in skills


def test_by_user_returns_single_anonymous_row(store: Any) -> None:
    _seed()
    rows = repo.by_user(datewin.today(), datewin.today())
    assert len(rows) == 1
    assert rows[0]["username"] == models.ANONYMOUS_USERNAME
    assert rows[0]["is_anonymous"] is True


def test_records_pagination_and_ordering(store: Any) -> None:
    _seed()
    today = datewin.today()
    first = repo.records(today, today, page=1, page_size=2)
    second = repo.records(today, today, page=2, page_size=2)
    assert first["total"] == 3
    assert len(first["items"]) == 2
    assert len(second["items"]) == 1
    ordered = repo.records(today, today, page=1, page_size=3, order_by="saved_hours", order="desc")
    hours = [row["saved_hours"] for row in ordered["items"]]
    assert hours == sorted(hours, reverse=True)


def test_conversation_trace_only_primary_sources(store: Any) -> None:
    _seed()
    trace = repo.conversation("t-2")
    assert trace["event_count"] == 1
    assert {row["source_type"] for row in trace["records"]} == {models.SOURCE_CONVERSATION}


def test_window_is_left_closed_right_open(store: Any) -> None:
    today = datewin.today()
    _record(event_id="old", created_at=f"{(today - timedelta(days=40)).isoformat()} 23:59:59")
    assert repo.totals(today - timedelta(days=1), today)["event_count"] == 0


# --------------------------------------------------------------------------- #
# 接口形状（长城同名同形）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client(store: Any):
    from fastapi.testclient import TestClient

    import server

    return TestClient(server.app)


def test_summary_envelope(client: Any) -> None:
    _seed()
    response = client.get("/api/ai-efficiency/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    for key in ("event_count", "total_elapsed_ms", "total_saved_hours", "total_saved_value", "avg_multiplier"):
        assert key in body["data"]
    assert body["disclaimer"]


def test_records_ships_both_items_and_data(client: Any) -> None:
    _seed()
    body = client.get("/api/ai-efficiency/records", params={"page_size": 2}).json()
    assert body["items"] == body["data"]
    assert body["page_size"] == 2
    assert body["total"] == 3
    assert body["pages"] == 2


def test_config_returns_multiplier_and_rate_tables(client: Any) -> None:
    body = client.get("/api/ai-efficiency/config").json()
    assert body["enabled"] is True
    assert body["data"]["default_multiplier"] == 10
    assert body["data"]["by_skill"]["fmg-mes-oee"] == 35
    assert body["data"]["intents"]["data_query"] == intent_module.INTENT_LABELS["data_query"]


def test_invalid_range_returns_400(client: Any) -> None:
    response = client.get(
        "/api/ai-efficiency/summary",
        params={"start_date": "2026-05-01", "end_date": "2026-01-01"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"]


def test_span_limit_is_rejected(client: Any) -> None:
    response = client.get(
        "/api/ai-efficiency/timeline",
        params={"start_date": "2000-01-01", "end_date": "2026-01-01"},
    )
    assert response.status_code == 400


def test_by_user_flags_anonymous(client: Any) -> None:
    _seed()
    body = client.get("/api/ai-efficiency/by-user").json()
    assert body["anonymous"] is True
    assert len(body["data"]) == 1


def test_timeline_rejects_unknown_granularity_gracefully(client: Any) -> None:
    body = client.get("/api/ai-efficiency/timeline", params={"granularity": "hour"}).json()
    assert body["granularity"] == "day"


def test_conversation_endpoint_404s_for_unknown_thread(client: Any) -> None:
    body = client.get("/api/ai-efficiency/conversation/nope").json()
    assert body["data"]["event_count"] == 0
    assert body["data"]["records"] == []


def test_date_window_argument_validation() -> None:
    with pytest.raises(datewin.DateRangeError):
        datewin.resolve_range("2026-02-01", "2026-01-01", 30)
    start, end = datewin.resolve_range(None, None, 7)
    assert end == date(*(int(part) for part in datewin.today().isoformat().split("-")))
    assert (end - start).days == 6
