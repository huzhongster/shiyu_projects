# -*- coding: utf-8 -*-
"""预签发 Token 管理。

本工具不注册账号、不猜口令、不读取验证码。测试账号与 Token 由环境隔离的
运维流程提供；角色以 /auth/me 返回为准，不信任配置里的角色名。
"""
from __future__ import annotations

from .config import Config
from .errors import Blocked


class AuthProvider:
    """认证提供者接口。

    当前只实现预签发 Bearer Token 兼容 provider；Cookie + 设备签名登录适配
    按项目确认暂缓，后续新增 provider 时复用同一接口，不改动用例主体。
    """

    mode = "bearer"
    implemented = True

    def roles(self) -> list[str]:
        raise NotImplementedError

    def token(self, role: str) -> str:
        raise NotImplementedError

    def any(self, *, non_admin: bool = False) -> tuple[str, str]:
        raise NotImplementedError

    def write_role(self) -> tuple[str, str]:
        raise NotImplementedError

    def describe(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "implemented": self.implemented,
            "roles": self.roles(),
            "note": "Cookie + 设备签名登录适配暂缓；当前仅支持预签发 Token",
        }


class TokenStore(AuthProvider):
    mode = "bearer"

    def __init__(self, config: Config):
        self._tokens = config.tokens()
        self._default_order = [
            str(x) for x in (config.section("auth").get("default_roles") or [])
        ]
        self._verified: dict[str, str] = {}

    def roles(self) -> list[str]:
        return sorted(self._tokens)

    def token(self, role: str) -> str:
        value = self._tokens.get(role)
        if not value:
            raise Blocked(
                f"未提供角色 {role} 的 Token（环境变量未设置或未配置 auth.tokens）"
            )
        return value

    def any(self, *, non_admin: bool = False) -> tuple[str, str]:
        order = [r for r in self._default_order if r in self._tokens]
        order += [r for r in sorted(self._tokens) if r not in order]
        if non_admin:
            order = [r for r in order if r != "admin"]
        if not order:
            raise Blocked("没有可用的预签发 Token")
        role = order[0]
        return role, self._tokens[role]

    def write_role(self) -> tuple[str, str]:
        order = [r for r in self._default_order if r in ("admin", "quality", "process", "engineer")]
        order += [r for r in ("admin", "quality", "process", "engineer") if r in self._tokens and r not in order]
        if not order:
            raise Blocked("写入用例需要 admin/quality/process/engineer 之一的 Token")
        role = order[0]
        return role, self._tokens[role]
