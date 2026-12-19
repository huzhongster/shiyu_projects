# -*- coding: utf-8 -*-
"""routes.user_admin_routes — /api/users 兼容代理端点（P1-4 抽取）。

账号数据仍由 auth.models（user_db）提供，保持与旧版完全一致的响应结构。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

import auth.models as user_db
from core.request_context import _extract_user_id_from_request

router = APIRouter(tags=["用户管理"])
logger = logging.getLogger("deepagent_plc")

# ============================================================
# 用户管理 API（/api/users 兼容前端调用）
# ============================================================
# 注：auth/auth_routes.py 中也有同名路由但 prefix=/auth，
# 前端统一使用 /api 前缀，此处提供兼容代理。

from auth import models as user_db
from fastapi import Query as _Query


def _check_rbac_or_admin(user_id: int) -> None:
    """校验用户是否具有 RBAC 角色或 admin 身份，否则抛 403"""
    try:
        from auth import permission_models as pm
        roles = pm.get_user_roles(user_id)
        if roles:
            return
    except Exception:
        pass
    # 兜底：检查旧 users.role 字段
    user_info = user_db.get_user_by_id(user_id)
    if user_info and user_info.get("role") == "admin":
        return
    raise HTTPException(status_code=403, detail="需要管理员或 RBAC 角色权限")


class UserUpdateRequest(BaseModel):
    """用户信息更新请求（/api 前缀兼容）"""
    username: str | None = Field(None, min_length=2, max_length=64)
    password: str | None = Field(None, min_length=6, max_length=128)
    phone: str | None = Field(None, max_length=20)
    email: str | None = Field(None, max_length=128)
    enterprise: str | None = Field(None, max_length=128)
    role: str | None = Field(None, description="admin / operator / viewer")
    is_active: int | None = Field(None, ge=0, le=1, description="1=启用 0=禁用")


@router.get("/api/users")
async def api_list_users(
    request: Request,
    page: int = _Query(1, ge=1),
    page_size: int = _Query(20, ge=1, le=100),
    keyword: str = _Query(""),
    enterprise: str = _Query(""),
    role: str = _Query(""),
    is_active: int | None = _Query(None),
):
    """分页查询用户列表（需登录）"""
    _extract_user_id_from_request(request)  # 只需登录验证
    return user_db.list_users(
        page=page,
        page_size=page_size,
        keyword=keyword,
        enterprise=enterprise,
        role=role,
        is_active=is_active,
    )


@router.get("/api/users/{user_id}")
async def api_get_user(user_id: int, request: Request):
    """获取用户详情"""
    _extract_user_id_from_request(request)
    full_user = user_db.get_user_by_id(user_id)
    if not full_user:
        raise HTTPException(status_code=404, detail="用户不存在")
    full_user.pop("password_hash", None)
    return {"success": True, "data": full_user}


@router.put("/api/users/{user_id}")
async def api_update_user(user_id: int, req: UserUpdateRequest, request: Request):
    """更新用户信息（需 RBAC 角色权限）"""
    user_id_from_token = _extract_user_id_from_request(request)
    if not user_id_from_token:
        raise HTTPException(status_code=401, detail="未登录")
    _check_rbac_or_admin(user_id_from_token)

    result = user_db.update_user(
        user_id=user_id,
        username=req.username,
        password=req.password,
        phone=req.phone,
        email=req.email,
        enterprise=req.enterprise,
        role=req.role,
        is_active=req.is_active,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    return result


@router.delete("/api/users/{user_id}")
async def api_delete_user(user_id: int, request: Request):
    """删除用户（需 RBAC 角色权限）"""
    user_id_from_token = _extract_user_id_from_request(request)
    if not user_id_from_token:
        raise HTTPException(status_code=401, detail="未登录")
    _check_rbac_or_admin(user_id_from_token)

    result = user_db.delete_user(user_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "用户不存在"))
    return result

