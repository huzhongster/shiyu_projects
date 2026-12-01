"""HTTP 客户端封装：统一断言响应信封、错误码与 traceId 一致性。

设计目标：
- 用例里只写业务断言，信封/状态码/编码规范由 :class:`Api` 兜底；
- 失败时抛出带上下文的 :class:`AssertionError`，一眼看出是哪个接口、返回了什么。
"""

from __future__ import annotations

import re
from typing import Any

import httpx

#: 统一信封的四个必备键
ENVELOPE_KEYS = ("code", "message", "data", "traceId")

_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")


def envelope_of(resp: httpx.Response) -> dict[str, Any]:
    """取出信封字典，非 JSON 直接判失败。"""
    ctype = resp.headers.get("content-type", "")
    if "application/json" not in ctype:
        raise AssertionError(
            f"期望 JSON 信封，实际 content-type={ctype!r} body={resp.text[:400]!r}"
        )
    body = resp.json()
    if not isinstance(body, dict):
        raise AssertionError(f"期望信封对象，实际 {type(body).__name__}: {str(body)[:400]}")
    return body


def assert_envelope(resp: httpx.Response, *, http_status: int | None = None) -> dict[str, Any]:
    """断言响应是统一信封且 traceId 与响应头一致。"""
    body = envelope_of(resp)
    missing = [key for key in ENVELOPE_KEYS if key not in body]
    assert not missing, f"信封缺少键 {missing}: {str(body)[:400]}"
    trace_id = body["traceId"]
    assert isinstance(trace_id, str) and trace_id, f"traceId 非法: {trace_id!r}"
    header = resp.headers.get("X-Trace-Id")
    if header is not None:
        assert header == trace_id, f"traceId({trace_id}) 与响应头 X-Trace-Id({header}) 不一致"
    if http_status is not None:
        assert resp.status_code == http_status, (
            f"期望 HTTP {http_status}，实际 {resp.status_code}: {str(body)[:400]}"
        )
    # code=0 表示成功（HTTP<400）；否则 code 前三位必须等于 HTTP 状态码
    code = int(body["code"])
    if code == 0:
        assert resp.status_code < 400, (
            f"code=0 但 HTTP {resp.status_code}: {str(body)[:400]}"
        )
    else:
        assert resp.status_code == code // 100, (
            f"code={code} 与 HTTP {resp.status_code} 不匹配: {str(body)[:400]}"
        )
    return body


def error_detail(body: dict[str, Any]) -> dict[str, Any]:
    """取出 ``AppError.detail``。

    全局异常处理器把业务异常的结构化补充信息统一放在 ``data.detail`` 下
    （见 ``app/main.py::_app_error``），这里做一次解包，避免每个用例都写
    ``body["data"]["detail"]["field"]``。
    """
    data = body.get("data") or {}
    detail = data.get("detail") if isinstance(data, dict) else None
    return detail if isinstance(detail, dict) else {}


class ApiError(AssertionError):
    """业务错误断言摘要。"""


class Api:
    """薄封装：注入 token，返回信封并自动断言。"""

    def __init__(self, client: httpx.AsyncClient, token: str | None = None,
                 *, device: str = "WEB", extra_headers: dict[str, str] | None = None) -> None:
        self.client = client
        self.token = token
        self.device = device
        self.extra_headers = dict(extra_headers or {})

    # ------------------------------------------------------------------ 派生
    def with_token(self, token: str | None) -> Api:
        return Api(self.client, token, device=self.device, extra_headers=self.extra_headers)

    def with_device(self, device: str) -> Api:
        return Api(self.client, self.token, device=device, extra_headers=self.extra_headers)

    def with_headers(self, **headers: str) -> Api:
        merged = dict(self.extra_headers)
        merged.update(headers)
        return Api(self.client, self.token, device=self.device, extra_headers=merged)

    def headers(self) -> dict[str, str]:
        out = {"X-Device": self.device}
        if self.token:
            out["Authorization"] = f"Bearer {self.token}"
        out.update(self.extra_headers)
        return out

    # ------------------------------------------------------------------ 请求
    async def raw(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        kwargs.setdefault("headers", {}).update(self.headers())
        return await self.client.request(method, path, **kwargs)

    async def call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        resp = await self.raw(method, path, **kwargs)
        return assert_envelope(resp)

    async def get(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.call("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.call("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.call("DELETE", path, **kwargs)

    # ------------------------------------------------------------------ 断言式
    async def ok(self, method: str, path: str, **kwargs: Any) -> Any:
        """期望成功，返回 ``data``。"""
        body = await self.call(method, path, **kwargs)
        assert body["code"] == 0, f"{method} {path} 期望成功，实际 code={body['code']} {body['message']}"
        return body["data"]

    async def fail(self, method: str, path: str, code: int, **kwargs: Any) -> dict[str, Any]:
        """期望业务错误码 ``code``，并校验 HTTP 状态码与 ``code//100`` 一致。"""
        resp = await self.raw(method, path, **kwargs)
        body = assert_envelope(resp, http_status=code // 100)
        assert body["code"] == code, (
            f"{method} {path} 期望 code={code}，实际 {body['code']} / {body['message']}"
        )
        return body

    async def fail_any(self, method: str, path: str, *codes: int, **kwargs: Any) -> dict[str, Any]:
        """期望命中 ``codes`` 中任意一个业务错误码。"""
        resp = await self.raw(method, path, **kwargs)
        body = envelope_of(resp)
        assert int(body.get("code") or 0) in codes, (
            f"{method} {path} 期望 code∈{codes}，实际 {body.get('code')} / "
            f"{body.get('message')} / HTTP {resp.status_code}"
        )
        return body


__all__ = ["Api", "ApiError", "ENVELOPE_KEYS", "assert_envelope", "envelope_of",
           "error_detail"]
