"""类型化错误体系。

所有业务异常都继承 AppError，携带机器可读 code、HTTP 状态码与安全的消息。
全局异常处理器负责把它们序列化成统一结构，绝不把堆栈或内部细节回传给客户端。
"""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    """应用级异常基类。"""

    status_code: int = 500
    code: str = "INTERNAL_ERROR"
    message: str = "服务内部错误"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details
        super().__init__(self.message)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
            }
        }
        if self.details is not None:
            payload["error"]["details"] = self.details
        return payload


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"
    message = "请求参数不合法"


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"
    message = "未认证或凭证已失效"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"
    message = "没有权限执行该操作"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message = "资源不存在"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"
    message = "资源冲突"


class RateLimitedError(AppError):
    status_code = 429
    code = "RATE_LIMITED"
    message = "请求过于频繁，请稍后再试"


class SkillNotFoundError(NotFoundError):
    code = "SKILL_NOT_FOUND"
    message = "技能不存在"


class AlreadyInstalledError(ConflictError):
    code = "ALREADY_INSTALLED"
    message = "该技能已安装"


class NotInstalledError(ConflictError):
    code = "NOT_INSTALLED"
    message = "该技能尚未安装"


class EmailAlreadyRegisteredError(ConflictError):
    code = "EMAIL_ALREADY_REGISTERED"
    message = "该邮箱已注册"


class InvalidCredentialsError(UnauthorizedError):
    code = "INVALID_CREDENTIALS"
    message = "邮箱或密码不正确"


class TokenExpiredError(UnauthorizedError):
    code = "TOKEN_EXPIRED"
    message = "登录状态已过期，请重新登录"


class InvalidTokenError(UnauthorizedError):
    code = "INVALID_TOKEN"
    message = "令牌无效"


class DatabaseError(AppError):
    status_code = 500
    code = "DATABASE_ERROR"
    message = "数据库操作失败"


class ActivationError(AppError):
    status_code = 500
    code = "ACTIVATION_FAILED"
    message = "技能生效失败"


class InvalidPathError(ValidationError):
    code = "INVALID_PATH"
    message = "路径不合法或越界"
