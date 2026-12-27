# -*- coding: utf-8 -*-
"""core.api_errors —— 业务错误码单一真相源。

`/api/v1` 全线（106+ 端点）共用同一套错误码。**不要在路由里手写数字**，
一律用这里的 ``ErrorCode`` 与 ``bad_param`` / ``not_found`` 等快捷构造函数：

    raise bad_param("point 必须是 56 点清单里的 ID", hint="见 GET /api/v1/spc/limits")

抛出的 ``ApiError`` 由 ``routes.api_v1.__init__`` 注册的异常处理器统一渲染成
``{code, data:null, message, error:{...}}``，HTTP 状态由 ``HTTP_STATUS`` 决定。

## 为什么错误码不是 HTTP 状态码

前端 ``src/api/http.js`` 的拆包逻辑是：

    if ('code' in payload && 'data' in payload) {
      if (payload.code !== 0 && payload.code !== 200) throw new ApiError(...)
      return payload.data
    }

也就是说它**先看 ``code`` 再决定要不要抛**，HTTP 状态只影响 ``resp.ok``。
若只回 HTTP 400 而不带 ``code``，前端会把错误响应当成正常数据返回。
因此：**成功与失败都必须同时有 ``code`` 和 ``data`` 键**（失败时 ``data`` 为 ``null``）。

## 码段约定

| 段 | 用途 |
|---|---|
| ``0`` | 成功 |
| ``4xxxx`` | 客户端问题（参数/时间/点位/枚举/鉴权/权限/不存在/冲突） |
| ``5xxxx`` | 服务端问题（内部错误/未实现/依赖不可用） |
| ``4000x`` 尾数 | 同一段内的具体原因，按登记顺序追加，**不复用不删除** |
"""
from __future__ import annotations

import enum
from typing import Any, Final

__all__ = [
    "ErrorCode",
    "HTTP_STATUS",
    "HTTP_STATUS_TO_CODE",
    "DEFAULT_HINTS",
    "ApiError",
    "http_status_of",
    "code_for_http_status",
    "symbol_of",
    "default_hint",
    "is_ok",
    "bad_param",
    "bad_time_range",
    "unknown_point",
    "unknown_enum",
    "cypher_forbidden",
    "unauthorized",
    "path_forbidden",
    "role_denied",
    "not_found",
    "conflict",
    "unprocessable",
    "rate_limited",
    "payload_too_large",
    "internal",
    "not_implemented",
    "store_unavailable",
    "agent_unavailable",
    "notify_unavailable",
]


class ErrorCode(enum.IntEnum):
    """业务错误码。值即对外 ``code``，**永不修改已发布的数字**。"""

    OK = 0

    # ── 4xxxx 客户端 ──
    BAD_PARAM = 40001
    BAD_TIME_RANGE = 40002
    UNKNOWN_POINT = 40003
    UNKNOWN_ENUM = 40004
    CYPHER_FORBIDDEN = 40005
    UNAUTHORIZED = 40101
    PATH_FORBIDDEN = 40301
    ROLE_DENIED = 40302
    NOT_FOUND = 40401
    CONFLICT = 40901
    UNPROCESSABLE = 42201
    PAYLOAD_TOO_LARGE = 41301
    RATE_LIMITED = 42901

    # ── 5xxxx 服务端 ──
    INTERNAL = 50001
    NOT_IMPLEMENTED = 50101
    STORE_UNAVAILABLE = 50301
    AGENT_UNAVAILABLE = 50302
    NOTIFY_UNAVAILABLE = 50303


#: 业务码 → HTTP 状态。未登记的码回退 500（宁可视作服务端问题也不静默成功）。
HTTP_STATUS: Final[dict[int, int]] = {
    ErrorCode.OK: 200,
    ErrorCode.BAD_PARAM: 400,
    ErrorCode.BAD_TIME_RANGE: 400,
    ErrorCode.UNKNOWN_POINT: 400,
    ErrorCode.UNKNOWN_ENUM: 400,
    ErrorCode.CYPHER_FORBIDDEN: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.PATH_FORBIDDEN: 403,
    ErrorCode.ROLE_DENIED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.UNPROCESSABLE: 422,
    ErrorCode.PAYLOAD_TOO_LARGE: 413,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL: 500,
    ErrorCode.NOT_IMPLEMENTED: 501,
    ErrorCode.STORE_UNAVAILABLE: 503,
    ErrorCode.AGENT_UNAVAILABLE: 503,
    ErrorCode.NOTIFY_UNAVAILABLE: 503,
}


