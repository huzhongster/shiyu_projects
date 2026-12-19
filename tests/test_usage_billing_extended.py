#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 用量统计与计费 — 扩展测试（补盲区 / 边界 / 并发 / 集成）
==============================================================
与 tests/test_usage_billing.py（35 个基础用例）互补，目标是"不留死角"：

  A. usage 提取盲区        仅 response_metadata / 零值 / 垃圾输入 / DeepSeek 字段优先级
  B. ContextVar 并发语义   早于/晚于 start_tracking 的 Task 聚合行为（子Agent 契约）
  C. 计价盲区              最长前缀匹配 / 文件缺失 / JSON 损坏 / mtime 热加载 / 大数
  D. 存储层查询 SQL        daily/weekly/monthly/custom/requests 的 SQL+参数+分页钳制
  E. 存储层对账与清理      rebuild_daily / cleanup_old_logs / init_usage_tables
  F. 写入边界              缺省值 / 截断 / 命名用户空用户名 / stat_date 覆盖
  G. 配额盲区              每日重置 / 并发槽位 / SQL 行数 / 恰好等于上限 / 全租户概览
  H. 调度器                env 门控 / 任务注册 / retention 分支 / CLI 分发 / 异常降级
  I. server 集成（重）     _finalize/_check_quota 单测 + 4 个端点的 200/429/500/SSE 全路径

不依赖真实 MySQL / LLM（conftest 已全局 mock pymysql/redis）。

运行：
    cd <项目根>
    python -m pytest tests/test_usage_billing_extended.py -v
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import types
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.usage_tracker import (  # noqa: E402
    RequestUsageContext,
    TokenUsageMiddleware,
    _extract_usage,
    calculate_cost,
    get_current_usage,
    load_pricing,
    record_model_response,
    snapshot_usage,
    start_request_tracking,
)
import core.usage_tracker as ut  # noqa: E402
import core.usage_store as store  # noqa: E402
from core.usage_store import ANONYMOUS_USER_ID  # noqa: E402
from core.quota_manager import (  # noqa: E402
    QuotaExceededError,
    QuotaLimits,
    QuotaManager,
    get_quota_manager,
)


# ============================================================
# 公共辅助
# ============================================================

class FakeAIMessage:
    """最小化 AIMessage 替身。"""

    def __init__(self, usage_metadata=None, response_metadata=None, model=None, content="ok"):
        self.usage_metadata = usage_metadata
        self.response_metadata = response_metadata
        self.model = model
        self.content = content


def _deepseek_response(prompt=1000, completion=200, hit=600, miss=None, model="deepseek-v4-flash"):
    if miss is None:
        miss = max(prompt - hit, 0)
    return FakeAIMessage(
        usage_metadata={
            "input_tokens": prompt,
            "output_tokens": completion,
            "total_tokens": prompt + completion,
            "input_token_details": {"cached_tokens": hit},
        },
        response_metadata={
            "model_name": model,
            "token_usage": {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "prompt_cache_hit_tokens": hit,
                "prompt_cache_miss_tokens": miss,
            },
        },
    )


@pytest.fixture(autouse=True)
def _clean_tracking_context():
    """每个用例后清理 ContextVar，避免跨用例污染。"""
    yield
    ut._current_usage.set(None)


def _run_async(coro):
    return asyncio.run(coro)


def _make_mock_conn(rows=None, fetchone=None, rowcount=0):
    """构造可捕获 SQL 的 mock 连接（cursor 支持上下文管理器 + 任意 cursor 类参数）。"""
    conn = MagicMock(name="conn")
    cursor = MagicMock(name="cursor")
    ctx = MagicMock(name="cursor_ctx")
    ctx.__enter__.return_value = cursor
    ctx.__exit__.return_value = False
    conn.cursor.return_value = ctx
    cursor.fetchall.return_value = rows or []
    cursor.fetchone.return_value = fetchone
    cursor.rowcount = rowcount
    return conn, cursor


# ═══════════════════════════════════════════════════════════════
# A. usage 提取盲区
# ═══════════════════════════════════════════════════════════════

class TestExtractUsageExtended:

    def test_response_metadata_only(self):
        """无 usage_metadata（旧版 SDK），仅 OpenAI 原始 token_usage。"""
        msg = FakeAIMessage(response_metadata={"token_usage": {
            "prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340,
            "prompt_cache_hit_tokens": 100, "prompt_cache_miss_tokens": 200,
        }})
        u = _extract_usage(msg)
        assert u == {"prompt": 300, "completion": 40, "total": 340,
                     "cache_hit": 100, "cache_miss": 200}

    def test_usage_metadata_without_total_derives_sum(self):
        msg = FakeAIMessage(usage_metadata={"input_tokens": 70, "output_tokens": 30})
        u = _extract_usage(msg)
        assert u["total"] == 100

    def test_zero_usage_returns_zero_dict(self):
        """两个来源都在但全为 0 → 返回零值 dict（而非 None）。"""
        msg = FakeAIMessage(usage_metadata={"input_tokens": 0, "output_tokens": 0,
                                            "total_tokens": 0})
        u = _extract_usage(msg)
        assert u == {"prompt": 0, "completion": 0, "total": 0,
                     "cache_hit": 0, "cache_miss": 0}

    def test_deepseek_cache_fields_override_usage_metadata(self):
        """DeepSeek 专有缓存字段优先级高于 usage_metadata.cached_tokens。"""
        msg = _deepseek_response(prompt=1000, completion=100, hit=100, miss=50)
        # usage_metadata 声称 cached=100，但 token_usage.hit=100/miss=50 为准
        u = _extract_usage(msg)
        assert u["cache_hit"] == 100
        assert u["cache_miss"] == 50

    def test_missing_cache_fields_fallback_miss(self):
        """token_usage 无缓存字段时：miss = prompt - usage_metadata.cached。"""
        msg = FakeAIMessage(
            usage_metadata={"input_tokens": 500, "output_tokens": 50,
                            "total_tokens": 550,
                            "input_token_details": {"cached_tokens": 120}},
            response_metadata={"token_usage": {"prompt_tokens": 500,
                                               "completion_tokens": 50,
                                               "total_tokens": 550}},
        )
        u = _extract_usage(msg)
        assert u["cache_hit"] == 120
        assert u["cache_miss"] == 380

    def test_non_dict_metadata_returns_none(self):
        assert _extract_usage(FakeAIMessage(usage_metadata="junk",
                                            response_metadata=123)) is None
        assert _extract_usage(FakeAIMessage(usage_metadata=[1, 2],
                                            response_metadata={"token_usage": "x"})) is None

    def test_none_like_objects(self):
        assert _extract_usage(None) is None
        assert _extract_usage("just a string") is None
        assert _extract_usage(42) is None

    def test_model_name_detection_priority(self):
        """record_model_response 的模型名识别：response_metadata.model_name 优先。"""
        start_request_tracking(user_id=1, endpoint="/chat")
        record_model_response(FakeAIMessage(
            usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            response_metadata={"model_name": "deepseek-v4-flash", "token_usage": {}},
            model="ignored-attr",
        ))
        assert get_current_usage().models_seen == ["deepseek-v4-flash"]

    def test_model_name_falls_back_to_attr(self):
        start_request_tracking(user_id=1, endpoint="/chat")
        record_model_response(FakeAIMessage(
            usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            model="fallback-model",
        ))
        ctx = get_current_usage()
        assert ctx.models_seen == ["fallback-model"]
        assert ctx.model == "fallback-model"  # 首个模型回填 ctx.model

    def test_record_garbage_response_never_raises(self):
        """record_model_response 对垃圾对象绝不抛异常（防御性契约）。"""
        start_request_tracking(user_id=1, endpoint="/chat")

        class _Boom:
            @property
            def usage_metadata(self):
                raise RuntimeError("boom")

        record_model_response(_Boom())
        assert get_current_usage().llm_call_count == 0


# ═══════════════════════════════════════════════════════════════
# B. ContextVar 并发语义（子Agent 聚合契约）
# ═══════════════════════════════════════════════════════════════

