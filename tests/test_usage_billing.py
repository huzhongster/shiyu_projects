#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 用量统计与计费 — 单元测试
==============================
覆盖：
  1. core/usage_tracker.py   usage 提取 / ContextVar 聚合 / 中间件 / 计价
  2. core/usage_store.py     明细+日聚合双写 SQL（mock 连接） / 匿名哨兵
  3. core/quota_manager.py   配额超限异常路径（429 的底层机制）
  4. routes/usage_routes.py  鉴权收敛（401 / 非 admin 限定自己 / admin 全量）

不依赖真实 MySQL / LLM（conftest 已全局 mock pymysql.connect）。

运行：
    cd <项目根>
    python -m pytest tests/test_usage_billing.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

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
from core.usage_store import ANONYMOUS_USER_ID, save_usage_record  # noqa: E402


# ============================================================
# 测试辅助：伪造模型响应
# ============================================================

class FakeAIMessage:
    """最小化的 AIMessage 替身：只带 usage 元数据属性。"""

    def __init__(self, usage_metadata=None, response_metadata=None, model=None):
        self.usage_metadata = usage_metadata
        self.response_metadata = response_metadata
        self.model = model
        self.content = "ok"


def _deepseek_response(prompt=1000, completion=200, hit=600, miss=None, model="deepseek-v4-flash"):
    """构造 DeepSeek 风格响应（response_metadata.token_usage 含缓存细分）。

    miss 缺省按 prompt - hit 推算（与真实 API 行为一致）。
    """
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
    from core import usage_tracker as _ut
    _ut._current_usage.set(None)


# ============================================================
# 1) usage 提取
# ============================================================

class TestExtractUsage:

    def test_from_usage_metadata_only(self):
        msg = FakeAIMessage(usage_metadata={
            "input_tokens": 100, "output_tokens": 50,
            "total_tokens": 150,
        })
        u = _extract_usage(msg)
        assert u == {"prompt": 100, "completion": 50, "total": 150,
                     "cache_hit": 0, "cache_miss": 100}

    def test_cached_tokens_from_details(self):
        msg = FakeAIMessage(usage_metadata={
            "input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
            "input_token_details": {"cached_tokens": 700},
        })
        u = _extract_usage(msg)
        assert u["cache_hit"] == 700
        assert u["cache_miss"] == 300  # 推算：输入 - 命中

    def test_deepseek_cache_fields_preferred(self):
        msg = _deepseek_response(prompt=1000, completion=200, hit=600, miss=400)
        u = _extract_usage(msg)
        assert u["prompt"] == 1000
        assert u["completion"] == 200
        assert u["cache_hit"] == 600
        assert u["cache_miss"] == 400

    def test_none_response_returns_none(self):
        assert _extract_usage(None) is None

    def test_no_usage_returns_none(self):
        assert _extract_usage(FakeAIMessage()) is None

    def test_never_raises_on_garbage(self):
        # 防御性：奇怪对象也不能抛异常
        assert _extract_usage(SimpleNamespace(usage_metadata="junk")) is None


# ============================================================
# 2) 请求级聚合（ContextVar）
# ============================================================

class TestRequestAccumulation:

    def test_start_sets_current(self):
        ctx = start_request_tracking(user_id=7, username="u7", endpoint="/chat")
        assert get_current_usage() is ctx
        assert ctx.endpoint == "/chat"
        assert ctx.prompt_tokens == 0

    def test_accumulate_across_calls(self):
        start_request_tracking(user_id=7, endpoint="/chat")
        record_model_response(_deepseek_response(prompt=1000, completion=200, hit=600))
        record_model_response(_deepseek_response(prompt=500, completion=100, hit=0))
        ctx = get_current_usage()
        assert ctx.prompt_tokens == 1500
        assert ctx.completion_tokens == 300
        assert ctx.total_tokens == 1800
        assert ctx.cache_hit_tokens == 600
        assert ctx.cache_miss_tokens == 900
        assert ctx.llm_call_count == 2
        assert "deepseek-v4-flash" in ctx.models_seen

    def test_record_without_context_is_noop(self):
        # 无上下文（如后台调度器）时静默跳过
        assert get_current_usage() is None
        record_model_response(_deepseek_response())  # 不应抛异常
        assert get_current_usage() is None

    def test_snapshot_shape(self):
        ctx = start_request_tracking(user_id=1, endpoint="/chat")
        record_model_response(_deepseek_response(prompt=100, completion=20, hit=10))
        snap = snapshot_usage(ctx)
        assert snap["prompt_tokens"] == 100
        assert snap["completion_tokens"] == 20
        assert snap["total_tokens"] == 120
        assert snap["cache_hit_tokens"] == 10
        assert snap["cache_miss_tokens"] == 90
        assert snap["llm_call_count"] == 1
        assert "request_id" in snap
        assert snapshot_usage() == snap  # 缺省取当前上下文

    def test_elapsed_ms_positive(self):
        ctx = RequestUsageContext()
        time.sleep(0.01)
        assert ctx.elapsed_ms() >= 10