#: 每个码的默认处置建议。``hint`` 是给人看的下一步动作，不是技术细节。
DEFAULT_HINTS: Final[dict[int, str]] = {
    ErrorCode.OK: "",
    ErrorCode.BAD_PARAM: "检查查询串/请求体的字段名与取值范围",
    ErrorCode.BAD_TIME_RANGE: "start 不得晚于 end，且窗口不得超出数据覆盖范围（2026-08-13 ~ 2026-11-12）",
    ErrorCode.UNKNOWN_POINT: "点位 ID 取自 GET /api/v1/spc/limits 或 GET /dict/point_dictionary",
    ErrorCode.UNKNOWN_ENUM: "枚举值取自 GET /dict/enum_dictionary",
    ErrorCode.CYPHER_FORBIDDEN: "只读白名单只允许 MATCH/RETURN/WITH/WHERE/ORDER/LIMIT，禁止 CREATE/MERGE/SET/DELETE/CALL",
    ErrorCode.UNAUTHORIZED: "请重新登录，浏览器会自动携带 HttpOnly 会话 Cookie",
    ErrorCode.PATH_FORBIDDEN: "只能访问 DOWNLOAD_ROOTS 白名单目录下的白名单后缀文件",
    ErrorCode.ROLE_DENIED: "该字段/该知识域对当前登录角色不可见",
    ErrorCode.NOT_FOUND: "确认资源 ID 是否正确、数据是否已落库",
    ErrorCode.CONFLICT: "同一幂等键已存在，或目标记录已被锁定（如 is_locked=1 的控制限）",
    ErrorCode.UNPROCESSABLE: "当前状态不允许该操作（例如对已闭环工单重复验证）",
    ErrorCode.PAYLOAD_TOO_LARGE: "请求体或上传文件超过允许的最大字节数",
    ErrorCode.RATE_LIMITED: "并发或访问频率已达上限，请稍后重试",
    ErrorCode.INTERNAL: "查看服务端日志（JAC_LOG_LEVEL=INFO）",
    ErrorCode.NOT_IMPLEMENTED: "该能力已在 OpenAPI 登记但实现尚未交付，见响应里的 hint 字段",
    ErrorCode.STORE_UNAVAILABLE: "检查 MySQL / TDengine / Neo4j 连通性（GET /health?deep=1）",
    ErrorCode.AGENT_UNAVAILABLE: "Agent 装配失败或 LLM 密钥缺失，见 GET /health 的 checks.llm_key",
    ErrorCode.NOTIFY_UNAVAILABLE: "检查通知渠道配置（GET /api/v1/notify/channels）与 SMTP/阿里云短信凭据",
}


def http_status_of(code: int | None) -> int:
    """业务码 → HTTP 状态。

    未知码回退 500（宁可视作服务端问题也不静默成功）；
    ``None`` 例外——视为代码 0（OK），因为旧端点返回裸 JSON 时确实不带 ``code``。
    注意本函数**不做**“数字是否登记”以外的校验，所以 0/200 都会返回 200。
    """
    try:
        return HTTP_STATUS.get(int(code or 0), 500)
    except (TypeError, ValueError):
        return 500


#: HTTP 状态 → 首选业务码（反查用）。
#: 同一状态对应多个码时取**语义最泛**的那个（400 取 BAD_PARAM 而不是 BAD_TIME_RANGE），
#: 因为反查场景（Starlette ``HTTPException``）只知道状态不知道具体原因。
HTTP_STATUS_TO_CODE: Final[dict[int, ErrorCode]] = {
    400: ErrorCode.BAD_PARAM,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.PATH_FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.CONFLICT,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    422: ErrorCode.UNPROCESSABLE,
    429: ErrorCode.RATE_LIMITED,
    500: ErrorCode.INTERNAL,
    501: ErrorCode.NOT_IMPLEMENTED,
    503: ErrorCode.STORE_UNAVAILABLE,
}


def code_for_http_status(status: int | None) -> ErrorCode:
    """HTTP 状态 → 业务码。

    存在的意义：路由里抛 ``HTTPException(403, ...)`` 时，若不反查，响应会出现
    **HTTP 403 + 业务码 40001（BAD_PARAM）** 这种状态与语义相互矛盾的情况；
    调用方按 ``error.code`` 分支时会把权限问题当成参数问题。
    未登记的状态：5xx → INTERNAL，其余 → BAD_PARAM。
    """
    try:
        s = int(status or 500)
    except (TypeError, ValueError):
        return ErrorCode.INTERNAL
    if s in HTTP_STATUS_TO_CODE:
        return HTTP_STATUS_TO_CODE[s]
    return ErrorCode.INTERNAL if s >= 500 else ErrorCode.BAD_PARAM


def symbol_of(code: int | None) -> str:
    """业务码 → 符号名（``BAD_PARAM`` 等）；未知码返回 ``"UNKNOWN"``。"""
    try:
        return ErrorCode(int(code or 0)).name
    except (TypeError, ValueError):
        return "UNKNOWN"


def default_hint(code: int | None) -> str:
    """业务码 → 默认提示。"""
    try:
        return DEFAULT_HINTS.get(int(code or 0), "")
    except (TypeError, ValueError):
        return ""


