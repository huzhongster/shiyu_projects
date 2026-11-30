# -*- coding: utf-8 -*-
"""统一错误码与异常类型 —— 单一来源。

约定：
* 成功时 ``code == 0`` 且 ``data`` 存在；
* **失败时 ``data`` 恒为 ``None``**，错误信息只出现在 ``error`` 里。

前端与测试都依赖这条契约，不要在路由里手写 ``{"code": ...}``。
"""
from __future__ import annotations

from enum import IntEnum
from typing import Any


class ErrorCode(IntEnum):
    OK = 0
    BAD_PARAM = 40001
    BAD_TIME_RANGE = 40002
    UNKNOWN_TABLE = 40003
    UNKNOWN_COLUMN = 40004
    UNKNOWN_SKILL = 40005
    UNKNOWN_SUBAGENT = 40006
    SQL_FORBIDDEN = 40301
    UNAUTHORIZED = 40101
    PATH_FORBIDDEN = 40302
    NOT_FOUND = 40401
    CONFLICT = 40901
    UNPROCESSABLE = 42201
    RATE_LIMITED = 42901
    INTERNAL = 50001
    NOT_IMPLEMENTED = 50101
    STORE_UNAVAILABLE = 50301
    AGENT_UNAVAILABLE = 50302


class ApiError(Exception):
    """业务异常。``to_payload()`` 的形状即 HTTP 响应体。"""

    def __init__(
        self,
        code: ErrorCode | int,
        message: str,
        *,
        hint: str | None = None,
        detail: Any = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = ErrorCode(code) if not isinstance(code, ErrorCode) else code
        self.message = message
        self.hint = hint
        self.detail = detail
        self.http_status = http_status if http_status is not None else code_to_http(self.code)

    def to_payload(self) -> dict[str, Any]:
        return {
            "code": int(self.code),
            "data": None,
            "message": self.message,
            "error": {
                "code": int(self.code),
                "symbol": self.code.name,
                "message": self.message,
                "hint": self.hint,
                "detail": self.detail,
            },
        }


_HTTP_BY_CODE = {
    ErrorCode.BAD_PARAM: 400,
    ErrorCode.BAD_TIME_RANGE: 400,
    ErrorCode.UNKNOWN_TABLE: 400,
    ErrorCode.UNKNOWN_COLUMN: 400,
    ErrorCode.UNKNOWN_SKILL: 400,
    ErrorCode.UNKNOWN_SUBAGENT: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.SQL_FORBIDDEN: 403,
    ErrorCode.PATH_FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.UNPROCESSABLE: 422,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL: 500,
    ErrorCode.NOT_IMPLEMENTED: 501,
    ErrorCode.STORE_UNAVAILABLE: 503,
    ErrorCode.AGENT_UNAVAILABLE: 503,
}


def code_for_http_status(status: int) -> ErrorCode:
    """Starlette ``HTTPException`` → 本项目错误码。"""
    if status == 404:
        return ErrorCode.NOT_FOUND
    if status == 401:
        return ErrorCode.UNAUTHORIZED
    if status == 403:
        return ErrorCode.PATH_FORBIDDEN
    if status == 422:
        return ErrorCode.UNPROCESSABLE
    if status == 429:
        return ErrorCode.RATE_LIMITED
    if status == 501:
        return ErrorCode.NOT_IMPLEMENTED
    if status in (502, 503, 504):
        return ErrorCode.STORE_UNAVAILABLE
    if 400 <= status < 500:
        return ErrorCode.BAD_PARAM
    return ErrorCode.INTERNAL


def code_to_http(code: ErrorCode) -> int:
    return _HTTP_BY_CODE.get(code, 500)