# ============================================================
# 3) 中间件
# ============================================================

class TestTokenUsageMiddleware:

    def test_awrap_model_call_records_usage(self):
        mw = TokenUsageMiddleware()
        start_request_tracking(user_id=1, endpoint="/chat")

        async def fake_handler(request):
            return _deepseek_response(prompt=800, completion=150, hit=500)

        async def _run():
            return await mw.awrap_model_call(MagicMock(), fake_handler)

        resp = _helper_async(_run())
        assert resp is not None
        ctx = get_current_usage()
        assert ctx.prompt_tokens == 800
        assert ctx.completion_tokens == 150
        assert ctx.llm_call_count == 1

    def test_handler_exception_propagates_without_recording(self):
        mw = TokenUsageMiddleware()
        start_request_tracking(user_id=1, endpoint="/chat")

        async def bad_handler(request):
            raise RuntimeError("model down")

        async def _run():
            return await mw.awrap_model_call(MagicMock(), bad_handler)

        with pytest.raises(RuntimeError):
            _helper_async(_run())
        assert get_current_usage().llm_call_count == 0


def _helper_async(coro):
    """同步驱动一个协程（避免依赖 pytest-asyncio）。"""
    import asyncio
    return asyncio.run(coro)


# ============================================================
# 4) 计价
# ============================================================

class TestPricing:

    def test_load_pricing_from_config(self):
        pricing = load_pricing(force=True)
        assert pricing["currency"] == "CNY"
        assert "deepseek-v4-flash" in pricing["models"]
        assert "default" in pricing

    def test_calculate_cost_math(self):
        # 单价：输入 2 元/M，输出 8 元/M，缓存命中 0.2 元/M
        cost = calculate_cost(
            prompt_tokens=1_000_000,     # 其中 100k 命中缓存
            completion_tokens=500_000,
            cache_hit_tokens=100_000,
            model="deepseek-v4-flash",
        )
        # 输入 = 900k*2/M + 100k*0.2/M = 1.8 + 0.02 = 1.82
        assert cost["prompt_cost"] == pytest.approx(1.82, abs=1e-6)
        # 输出 = 500k*8/M = 4.0
        assert cost["completion_cost"] == pytest.approx(4.0, abs=1e-6)
        # 折扣 = 100k*(2-0.2)/M = 0.18
        assert cost["cache_discount"] == pytest.approx(0.18, abs=1e-6)
        assert cost["total_cost"] == pytest.approx(5.82, abs=1e-6)
        assert cost["currency"] == "CNY"
        assert cost["pricing_key"] == "deepseek-v4-flash"

    def test_unknown_model_falls_back_to_default(self):
        cost = calculate_cost(1000, 1000, 0, model="gpt-not-configured-xyz")
        assert cost["pricing_key"] == "default"

    def test_zero_and_negative_safe(self):
        cost = calculate_cost(0, 0, 0)
        assert cost["total_cost"] == 0.0
        cost2 = calculate_cost(-5, -5, 99)  # 负数钳 0；hit>prompt 钳到 prompt
        assert cost2["total_cost"] == 0.0


# ============================================================
# 5) 落库（mock 连接）：明细 + 日聚合双写
# ============================================================