class TestContextVarConcurrency:

    def test_task_created_after_tracking_aggregates(self):
        """start_request_tracking 之后创建的 Task（模拟 LangGraph 子Agent Task）
        拷贝上下文后，对同一可变 ctx 的累加对父协程可见。"""

        async def scenario():
            ctx = start_request_tracking(user_id=1, endpoint="/chat/stream")

            async def subagent_call(p, c):
                record_model_response(_deepseek_response(prompt=p, completion=c))

            await asyncio.gather(
                subagent_call(1000, 100),
                subagent_call(500, 50),
                subagent_call(200, 20),
            )
            return ctx

        ctx = _run_async(scenario())
        assert ctx.prompt_tokens == 1700
        assert ctx.completion_tokens == 170
        assert ctx.llm_call_count == 3

    def test_task_created_before_tracking_is_isolated(self):
        """start_request_tracking 之前创建的 Task 上下文里 ctx=None，
        其用量被静默丢弃 —— 印证「必须在 agent 调用前启动追踪」的设计约束。"""

        async def scenario():
            async def early_bird():
                record_model_response(_deepseek_response(prompt=999, completion=99))

            task = asyncio.create_task(early_bird())  # 先建 Task（ctx 仍为 None）
            await asyncio.sleep(0)                    # 让 Task 启动并完成记录
            ctx = start_request_tracking(user_id=1, endpoint="/chat")
            await task
            return ctx

        ctx = _run_async(scenario())
        assert ctx.prompt_tokens == 0
        assert ctx.llm_call_count == 0

    def test_request_id_unique_per_context(self):
        c1 = start_request_tracking()
        ut._current_usage.set(None)
        c2 = start_request_tracking()
        assert c1.request_id != c2.request_id

    def test_restart_tracking_replaces_context(self):
        start_request_tracking(user_id=1, endpoint="/a")
        record_model_response(_deepseek_response(prompt=100, completion=10))
        ctx2 = start_request_tracking(user_id=2, endpoint="/b")
        assert get_current_usage() is ctx2
        assert ctx2.endpoint == "/b"
        assert snapshot_usage(ctx2)["prompt_tokens"] == 0  # 不受上一个请求污染

    def test_tenant_and_metadata_stored(self):
        ctx = start_request_tracking(
            user_id=42, username="alice", endpoint="/api/approve",
            model="m", thread_id="t-1", intent="hitl_resume", tenant_id="tenant-x",
        )
        assert (ctx.user_id, ctx.username, ctx.endpoint) == (42, "alice", "/api/approve")
        assert (ctx.thread_id, ctx.intent, ctx.tenant_id) == ("t-1", "hitl_resume", "tenant-x")

    def test_snapshot_empty_context_returns_empty_dict(self):
        assert snapshot_usage(None) == {}

    def test_multiple_models_accumulated(self):
        start_request_tracking(endpoint="/chat")
        record_model_response(_deepseek_response(model="deepseek-v4-flash"))
        record_model_response(_deepseek_response(model="deepseek-reasoner"))
        ctx = get_current_usage()
        assert set(ctx.models_seen) == {"deepseek-v4-flash", "deepseek-reasoner"}


# ═══════════════════════════════════════════════════════════════
# C. 计价盲区
# ═══════════════════════════════════════════════════════════════

