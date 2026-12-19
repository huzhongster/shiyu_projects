"""
权限管理 API 路由
=================
提供资产管理、角色管理、权限分配、审计日志查询的 HTTP 接口。

端点列表：
  # 资产管理
  GET    /api/assets                          - 列出所有资产
  POST   /api/assets                          - 注册新资产 [admin]
  PUT    /api/assets/{asset_id}               - 更新资产 [admin]
  DELETE /api/assets/{asset_id}               - 删除资产 [admin]
  
  # 角色管理
  GET    /api/roles                           - 列出所有角色
  POST   /api/roles                           - 创建角色 [admin]
  PUT    /api/roles/{role_id}                 - 更新角色 [admin]
  DELETE /api/roles/{role_id}                 - 删除角色 [admin]
  
  # 权限分配
  GET    /api/roles/{role_id}/permissions     - 查看角色权限
  PUT    /api/roles/{role_id}/permissions     - 批量更新角色权限 [admin]
  POST   /api/roles/{role_id}/permissions/{asset_id} - 添加单个权限 [admin]
  DELETE /api/roles/{role_id}/permissions/{asset_id} - 移除权限 [admin]
  
  # 用户-角色
  GET    /api/users                           - 列出所有用户 [admin]
  GET    /api/users/{user_id}/roles           - 查看用户角色
  PUT    /api/users/{user_id}/roles           - 设置用户角色 [admin]
  POST   /api/roles/{role_id}/users           - 角色批量绑定用户 [admin]
  DELETE /api/roles/{role_id}/users/{user_id} - 解除用户角色绑定 [admin]
  
  # 审计日志
  GET    /api/audit/access-logs               - 查询审计日志 [admin]
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import permission_models as pm
from . import menu_models as mm
from . import models as um
from .permission_checker import get_permission_checker
from .auth_routes import _get_current_user, _require_admin, _require_rbac_role

logger = logging.getLogger("deepagent_plc.permission_routes")

router = APIRouter(prefix="/api", tags=["权限管理"])


# ============================================================
# 请求/响应模型
# ============================================================

class AssetCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="资产名称")
    asset_type: str = Field(..., description="类型: database_table | file_directory | file_path")
    asset_identifier: str = Field(..., min_length=1, max_length=512, description="表名或目录绝对路径")
    description: str = Field(default="", max_length=512)
    is_sensitive: int = Field(default=0, ge=0, le=1, description="1=敏感资产")


class AssetUpdateRequest(BaseModel):
    name: str | None = Field(None, max_length=128)
    description: str | None = Field(None, max_length=512)
    is_sensitive: int | None = Field(None, ge=0, le=1)


class RoleCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=32, description="角色名")
    description: str = Field(default="", max_length=255)


class RoleUpdateRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=32)
    description: str | None = Field(None, max_length=255)


class PermissionItem(BaseModel):
    asset_id: int
    can_read: int = Field(default=0, ge=0, le=1)
    can_write: int = Field(default=0, ge=0, le=1)
    can_admin: int = Field(default=0, ge=0, le=1)


class BatchPermissionRequest(BaseModel):
    permissions: list[PermissionItem]


class UserRolesRequest(BaseModel):
    role_ids: list[int] = Field(..., description="角色ID列表")


class RoleUsersRequest(BaseModel):
    user_ids: list[int] = Field(..., description="用户ID列表")


# ============================================================
# 1. 资产管理
# ============================================================

@router.get("/assets", summary="列出所有资产")
async def list_assets(
    asset_type: str = Query(default="", description="筛选类型"),
    _user: dict = Depends(_get_current_user),
):
    """列出所有已注册的资产，可按类型筛选"""
    data = pm.list_assets(asset_type) if asset_type else pm.list_assets()
    return {"success": True, "data": data, "total": len(data)}


@router.post("/assets", summary="注册新资产")
async def create_asset(
    req: AssetCreateRequest,
    _admin: dict = Depends(_require_admin),
):
    """注册新的数据资产（数据库表或文件目录）"""
    result = pm.create_asset(
        name=req.name,
        asset_type=req.asset_type,
        asset_identifier=req.asset_identifier,
        description=req.description,
        is_sensitive=req.is_sensitive,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建失败"))
    
    # 清除权限缓存
    get_permission_checker().invalidate_cache()
    
    logger.info("资产注册成功 | name=%s type=%s identifier=%s",
                req.name, req.asset_type, req.asset_identifier)
    return result


@router.put("/assets/{asset_id}", summary="更新资产")
async def update_asset(
    asset_id: int,
    req: AssetUpdateRequest,
    _admin: dict = Depends(_require_admin),
):
    """更新已注册资产的信息"""
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    result = pm.update_asset(asset_id, **updates)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    get_permission_checker().invalidate_cache()
    return result


@router.delete("/assets/{asset_id}", summary="删除资产")
async def delete_asset(
    asset_id: int,
    _admin: dict = Depends(_require_admin),
):
    """删除已注册的资产（同时删除关联权限）"""
    result = pm.delete_asset(asset_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "删除失败"))
    get_permission_checker().invalidate_cache()
    return result


# ============================================================
# 2. 角色管理
# ============================================================

@router.get("/roles", summary="列出所有角色")
async def list_roles(_user: dict = Depends(_get_current_user)):
    """列出所有角色"""
    data = pm.list_roles()
    return {"success": True, "data": data, "total": len(data)}


@router.post("/roles", summary="创建角色")
async def create_role(
    req: RoleCreateRequest,
    _admin: dict = Depends(_require_admin),
):
    """创建自定义角色"""
    result = pm.create_role(name=req.name, description=req.description)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建失败"))
    get_permission_checker().invalidate_cache()
    logger.info("角色创建成功 | name=%s", req.name)
    return result


@router.put("/roles/{role_id}", summary="更新角色")
async def update_role(
    role_id: int,
    req: RoleUpdateRequest,
    _admin: dict = Depends(_require_admin),
):
    """更新角色名称或描述"""
    result = pm.update_role(role_id, name=req.name or "", description=req.description or "")
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    get_permission_checker().invalidate_cache()
    return result


@router.delete("/roles/{role_id}", summary="删除角色")
async def delete_role(
    role_id: int,
    _admin: dict = Depends(_require_admin),
):
    """删除角色（系统内置角色不可删除）"""
    result = pm.delete_role(role_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "删除失败"))
    get_permission_checker().invalidate_cache()
    return result


# ============================================================
# 3. 权限分配
# ============================================================

@router.get("/roles/{role_id}/permissions", summary="查看角色权限")
async def get_role_permissions(
    role_id: int,
    _user: dict = Depends(_get_current_user),
):
    """获取某角色的所有资产权限"""
    perms = pm.get_role_permissions(role_id)
    matrix = pm.get_role_permissions_matrix(role_id)
    return {"success": True, "data": perms, "matrix": matrix}


@router.put("/roles/{role_id}/permissions", summary="批量更新角色权限")
async def batch_set_role_permissions(
    role_id: int,
    req: BatchPermissionRequest,
    _admin: dict = Depends(_require_admin),
):
    """批量设置角色的资产权限（覆盖式更新）"""
    result = pm.batch_set_role_permissions(
        role_id,
        [p.model_dump() for p in req.permissions],
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    get_permission_checker().invalidate_cache()
    return result


@router.post("/roles/{role_id}/permissions/{asset_id}", summary="添加/更新单个权限")
async def set_single_permission(
    role_id: int,
    asset_id: int,
    req: PermissionItem,
    _admin: dict = Depends(_require_admin),
):
    """为角色添加或更新对某个资产的权限"""
    result = pm.set_role_permission(
        role_id, asset_id,
        can_read=req.can_read, can_write=req.can_write, can_admin=req.can_admin,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "操作失败"))
    get_permission_checker().invalidate_cache()
    return result


@router.delete("/roles/{role_id}/permissions/{asset_id}", summary="移除权限")
async def remove_permission(
    role_id: int,
    asset_id: int,
    _admin: dict = Depends(_require_admin),
):
    """移除角色对某个资产的权限"""
    result = pm.delete_role_permission(role_id, asset_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "操作失败"))
    get_permission_checker().invalidate_cache()
    return result


# ============================================================
# 4. 用户-角色关联
# ============================================================

@router.get("/users", summary="列出所有用户")
async def list_users(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=200, description="每页数量"),
    keyword: str = Query(default="", description="关键字搜索（用户名/手机/邮箱/企业）"),
    enterprise: str = Query(default="", description="企业筛选"),
    role: str = Query(default="", description="角色筛选"),
    is_active: int | None = Query(default=None, description="状态筛选: 1=启用 0=禁用"),
    _user: dict = Depends(_require_rbac_role),
):
    """分页查询用户列表，支持多条件筛选（需 RBAC 角色权限）"""
    return um.list_users(
        page=page,
        page_size=page_size,
        keyword=keyword,
        enterprise=enterprise,
        role=role,
        is_active=is_active,
    )


@router.get("/users/{user_id}/roles", summary="查看用户角色")
async def get_user_roles(
    user_id: int,
    _user: dict = Depends(_get_current_user),
):
    """获取用户的所有角色"""
    roles = pm.get_user_roles_detailed(user_id)
    role_names = pm.get_user_roles(user_id)
    return {"success": True, "data": roles, "role_names": role_names}


@router.put("/users/{user_id}/roles", summary="设置用户角色")
async def set_user_roles(
    user_id: int,
    req: UserRolesRequest,
    _user: dict = Depends(_require_rbac_role),
):
    """设置用户的角色（覆盖式，需 RBAC 角色权限）"""
    result = pm.set_user_roles(user_id, req.role_ids)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "设置失败"))
    get_permission_checker().invalidate_cache(user_id)
    return result


@router.post("/roles/{role_id}/users", summary="角色绑定多个用户")
async def bind_role_users(
    role_id: int,
    req: RoleUsersRequest,
    _user: dict = Depends(_require_rbac_role),
):
    """将一个角色批量绑定到多个用户（upsert，已存在则跳过，需 RBAC 角色权限）"""
    if not req.user_ids:
        raise HTTPException(status_code=400, detail="user_ids 不能为空")
    result = pm.bind_users_to_role(role_id, req.user_ids)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "绑定失败"))
    # 清除所有受影响用户的权限缓存
    for uid in req.user_ids:
        get_permission_checker().invalidate_cache(uid)
    return result


@router.delete("/roles/{role_id}/users/{user_id}", summary="解除用户角色绑定")
async def unbind_role_user(
    role_id: int,
    user_id: int,
    _user: dict = Depends(_require_rbac_role),
):
    """删除用户与角色的绑定关系（需 RBAC 角色权限）"""
    result = pm.remove_user_from_role(role_id, user_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "解绑失败"))
    # 清除权限缓存
    get_permission_checker().invalidate_cache(user_id)
    return result


@router.get("/roles/{role_id}/users", summary="查询角色下的所有用户")
async def get_users_by_role(
    role_id: int,
    _user: dict = Depends(_get_current_user),
):
    """根据角色 ID 查询该角色下绑定的所有用户（登录即可访问）"""
    # 验证角色是否存在
    roles = pm.list_roles()
    if not any(r.get("id") == role_id for r in roles):
        raise HTTPException(status_code=404, detail=f"角色不存在: role_id={role_id}")
    users = pm.get_users_by_role(role_id)
    return {"success": True, "data": users, "total": len(users)}


# ============================================================
# 5. 审计日志
# ============================================================

@router.get("/audit/access-logs", summary="查询审计日志")
async def query_audit_logs(
    user_id: int = Query(default=0, description="按用户ID筛选"),
    action: str = Query(default="", description="按操作类型筛选: READ/WRITE/DENIED"),
    start_date: str = Query(default="", description="开始日期 YYYY-MM-DD"),
    end_date: str = Query(default="", description="结束日期 YYYY-MM-DD"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _admin: dict = Depends(_require_admin),
):
    """查询访问审计日志（需管理员权限）"""
    return pm.query_audit_logs(
        user_id=user_id, action=action,
        start_date=start_date, end_date=end_date,
        page=page, page_size=page_size,
    )


# ============================================================
# 6. 菜单管理
# ============================================================

class MenuCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="菜单编码")
    name_zh: str = Field(default="", max_length=128)
    name_en: str = Field(default="", max_length=128)
    file_path: str = Field(default="", max_length=512)
    menu_group: str = Field(default="", max_length=64)
    desc_zh: str = Field(default="", max_length=512)
    desc_en: str = Field(default="", max_length=512)
    icon: str = Field(default="", max_length=128)
    sort_order: int = Field(default=0)
    is_active: int = Field(default=1, ge=0, le=1)


class MenuUpdateRequest(BaseModel):
    code: str | None = Field(None, max_length=64)
    name_zh: str | None = Field(None, max_length=128)
    name_en: str | None = Field(None, max_length=128)
    file_path: str | None = Field(None, max_length=512)
    menu_group: str | None = Field(None, max_length=64)
    desc_zh: str | None = Field(None, max_length=512)
    desc_en: str | None = Field(None, max_length=512)
    icon: str | None = Field(None, max_length=128)
    sort_order: int | None = Field(None)
    is_active: int | None = Field(None, ge=0, le=1)


@router.get("/menus", summary="列出所有菜单")
async def list_menus(
    menu_group: str = Query(default="", description="按分组筛选"),
    only_active: bool = Query(default=False, description="仅返回启用菜单"),
    _user: dict = Depends(_get_current_user),
):
    """列出菜单（管理后台用）"""
    return {"success": True, "data": mm.list_menus(menu_group=menu_group, only_active=only_active)}


@router.get("/menus/{menu_id}", summary="获取菜单详情")
async def get_menu(menu_id: int, _user: dict = Depends(_get_current_user)):
    menu = mm.get_menu(menu_id)
    if not menu:
        raise HTTPException(status_code=404, detail="菜单不存在")
    return {"success": True, "data": menu}


@router.post("/menus", summary="创建菜单")
async def create_menu(req: MenuCreateRequest, _admin: dict = Depends(_require_admin)):
    result = mm.create_menu(**req.model_dump())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建失败"))
    return result


@router.put("/menus/{menu_id}", summary="更新菜单")
async def update_menu(menu_id: int, req: MenuUpdateRequest, _admin: dict = Depends(_require_admin)):
    result = mm.update_menu(menu_id, **req.model_dump(exclude_none=True))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    return result


@router.delete("/menus/{menu_id}", summary="删除菜单")
async def delete_menu(menu_id: int, _admin: dict = Depends(_require_admin)):
    return mm.delete_menu(menu_id)


@router.get("/menus/me/list", summary="获取当前用户可见菜单")
async def get_my_menus(_user: dict = Depends(_get_current_user)):
    """根据当前登录用户的角色返回过滤后的菜单"""
    user_id = _user["user_id"]
    role_names = get_permission_checker().get_user_roles(user_id)
    # 将 roles 传给 get_menus_for_user，由其内部统一处理兜底逻辑
    menus = mm.get_menus_for_user(user_id, role_names if role_names else None)
    return {"success": True, "data": menus}


# ============================================================
# 7. 角色-菜单关联
# ============================================================

class RoleMenusRequest(BaseModel):
    menu_ids: list[int] = Field(..., description="菜单ID列表")


@router.get("/roles/{role_id}/menus", summary="查看角色菜单")
async def get_role_menus(role_id: int, _user: dict = Depends(_get_current_user)):
    return {"success": True, "data": mm.get_role_menu_ids(role_id)}


@router.put("/roles/{role_id}/menus", summary="设置角色菜单")
async def set_role_menus(
    role_id: int, req: RoleMenusRequest, _admin: dict = Depends(_require_admin)
):
    """覆盖式设置角色可见菜单"""
    return mm.set_role_menus(role_id, req.menu_ids)


# ============================================================
# 8. 语言词条管理（i18n）
# ============================================================

class LanguageCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=128, description="词条编码")
    text_zh: str = Field(default="", max_length=512)
    text_en: str = Field(default="", max_length=512)


class LanguageUpdateRequest(BaseModel):
    code: str | None = Field(None, max_length=128)
    text_zh: str | None = Field(None, max_length=512)
    text_en: str | None = Field(None, max_length=512)


@router.get("/languages", summary="列出语言词条")
async def list_languages(
    keyword: str = Query(default="", description="按编码/中文/英文模糊搜索"),
):
    return {"success": True, "data": mm.list_languages(keyword=keyword)}


@router.get("/languages/{lang_id}", summary="获取词条详情")
async def get_language(lang_id: int):
    lang = mm.get_language(lang_id)
    if not lang:
        raise HTTPException(status_code=404, detail="词条不存在")
    return {"success": True, "data": lang}


@router.post("/languages", summary="创建语言词条")
async def create_language(req: LanguageCreateRequest):
    result = mm.create_language(**req.model_dump())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建失败"))
    return result


@router.put("/languages/{lang_id}", summary="更新语言词条")
async def update_language(
    lang_id: int, req: LanguageUpdateRequest
):
    result = mm.update_language(lang_id, **req.model_dump(exclude_none=True))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    return result


@router.delete("/languages/{lang_id}", summary="删除语言词条")
async def delete_language(lang_id: int):
    return mm.delete_language(lang_id)