def is_ok(code: int | None) -> bool:
    """``0`` / ``200`` 都算成功（兼容前端对 ``code===200`` 的放行）。"""
    try:
        return int(code or 0) in (0, 200)
    except (TypeError, ValueError):
        return False


class ApiError(Exception):
    """业务异常。抛出后由 ``/api/v1`` 的异常处理器渲染成统一错误包络。

    Args:
        code: ``ErrorCode`` 成员或其整数值。
        message: 面向用户的单句说明（中文，不含堆栈）。
        hint: 面向调用方的处置建议；``None`` 时取 ``DEFAULT_HINTS``。
        detail: 调试细节（如触发校验的原始值）；生产环境只输出摘要。
        http_status: 覆盖默认 HTTP 状态（极少用，例如把 NOT_FOUND 降级成 200 空结果）。
    """

    __slots__ = ("code", "message", "hint", "detail", "http_status")

    def __init__(
        self,
        code: int | ErrorCode,
        message: str,
        *,
        hint: str | None = None,
        detail: Any = None,
        http_status: int | None = None,
    ) -> None:
        try:
            code_int = int(code)
        except (TypeError, ValueError):  # pragma: no cover - 防御：
            code_int = int(ErrorCode.INTERNAL)
        self.code = code_int
        self.message = str(message or symbol_of(code_int))
        self.hint = default_hint(code_int) if hint is None else str(hint)
        self.detail = detail
        self.http_status = int(http_status) if http_status is not None else http_status_of(code_int)
        super().__init__(self.message)

    # ── 派生属性 ──
    @property
    def symbol(self) -> str:
        return symbol_of(self.code)

    def to_payload(self, *, trace_id: str | None = None) -> dict[str, Any]:
        """渲染成前端可直接消费的错误包络（**必带 ``data: null``**）。"""
        error: dict[str, Any] = {
            "code": self.code,
            "symbol": self.symbol,
            "message": self.message,
            "hint": self.hint,
        }
        if self.detail is not None:
            error["detail"] = self.detail if isinstance(self.detail, (str, int, float, bool, list, dict)) else str(self.detail)
        payload: dict[str, Any] = {
            "code": self.code,
            "data": None,
            "message": self.message,
            "error": error,
        }
        if trace_id:
            payload["meta"] = {"trace_id": trace_id}
        return payload

    def __str__(self) -> str:  # pragma: no cover - 仅日志
        return f"[{self.code} {self.symbol}] {self.message}"

    def __repr__(self) -> str:  # pragma: no cover - 仅调试
        return f"ApiError(code={self.code}, message={self.message!r})"


# ============================================================
# 快捷构造函数（推荐用法：``raise bad_param(...)``）
# ============================================================
def _make(code: ErrorCode, message: str, *, hint: str | None = None,
          detail: Any = None, http_status: int | None = None) -> ApiError:
    return ApiError(code, message, hint=hint, detail=detail, http_status=http_status)


def bad_param(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.BAD_PARAM, message, hint=hint, detail=detail)


def bad_time_range(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.BAD_TIME_RANGE, message, hint=hint, detail=detail)


def unknown_point(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.UNKNOWN_POINT, message, hint=hint, detail=detail)


def unknown_enum(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.UNKNOWN_ENUM, message, hint=hint, detail=detail)


def cypher_forbidden(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.CYPHER_FORBIDDEN, message, hint=hint, detail=detail)


def unauthorized(message: str = "缺少或错误的访问令牌", *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.UNAUTHORIZED, message, hint=hint, detail=detail)


def path_forbidden(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.PATH_FORBIDDEN, message, hint=hint, detail=detail)


def role_denied(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.ROLE_DENIED, message, hint=hint, detail=detail)


def not_found(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.NOT_FOUND, message, hint=hint, detail=detail)


def conflict(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.CONFLICT, message, hint=hint, detail=detail)


def unprocessable(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.UNPROCESSABLE, message, hint=hint, detail=detail)


def rate_limited(message: str = "并发已达上限，请稍后重试", *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.RATE_LIMITED, message, hint=hint, detail=detail)


def payload_too_large(message: str = "请求体过大", *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.PAYLOAD_TOO_LARGE, message, hint=hint, detail=detail)


def internal(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.INTERNAL, message, hint=hint, detail=detail)


def not_implemented(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.NOT_IMPLEMENTED, message, hint=hint, detail=detail)


def store_unavailable(message: str, *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.STORE_UNAVAILABLE, message, hint=hint, detail=detail)


def agent_unavailable(message: str = "Agent 尚未初始化", *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.AGENT_UNAVAILABLE, message, hint=hint, detail=detail)


def notify_unavailable(message: str = "通知渠道发送失败", *, hint: str | None = None, detail: Any = None) -> ApiError:
    return _make(ErrorCode.NOTIFY_UNAVAILABLE, message, hint=hint, detail=detail)