class TestPricingExtended:

    def test_longest_prefix_match(self, monkeypatch):
        """最长前缀优先：deepseek-v4-flash 应命中 deepseek-v4 而非 deepseek。"""
        rates_a = {"prompt_per_million": 1.0, "completion_per_million": 2.0,
                   "cache_hit_per_million": 0.1}
        rates_b = {"prompt_per_million": 4.0, "completion_per_million": 16.0,
                   "cache_hit_per_million": 0.4}
        monkeypatch.setattr(ut, "_pricing_cache", {
            "currency": "CNY",
            "default": {"prompt_per_million": 9.9, "completion_per_million": 9.9,
                        "cache_hit_per_million": 9.9},
            "models": {"deepseek": rates_a, "deepseek-v4": rates_b},
        })
        monkeypatch.setattr(ut, "_pricing_mtime", ut._PRICING_FILE.stat().st_mtime)

        entry, key = ut.get_model_pricing("deepseek-v4-flash")
        assert key == "deepseek-v4"
        assert entry is rates_b

        entry2, key2 = ut.get_model_pricing("deepseek-chat")
        assert key2 == "deepseek"
        assert entry2 is rates_a

    def test_empty_and_none_model_use_default(self, monkeypatch):
        monkeypatch.setattr(ut, "_pricing_cache", {
            "currency": "CNY",
            "default": {"prompt_per_million": 2.0, "completion_per_million": 8.0,
                        "cache_hit_per_million": 0.2},
            "models": {"deepseek": {"prompt_per_million": 1.0}},
        })
        monkeypatch.setattr(ut, "_pricing_mtime", ut._PRICING_FILE.stat().st_mtime)
        assert ut.get_model_pricing(None)[1] == "default"
        assert ut.get_model_pricing("")[1] == "default"

    def test_missing_pricing_file_falls_back_to_default(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ut, "_PRICING_FILE", tmp_path / "not_exist.json")
        monkeypatch.setattr(ut, "_pricing_cache", None)
        monkeypatch.setattr(ut, "_pricing_mtime", None)
        pricing = load_pricing()
        assert pricing["currency"] == "CNY"
        assert pricing["default"]["prompt_per_million"] == 2.0
        assert pricing.get("models", {}) == {}

    def test_corrupt_json_falls_back_to_default(self, monkeypatch, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{ not valid json !!!", encoding="utf-8")
        monkeypatch.setattr(ut, "_PRICING_FILE", bad)
        monkeypatch.setattr(ut, "_pricing_cache", None)
        monkeypatch.setattr(ut, "_pricing_mtime", None)
        pricing = load_pricing()
        assert pricing["default"]["completion_per_million"] == 8.0

    def test_pricing_node_missing_uses_default(self, monkeypatch, tmp_path):
        """配置文件存在但没有 pricing 节 → 兜底单价。"""
        f = tmp_path / "conf.json"
        f.write_text(json.dumps({"llm": {"model": "x"}}), encoding="utf-8")
        monkeypatch.setattr(ut, "_PRICING_FILE", f)
        monkeypatch.setattr(ut, "_pricing_cache", None)
        monkeypatch.setattr(ut, "_pricing_mtime", None)
        pricing = load_pricing()
        assert pricing.get("models", {}) == {}
        assert pricing["default"]["prompt_per_million"] == 2.0

    def test_mtime_change_triggers_reload(self, monkeypatch, tmp_path):
        """mtime 缓存失效 → 不带 force 也重新读文件（改价热生效）。"""
        f = tmp_path / "pricing.json"
        f.write_text(json.dumps({"pricing": {
            "currency": "USD", "default": {"prompt_per_million": 1.0,
                                           "completion_per_million": 1.0,
                                           "cache_hit_per_million": 0.5},
        }}), encoding="utf-8")
        monkeypatch.setattr(ut, "_PRICING_FILE", f)
        monkeypatch.setattr(ut, "_pricing_cache", None)
        monkeypatch.setattr(ut, "_pricing_mtime", None)

        first = load_pricing()
        assert first["currency"] == "USD"
        # 篡改 mtime 使缓存失效
        monkeypatch.setattr(ut, "_pricing_mtime", 0.0)
        f.write_text(json.dumps({"pricing": {
            "currency": "EUR", "default": {"prompt_per_million": 3.0},
        }}), encoding="utf-8")
        second = load_pricing()  # 不带 force
        assert second["currency"] == "EUR"
        assert second["default"]["prompt_per_million"] == 3.0

    def test_default_merged_with_partial_node(self, monkeypatch, tmp_path):
        """pricing.default 只给部分字段 → 与兜底单价合并。"""
        f = tmp_path / "p2.json"
        f.write_text(json.dumps({"pricing": {"default": {"prompt_per_million": 6.0}}}), encoding="utf-8")
        monkeypatch.setattr(ut, "_PRICING_FILE", f)
        monkeypatch.setattr(ut, "_pricing_cache", None)
        monkeypatch.setattr(ut, "_pricing_mtime", None)
        pricing = load_pricing()
        assert pricing["default"]["prompt_per_million"] == 6.0
        assert pricing["default"]["completion_per_million"] == 8.0  # 兜底补齐

    def test_calculate_cost_rounds_to_6_decimals(self):
        cost = calculate_cost(1, 1, 0)  # 1 token 按百万单价
        assert cost["prompt_cost"] == round(2.0 / 1_000_000, 6)
        for k in ("prompt_cost", "completion_cost", "cache_discount", "total_cost"):
            assert cost[k] == round(cost[k], 6)

    def test_calculate_cost_huge_tokens(self):
        cost = calculate_cost(
            prompt_tokens=10**12, completion_tokens=10**12, cache_hit_tokens=10**11)
        assert cost["total_cost"] == pytest.approx(
            9 * 10**11 * 2 / 1e6 + 10**11 * 0.2 / 1e6 + 10**12 * 8 / 1e6)

    def test_calculate_cost_rates_echoed(self):
        cost = calculate_cost(0, 0, 0, model="deepseek-v4-flash")
        assert cost["rates"]["prompt_per_million"] == 2.0
        assert cost["currency"] == "CNY"

    def test_cache_hit_greater_than_prompt_clamped(self):
        """hit > prompt 时钳制到 prompt → miss=0，不产生负费用。"""
        cost = calculate_cost(prompt_tokens=100, completion_tokens=0, cache_hit_tokens=999)
        assert cost["prompt_cost"] == pytest.approx(100 * 0.2 / 1e6)
        assert cost["total_cost"] >= 0


# ═══════════════════════════════════════════════════════════════
# D. 存储层查询：SQL / 参数 / 分页
# ═══════════════════════════════════════════════════════════════

class TestStoreQueries:

    def test_query_daily_sql_and_params(self, monkeypatch):
        conn, cursor = _make_mock_conn(rows=[{"stat_date": date(2026, 8, 1),
                                              "request_count": 3}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        rows = store.query_daily("2026-08-01", "2026-08-07")
        sql, params = cursor.execute.call_args.args
        assert "FROM llm_usage_daily" in sql
        assert "GROUP BY stat_date" in sql
        assert params == ("2026-08-01", "2026-08-07")
        assert rows[0]["stat_date"] == "2026-08-01"  # date → str

    def test_query_daily_user_filter(self, monkeypatch):
        conn, cursor = _make_mock_conn()
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        store.query_daily(date(2026, 8, 1), date(2026, 8, 2), user_id=42)
        _, params = cursor.execute.call_args.args
        assert params == (date(2026, 8, 1), date(2026, 8, 2), 42)
        assert "user_id = %s" in cursor.execute.call_args.args[0]

    def test_query_weekly_iso_week_sql(self, monkeypatch):
        conn, cursor = _make_mock_conn(rows=[{"period": "2026-W35", "request_count": 10}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        rows = store.query_weekly("2026-08-01", "2026-08-31")
        sql, _ = cursor.execute.call_args.args
        assert "YEARWEEK(stat_date,1)" in sql
        assert rows[0]["period"] == "2026-W35"

    def test_query_monthly_sql(self, monkeypatch):
        conn, cursor = _make_mock_conn(rows=[{"period": "2026-08"}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        rows = store.query_monthly("2026-01-01", "2026-12-31", user_id=7)
        sql, params = cursor.execute.call_args.args
        assert "DATE_FORMAT(stat_date" in sql
        assert params[-1] == 7
        assert rows[0]["period"] == "2026-08"

    @pytest.mark.parametrize("granularity,frag", [
        ("hour", "%H:00"),
        ("day", "DATE(created_at)"),
        ("week", "YEARWEEK(created_at,1)"),
        ("month", "'%%Y-%%m'"),
    ])
    def test_query_custom_granularities(self, monkeypatch, granularity, frag):
        conn, cursor = _make_mock_conn(rows=[{"period": "p"}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        rows = store.query_custom(datetime(2026, 8, 1), datetime(2026, 8, 2),
                                  granularity=granularity)
        sql = cursor.execute.call_args.args[0]
        assert "FROM llm_usage_log" in sql  # custom 走明细表
        assert frag in sql
        assert len(rows) == 1

    def test_query_custom_invalid_granularity(self):
        with pytest.raises(ValueError, match="granularity"):
            store.query_custom(datetime(2026, 8, 1), datetime(2026, 8, 2), granularity="year")

    def test_query_custom_half_open_interval(self, monkeypatch):
        """custom 窗口为左闭右开 [start, end)。"""
        conn, cursor = _make_mock_conn()
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        store.query_custom(datetime(2026, 8, 1, 10, 0, 0), datetime(2026, 8, 1, 11, 0, 0))
        sql, params = cursor.execute.call_args.args
        assert "created_at >= %s AND created_at < %s" in sql
        assert params[0] == datetime(2026, 8, 1, 10, 0, 0)
        assert params[1] == datetime(2026, 8, 1, 11, 0, 0)

    def test_query_requests_no_filters(self, monkeypatch):
        conn, cursor = _make_mock_conn(fetchone={"cnt": 0})
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        result = store.query_requests()
        count_sql = cursor.execute.call_args_list[0].args[0]
        data_sql, data_params = cursor.execute.call_args_list[1].args
        assert "WHERE" not in count_sql
        assert "ORDER BY created_at DESC" in data_sql
        assert data_params == (20, 0)  # LIMIT 20 OFFSET 0
        assert result["total"] == 0
        assert result["total_pages"] == 0
        assert result["data"] == []

    def test_query_requests_all_filters_and_pagination(self, monkeypatch):
        conn, cursor = _make_mock_conn(
            fetchone={"cnt": 41},
            rows=[{"id": 1, "user_id": 7, "endpoint": "/chat", "status": "ok"}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        result = store.query_requests(
            user_id=7, endpoint="/chat", status="ok",
            start_dt="2026-08-01 00:00:00", end_dt="2026-08-02 00:00:00",
            page=3, page_size=20)
        count_sql, count_params = cursor.execute.call_args_list[0].args
        assert count_sql.count("%s") == 5  # user/endpoint/status/start/end
        assert count_params == (7, "/chat", "ok", "2026-08-01 00:00:00", "2026-08-02 00:00:00")
        data_params = cursor.execute.call_args_list[1].args[1]
        assert data_params[-2:] == (20, 40)  # LIMIT 20 OFFSET 40
        assert result["total"] == 41
        assert result["total_pages"] == 3
        assert result["page"] == 3

    def test_query_requests_page_and_size_clamped(self, monkeypatch):
        conn, cursor = _make_mock_conn(fetchone={"cnt": 1000})
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        store.query_requests(page=0, page_size=9999)  # → page=1, size=200
        data_params = cursor.execute.call_args_list[1].args[1]
        assert data_params[-2:] == (200, 0)

    def test_query_summary_sentinel_normalization(self, monkeypatch):
        """top_users 中 0 哨兵 → 匿名用户展示（user_id=None + 匿名用户）。"""
        conn, cursor = _make_mock_conn(
            fetchone={"request_count": 5, "prompt_tokens": 100},
            rows=[{"user_id": 0, "username": "x", "total_tokens": 60},
                  {"user_id": 42, "username": "alice", "total_tokens": 40}])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        result = store.query_summary("2026-08-01", "2026-08-31", top=10)
        assert result["totals"]["prompt_tokens"] == 100
        assert result["top_users"][0]["user_id"] is None
        assert result["top_users"][0]["username"] == "匿名用户"
        assert result["top_users"][1]["user_id"] == 42

    def test_query_summary_user_filter_params(self, monkeypatch):
        conn, cursor = _make_mock_conn(fetchone={}, rows=[])
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        store.query_summary("2026-08-01", "2026-08-02", user_id=7)
        totals_params = cursor.execute.call_args_list[0].args[1]
        top_params = cursor.execute.call_args_list[1].args[1]
        assert totals_params == ("2026-08-01", "2026-08-02", 7)
        assert "user_id = %s" in cursor.execute.call_args_list[0].args[0]
        # (哨兵, start, end, user过滤, LIMIT top)
        assert top_params == (ANONYMOUS_USER_ID, "2026-08-01", "2026-08-02", 7, 10)


# ═══════════════════════════════════════════════════════════════
# E. 对账重建 / 保留期清理 / 建表
# ═══════════════════════════════════════════════════════════════

class TestRebuildAndCleanup:

    def test_rebuild_daily_sql_and_window(self, monkeypatch):
        conn, cursor = _make_mock_conn(rowcount=4)
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        result = store.rebuild_daily("2026-08-20")  # str → date
        del_sql, del_params = cursor.execute.call_args_list[0].args
        ins_sql, ins_params = cursor.execute.call_args_list[1].args
        assert "DELETE FROM llm_usage_daily" in del_sql
        assert del_params == (date(2026, 8, 20),)
        assert "INSERT INTO llm_usage_daily" in ins_sql
        assert "FROM llm_usage_log" in ins_sql
        assert "GROUP BY DATE(created_at), COALESCE(user_id, %s)" in ins_sql
        # [哨兵, 匿名用户, 窗口起, 窗口止(次日0点), 哨兵]
        assert ins_params[0] == ANONYMOUS_USER_ID
        assert ins_params[1] == "匿名用户"
        assert ins_params[2] == datetime(2026, 8, 20, 0, 0, 0)
        assert ins_params[3] == datetime(2026, 8, 21, 0, 0, 0)
        assert ins_params[4] == ANONYMOUS_USER_ID
        assert result == {"success": True, "date": "2026-08-20", "rows": 4}
        assert conn.commit.called

    def test_rebuild_daily_db_failure(self, monkeypatch):
        monkeypatch.setattr(store, "_get_conn", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
        result = store.rebuild_daily(date(2026, 8, 20))
        assert result["success"] is False
        assert "db down" in result["error"]

    def test_cleanup_old_logs_cutoff_math(self, monkeypatch):
        conn, cursor = _make_mock_conn(rowcount=123)
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        result = store.cleanup_old_logs(7)
        sql, params = cursor.execute.call_args.args
        assert sql.startswith("DELETE FROM llm_usage_log")
        expected_cutoff = datetime.combine(date.today() - timedelta(days=7),
                                           datetime.min.time())
        assert params == (expected_cutoff,)
        assert result == {"success": True, "cutoff": str(expected_cutoff), "deleted": 123}

    def test_cleanup_old_logs_failure(self, monkeypatch):
        def _boom():
            raise RuntimeError("no db")
        monkeypatch.setattr(store, "_get_conn", _boom)
        result = store.cleanup_old_logs(7)
        assert result["success"] is False

    def test_init_usage_tables_success(self, monkeypatch):
        conn, cursor = _make_mock_conn()
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        assert store.init_usage_tables() is True
        assert cursor.execute.call_count == 2
        assert "CREATE TABLE IF NOT EXISTS llm_usage_log" in cursor.execute.call_args_list[0].args[0]
        assert "CREATE TABLE IF NOT EXISTS llm_usage_daily" in cursor.execute.call_args_list[1].args[0]

    def test_init_usage_tables_db_not_ready(self, monkeypatch):
        monkeypatch.setattr(store, "_get_conn", lambda: (_ for _ in ()).throw(ConnectionError("not ready")))
        assert store.init_usage_tables() is False


# ═══════════════════════════════════════════════════════════════
# F. 写入边界
# ═══════════════════════════════════════════════════════════════

class TestSaveUsageRecordExtended:

    def _patch_conn(self, monkeypatch, **kw):
        conn, cursor = _make_mock_conn(**kw)
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        return conn, cursor

    def test_minimal_record_defaults(self, monkeypatch):
        """仅 endpoint 的最小记录：endpoint 缺省/截断、数值归零、状态 ok。"""
        conn, cursor = self._patch_conn(monkeypatch)
        assert store.save_usage_record({}) is True
        sql, params = cursor.execute.call_args_list[0].args
        assert "INSERT INTO llm_usage_log" in sql
        assert params[3] == "unknown"      # endpoint 默认
        assert params[7:13] == (0, 0, 0, 0, 0, 0)  # 计数字段归零
        assert params[13] == "ok"          # status 默认
        assert params[14] is None          # error_msg 默认
        assert params[15] == 0             # elapsed 默认

    def test_username_truncated_to_64(self, monkeypatch):
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"user_id": 1, "username": "u" * 100, "endpoint": "/chat"})
        assert cursor.execute.call_args_list[0].args[1][2] == "u" * 64

    def test_error_msg_truncated_to_512(self, monkeypatch):
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"endpoint": "/chat", "status": "error",
                                 "error_msg": "e" * 1000})
        assert len(cursor.execute.call_args_list[0].args[1][14]) == 512

    def test_endpoint_truncated_to_64(self, monkeypatch):
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"endpoint": "x" * 100})
        assert cursor.execute.call_args_list[0].args[1][3] == "x" * 64

    def test_named_user_empty_username_stays_null(self, monkeypatch):
        """命名用户 username 为空 → 日聚合 username=None（不误标为匿名用户）。"""
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"user_id": 42, "username": None, "endpoint": "/chat"})
        daily_params = cursor.execute.call_args_list[1].args[1]
        assert daily_params[1] == 42
        assert daily_params[2] is None

    def test_stat_date_override(self, monkeypatch):
        """补录历史日期：record.stat_date 优先于 today()。"""
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"user_id": 1, "endpoint": "/chat",
                                 "stat_date": date(2026, 1, 15)})
        daily_params = cursor.execute.call_args_list[1].args[1]
        assert daily_params[0] == date(2026, 1, 15)

    def test_daily_upsert_partial_status_counts(self, monkeypatch):
        """status=partial（非 ok）→ 计入 error_count 列。"""
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"user_id": 1, "endpoint": "/chat", "status": "partial"})
        daily_params = cursor.execute.call_args_list[1].args[1]
        # VALUES(...,request_count=1, success, error, ...)
        assert daily_params[3] == 0  # success_count
        assert daily_params[4] == 1  # error_count

    def test_duplicate_request_id_upsert_sql(self, monkeypatch):
        """request_id 唯一键冲突 → 增量累加而非报错。"""
        _, cursor = self._patch_conn(monkeypatch)
        store.save_usage_record({"request_id": "dup-1", "endpoint": "/chat",
                                 "prompt_tokens": 10})
        sql = cursor.execute.call_args_list[0].args[0]
        assert "ON DUPLICATE KEY UPDATE" in sql
        assert "prompt_tokens    = prompt_tokens    + VALUES(prompt_tokens)" in sql


# ═══════════════════════════════════════════════════════════════
# G. 配额盲区
# ═══════════════════════════════════════════════════════════════

class TestQuotaManagerExtended:

    def test_daily_reset_after_crossing_midnight(self):
        m = QuotaManager()
        m.set_limits("t", QuotaLimits(max_daily_api_calls=1))
        m.check_api_call("t")
        with pytest.raises(QuotaExceededError):
            m.check_api_call("t")
        # 回拨 last_reset_time 到昨天 → 触发跨天重置
        m._usage["t"].last_reset_time = time.time() - 86400 * 2
        assert m.get_usage("t").daily_api_calls == 0
        m.check_api_call("t")  # 重置后不再超限
        assert m.get_usage("t").daily_api_calls == 1

    def test_tokens_exactly_at_limit_allowed(self):
        """恰好用到上限（不超出）→ 放行；再 +1 才拒绝。"""
        m = QuotaManager()
        m.set_limits("t", QuotaLimits(max_daily_tokens=100))
        m.check_tokens("t", 100)
        assert m.get_usage("t").daily_tokens == 100
        with pytest.raises(QuotaExceededError):
            m.check_tokens("t", 1)

    def test_sql_query_row_limit(self):
        m = QuotaManager()
        m.set_limits("t", QuotaLimits(max_sql_rows_per_query=1000))
        with pytest.raises(QuotaExceededError, match="行数"):
            m.check_sql_query("t", row_count=2000)
        assert m.get_usage("t").daily_sql_queries == 0  # 被拒的不计数
        m.check_sql_query("t", row_count=100)
        assert m.get_usage("t").daily_sql_queries == 1

    def test_concurrent_slots(self):
        m = QuotaManager()
        m.set_limits("t", QuotaLimits(max_concurrent_requests=2))
        assert m.check_concurrent("t") == 1
        assert m.check_concurrent("t") == 2
        with pytest.raises(QuotaExceededError, match="并发"):
            m.check_concurrent("t")
        m.release_concurrent("t")
        assert m.check_concurrent("t") == 2
        # 释放不跌破 0
        m.release_concurrent("t"); m.release_concurrent("t"); m.release_concurrent("t")
        assert m.get_usage("t").concurrent_requests == 0

    def test_get_all_tenant_usage_shape(self):
        m = QuotaManager()
        m.set_limits("ta", QuotaLimits(max_daily_api_calls=5))
        m.check_api_call("ta")
        overview = m.get_all_tenant_usage()
        assert overview["ta"]["daily_api_calls"] == "1/5"
        assert "last_reset" in overview["ta"]

    def test_exceeded_error_attributes(self):
        m = QuotaManager()
        m.set_limits("t", QuotaLimits(max_daily_tokens=10))
        with pytest.raises(QuotaExceededError) as ei:
            m.check_tokens("t", 50)
        assert ei.value.dimension == "每日 Token 消耗"
        assert ei.value.tenant_id == "t"
        assert ei.value.current == 50 and ei.value.limit_val == 10

    def test_singleton_identity(self):
        assert get_quota_manager() is get_quota_manager()


# ═══════════════════════════════════════════════════════════════
# H. 调度器
# ═══════════════════════════════════════════════════════════════

class _FakeAsyncIOScheduler:
    """记录最近创建的实例（被测代码会自行 new AsyncIOScheduler()）。"""

    last: "_FakeAsyncIOScheduler | None" = None

    def __init__(self):
        self.jobs = []
        self.started = False
        self.shutdown_called = False
        _FakeAsyncIOScheduler.last = self

    def add_job(self, fn, trigger=None, **kwargs):
        self.jobs.append({"fn": fn, "trigger": trigger, **kwargs})

    def start(self):
        self.started = True

    def shutdown(self, wait=True):
        self.shutdown_called = True


def _install_fake_apscheduler(monkeypatch):
    fake_aps = types.ModuleType("apscheduler")
    fake_sched_pkg = types.ModuleType("apscheduler.schedulers")
    fake_aio = types.ModuleType("apscheduler.schedulers.asyncio")
    fake_aio.AsyncIOScheduler = _FakeAsyncIOScheduler
    fake_sched_pkg.asyncio = fake_aio
    fake_aps.schedulers = fake_sched_pkg
    monkeypatch.setitem(sys.modules, "apscheduler", fake_aps)
    monkeypatch.setitem(sys.modules, "apscheduler.schedulers", fake_sched_pkg)
    monkeypatch.setitem(sys.modules, "apscheduler.schedulers.asyncio", fake_aio)
    return _FakeAsyncIOScheduler


class TestUsageStatsScheduler:

    @pytest.fixture(autouse=True)
    def _reset_scheduler_global(self, monkeypatch):
        import tools.usage_stats_scheduler as sched
        monkeypatch.setattr(sched, "_scheduler", None)
        self.sched = sched

    def test_coerce_stat_date(self):
        f = self.sched._coerce_stat_date
        assert f(None) == date.today() - timedelta(days=1)
        assert f("2026-08-20") == date(2026, 8, 20)
        assert f(date(2026, 8, 19)) == date(2026, 8, 19)

    def test_env_gate_off(self, monkeypatch):
        monkeypatch.delenv("USAGE_STATS_SCHEDULER_ENABLED", raising=False)
        assert self.sched.start_usage_stats_scheduler() is False

    def test_start_registers_rebuild_job(self, monkeypatch):
        monkeypatch.setenv("USAGE_STATS_SCHEDULER_ENABLED", "1")
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "0")
        _install_fake_apscheduler(monkeypatch)
        assert self.sched.start_usage_stats_scheduler() is True
        fake = _FakeAsyncIOScheduler.last
        assert fake is not None and fake.started is True
        ids = [j["id"] for j in fake.jobs]
        assert ids == ["usage_rebuild_daily"]
        job = fake.jobs[0]
        assert job["trigger"] == "cron" and job["hour"] == 0 and job["minute"] == 30
        # 幂等：重复启动不新建调度器
        assert self.sched.start_usage_stats_scheduler() is True
        assert self.sched._scheduler is fake
        assert _FakeAsyncIOScheduler.last is fake

    def test_start_with_retention_adds_cleanup_job(self, monkeypatch):
        monkeypatch.setenv("USAGE_STATS_SCHEDULER_ENABLED", "1")
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "90")
        _install_fake_apscheduler(monkeypatch)
        assert self.sched.start_usage_stats_scheduler() is True
        fake = _FakeAsyncIOScheduler.last
        ids = [j["id"] for j in fake.jobs]
        assert ids == ["usage_rebuild_daily", "usage_cleanup_logs"]
        assert fake.jobs[1]["hour"] == 3 and fake.jobs[1]["minute"] == 10

    def test_start_without_apscheduler(self, monkeypatch):
        monkeypatch.setenv("USAGE_STATS_SCHEDULER_ENABLED", "1")
        monkeypatch.setitem(sys.modules, "apscheduler.schedulers.asyncio", None)
        assert self.sched.start_usage_stats_scheduler() is False

    def test_stop(self, monkeypatch):
        monkeypatch.setenv("USAGE_STATS_SCHEDULER_ENABLED", "1")
        _install_fake_apscheduler(monkeypatch)
        self.sched.start_usage_stats_scheduler()
        fake = self.sched._scheduler
        self.sched.stop_usage_stats_scheduler()
        assert fake.shutdown_called is True
        assert self.sched._scheduler is None
        self.sched.stop_usage_stats_scheduler()  # 再停不报错

    def test_job_rebuild_daily_dispatch(self, monkeypatch):
        calls = {}

        def fake_rebuild(d):
            calls["d"] = d
            return {"success": True, "rows": 5}

        monkeypatch.setattr(store, "rebuild_daily", fake_rebuild)
        result = self.sched._job_rebuild_daily("2026-08-20")
        assert calls["d"] == date(2026, 8, 20)
        assert result == {"task": "rebuild_daily", "stat_date": "2026-08-20",
                          "success": True, "rows": 5}

    def test_job_rebuild_daily_failure_dict(self, monkeypatch):
        monkeypatch.setattr(store, "rebuild_daily",
                            lambda d: {"success": False, "error": "boom"})
        result = self.sched._job_rebuild_daily()
        assert result["task"] == "rebuild_daily"
        assert result["stat_date"] == str(date.today() - timedelta(days=1))
        assert result["success"] is False

    def test_job_rebuild_daily_exception(self, monkeypatch):
        def _boom(d):
            raise RuntimeError("x")
        monkeypatch.setattr(store, "rebuild_daily", _boom)
        result = self.sched._job_rebuild_daily("2026-08-20")
        assert result["task"] == "rebuild_daily"
        assert "x" in result["error"]

    def test_job_cleanup_disabled(self, monkeypatch):
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "0")
        result = self.sched._job_cleanup_logs()
        assert result["deleted"] == 0 and result["retention_days"] == 0

    def test_job_cleanup_dispatch(self, monkeypatch):
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "30")
        monkeypatch.setattr(store, "cleanup_old_logs", lambda days: 7)
        result = self.sched._job_cleanup_logs()
        assert result == {"task": "cleanup_logs", "deleted": 7, "retention_days": 30}

    def test_job_cleanup_invalid_env_treated_zero(self, monkeypatch):
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "not-a-number")
        assert self.sched._job_cleanup_logs()["deleted"] == 0

    def test_job_cleanup_exception(self, monkeypatch):
        monkeypatch.setenv("USAGE_LOG_RETENTION_DAYS", "30")
        def _boom(days):
            raise RuntimeError("db gone")
        monkeypatch.setattr(store, "cleanup_old_logs", _boom)
        result = self.sched._job_cleanup_logs()
        assert "db gone" in result["error"]

    def test_run_once_dispatch(self, monkeypatch):
        monkeypatch.setattr(store, "rebuild_daily", lambda d: {"success": True, "rows": 1})
        assert self.sched.run_once("rebuild", "2026-08-01")["success"] is True
        with pytest.raises(ValueError, match="未知任务"):
            self.sched.run_once("nope")


