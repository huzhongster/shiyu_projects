# -*- coding: utf-8 -*-
"""
多租户上下文管理
================
提供 TenantContext 数据结构和 TenantManager，贯穿认证 → 权限 → 数据访问全链路。

设计原则：
  - 从 JWT token 中提取 tenant_id，注入到请求上下文中
  - TenantManager 负责租户/工作空间的 CRUD 操作
  - 与现有 auth 模块集成，向后兼容（无 tenant_id 时回退到默认租户）
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

logger = logging.getLogger("deepagent_plc.tenant_manager")

# ── 默认租户 ID（当 JWT 中不含 tenant_id 时回退） ──
DEFAULT_TENANT_ID = "default"


@dataclass
class TenantContext:
    """
    租户上下文 — 贯穿整个请求生命周期。

    从 JWT token 中解析，注入到 agent config 的 user_context 中。
    """
    tenant_id: str = DEFAULT_TENANT_ID
    tenant_name: str = ""                       # 租户显示名称
    workspace_id: str = ""                      # 当前工作空间ID（可选）
    user_id: int = 0
    username: str = ""
    roles: list[str] = field(default_factory=list)
    plan: str = "basic"                         # basic / pro / enterprise
    # 该租户已注册的数据源 ID 列表
    data_source_ids: list[str] = field(default_factory=list)

    @property
    def is_authenticated(self) -> bool:
        return self.user_id > 0

    @property
    def is_default_tenant(self) -> bool:
        return self.tenant_id == DEFAULT_TENANT_ID

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "tenant_name": self.tenant_name,
            "workspace_id": self.workspace_id,
            "user_id": self.user_id,
            "username": self.username,
            "roles": self.roles,
            "plan": self.plan,
            "data_source_ids": self.data_source_ids,
        }


def get_tenant_context_from_token(
    user_info: dict[str, Any] | None,
    tenant_id: str | None = None,
) -> TenantContext:
    """
    从 JWT 用户信息和请求参数构建 TenantContext。

    Args:
        user_info: get_user_from_token() 的返回结果
        tenant_id: 请求中显式传入的 tenant_id（如 header X-Tenant-ID）

    Returns:
        TenantContext 实例，未认证时返回默认空上下文
    """
    if not user_info:
        return TenantContext()

    # 优先使用显式传入的 tenant_id，其次从 user_info 中提取
    resolved_tenant = (
        tenant_id
        or user_info.get("tenant_id")
        or DEFAULT_TENANT_ID
    )

    return TenantContext(
        tenant_id=resolved_tenant,
        tenant_name=user_info.get("tenant_name", ""),
        user_id=int(user_info.get("user_id", 0)),
        username=user_info.get("username", ""),
        roles=user_info.get("roles", []),
    )


class TenantManager:
    """
    租户管理器 — 负责租户 / 工作空间的 CRUD。

    当前为内存实现（后续可改为 MySQL 持久化）。
    """

    def __init__(self) -> None:
        self._tenants: dict[str, dict[str, Any]] = {}
        # 注册默认租户
        self._tenants[DEFAULT_TENANT_ID] = {
            "tenant_id": DEFAULT_TENANT_ID,
            "tenant_name": "默认租户",
            "plan": "enterprise",
            "status": "active",
            "created_at": datetime.now().isoformat(),
        }

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        """获取租户信息。"""
        return self._tenants.get(tenant_id)

    def register_tenant(
        self,
        tenant_id: str,
        tenant_name: str,
        plan: str = "basic",
    ) -> dict[str, Any]:
        """注册新租户。"""
        if tenant_id in self._tenants:
            logger.warning("租户已存在，将覆盖 | tenant_id=%s", tenant_id)

        tenant_info = {
            "tenant_id": tenant_id,
            "tenant_name": tenant_name,
            "plan": plan,
            "status": "active",
            "created_at": datetime.now().isoformat(),
        }
        self._tenants[tenant_id] = tenant_info
        logger.info("租户已注册 | tenant_id=%s name=%s plan=%s",
                    tenant_id, tenant_name, plan)
        return tenant_info

    def list_tenants(self) -> list[dict[str, Any]]:
        """列出所有租户。"""
        return list(self._tenants.values())

    def tenant_exists(self, tenant_id: str) -> bool:
        """检查租户是否存在。"""
        return tenant_id in self._tenants


# ── 模块级单例 ──

_default_tenant_manager: TenantManager | None = None


def get_default_tenant_manager() -> TenantManager:
    """获取全局 TenantManager 单例。"""
    global _default_tenant_manager
    if _default_tenant_manager is None:
        _default_tenant_manager = TenantManager()
    return _default_tenant_manager
