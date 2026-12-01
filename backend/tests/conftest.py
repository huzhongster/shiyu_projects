"""pytest 全局配置。

由于环境未安装 ``pytest-asyncio``，这里统一用 ``asyncio.run`` 手写跑异步用例：
每个用例是一个同步函数，内部调用 :func:`run` 执行协程。

数据库使用临时 SQLite 文件，整个测试会话只初始化 + 播种一次，
因此用例之间共享同一份基础资料（账号、产品、仓库……）。
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import tempfile
from collections.abc import Coroutine
from typing import Any, TypeVar

_TMP_DIR = pathlib.Path(tempfile.mkdtemp(prefix="blacklake-test-"))
_DB_FILE = _TMP_DIR / "test.db"
os.environ["APP_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_FILE}"
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("APP_DEBUG", "false")
# 限流会与「扫描全量路由」冲突：默认关闭，专门的限流用例内部再打开。
os.environ.setdefault("APP_RATE_LIMIT_USER", "0")
os.environ.setdefault("APP_RATE_LIMIT_LOGIN", "0")
os.environ.setdefault("APP_RATE_LIMIT_TENANT", "0")
os.environ.setdefault("APP_RATE_LIMIT_EXPORT", "0")
os.environ.setdefault("APP_RATE_LIMIT_IMPORT", "0")
os.environ.setdefault("APP_RATE_LIMIT_AI", "0")
# 开户/注册默认放行，避免全量扫描时把自己限流掉；限流用例内部再显式打开。
os.environ.setdefault("APP_RATE_LIMIT_REGISTER", "0")
# 自助开户相关用例需要 OFFER 模式；CLOSED/INVITE 的断言在用例内临时覆盖。
os.environ.setdefault("APP_REGISTER_MODE", "OPEN")
import httpx  # noqa: E402
import pytest  # noqa: E402

from app import cli  # noqa: E402
from app.main import app  # noqa: E402
from tests.support import db as tdb  # noqa: E402
from tests.support.api import Api  # noqa: E402
from tests.support.seed import (  # noqa: E402
    SECOND_TENANT_ADMIN,
    SECOND_TENANT_CODE,
    SECOND_TENANT_PASSWORD,
    ensure_second_tenant,
)

T = TypeVar("T")

ADMIN_ACCOUNT = cli.ADMIN_ACCOUNT
ADMIN_PASSWORD = cli.ADMIN_PASSWORD
STAFF_PASSWORD = "Aa123456"

#: 6 个内置角色对应的账号（R1..R6）
ROLE_ACCOUNTS = {
    "R1": ADMIN_ACCOUNT,
    "R2": "planner",
    "R3": "worker",
    "R4": "keeper",
    "R5": "qc",
    "R6": "finance",
}


_TOKEN_CACHE: dict[str, dict] = {}


def run(coro: Coroutine[Any, Any, T]) -> T:
    """在同步用例里执行协程。"""
    return asyncio.run(coro)


def make_client() -> httpx.AsyncClient:
    """构造直连 ASGI 应用的客户端。"""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.fixture(scope="session")
def seeded() -> pathlib.Path:
    """初始化 97 张表并写入基础数据（租户、账号、产品、仓库……）。"""

    async def _prepare() -> None:
        await cli.cmd_init_db(drop=True)
        await cli.cmd_seed(with_demo=False)

    run(_prepare())
    tdb.bind(str(_DB_FILE))
    yield _DB_FILE


@pytest.fixture(autouse=True)
def _ensure_seed(seeded: pathlib.Path) -> pathlib.Path:
    """所有用例都依赖已播种的库，且必须使用本会话的临时库。"""
    assert os.environ["APP_DATABASE_URL"].endswith(str(seeded))
    return seeded


@pytest.fixture(scope="session")
def second_tenant(seeded: pathlib.Path) -> dict[str, Any]:
    """租户 B：与主租户同编码的产品/账号，用于横向越权断言。"""
    return ensure_second_tenant()


async def login(client: httpx.AsyncClient, account: str,
                password: str = ADMIN_PASSWORD, *,
                tenant_code: str | None = None,
                cache_key: str | None = None) -> dict:
    # 登录接口有限流（默认 10 次/分钟），同一测试会话内复用令牌。
    # 注意：登录会作废该账号的旧会话（单点登录），因此缓存命中后要先探活。
    key = cache_key or account
    cached = _TOKEN_CACHE.get(key)
    if cached is not None:
        probe = await client.get("/api/v1/auth/me", headers={
            "Authorization": f"Bearer {cached['accessToken']}",
        })
        if probe.status_code == 200 and probe.json().get("code") == 0:
            return cached
        _TOKEN_CACHE.pop(key, None)
    body_payload = {"account": account, "password": password}
    if tenant_code is not None:
        body_payload["tenantCode"] = tenant_code
    resp = await client.post("/api/v1/auth/login", json=body_payload)
    body = resp.json()
    assert body.get("code") == 0, body
    _TOKEN_CACHE[key] = body["data"]
    return body["data"]


async def auth_headers(client: httpx.AsyncClient, account: str = ADMIN_ACCOUNT,
                       password: str = ADMIN_PASSWORD) -> dict[str, str]:
    data = await login(client, account, password)
    return {"Authorization": f"Bearer {data['accessToken']}"}


async def token_of(client: httpx.AsyncClient, account: str,
                   password: str = ADMIN_PASSWORD, *,
                   tenant_code: str | None = None,
                   cache_key: str | None = None) -> str:
    data = await login(client, account, password, tenant_code=tenant_code,
                       cache_key=cache_key)
    return data["accessToken"]


async def api_of(client: httpx.AsyncClient, account: str = ADMIN_ACCOUNT,
                 password: str = ADMIN_PASSWORD, *, device: str = "WEB",
                 cache_key: str | None = None) -> Api:
    token = await token_of(client, account, password, cache_key=cache_key)
    return Api(client, token, device=device)


async def api_by_role(client: httpx.AsyncClient, role: str, *, device: str = "WEB") -> Api:
    """按内置角色代号取客户端（R1..R6）。"""
    account = ROLE_ACCOUNTS[role]
    password = ADMIN_PASSWORD if role == "R1" else STAFF_PASSWORD
    return await api_of(client, account, password, device=device)


async def api_second_tenant(client: httpx.AsyncClient) -> Api:
    token = await token_of(client, SECOND_TENANT_ADMIN, SECOND_TENANT_PASSWORD,
                          tenant_code=SECOND_TENANT_CODE,
                          cache_key=f"{SECOND_TENANT_CODE}:{SECOND_TENANT_ADMIN}")
    return Api(client, token)


def db_id(table: str, value: str | None = None,
          code_columns: tuple[str, ...] = ("code", "emp_no", "employee_no", "no", "name")) -> int:
    """按业务编码取主键。

    传了 ``value`` 就**必须**命中某个编码列，否则直接报错 —— 早期实现「查不到
    就退回第一条记录」，导致 ``db_id("employee", "E002")`` 静默返回 E001 的主键，
    让「他人报工对我不可见」这类断言在错误的实体上跑通（假绿）。
    不传 ``value`` 时才退回该表第一条记录。
    """
    if value is not None:
        columns = [name for name in code_columns if name in tdb.table_columns(table)]
        for column in columns:
            found = tdb.scalar(
                f"SELECT id FROM {table} WHERE {column} = ? ORDER BY id LIMIT 1", (value,)
            )
            if found is not None:
                return int(found)
        raise AssertionError(
            f"{table} 中找不到编码 {value!r}（已尝试列：{columns or '无可用编码列'}）"
        )
    row = tdb.first_id(table)
    assert row is not None, f"{table} 表没有数据"
    return int(row)


def clear_token_cache() -> None:
    """测试修改密码/禁用账号后调用，避免复用失效令牌。"""
    _TOKEN_CACHE.clear()


__all__ = [
    "ADMIN_ACCOUNT",
    "ADMIN_PASSWORD",
    "ROLE_ACCOUNTS",
    "SECOND_TENANT_ADMIN",
    "SECOND_TENANT_CODE",
    "SECOND_TENANT_PASSWORD",
    "STAFF_PASSWORD",
    "Api",
    "api_by_role",
    "api_of",
    "api_second_tenant",
    "app",
    "auth_headers",
    "clear_token_cache",
    "db_id",
    "login",
    "make_client",
    "run",
    "tdb",
    "token_of",
]