# ═══════════════════════════════════════════════════════════════
# I. server 集成（重导入，模块级 fixture 只导一次）
# ═══════════════════════════════════════════════════════════════

def _make_conn_any(*args, **kwargs):
    conn, _ = _make_mock_conn()
    return conn


@pytest.fixture(scope="module")
def server_mod():
    """导入 server 模块一次（重），整个模块复用。

    server 模块级 DB 初始化会向 pymysql.connect 传 kwargs，conftest 的
    全局 mock 不接受 kwargs → 导入期间换成接受任意参数的 mock。
    各 init 函数均有"数据库未就绪静默失败"保护，导入是安全的。
    """
    import pymysql
    with patch.object(pymysql, "connect", side_effect=_make_conn_any):
        import server  # noqa: F401
    return server


@pytest.fixture()
def client(server_mod):
    from fastapi.testclient import TestClient
    return TestClient(server_mod.app)


@pytest.fixture()
def captured_records(server_mod, monkeypatch):
    """拦截 _save_usage_record，捕获落库记录。"""
    saved = []

    def _capture(rec):
        saved.append(rec)
        return True

    monkeypatch.setattr(server_mod, "_save_usage_record", _capture)
    return saved


@pytest.fixture()
def fake_usage_snapshot(server_mod, monkeypatch):
    usage = {"request_id": "req-it-001", "prompt_tokens": 500, "completion_tokens": 120,
             "total_tokens": 620, "cache_hit_tokens": 200, "cache_miss_tokens": 300,
             "llm_call_count": 2}
    monkeypatch.setattr(server_mod, "snapshot_usage", lambda ctx=None: dict(usage))
    return usage


