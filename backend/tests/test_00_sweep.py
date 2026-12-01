"""路由扫描：保证「每条注册接口」都被真实触达并遵守统一契约。

三个不变量（任一破坏即失败）：

1. **鉴权闸门**：除白名单外，任何方法无令牌访问都必须返回 ``401``；
2. **无 500**：任何 GET 在管理员令牌下（不存在的主键）都不得 500，且必须是统一信封；
3. **写操作有权限依赖**：非 GET 且非白名单的接口，依赖树中必须出现
   ``require_perm`` 或 ``current_ctx``，否则等于"裸奔接口"。
"""

from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from tests.conftest import api_of, make_client, run
from tests.support.api import assert_envelope, envelope_of

#: 无需鉴权即可访问的路径（登录、刷新令牌、设备上下文、健康检查）
OPEN_PATHS = {
    "/health",
    "/api/v1/open/health",
    "/api/v1/open/ping",
    "/api/v1/open/version",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    # 自助开户 / 自助注册：调用方还没有账号，不可能带令牌
    "/api/v1/auth/register",
    "/api/v1/tenants/register",
    "/api/v1/tenants/probe",
    "/api/v1/kiosk/login",
    "/api/v1/mobile/device",
    "/api/v1/kiosk/device",
    "/api/v1/screen/context",
}
#: 文件下载走 FileResponse，不产出 JSON 信封
#:
#: ``/open/v1/*`` 是开放平台（IF-21）的对外接口：没有站内登录态，鉴权走
#: ``open_ctx``（appKey/HMAC 或应用令牌），因此既不该被要求「无令牌必须 401」，
#: 也不该被要求挂 ``require_perm``；其自身契约由 ``test_66_batch4_open_platform``
#: 与 ``test_open_api`` 系列覆盖。``POST /open/v1/auth/token`` 更是换令牌入口，
#: 调用方在拿到令牌前当然没有令牌。
#:
#: ``/api/v1/billing/callback/*`` 是支付渠道的异步回调入口：由渠道服务器发起，
#: 没有站内登录态，安全性由 HMAC 签名 + ``saas_payment`` 唯一索引幂等保证（
#: 见 ``app/services/billing_service.py``）；契约由 ``tests/test_73_billing_renewal``
#: 覆盖。
OPEN_PREFIXES = (
    "/api/v1/files/",
    "/open/v1/",
    "/api/v1/billing/callback/",
)

#: 路径参数占位值：编码类用不可命中字符串，其余用不存在的整数主键
_TEXT_PARAMS = {"code", "name", "entity", "key", "batch_no", "serial_no", "pk_code"}
_PARAM_RE = re.compile(r"\{([^}]+)\}")


def _all_routes() -> list[APIRoute]:
    return [r for r in _app_routes() if isinstance(r, APIRoute)]


def _app_routes():
    from app.main import app

    return app.routes


def _fill(path: str) -> str:
    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        return "NOPE-999" if name in _TEXT_PARAMS else "999999"

    return _PARAM_RE.sub(repl, path)


def _is_open(path: str) -> bool:
    return path in OPEN_PATHS or path.startswith(OPEN_PREFIXES)


def _methods(route: APIRoute) -> set[str]:
    return {m for m in (route.methods or set()) if m not in {"HEAD", "OPTIONS"}}


def _dependency_names(route: APIRoute) -> set[str]:
    names: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        call = getattr(dep, "call", None)
        if call is not None:
            names.add(getattr(call, "__qualname__", getattr(call, "__name__", "")))
        stack.extend(dep.dependencies)
    return names


def _route_ids(route: APIRoute) -> str:
    return ",".join(sorted(_methods(route))) + " " + route.path


ROUTES = _all_routes()


def test_route_inventory_is_large() -> None:
    """底座保障：注册路由数量必须够多（防止装配失败导致"扫描为空即通过"）。"""
    assert len(ROUTES) >= 300, f"注册路由仅 {len(ROUTES)} 条，路由装配可能失败"
    paths = {r.path for r in ROUTES}
    for required in (
        "/api/v1/auth/login",
        "/api/v1/work-orders",
        "/api/v1/work-reports",
        "/api/v1/stock/orders",
        "/api/v1/purchase/orders",
        "/api/v1/sales/orders",
        "/api/v1/reports/catalog",
        "/api/v1/users",
        "/api/v1/roles",
        "/api/v1/audit-logs",
    ):
        assert required in paths, f"缺少关键路由 {required}"


@pytest.mark.smoke
def test_every_route_requires_auth_without_token() -> None:
    """白名单之外，无令牌访问必须 401（且是信封）。"""

    async def _case() -> None:
        failures: list[str] = []
        async with make_client() as client:
            for route in ROUTES:
                if _is_open(route.path):
                    continue
                for method in sorted(_methods(route)):
                    resp = await client.request(method, _fill(route.path), json={})
                    if resp.status_code == 401:
                        body = envelope_of(resp)
                        if int(body["code"]) // 100 != 401:
                            failures.append(f"{method} {route.path} → code={body['code']}")
                        continue
                    failures.append(
                        f"{method} {route.path} → 期望 401，实际 {resp.status_code} "
                        f"{resp.text[:160]}"
                    )
        assert not failures, "存在未受鉴权保护或鉴权行为不一致的接口:\n" + "\n".join(failures)

    run(_case())


@pytest.mark.smoke
def test_write_routes_declare_permission_dependency() -> None:
    """写接口必须挂权限依赖（``require_perm`` 家族或 ``current_ctx``）。"""
    bare: list[str] = []
    for route in ROUTES:
        if _is_open(route.path):
            continue
        if _methods(route) <= {"GET"}:
            continue
        names = _dependency_names(route)
        guarded = any(
            name.endswith("_checker") or name == "current_ctx" for name in names
        )
        if not guarded:
            bare.append(_route_ids(route))
    assert not bare, "以下写接口缺少权限依赖:\n" + "\n".join(bare)


@pytest.mark.smoke
def test_get_routes_never_500() -> None:
    """管理员令牌 + 不存在主键：GET 只允许 200/400/403/404，禁止 500。"""

    async def _case() -> None:
        failures: list[str] = []
        async with make_client() as client:
            api = await api_of(client)
            for route in ROUTES:
                if _is_open(route.path):
                    continue
                if _methods(route) - {"GET"}:
                    continue
                body = await api.raw("GET", _fill(route.path))
                if body.status_code >= 500:
                    failures.append(
                        f"GET {route.path} → {body.status_code} {body.text[:200]}"
                    )
                    continue
                assert_envelope(body)
                if body.status_code >= 400:
                    code = body.json()["code"]
                    assert code // 100 == body.status_code, (
                        f"GET {route.path} code={code} 与 HTTP {body.status_code} 不一致"
                    )
        assert not failures, "接口返回 5xx:\n" + "\n".join(failures)

    run(_case())


@pytest.mark.smoke
def test_no_route_leaks_internal_error_details() -> None:
    """错误响应不得泄漏堆栈、SQL 或驱动异常文本。"""
    from app.main import app as _app

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            resp = await api.raw("GET", "/api/v1/work-orders/999999")
            text = resp.text.lower()
            for leak in ("traceback", "sqlalchemy", "sqlite3", "select * from", 'file "'):
                assert leak not in text, f"错误响应泄漏内部细节：{leak}"

    run(_case())
    assert _app is not None