class TestSaveUsageRecord:

    def _patch_conn(self, monkeypatch):
        """将 usage_store 的连接替换为可捕获 SQL 的 mock。"""
        import core.usage_store as store
        conn = MagicMock()
        cursor = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        ctx.__exit__.return_value = False
        conn.cursor.return_value = ctx
        monkeypatch.setattr(store, "_get_conn", lambda: conn)
        return conn, cursor

    def test_double_write_and_anonymous_sentinel(self, monkeypatch):
        conn, cursor = self._patch_conn(monkeypatch)
        ok = save_usage_record({
            "request_id": "req-001",
            "user_id": None,             # 匿名请求
            "username": None,
            "endpoint": "/chat",
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cache_hit_tokens": 10,
            "cache_miss_tokens": 90,
            "llm_call_count": 1,
            "status": "ok",
        })
        assert ok is True
        assert cursor.execute.call_count == 2  # 明细 + 日聚合
        # 第一次：明细 INSERT ... ON DUPLICATE KEY UPDATE
        first_sql = cursor.execute.call_args_list[0].args[0]
        assert "INSERT INTO llm_usage_log" in first_sql
        assert "ON DUPLICATE KEY UPDATE" in first_sql
        # 第二次：日聚合，匿名 → 0 哨兵 + 「匿名用户」
        second_sql, second_params = cursor.execute.call_args_list[1].args
        assert "INSERT INTO llm_usage_daily" in second_sql
        assert second_params[1] == ANONYMOUS_USER_ID
        assert second_params[2] == "匿名用户"
        assert conn.commit.called

    def test_named_user_daily_not_sentinel(self, monkeypatch):
        conn, cursor = self._patch_conn(monkeypatch)
        save_usage_record({
            "request_id": "req-002",
            "user_id": 42,
            "username": "alice",
            "endpoint": "/chat/stream",
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "llm_call_count": 1,
            "status": "error",
            "error_msg": "boom",
        })
        _, daily_params = cursor.execute.call_args_list[1].args
        assert daily_params[1] == 42
        assert daily_params[2] == "alice"
        # error 请求计入 error_count
        assert daily_params[4] == 1  # success_count=0, error_count=1

    def test_db_failure_returns_false_not_raise(self, monkeypatch):
        import core.usage_store as store
        def _boom():
            raise RuntimeError("db down")
        monkeypatch.setattr(store, "_get_conn", _boom)
        assert save_usage_record({"request_id": "r", "endpoint": "/chat"}) is False


# ============================================================
# 6) 配额（429 底层机制）
# ============================================================

class TestQuotaManager:

    def test_api_call_limit_raises(self):
        from core.quota_manager import QuotaExceededError, QuotaLimits, QuotaManager
        m = QuotaManager()
        m.set_limits("t1", QuotaLimits(max_daily_api_calls=2))
        m.check_api_call("t1")
        m.check_api_call("t1")
        with pytest.raises(QuotaExceededError):
            m.check_api_call("t1")

    def test_token_limit_raises(self):
        from core.quota_manager import QuotaExceededError, QuotaLimits, QuotaManager
        m = QuotaManager()
        m.set_limits("t2", QuotaLimits(max_daily_tokens=100))
        m.check_tokens("t2", 60)
        assert m.get_usage("t2").daily_tokens == 60
        with pytest.raises(QuotaExceededError):
            m.check_tokens("t2", 60)

    def test_usage_and_limits_readback(self):
        from core.quota_manager import QuotaLimits, QuotaManager
        m = QuotaManager()
        m.set_limits("t3", QuotaLimits(max_daily_tokens=1000))
        m.check_tokens("t3", 100)
        assert m.get_usage("t3").daily_tokens == 100
        assert m.get_limits("t3").max_daily_tokens == 1000


# ============================================================
# 7) 查询路由（TestClient）
# ============================================================

def _make_app():
    from fastapi import FastAPI
    from routes.usage_routes import router
    app = FastAPI()
    app.include_router(router)
    return app


def _token(user_id=7, role="operator"):
    from auth.jwt_handler import create_token
    return create_token({"id": user_id, "username": f"user{user_id}", "role": role})