class FakeAgent:
    """替身 Agent：astream_events / ainvoke / get_state 全可编程。"""

    def __init__(self, events=None, messages=None, error=None):
        self._events = events or []
        self._messages = messages or []
        self._error = error
        self.calls = {"astream": 0, "ainvoke": 0, "get_state": 0}

    def astream_events(self, inputs, config=None, version=None):
        async def _gen():
            self.calls["astream"] += 1
            if self._error:
                raise self._error
            for e in self._events:
                yield e
        return _gen()

    async def ainvoke(self, inputs, config=None):
        self.calls["ainvoke"] += 1
        return {"messages": self._messages}

    def get_state(self, config):
        self.calls["get_state"] += 1
        return SimpleNamespace(tasks=[])


def _raise_quota_exceeded(tenant_id):
    raise QuotaExceededError("每日 API 调用次数", 10001, 10000, tenant_id or "t")


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


class TestServerHelpers:
    """_finalize_usage_tracking / _check_quota_or_raise 单元级验证。"""

    def test_check_quota_none_tenant_skips_manager(self, server_mod, monkeypatch):
        def _unexpected():
            raise AssertionError("匿名请求不应触发配额管理器")
        monkeypatch.setattr(server_mod, "get_quota_manager", _unexpected)
        server_mod._check_quota_or_raise(None)  # 不抛即通过

    def test_check_quota_calls_manager(self, server_mod, monkeypatch):
        calls = []
        fake_qm = SimpleNamespace(check_api_call=lambda t: calls.append(t))
        monkeypatch.setattr(server_mod, "get_quota_manager", lambda: fake_qm)
        server_mod._check_quota_or_raise("tenant-a")
        assert calls == ["tenant-a"]

    def test_check_quota_propagates_exceeded(self, server_mod, monkeypatch):
        fake_qm = SimpleNamespace(
            check_api_call=lambda t: _raise_quota_exceeded(t))
        monkeypatch.setattr(server_mod, "get_quota_manager", lambda: fake_qm)
        with pytest.raises(QuotaExceededError):
            server_mod._check_quota_or_raise("tenant-b")

    def test_finalize_none_ctx_returns_none(self, server_mod, captured_records):
        result = _run_async(server_mod._finalize_usage_tracking(None))
        assert result is None
        assert captured_records == []

    def test_finalize_saves_record_and_returns_usage(self, server_mod, captured_records):
        ctx = start_request_tracking(user_id=7, username="u7", endpoint="/chat",
                                     model="deepseek-v4-flash", tenant_id=None)
        record_model_response(_deepseek_response(prompt=100, completion=20, hit=30))
        result = _run_async(server_mod._finalize_usage_tracking(ctx))
        assert result["prompt_tokens"] == 100
        assert len(captured_records) == 1
        rec = captured_records[0]
        assert rec["user_id"] == 7 and rec["endpoint"] == "/chat"
        assert rec["status"] == "ok" and rec["error_msg"] is None
        assert rec["elapsed_ms"] >= 0 and isinstance(rec["elapsed_ms"], int)
        assert rec["request_id"] == result["request_id"]

    def test_finalize_overrides_status_and_metadata(self, server_mod, captured_records):
        ctx = start_request_tracking(user_id=1, endpoint="/chat/stream",
                                     thread_id="t-old", intent="old")
        record_model_response(_deepseek_response(prompt=10, completion=5))
        _run_async(server_mod._finalize_usage_tracking(
            ctx, status="error", error_msg="boom", elapsed_ms=123.4,
            thread_id="t-new", intent="new-intent"))
        rec = captured_records[0]
        assert rec["status"] == "error" and rec["error_msg"] == "boom"
        assert rec["thread_id"] == "t-new" and rec["intent"] == "new-intent"
        assert rec["elapsed_ms"] == 123  # 取整

    def test_finalize_quota_exceeded_only_warns(self, server_mod, monkeypatch,
                                                captured_records):
        """事后 token 入账超限 → 只告警不拦截，记录照常落库。"""
        ctx = start_request_tracking(user_id=1, endpoint="/chat", tenant_id="tenant-q")
        record_model_response(_deepseek_response(prompt=100, completion=10))
        fake_qm = SimpleNamespace(
            check_tokens=lambda t, n: _raise_quota_exceeded(t))
        monkeypatch.setattr(server_mod, "get_quota_manager", lambda: fake_qm)
        result = _run_async(server_mod._finalize_usage_tracking(ctx))
        assert result is not None           # 不受配额影响
        assert len(captured_records) == 1   # 照常落库

    def test_finalize_quota_manager_error_swallowed(self, server_mod, monkeypatch,
                                                    captured_records):
        ctx = start_request_tracking(user_id=1, endpoint="/chat", tenant_id="t")
        record_model_response(_deepseek_response(prompt=10, completion=1))
        monkeypatch.setattr(server_mod, "get_quota_manager",
                            lambda: (_ for _ in ()).throw(RuntimeError("qm broken")))
        result = _run_async(server_mod._finalize_usage_tracking(ctx))
        assert result is not None
        assert captured_records

    def test_finalize_db_failure_never_raises(self, server_mod, monkeypatch):
        ctx = start_request_tracking(user_id=1, endpoint="/chat")
        record_model_response(_deepseek_response(prompt=10, completion=1))
        monkeypatch.setattr(server_mod, "_save_usage_record",
                            lambda rec: (_ for _ in ()).throw(RuntimeError("db down")))
        result = _run_async(server_mod._finalize_usage_tracking(ctx))
        assert result["total_tokens"] == 11  # 仍返回用量供响应体使用


