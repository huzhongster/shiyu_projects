# -*- coding: utf-8 -*-
"""用量账本 —— 记账不能拖垮对话，成本不能凭空捏造（**零外部依赖**）。

两条不可退让的性质：

1. ``record()`` **永不抛异常**。统计挂了丢一行数据可以接受，把一次成功的问答
   变成 500 不可接受 —— 所以这条用「故意把库打坏」来验证。
2. 价格没配就**不许返回金额**。给业务看一个瞎猜的成本，比不给他看危险得多。
"""
from __future__ import annotations

from typing import Any, Iterator

import pytest

from core import sqlite_store
from services import usage_store


@pytest.fixture()
def event_log(tmp_path: Any, monkeypatch: Any) -> Iterator[Any]:
    """临时库 + 临时价格表，绝不碰 ``data/store/service.sqlite3``。"""
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    monkeypatch.setattr(usage_store, "PRICING_PATH", tmp_path / "usage_pricing.json")
    monkeypatch.setattr(usage_store, "_PRICE_CACHE", None)
    yield tmp_path


def _write_pricing(path: Any, *, pin: float | None, pout: float | None, model: str = "") -> None:
    import json

    payload = {
        "currency": "CNY",
        "unit": "per_1m_tokens",
        "models": {model or "m1": {"input": pin, "output": pout}},
        "default": {"input": None, "output": None},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


# --------------------------------------------------------------------------- #
# 记账
# --------------------------------------------------------------------------- #
def test_record_fills_total_tokens_when_omitted(event_log: Any) -> None:
    usage_store.record(prompt_tokens=120, completion_tokens=80, ok=True, thread_id="t1")
    row = sqlite_store.query("SELECT * FROM usage_events")[0]
    assert row["total_tokens"] == 200
    assert usage_store.count() == 1


def test_record_never_raises(event_log: Any, monkeypatch: Any) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> int:
        raise RuntimeError("库被锁死了")

    monkeypatch.setattr(sqlite_store, "execute", boom)
    # 关键：不 try/except，函数自己就该吞掉异常并返回 0
    assert usage_store.record(prompt_tokens=1, completion_tokens=1) == 0


def test_summary_reports_success_rate_and_latency(event_log: Any) -> None:
    usage_store.record(thread_id="a", prompt_tokens=100, completion_tokens=50, elapsed_ms=1000, tool_calls=2, llm_calls=1)
    usage_store.record(thread_id="a", prompt_tokens=200, completion_tokens=60, elapsed_ms=3000, tool_calls=1, llm_calls=2)
    usage_store.record(thread_id="b", prompt_tokens=0, completion_tokens=0, elapsed_ms=0, ok=False, error="boom")

    data = usage_store.summary(days=7)
    totals = data["totals"]
    assert totals["requests"] == 3
    assert totals["ok_requests"] == 2 and totals["failed_requests"] == 1
    assert totals["threads"] == 2
    assert totals["success_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert totals["total_tokens"] == 410
    assert data["latency"]["max_ms"] == 3000
    assert data["latency"]["p95_ms"] is not None
    # 明细里 by_kind / by_model 至少要给出分组键，前端表格靠它渲染
    assert data["by_kind"] and "kind" in data["by_kind"][0]


def test_summary_of_empty_store_does_not_divide_by_zero(event_log: Any) -> None:
    data = usage_store.summary(days=30)
    assert data["totals"]["requests"] == 0
    assert data["totals"]["success_rate"] is None
    assert data["latency"]["avg_ms"] is None


def test_trend_falls_back_to_day_for_unknown_granularity(event_log: Any) -> None:
    usage_store.record(prompt_tokens=1, completion_tokens=1)
    assert usage_store.trend(granularity="fortnight")["granularity"] == "day"
    assert usage_store.trend(granularity="hour")["granularity"] == "hour"
    assert usage_store.trend(days=7)["count"] == 1


def test_purge_dry_run_keeps_old_rows(event_log: Any) -> None:
    sqlite_store.execute(
        "INSERT INTO usage_events (ts, thread_id, kind, model, ok)"
        " VALUES (?, ?, ?, ?, ?)",
        ["2020-01-01T00:00:00", "ancient", "chat", "", 1],
    )
    usage_store.record()

    dry = usage_store.purge(days=30, dry_run=True)
    assert dry["matched"] == 1 and dry["deleted"] == 0
    assert usage_store.count() == 2

    real = usage_store.purge(days=30, dry_run=False)
    assert real["deleted"] == 1
    assert usage_store.count() == 1


# --------------------------------------------------------------------------- #
# 成本
# --------------------------------------------------------------------------- #
def test_shipped_price_table_refuses_to_guess(event_log: Any, monkeypatch: Any) -> None:
    """仓库里的价格表故意是 null —— 未知单价必须返回 None，不是 0。"""
    from core import paths

    monkeypatch.setattr(usage_store, "PRICING_PATH", paths.CONF_DIR / "usage_pricing.json")
    monkeypatch.setattr(usage_store, "_PRICE_CACHE", None)
    table = usage_store.pricing()
    assert table["configured"] is False
    assert table["hint"]
    assert usage_store.cost(1_000_000, 1_000_000) is None
    assert usage_store.cost_summary(days=7)["total_cost"] is None


def test_cost_math_uses_per_million_tokens(event_log: Any) -> None:
    _write_pricing(event_log / "usage_pricing.json", pin=2.0, pout=6.0, model="m1")
    assert usage_store.pricing()["configured"] is True
    # 100 万输入 + 50 万输出 = 2 + 3
    assert usage_store.cost(1_000_000, 500_000, "m1") == pytest.approx(5.0)
    assert usage_store.cost(1_000_000, 500_000) is None  # 未定价的模型不回退到 m1


def test_cost_summary_marks_configured(event_log: Any) -> None:
    _write_pricing(event_log / "usage_pricing.json", pin=1.0, pout=2.0, model="m1")
    usage_store.record(model="m1", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    data = usage_store.cost_summary(days=7)
    assert data["configured"] is True
    assert data["total_cost"] == pytest.approx(3.0)
    assert data["models"][0]["cost"] == pytest.approx(3.0)
