"""开放平台测试脚手架：建应用、换令牌、签名头、幂等写入辅助。

`test_66_batch4_open_platform.py` 里已经有一套私有实现，本模块把它抽出来供
`test_104`（`/open/v1` 业务端点）与 `test_108`（管理端）复用，避免两个文件
各自维护一份「怎么建应用 / 怎么签名」的隐知识。

设计要点：

* **应用一律走真实管理接口创建**（`POST /api/v1/system/open-api/apps`），
  不直接写库——否则测不到「建应用返回的明文密钥能否真的换到令牌」这条链路。
* **令牌走真实 `/open/v1/auth/token`**，不自己造 JWT。
* 需要签名鉴权的场景用 :func:`hmac_headers`；它与服务端
  `sign_request` 用的是同一个函数，因此签名算法本身不会被「测成自证」——
  签名算法另有 `test_66` 的篡改用例覆盖。
* 所有 helper 都是「调用方给 api，我返回数据」，不自建 client，
  便于用例复用同一个 `make_client()` 上下文与连接池。
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.services.open_platform_service import sign_request
from tests.support.api import Api, assert_envelope

#: 建应用（scopes 默认全开）→ 返回含 appKey / appSecret 的字典
DEFAULT_SCOPES = ["*"]


def uniq(prefix: str = "EXT") -> str:
    """毫秒级唯一串，足够在同一测试进程内避免撞车。"""
    return f"{prefix}{int(time.time() * 1000) % 10_000_000}{id(object()) % 1000}"


async def create_app(api: Api, *, scopes: list[str] | None = None,
                     name: str | None = None,
                     rate: int | None = None, **extra: Any) -> dict[str, Any]:
    """建一个开放平台应用，返回含 ``appKey`` / ``appSecret`` 的完整对象。"""
    payload: dict[str, Any] = {
        "appName": name or f"测试应用-{uniq('A')}",
        "scopes": scopes if scopes is not None else list(DEFAULT_SCOPES),
    }
    if rate is not None:
        payload["rateLimitPerHour"] = rate
    payload.update(extra)
    return await api.ok("POST", "/api/v1/system/open-api/apps", json=payload)


async def delete_app(api: Api, app_id: int) -> None:
    """尽力删除应用（清理用；应用已被删时不报错）。"""
    resp = await api.raw("DELETE", f"/api/v1/system/open-api/apps/{app_id}")
    body = resp.json()
    assert body.get("code") in (0, 40401), f"删除应用失败：{body}"


async def app_token(client: httpx.AsyncClient, app: dict[str, Any]) -> str:
    """用 appKey + appSecret 换访问令牌（真实接口）。"""
    resp = await client.post(
        "/open/v1/auth/token",
        json={"appKey": app["appKey"], "appSecret": app["appSecret"]},
    )
    body = assert_envelope(resp)
    assert body["code"] == 0, f"换令牌失败：{body['code']} {body['message']}"
    data = body["data"]
    assert data.get("accessToken"), f"换令牌未返回 accessToken：{data}"
    return data["accessToken"]


async def open_api(client: httpx.AsyncClient, app: dict[str, Any]) -> Api:
    """返回已带开放平台令牌的 :class:`Api`（``X-Device`` 记为 API）。"""
    token = await app_token(client, app)
    return Api(client, token, device="API")


def hmac_headers(app: dict[str, Any], method: str, path: str,
                 body: bytes = b"", *, nonce: str | None = None,
                 tamper: bool = False) -> dict[str, str]:
    """构造 HMAC 头签名（``X-Api-Key`` / ``X-Timestamp`` / ``X-Nonce`` / ``X-Signature``）。"""
    ts = str(int(time.time()))
    nonce = nonce or f"n-{uniq('N')}"
    sign = sign_request(app["appSecret"], method, path, ts, nonce, body)
    if tamper:
        sign = "0" * 64
    return {
        "X-Api-Key": app["appKey"],
        "X-Timestamp": ts,
        "X-Nonce": nonce,
        "X-Signature": sign,
    }


async def replay(api: Api, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """重放同一个 ``externalId`` 的写请求，返回信封体（不改 http 断言）。"""
    resp = await api.raw(method, path, json=payload)
    return assert_envelope(resp)


__all__ = [
    "DEFAULT_SCOPES",
    "app_token",
    "create_app",
    "delete_app",
    "hmac_headers",
    "open_api",
    "replay",
    "uniq",
]