class TestChatEndpointIntegration:
    """/chat 全路径：200 / 429 / 500。"""

    def _fake_agent_ok(self):
        from langchain_core.messages import AIMessage, HumanMessage
        stream_event = {"event": "on_chat_model_stream",
                        "name": "llm", "data": {"chunk": SimpleNamespace(content="答")}}
        return FakeAgent(
            events=[stream_event],
            messages=[HumanMessage(content="q"), AIMessage(content="集成测试回答")],
        )

    def test_chat_happy_path(self, server_mod, client, monkeypatch,
                             captured_records, fake_usage_snapshot):
        fake_agent = self._fake_agent_ok()
        monkeypatch.setattr(server_mod, "agent", fake_agent)
        r = client.post("/chat", json={"query": "设备OEE如何？"})
        assert r.status_code == 200
        body = r.json()
        assert body["answer"] == "集成测试回答"
        assert body["token_usage"] == fake_usage_snapshot  # 响应体携带真实聚合
        assert len(captured_records) == 1
        rec = captured_records[0]
        assert rec["endpoint"] == "/chat"
        assert rec["status"] == "ok"
        assert rec["total_tokens"] == 620
        assert rec["thread_id"] == body["thread_id"]
        assert rec["intent"] is not None

    def test_chat_error_path_saves_error_record(self, server_mod, client, monkeypatch,
                                                captured_records):
        monkeypatch.setattr(server_mod, "agent",
                            FakeAgent(error=RuntimeError("agent exploded")))
        r = client.post("/chat", json={"query": "hi"})
        assert r.status_code == 500
        assert "agent exploded" in r.json()["detail"]["error"]
        assert len(captured_records) == 1
        rec = captured_records[0]
        assert rec["status"] == "error"
        assert "agent exploded" in rec["error_msg"]

    def test_chat_quota_429(self, server_mod, client, monkeypatch, captured_records):
        monkeypatch.setattr(server_mod, "_check_quota_or_raise", _raise_quota_exceeded)
        r = client.post("/chat", json={"query": "hi"})
        assert r.status_code == 429
        detail = r.json()["detail"]
        assert detail["error"] == "quota_exceeded"
        assert "配额" in detail["message"]
        assert captured_records == []  # 入口拒绝，不产生用量