class TestUsageRoutes:

    @pytest.fixture()
    def client(self):
        from fastapi.testclient import TestClient
        return TestClient(_make_app())

    def test_pricing_no_auth_required(self, client):
        r = client.get("/api/usage/pricing")
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["data"]["currency"] == "CNY"
        assert "deepseek-v4-flash" in body["data"]["models"]

    def test_daily_requires_auth(self, client):
        r = client.get("/api/usage/daily")
        assert r.status_code == 401

    def test_daily_invalid_token_401(self, client):
        r = client.get("/api/usage/daily", headers={"Authorization": "Bearer bad.token.here"})
        assert r.status_code == 401

    def test_daily_nonadmin_forced_to_own_user(self, client, monkeypatch):
        import routes.usage_routes as ur
        captured = {}

        def fake_query_daily(start, end, user_id=None):
            captured["user_id"] = user_id
            captured["range"] = (str(start), str(end))
            return [{"stat_date": "2026-08-01", "prompt_tokens": 100,
                     "completion_tokens": 20, "cache_hit_tokens": 0,
                     "cache_miss_tokens": 100}]

        monkeypatch.setattr(ur, "query_daily", fake_query_daily)
        r = client.get("/api/usage/daily?user_id=999",  # 试图查别人 → 被收敛为自己
                       headers={"Authorization": f"Bearer {_token(user_id=7)}"})
        assert r.status_code == 200
        assert captured["user_id"] == 7  # 非 admin 强制自己的 user_id
        body = r.json()
        assert body["data"][0]["cost"]["total_cost"] > 0

    def test_daily_admin_can_query_all(self, client, monkeypatch):
        import routes.usage_routes as ur
        captured = {}

        def fake_query_daily(start, end, user_id=None):
            captured["user_id"] = user_id
            return []

        monkeypatch.setattr(ur, "query_daily", fake_query_daily)
        r = client.get("/api/usage/daily",
                       headers={"Authorization": f"Bearer {_token(user_id=1, role='admin')}"})
        assert r.status_code == 200
        assert captured["user_id"] is None  # admin 不传 user_id → 全量

    def test_daily_admin_filter_specific_user(self, client, monkeypatch):
        import routes.usage_routes as ur
        captured = {}

        def fake_query_daily(start, end, user_id=None):
            captured["user_id"] = user_id
            return []

        monkeypatch.setattr(ur, "query_daily", fake_query_daily)
        r = client.get("/api/usage/daily?user_id=42",
                       headers={"Authorization": f"Bearer {_token(user_id=1, role='admin')}"})
        assert r.status_code == 200
        assert captured["user_id"] == 42

    def test_custom_bad_granularity_422(self, client):
        r = client.get(
            "/api/usage/custom?start=2026-08-01 00:00:00&end=2026-08-02 00:00:00&granularity=year",
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r.status_code == 422

    def test_custom_start_after_end_400(self, client):
        r = client.get(
            "/api/usage/custom?start=2026-08-02&end=2026-08-01&granularity=day",
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r.status_code == 400

    def test_daily_bad_date_format_400(self, client):
        r = client.get("/api/usage/daily?start_date=2026/08/01",
                       headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 400

    def test_requests_endpoint(self, client, monkeypatch):
        import routes.usage_routes as ur

        def fake_query_requests(**kwargs):
            return {"success": True, "data": [
                {"id": 1, "user_id": 7, "username": "user7", "endpoint": "/chat",
                 "model": "deepseek-v4-flash", "prompt_tokens": 100,
                 "completion_tokens": 20, "cache_hit_tokens": 0,
                 "status": "ok", "created_at": "2026-08-01 10:00:00"},
            ], "total": 1, "page": 1, "page_size": 20, "total_pages": 1}

        monkeypatch.setattr(ur, "query_requests", fake_query_requests)
        r = client.get("/api/usage/requests?status=ok",
                       headers={"Authorization": f"Bearer {_token(user_id=7)}"})
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["data"][0]["cost"]["pricing_key"] == "deepseek-v4-flash"

    def test_quota_endpoint(self, client):
        r = client.get("/api/usage/quota",
                       headers={"Authorization": f"Bearer {_token()}"})
        assert r.status_code == 200
        data = r.json()["data"]
        assert data["tenant_id"] == "default"
        assert "usage" in data and "limits" in data and "remaining" in data

    def test_summary_endpoint(self, client, monkeypatch):
        import routes.usage_routes as ur

        def fake_query_summary(start, end, top=10, user_id=None):
            return {"totals": {"prompt_tokens": 100, "completion_tokens": 20,
                               "cache_hit_tokens": 0, "cache_miss_tokens": 100},
                    "top_users": [{"user_id": 7, "username": "user7",
                                   "prompt_tokens": 100, "completion_tokens": 20,
                                   "cache_hit_tokens": 0, "cache_miss_tokens": 100}]}

        monkeypatch.setattr(ur, "query_summary", fake_query_summary)
        r = client.get("/api/usage/summary",
                       headers={"Authorization": f"Bearer {_token(user_id=7)}"})
        assert r.status_code == 200
        body = r.json()["data"]
        assert body["totals"]["cost"]["total_cost"] > 0
        assert body["top_users"][0]["cost"]["total_cost"] > 0
