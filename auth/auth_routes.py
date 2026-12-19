"""
认证 API 路由
=============
提供两种登录方式 + 用户管理的 HTTP 接口。

端点列表：
  POST /auth/register              - 注册新用户
  POST /auth/login/password        - 用户名+密码登录
  POST /auth/login/sms/send        - 发送短信验证码
  POST /auth/login/sms/verify      - 短信验证码登录
  POST /auth/token/refresh         - 刷新 token
  GET  /auth/users                 - 用户列表（需 admin）
  GET  /auth/users/me              - 当前用户信息
  PUT  /auth/users/{user_id}       - 更新用户
  DELETE /auth/users/{user_id}     - 删除用户
  PUT  /auth/users/{user_id}/password - 修改密码
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel, Field

from . import jwt_handler
from . import models as user_db
from .sms_service import send_sms, store_code, verify_code, check_send_throttle, generate_code

logger = logging.getLogger("deepagent_plc.auth")

router = APIRouter(prefix="/auth", tags=["认证"])

# ─────────────────────────────────────────────
# 请求/响应模型
# ─────────────────────────────────────────────


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64, description="用户名")
    password: str = Field(..., min_length=6, max_length=128, description="密码（最少 6 位）")
    phone: str = Field(..., min_length=11, max_length=20, description="手机号（必填，需通过短信验证码校验）")
    code: str = Field(..., min_length=4, max_length=10, description="短信验证码")
    email: str = Field(default="", max_length=128, description="邮箱")
    enterprise: str = Field(default="", max_length=128, description="企业/公司名称")
    role: str = Field(default="operator", description="角色: admin / operator / viewer")


class PasswordLoginRequest(BaseModel):
    username: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")


class SmsSendRequest(BaseModel):
    phone: str = Field(..., description="手机号", examples=["13800138000"])
    purpose: str = Field(
        default="login",
        description="用途: login（登录）/ register（注册）",
        examples=["login", "register"],
    )


class SmsLoginRequest(BaseModel):
    phone: str = Field(..., description="手机号")
    code: str = Field(..., min_length=4, max_length=10, description="短信验证码")
    enterprise: str = Field(default="", max_length=128, description="企业/公司名称（首次登录时保存）")


class UpdateUserRequest(BaseModel):
    username: str | None = Field(None, min_length=2, max_length=64)
    password: str | None = Field(None, min_length=6, max_length=128)
    phone: str | None = Field(None, max_length=20)
    email: str | None = Field(None, max_length=128)
    enterprise: str | None = Field(None, max_length=128, description="企业/公司名称")
    role: str | None = Field(None, description="admin / operator / viewer")
    is_active: int | None = Field(None, ge=0, le=1, description="1=启用 0=禁用")


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., description="原密码")
    new_password: str = Field(..., min_length=6, max_length=128, description="新密码")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict[str, Any]
    roles: list[str] = []
    menus: list[dict[str, Any]] = []


# ─────────────────────────────────────────────
# 工具函数
# ─────────────────────────────────────────────

def _validate_phone(phone: str) -> bool:
    """简易手机号格式校验"""
    return bool(re.match(r"^1[3-9]\d{9}$", phone))


def _get_current_user(authorization: str = Header(...)) -> dict[str, Any]:
    """从 Authorization Header 中解析当前用户（用于依赖注入）"""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="认证格式错误，需要 Bearer token")
    token = authorization[7:]
    user = jwt_handler.get_user_from_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="token 无效或已过期，请重新登录")
    return user


def _require_admin(user: dict[str, Any] = Depends(_get_current_user)) -> dict[str, Any]:
    """要求管理员权限（同时支持旧 users.role 字段和 RBAC 角色体系）

    检查逻辑：
    1. users.role == 'admin' → 放行（兼容旧数据）
    2. RBAC user_roles 表中拥有 'admin' 角色 → 放行
    3. 否则 → 403
    """
    from . import models as _user_db
    if user.get("role") == "admin":
        return user
    # 检查 RBAC 角色
    try:
        from . import permission_models as pm
        roles = pm.get_user_roles(user["user_id"])
        if "admin" in roles:
            return user
    except Exception:
        pass
    raise HTTPException(status_code=403, detail="需要管理员权限")


def _require_rbac_role(user: dict[str, Any] = Depends(_get_current_user)) -> dict[str, Any]:
    """要求用户在 RBAC 体系中拥有至少一个角色（替代纯 admin 硬编码）
    
    检查逻辑：
    1. 查询 user_roles 表，若用户有任何角色绑定 → 放行
    2. 若 user_roles 无记录但 users.role == 'admin' → 放行（兼容旧数据）
    3. 否则 → 403
    """
    try:
        from . import permission_models as pm
        roles = pm.get_user_roles(user["user_id"])
        if roles:
            return user
    except Exception:
        pass
    # 兜底：检查旧 users.role 字段
    if user.get("role") == "admin":
        return user
    raise HTTPException(status_code=403, detail="需要管理员或 RBAC 角色权限")


def _build_token_response(user: dict[str, Any]) -> TokenResponse:
    """构建 token 响应（含按角色过滤后的菜单）"""
    token = jwt_handler.create_token(user)

    # 按用户角色过滤菜单
    roles: list[str] = []
    menus: list[dict[str, Any]] = []
    try:
        from . import menu_models as mm
        from .permission_checker import get_permission_checker
        roles = get_permission_checker().get_user_roles(user["id"]) or []
        # 将 roles 传给 get_menus_for_user，由其内部统一处理兜底逻辑
        # （不再在外部用 users.role 字段覆盖 RBAC 角色）
        menus = mm.get_menus_for_user(user["id"], roles if roles else None)
    except Exception as e:
        logger.warning("加载用户菜单失败 | user_id=%s err=%s", user.get("id"), e)

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=jwt_handler.JWT_EXPIRE_HOURS * 3600,
        user={
            "id": user["id"],
            "username": user["username"],
            "role": user.get("role", "operator"),
            "phone": user.get("phone", ""),
            "email": user.get("email", ""),
            "enterprise": user.get("enterprise", ""),
        },
        roles=roles,
        menus=menus,
    )


# ─────────────────────────────────────────────
# 1. 用户注册
# ─────────────────────────────────────────────

@router.post("/register", summary="注册新用户")
async def register(req: RegisterRequest):
    """注册新用户（用户名 + 密码 + 手机号验证码校验）。

    - 手机号格式需合法
    - 必须先调用 /auth/login/sms/send 获取验证码，校验通过才能注册
    """
    phone = req.phone.strip()

    # 1. 手机号格式校验
    if not _validate_phone(phone):
        raise HTTPException(status_code=400, detail="手机号格式不正确")

    # 2. 短信验证码校验
    #    先按 register 校验，失败则回退到 login（兼容前端未传 purpose 的场景）
    code_ok = (
        verify_code(phone, req.code.strip(), "register")
        or verify_code(phone, req.code.strip(), "login")
    )
    if not code_ok:
        raise HTTPException(status_code=401, detail="验证码错误或已过期")

    # 3. 创建用户
    result = user_db.create_user(
        username=req.username,
        password=req.password,
        phone=phone,
        email=req.email,
        enterprise=req.enterprise,
        role=req.role,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "注册失败"))
    logger.info("用户注册成功 | username=%s user_id=%s", req.username, result.get("user_id"))
    return {"success": True, "message": "注册成功", "user_id": result["user_id"]}


# ─────────────────────────────────────────────
# 2. 用户名 + 密码登录
# ─────────────────────────────────────────────

@router.post("/login/password", response_model=TokenResponse, summary="用户名+密码登录")
async def login_password(req: PasswordLoginRequest):
    """使用用户名和密码登录，返回 JWT token"""
    user = user_db.authenticate_user(req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误，或账户已被禁用")
    logger.info("密码登录成功 | username=%s user_id=%s", req.username, user["id"])
    return _build_token_response(user)


# ─────────────────────────────────────────────
# 3. 短信验证码 — 发送
# ─────────────────────────────────────────────

@router.post("/login/sms/send", summary="发送短信验证码")
async def send_sms_code(req: SmsSendRequest):
    """
    向指定手机号发送验证码（登录或注册）。

    - 验证码有效期 5 分钟
    - 同一手机号 60 秒内只能发送一次
    - purpose=login：无需提前注册，验证码校验通过即可登录
    - purpose=register：用于注册时的手机号校验
    """
    phone = req.phone.strip()
    purpose = req.purpose.strip() or "login"

    if purpose not in ("login", "register"):
        raise HTTPException(status_code=400, detail="purpose 仅支持 login 或 register")

    if not _validate_phone(phone):
        raise HTTPException(status_code=400, detail="手机号格式不正确")

    # 频率限制检查
    throttle = check_send_throttle(phone, purpose, 60)
    if throttle is not None and throttle > 0:
        raise HTTPException(
            status_code=429,
            detail=f"发送过于频繁，请 {throttle} 秒后再试",
        )

    # 生成验证码
    code = generate_code(6)

    # 发送短信
    sms_result = send_sms(phone, code)
    if not sms_result.get("success"):
        raise HTTPException(status_code=500, detail=sms_result.get("error", "短信发送失败"))

    # 存储验证码（Redis + MySQL）
    store_code(phone, code, purpose)

    masked = phone[:3] + "****" + phone[-4:] if len(phone) > 7 else phone
    logger.info("短信验证码已发送 | phone=%s purpose=%s", masked, purpose)
    return {"success": True, "message": f"验证码已发送至 {masked}，5 分钟内有效"}


# ─────────────────────────────────────────────
# 4. 短信验证码 — 登录
# ─────────────────────────────────────────────

@router.post("/login/sms/verify", response_model=TokenResponse, summary="短信验证码登录")
async def login_sms(req: SmsLoginRequest):
    """
    使用手机号和短信验证码登录。

    - 验证码校验通过后立即失效
    - 返回 JWT token
    """
    phone = req.phone.strip()
    code = req.code.strip()

    if not _validate_phone(phone):
        raise HTTPException(status_code=400, detail="手机号格式不正确")

    # 校验验证码
    if not verify_code(phone, code, "login"):
        raise HTTPException(status_code=401, detail="验证码错误或已过期")

    # 查询用户，不存在则自动创建（首次短信登录即注册）
    user = user_db.get_user_by_phone(phone)
    if not user:
        enterprise = req.enterprise.strip() if req.enterprise else ""
        create_result = user_db.create_user(
            username=phone,
            password=generate_code(16),  # 随机密码，用户后续可通过短信登录
            phone=phone,
            role="operator",
            enterprise=enterprise,
        )
        if not create_result.get("success"):
            logger.error("短信登录自动创建用户失败 | phone=%s err=%s",
                         phone[:3] + "****", create_result.get("error"))
            raise HTTPException(status_code=500, detail="登录失败，请稍后重试")
        user = user_db.get_user_by_phone(phone)
        logger.info("短信登录自动创建用户成功 | phone=%s user_id=%s",
                    phone[:3] + "****", user["id"] if user else None)

    if not user.get("is_active"):
        raise HTTPException(status_code=403, detail="该账户已被禁用")

    # ── 老用户补充企业名称（首次登录时未提供，后续提供了则更新）──
    enterprise = req.enterprise.strip() if req.enterprise else ""
    if enterprise and not user.get("enterprise"):
        try:
            user_db.update_user(user_id=user["id"], enterprise=enterprise)
            user["enterprise"] = enterprise
            logger.info("短信登录补充企业名称 | user_id=%s enterprise=%s", user["id"], enterprise)
        except Exception:
            pass

    user.pop("password_hash", None)
    logger.info("短信验证码登录成功 | phone=%s user_id=%s", phone[:3] + "****", user["id"])
    return _build_token_response(user)


# ─────────────────────────────────────────────
# 5. Token 刷新
# ─────────────────────────────────────────────

@router.post("/token/refresh", summary="刷新 token")
async def refresh_token(user: dict[str, Any] = Depends(_get_current_user)):
    """使用当前有效的 token 换取新 token"""
    full_user = user_db.get_user_by_id(user["user_id"])
    if not full_user:
        raise HTTPException(status_code=404, detail="用户不存在")
    full_user.pop("password_hash", None)
    return _build_token_response(full_user)


# ─────────────────────────────────────────────
# 6. 当前用户信息
# ─────────────────────────────────────────────

@router.get("/users/me", summary="获取当前用户信息")
async def get_current_user_info(user: dict[str, Any] = Depends(_get_current_user)):
    """返回当前登录用户的信息"""
    full_user = user_db.get_user_by_id(user["user_id"])
    if not full_user:
        raise HTTPException(status_code=404, detail="用户不存在")
    full_user.pop("password_hash", None)
    return {"success": True, "data": full_user}


# ─────────────────────────────────────────────
# 7. 用户列表（管理员）
# ─────────────────────────────────────────────

@router.get("/users", summary="用户列表")
async def list_users(
    page: int = 1,
    page_size: int = 20,
    keyword: str = "",
    enterprise: str = "",
    role: str = "",
    is_active: int | None = None,
    _user: dict[str, Any] = Depends(_require_rbac_role),
):
    """分页查询用户列表，支持多条件筛选（需 RBAC 角色权限）"""
    return user_db.list_users(
        page=page,
        page_size=page_size,
        keyword=keyword,
        enterprise=enterprise,
        role=role,
        is_active=is_active,
    )


# ─────────────────────────────────────────────
# 8. 更新用户（管理员）
# ─────────────────────────────────────────────

@router.put("/users/{user_id}", summary="更新用户信息")
async def update_user(
    user_id: int,
    req: UpdateUserRequest,
    _user: dict[str, Any] = Depends(_require_rbac_role),
):
    """更新用户信息（需 RBAC 角色权限）"""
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


# ─────────────────────────────────────────────
# 9. 删除用户（管理员）
# ─────────────────────────────────────────────

@router.delete("/users/{user_id}", summary="删除用户")
async def delete_user(
    user_id: int,
    _user: dict[str, Any] = Depends(_require_rbac_role),
):
    """删除用户（需 RBAC 角色权限）"""
    result = user_db.delete_user(user_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "用户不存在"))
    return result


# ─────────────────────────────────────────────
# 10. 修改密码（当前用户）
# ─────────────────────────────────────────────

@router.put("/users/{user_id}/password", summary="修改密码")
async def change_password(
    user_id: int,
    req: ChangePasswordRequest,
    user: dict[str, Any] = Depends(_get_current_user),
):
    """修改当前用户的密码（只能修改自己的密码，管理员除外）"""
    if user["user_id"] != user_id and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="只能修改自己的密码")

    result = user_db.change_password(user_id, req.old_password, req.new_password)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "密码修改失败"))
    return result