class TestChatStreamEndpointIntegration:
    """/chat/stream SSE 全路径。"""

    def test_stream_happy_path_sse(self, server_mod, client, monkeypatch,
                                   captured_records, fake_usage_snapshot):
        stream_event = {"event": "on_chat_model_stream", "name": "llm",
                        "data": {"chunk": SimpleNamespace(content="流式回答")}}
        monkeypatch.setattr(server_mod, "agent", FakeAgent(events=[stream_event]))
        r = client.post("/chat/stream", json={"query": "产能分析"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(r.text)
        types = [e["type"] for e in events]
        assert "status" in types and "token" in types
        assert "full_text" in types and "done" in types
        done = [e for e in events if e["type"] == "done"][0]
        assert done["token_usage"] == fake_usage_snapshot
        full = [e for e in events if e["type"] == "full_text"][0]
        assert "流式回答" in full["text"]
        assert len(captured_records) == 1
        assert captured_records[0]["endpoint"] == "/chat/stream"
        assert captured_records[0]["status"] == "ok"

    def test_stream_agent_error_saves_error_record(self, server_mod, client,
                                                   monkeypatch, captured_records):
        monkeypatch.setattr(server_mod, "agent",
                            FakeAgent(error=RuntimeError("stream boom")))
        r = client.post("/chat/stream", json={"query": "hi"})
        assert r.status_code == 200  # SSE 错误也走 HTTP 200
        events = _parse_sse(r.text)
        err = [e for e in events if e["type"] == "error"][0]
        assert "stream boom" in err["error"]
        assert captured_records[0]["status"] == "error"

    def test_stream_quota_error_event(self, server_mod, client, monkeypatch,
                                      captured_records):
        monkeypatch.setattr(server_mod, "_check_quota_or_raise", _raise_quota_exceeded)
        r = client.post("/chat/stream", json={"query": "hi"})
        assert r.status_code == 200  # SSE 语义：HTTP 200 + error 事件
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(r.text)
        assert len(events) == 1
        assert events[0]["type"] == "error"
        assert events[0]["error"] == "quota_exceeded"
        assert captured_records == []


class TestRecommendedQuestionsIntegration:

    def _fake_llm(self, content):
        msg = FakeAIMessage(
            content=content,
            usage_metadata={"input_tokens": 200, "output_tokens": 80,
                            "total_tokens": 280},
            response_metadata={"model_name": "deepseek-v4-flash", "token_usage": {
                "prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280,
                "prompt_cache_hit_tokens": 50, "prompt_cache_miss_tokens": 150}},
        )

        class _FakeLLM:
            async def ainvoke(self, messages):
                return msg
        return _FakeLLM()

    def test_recommend_happy_path(self, server_mod, client, monkeypatch,
                                  captured_records):
        monkeypatch.setattr(server_mod, "_llm_instance",
                            self._fake_llm('[{"question":"Q1","category":"c"},'
                                           '{"question":"Q2","category":"c"}]'))
        r = client.post("/recommended_questions",
                        json={"type": "capacity_analysis", "count": 2})
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert [q["question"] for q in body["questions"]] == ["Q1", "Q2"]
        assert len(captured_records) == 1
        rec = captured_records[0]
        assert rec["endpoint"] == "/recommended_questions"
        assert rec["status"] == "ok"
        assert rec["prompt_tokens"] == 200
        assert rec["cache_hit_tokens"] == 50
        assert rec["intent"].startswith("recommended_questions:")

    def test_recommend_alias_and_bad_type(self, server_mod, client, monkeypatch):
        monkeypatch.setattr(server_mod, "_llm_instance", self._fake_llm("[]"))
        r1 = client.post("/recommended_questions", json={"type": "oee", "count": 1})
        assert r1.status_code == 200  # 别名 oee → capacity_analysis
        r2 = client.post("/recommended_questions", json={"type": "nope", "count": 1})
        assert r2.status_code == 400

    def test_recommend_unparsable_llm_output(self, server_mod, client, monkeypatch,
                                             captured_records):
        monkeypatch.setattr(server_mod, "_llm_instance",
                            self._fake_llm("这不是 JSON"))
        r = client.post("/recommended_questions", json={"type": "oee", "count": 3})
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is False
        assert body["questions"] == []
        # 即使解析失败，已消耗的 token 也要计费
        assert captured_records[0]["prompt_tokens"] == 200

    def test_recommend_quota_429(self, server_mod, client, monkeypatch):
        monkeypatch.setattr(server_mod, "_check_quota_or_raise", _raise_quota_exceeded)
        r = client.post("/recommended_questions", json={"type": "oee", "count": 1})
        assert r.status_code == 429
        assert r.json()["detail"]["error"] == "quota_exceeded"


class TestApproveEndpointIntegration:

    def test_approve_invalid_decision_400(self, server_mod, client):
        r = client.post("/api/approve", json={"thread_id": "t1", "decision": "maybe"})
        assert r.status_code == 400

    def test_approve_quota_429(self, server_mod, client, monkeypatch):
        monkeypatch.setattr(server_mod, "_check_quota_or_raise", _raise_quota_exceeded)
        r = client.post("/api/approve", json={"thread_id": "t1", "decision": "approve"})
        assert r.status_code == 429
        assert r.json()["detail"]["error"] == "quota_exceeded"

    def test_approve_happy_path_sse(self, server_mod, client, monkeypatch,
                                    captured_records, fake_usage_snapshot):
        stream_event = {"event": "on_chat_model_stream", "name": "llm",
                        "data": {"chunk": SimpleNamespace(content="已执行")}}
        monkeypatch.setattr(server_mod, "agent", FakeAgent(events=[stream_event]))
        r = client.post("/api/approve",
                        json={"thread_id": "t-hitl", "decision": "approve"})
        assert r.status_code == 200
        events = _parse_sse(r.text)
        done = [e for e in events if e["type"] == "done"][0]
        assert done["decision"] == "approve"
        assert done["token_usage"] == fake_usage_snapshot
        assert captured_records[0]["endpoint"] == "/api/approve"
        assert captured_records[0]["intent"] == "hitl_resume"
        assert captured_records[0]["thread_id"] == "t-hitl"

    def test_approve_reject_with_reason(self, server_mod, client, monkeypatch,
                                        captured_records):
        monkeypatch.setattr(server_mod, "agent", FakeAgent(events=[]))
        r = client.post("/api/approve",
                        json={"thread_id": "t2", "decision": "reject", "reason": "风险太高"})
        assert r.status_code == 200
        events = _parse_sse(r.text)
        done = [e for e in events if e["type"] == "done"][0]
        assert done["decision"] == "reject"

    def test_approve_error_path_saves_error_record(self, server_mod, client,
                                                   monkeypatch, captured_records):
        monkeypatch.setattr(server_mod, "agent",
                            FakeAgent(error=RuntimeError("resume boom")))
        r = client.post("/api/approve", json={"thread_id": "t3", "decision": "approve"})
        assert r.status_code == 200
        events = _parse_sse(r.text)
        assert events[-1]["type"] == "error"
        assert captured_records[0]["status"] == "error"


# ═══════════════════════════════════════════════════════════════
# J. 路由扩展（轻量 app：weekly/monthly/边界/鉴权盲区）
# ═══════════════════════════════════════════════════════════════

def _make_app():
    from fastapi import FastAPI
    from routes.usage_routes import router
    app = FastAPI()
    app.include_router(router)
    return app


def _token(user_id=7, role="operator", tenant_id=None):
    from auth.jwt_handler import create_token
    payload = {"id": user_id, "username": f"user{user_id}", "role": role}
    if tenant_id:
        payload["tenant_id"] = tenant_id
    return create_token(payload)


@pytest.fixture()
def route_client():
    from fastapi.testclient import TestClient
    return TestClient(_make_app())


class TestUsageRoutesExtended:

    def test_all_protected_endpoints_401(self, route_client):
        paths = ["/api/usage/daily", "/api/usage/weekly", "/api/usage/monthly",
                 "/api/usage/custom?start=2026-08-01&end=2026-08-02",
                 "/api/usage/summary", "/api/usage/requests", "/api/usage/quota"]
        for p in paths:
            assert route_client.get(p).status_code == 401, p

    def test_expired_token_401(self, route_client):
        from auth.jwt_handler import create_token
        expired = create_token({"id": 7, "username": "u7", "role": "operator"},
                               expires_in_hours=-1)
        r = route_client.get("/api/usage/daily",
                             headers={"Authorization": f"Bearer {expired}"})
        assert r.status_code == 401

    def test_malformed_authorization_header_401(self, route_client):
        r = route_client.get("/api/usage/daily", headers={"Authorization": "Basic abc"})
        assert r.status_code == 401

    def test_weekly_nonadmin_forced_own(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_weekly",
                            lambda s, e, user_id=None: cap.update(u=user_id) or [])
        r = route_client.get("/api/usage/weekly?user_id=999",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 200
        assert cap["u"] == 7

    def test_monthly_admin_and_filter(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_monthly",
                            lambda s, e, user_id=None: cap.update(u=user_id) or [])
        r = route_client.get("/api/usage/monthly?user_id=42",
                             headers={"Authorization": f"Bearer {_token(1, 'admin')}"})
        assert r.status_code == 200
        assert cap["u"] == 42

    def test_weekly_default_range_8_weeks(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_weekly",
                            lambda s, e, user_id=None: cap.update(s=s, e=e) or [])
        route_client.get("/api/usage/weekly",
                         headers={"Authorization": f"Bearer {_token()}"})
        today = date.today()
        assert cap["e"] == today
        assert cap["s"] == today - timedelta(days=55)

    def test_daily_only_end_date_backfills_start(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_daily",
                            lambda s, e, user_id=None: cap.update(s=s, e=e) or [])
        route_client.get("/api/usage/daily?end_date=2026-08-01",
                         headers={"Authorization": f"Bearer {_token()}"})
        assert cap["e"] == date(2026, 8, 1)
        assert cap["s"] == date(2026, 8, 1) - timedelta(days=29)

    def test_daily_span_over_2yrs_400(self, route_client):
        r = route_client.get("/api/usage/daily?start_date=2020-01-01&end_date=2026-08-01",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 400

    def test_custom_equal_start_end_400(self, route_client):
        r = route_client.get(
            "/api/usage/custom?start=2026-08-01&end=2026-08-01&granularity=day",
            headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 400

    def test_custom_granularity_passthrough(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_custom",
                            lambda s, e, granularity="day", user_id=None:
                            cap.update(g=granularity, s=s, e=e) or [])
        r = route_client.get(
            "/api/usage/custom?start=2026-08-01 08:00:00&end=2026-08-01 20:00:00&granularity=hour",
            headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 200
        assert cap["g"] == "hour"
        assert cap["s"] == datetime(2026, 8, 1, 8, 0, 0)
        body = r.json()
        assert body["granularity"] == "hour"

    def test_custom_date_only_format_accepted(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        monkeypatch.setattr(ur, "query_custom", lambda *a, **k: [])
        r = route_client.get(
            "/api/usage/custom?start=2026-08-01&end=2026-08-05&granularity=week",
            headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 200

    def test_custom_bad_datetime_400(self, route_client):
        r = route_client.get(
            "/api/usage/custom?start=08/01/2026&end=2026-08-05&granularity=day",
            headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 400

    def test_requests_filters_passthrough(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}

        def fake_qr(**kwargs):
            cap.update(kwargs)
            return {"success": True, "data": [], "total": 0, "page": 2,
                    "page_size": 50, "total_pages": 0}

        monkeypatch.setattr(ur, "query_requests", fake_qr)
        r = route_client.get(
            "/api/usage/requests?endpoint=/chat&status=error"
            "&start=2026-08-01 00:00:00&end=2026-08-02 00:00:00&page=2&page_size=50",
            headers={"Authorization": f"Bearer {_token(user_id=7)}"})
        assert r.status_code == 200
        assert cap["endpoint"] == "/chat"
        assert cap["status"] == "error"
        assert cap["start_dt"] == datetime(2026, 8, 1, 0, 0, 0)
        assert cap["user_id"] == 7  # 非 admin 收敛为自己
        assert cap["page"] == 2 and cap["page_size"] == 50

    def test_requests_bad_status_422(self, route_client):
        r = route_client.get("/api/usage/requests?status=weird",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 422

    def test_requests_page_size_over_cap_422(self, route_client):
        r = route_client.get("/api/usage/requests?page_size=201",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 422

    def test_requests_page_zero_422(self, route_client):
        r = route_client.get("/api/usage/requests?page=0",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 422

    def test_requests_start_after_end_400(self, route_client):
        r = route_client.get(
            "/api/usage/requests?start=2026-08-02&end=2026-08-01",
            headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 400

    def test_requests_anonymous_row_normalized(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        monkeypatch.setattr(ur, "query_requests", lambda **kwargs: {
            "success": True, "total": 1, "page": 1, "page_size": 20, "total_pages": 1,
            "data": [{"id": 1, "user_id": 0, "username": "x", "endpoint": "/chat",
                      "model": "deepseek-v4-flash", "prompt_tokens": 10,
                      "completion_tokens": 2, "cache_hit_tokens": 0, "status": "ok"}]})
        r = route_client.get("/api/usage/requests",
                             headers={"Authorization": f"Bearer {_token()}"})
        row = r.json()["data"][0]
        assert row["username"] == "匿名用户"
        assert row["is_anonymous"] is True

    def test_summary_top_bounds_422(self, route_client):
        r = route_client.get("/api/usage/summary?top=0",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 422
        r2 = route_client.get("/api/usage/summary?top=101",
                              headers={"Authorization": f"Bearer {_token()}"})
        assert r2.status_code == 422

    def test_summary_nonadmin_forced_own(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_summary",
                            lambda s, e, top=10, user_id=None:
                            cap.update(u=user_id) or {"totals": {}, "top_users": []})
        route_client.get("/api/usage/summary",
                         headers={"Authorization": f"Bearer {_token()}"})
        assert cap["u"] == 7

    def test_summary_admin_sees_all(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        cap = {}
        monkeypatch.setattr(ur, "query_summary",
                            lambda s, e, top=10, user_id=None:
                            cap.update(u=user_id) or {"totals": {}, "top_users": []})
        route_client.get("/api/usage/summary",
                         headers={"Authorization": f"Bearer {_token(1, 'admin')}"})
        assert cap["u"] is None

    def test_quota_tenant_from_token(self, route_client):
        r = route_client.get("/api/usage/quota",
                             headers={"Authorization": f"Bearer {_token(tenant_id='tenant-qa')}"})
        assert r.status_code == 200
        assert r.json()["data"]["tenant_id"] == "tenant-qa"

    def test_quota_default_tenant_when_missing(self, route_client):
        r = route_client.get("/api/usage/quota",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.json()["data"]["tenant_id"] == "default"

    def test_query_exception_wrapped_500(self, route_client, monkeypatch):
        import routes.usage_routes as ur
        monkeypatch.setattr(ur, "query_daily",
                            lambda s, e, user_id=None: (_ for _ in ()).throw(RuntimeError("sql bad")))
        r = route_client.get("/api/usage/daily",
                             headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 500
        assert "用量查询失败" in r.json()["detail"]

    def test_pricing_endpoint_shape(self, route_client):
        body = route_client.get("/api/usage/pricing").json()["data"]
        assert body["default"]["prompt_per_million"] > 0
        assert body["default"]["completion_per_million"] > 0
        assert body["default"]["cache_hit_per_million"] > 0
