"""限流测试：普通接口、登录、导出、导入四类限流桶。

默认测试会话关闭限流（``APP_RATE_LIMIT_* = 0``），这里临时把阈值调小以复现
429，并在用例结束时还原，避免影响其它用例。

约定（见 ``app/core/middleware.py``）：

* 普通接口 → 42901，60s 窗口
* 登录     → 42903，60s 窗口
* 导出     → 42904，3600s 窗口
* 导入     → 42905，3600s 窗口

所有响应都带 ``X-RateLimit-Limit/Remaining/Reset/Bucket``；被限流时额外带
``Retry-After``。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

import app.core.middleware as mw
from tests.conftest import (
    ADMIN_ACCOUNT,
    ADMIN_PASSWORD,
    api_of,
    clear_token_cache,
    make_client,
    run,
)
from tests.support.api import envelope_of

settings = mw.settings


@contextlib.contextmanager
def _limits(**values: int) -> Iterator[None]:
    backup = {key: getattr(settings, key) for key in values}
    for key, value in values.items():
        object.__setattr__(settings, key, value)
    try:
        yield
    finally:
        for key, value in backup.items():
            object.__setattr__(settings, key, value)


async def _clear_bucket(bucket: str) -> None:
    """清空某个限流桶的计数，避免同一分钟内多次运行互相干扰。"""
    from app.infra.redis import get_cache, rate_key

    await get_cache().delete_prefix(rate_key(bucket, ""))


def test_general_api_rate_limit() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("api")
            with _limits(rate_limit_user=2):
                first = await api.get("/api/v1/auth/me")
                assert first["code"] == 0
                second = await api.get("/api/v1/auth/me")
                assert second["code"] == 0
                resp = await api.raw("GET", "/api/v1/auth/me")
                body = envelope_of(resp)
                assert resp.status_code == 429
                assert body["code"] == 42901
                assert resp.headers["X-RateLimit-Limit"] == "2"
                assert resp.headers["X-RateLimit-Remaining"] == "0"
                assert int(resp.headers["Retry-After"]) > 0
                assert resp.headers["X-RateLimit-Bucket"] == "api"
                assert body["data"]["detail"]["limit"] == 2

    run(_case())


def test_successful_response_carries_ratelimit_headers() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("api")
            with _limits(rate_limit_user=10):
                resp = await api.raw("GET", "/api/v1/auth/me")
                assert resp.status_code == 200
                assert resp.headers["X-RateLimit-Limit"] == "10"
                assert resp.headers["X-RateLimit-Remaining"] == "9"
                assert int(resp.headers["X-RateLimit-Reset"]) >= 0

    run(_case())


def test_login_rate_limit_uses_dedicated_code() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            await _clear_bucket("login")
            with _limits(rate_limit_login=2):
                for _ in range(2):
                    resp = await client.post("/api/v1/auth/login", json={
                        "account": ADMIN_ACCOUNT, "password": ADMIN_PASSWORD,
                    })
                    assert resp.json()["code"] == 0
                blocked = await client.post("/api/v1/auth/login", json={
                    "account": ADMIN_ACCOUNT, "password": ADMIN_PASSWORD,
                })
                assert blocked.status_code == 429
                assert blocked.json()["code"] == 42903
                assert blocked.headers["X-RateLimit-Bucket"] == "login"
            # 登录成功的令牌仍然可用（限流只拦该接口）
            api = await api_of(client)
            assert (await api.get("/api/v1/auth/me"))["code"] == 0
            # 本次原始登录已作废 conftest 缓存的 admin 会话
            clear_token_cache()

    run(_case())


def test_export_rate_limit() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("export")
            with _limits(rate_limit_export=1):
                # 报表编码不存在也照样计数（限流在路由之前生效）
                first = await api.raw("GET", "/api/v1/reports/NOPE/export")
                assert first.status_code < 500
                blocked = await api.raw("GET", "/api/v1/reports/NOPE/export")
                assert blocked.status_code == 429
                assert blocked.json()["code"] == 42904
                assert blocked.headers["X-RateLimit-Bucket"] == "export"

    run(_case())


def test_import_rate_limit() -> None:
    """V1 暂未开放导入接口，这里验证限流策略已就绪（路径命中即计数）。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("import")
            with _limits(rate_limit_import=1):
                first = await api.raw("POST", "/api/v1/products/import", json={})
                assert first.status_code < 500
                blocked = await api.raw("POST", "/api/v1/products/import", json={})
                assert blocked.status_code == 429
                assert blocked.json()["code"] == 42905
                assert blocked.headers["X-RateLimit-Bucket"] == "import"

    run(_case())


def test_import_reads_use_normal_bucket() -> None:
    """导入中心打开时的只读请求（模板 / 任务列表）落到普通接口桶，不消耗导入配额。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("import")
            with _limits(rate_limit_import=1, rate_limit_user=5):
                for _ in range(3):
                    res = await api.raw("GET", "/api/v1/imports/templates")
                    assert res.status_code < 500
                    assert res.headers["X-RateLimit-Bucket"] == "api"

    run(_case())


def test_limits_disabled_means_no_headers() -> None:
    """默认测试环境关闭限流时不写限流头，也不消耗计数。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            with _limits(rate_limit_user=0):
                resp = await api.raw("GET", "/api/v1/auth/me")
                assert resp.status_code == 200
                assert "X-RateLimit-Limit" not in resp.headers

    run(_case())


def test_ai_bucket_is_dedicated() -> None:
    """智能问数单独一个桶：不能吃掉普通接口额度，反过来也不受影响。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await _clear_bucket("ai")
            await _clear_bucket("api")
            with _limits(rate_limit_ai=2, rate_limit_user=100):
                for _ in range(2):
                    res = await api.raw("GET", "/api/v1/ai/suggestions")
                    assert res.status_code == 200
                    assert res.headers["X-RateLimit-Bucket"] == "ai"
                blocked = await api.raw("GET", "/api/v1/ai/suggestions")
                assert blocked.status_code == 429
                assert blocked.headers["X-RateLimit-Bucket"] == "ai"
                assert envelope_of(blocked)["code"] == 42901
                # 普通接口不受影响
                other = await api.raw("GET", "/api/v1/auth/me")
                assert other.status_code == 200
                assert other.headers["X-RateLimit-Bucket"] == "api"

    run(_case())


def test_policy_mapping() -> None:
    assert mw._rate_policy("/api/v1/auth/login")[0] == "login"
    assert mw._rate_policy("/api/v1/kiosk/login")[0] == "login"
    assert mw._rate_policy("/api/v1/products/import", "POST")[0] == "import"
    # 导入的只读请求不占导入配额
    assert mw._rate_policy("/api/v1/imports/templates", "GET")[0] == "api"
    assert mw._rate_policy("/api/v1/reports/x/export")[0] == "export"
    assert mw._rate_policy("/api/v1/ai/ask")[0] == "ai"
    # 注意：大模型**配置**接口不算问数，别被前面的前缀吃掉
    assert mw._rate_policy("/api/v1/ai-config")[0] == "api"
    assert mw._rate_policy("/api/v1/products")[0] == "api"
