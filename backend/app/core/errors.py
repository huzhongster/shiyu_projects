"""类型化错误体系：客户端只看到规范化结构，绝不暴露堆栈。"""
from __future__ import annotations

from typing import Any

from app.i18n.messages import tmsg


class AppError(Exception):
    """所有业务异常基类。"""

    status_code: int = 500
    code: str = "INTERNAL_ERROR"
    message_key: str = "error.internal"
    message: str = "服务器内部错误"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        self.message = message or tmsg(self.message_key)
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details
        super().__init__(self.message)

    def to_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            body["details"] = self.details
        return body


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"
    message_key = "error.validation"
    message = "请求参数校验失败"


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"
    message_key = "error.unauthorized"
    message = "未认证或凭证已失效"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"
    message_key = "error.forbidden"
    message = "当前角色无权执行该操作"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message_key = "error.notFound"
    message = "资源不存在"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"
    message_key = "error.conflict"
    message = "资源状态冲突"


class RateLimitError(AppError):
    status_code = 429
    code = "RATE_LIMITED"
    message_key = "error.rateLimited"
    message = "请求过于频繁，请稍后重试"
