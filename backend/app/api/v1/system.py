"""系统与组织接口：部门、班组、用户、角色权限、日志、通知、IP 规则。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.crud_router import build_crud_router
from app.api.deps import current_ctx, get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services.ai_config_service import AiConfigService
from app.services.notification_dispatch_service import NotificationDispatchService
from app.services.system_service import (
    AuditLogService,
    DeptService,
    InitService,
    IpRuleService,
    NotificationChannelService,
    NotificationRuleService,
    NotificationService,
    NotificationSettingService,
    RoleService,
    TeamService,
    TenantService,
    UserIpPolicyService,
    UserService,
)

router = APIRouter(route_class=EnvelopeRoute)


# ------------------------------------------------------------------ 部门
def _dept_extra(api: APIRouter) -> None:
    @api.get("/tree", summary="部门树")
    async def tree(session: AsyncSession = Depends(get_db),
                   ctx: RequestContext = Depends(require_any("system:view"))):
        return await DeptService(session).tree()


router.include_router(build_crud_router(
    service_cls=DeptService, prefix="/depts", tags=["系统-部门"],
    perm="system", summary_name="部门", extra=_dept_extra,
))
router.include_router(build_crud_router(
    service_cls=TeamService, prefix="/teams", tags=["系统-班组"],
    perm="system", summary_name="班组",
))


# ------------------------------------------------------------------ 用户
def _user_extra(api: APIRouter) -> None:
    @api.put("/{user_id}/roles", summary="分配角色")
    async def assign_roles(
        user_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:user:edit")),
    ):
        await UserService(session).assign_roles(user_id, payload.get("roleIds") or [])
        await session.commit()
        return {"success": True}

    @api.put("/{user_id}/status", summary="启用/停用账号")
    async def set_status(
        user_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:user:edit")),
    ):
        result = await UserService(session).set_status(user_id, str(payload.get("status") or "ACTIVE"))
        await session.commit()
        return result

    @api.put("/{user_id}/expire", summary="设置账号有效期")
    async def set_expire(
        user_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:user:edit")),
    ):
        """覆盖式设置失效日；``expireAt`` 传 ``null`` 即恢复为永久有效。"""
        result = await UserService(session).set_expire(user_id, payload or {})
        await session.commit()
        return result

    @api.post("/{user_id}/renew", summary="账号续费（顺延或指定到期日）")
    async def renew(
        user_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:user:edit")),
    ):
        result = await UserService(session).renew(user_id, payload or {})
        await session.commit()
        return result

    @api.post("/batch-expire", summary="批量设置/顺延账号有效期")
    async def batch_expire(
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:user:edit")),
    ):
        result = await UserService(session).batch_expire(payload or {})
        await session.commit()
        return result


router.include_router(build_crud_router(
    service_cls=UserService, prefix="/users", tags=["系统-用户"],
    perm="system", summary_name="用户", extra=_user_extra,
))


# ------------------------------------------------------------------ 角色
def _role_extra(api: APIRouter) -> None:
    @api.get("/permission-catalog", summary="权限目录")
    async def catalog(session: AsyncSession = Depends(get_db),
                      ctx: RequestContext = Depends(require_any("system:view"))):
        return await RoleService(session).permission_catalog()

    @api.put("/{role_id}/permissions", summary="设置角色权限")
    async def set_permissions(
        role_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:role:edit")),
    ):
        codes = await RoleService(session).set_permissions(role_id, payload.get("codes") or [])
        await session.commit()
        return {"codes": codes}

    @api.put("/{role_id}/field-permissions", summary="设置字段级权限")
    async def set_field_permissions(
        role_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_all("system:role:edit")),
    ):
        items = payload.get("fieldPermissions") or payload.get("items") or []
        await RoleService(session).set_field_permissions(role_id, items)
        await session.commit()
        return {"success": True}


router.include_router(build_crud_router(
    service_cls=RoleService, prefix="/roles", tags=["系统-角色"],
    perm="system", summary_name="角色", extra=_role_extra,
))

router.include_router(build_crud_router(
    service_cls=IpRuleService, prefix="/ip-rules", tags=["系统-IP 规则"],
    perm="system", summary_name="IP 规则",
))

router.include_router(build_crud_router(
    service_cls=NotificationRuleService, prefix="/notification-rules", tags=["系统-通知规则"],
    perm="system", summary_name="通知规则",
))

router.include_router(build_crud_router(
    service_cls=UserIpPolicyService, prefix="/user-ip-policies", tags=["系统-用户IP策略"],
    perm="system", summary_name="用户IP策略",
))


# ------------------------------------------------------------------ 通知通道
@router.get("/notification-channels", tags=["系统-通知通道"], summary="通知通道配置")
async def notification_channels(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await NotificationChannelService(session).list()


@router.put("/notification-channels/{code}", tags=["系统-通知通道"], summary="保存通道配置")
async def notification_channel_update(
    code: str,
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await NotificationChannelService(session).update(code, payload)
    await session.commit()
    return result


@router.get("/notification-setting", tags=["系统-通知通道"], summary="免打扰设置")
async def notification_setting(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await NotificationSettingService(session).get()


@router.put("/notification-setting", tags=["系统-通知通道"], summary="保存免打扰设置")
async def notification_setting_update(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await NotificationSettingService(session).update(payload)
    await session.commit()
    return result


@router.post("/notification-channels/{code}/test", tags=["系统-通知通道"],
             summary="发送测试消息（验证通道连通性）")
async def notification_channel_test(
    code: str,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await NotificationDispatchService(session).test_channel(code)
    await session.commit()
    return result


@router.get("/notification-deliveries", tags=["系统-通知通道"], summary="外部通道投递日志")
async def notification_deliveries(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await NotificationDispatchService(session).deliveries(dict(request.query_params))


@router.post("/notifications/dispatch", tags=["系统-通知"], summary="手动触发一次事件分发")
async def notification_dispatch(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await NotificationDispatchService(session).dispatch(
        str(payload.get("event") or "").strip(),
        title=str(payload.get("title") or "手动通知"),
        content=payload.get("content"),
        link=payload.get("link"),
        level=str(payload.get("level") or "INFO"),
        category=str(payload.get("category") or "SYSTEM"),
        biz_type=payload.get("bizType"),
        biz_id=payload.get("bizId"),
        user_ids=payload.get("userIds") or None,
    )
    await session.commit()
    return result


# ------------------------------------------------------------------ 工厂信息
@router.get("/tenant", tags=["系统-工厂"], summary="工厂信息")
async def tenant_overview(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await TenantService(session).overview()


@router.put("/tenant", tags=["系统-工厂"], summary="修改工厂信息")
async def tenant_update(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await TenantService(session).update(payload)
    await session.commit()
    return result


@router.get("/tenant/features", tags=["系统-工厂"], summary="功能开关与用量")
async def tenant_features(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await TenantService(session).features()


@router.put("/tenant/features/{feature_code}", tags=["系统-工厂"], summary="修改功能开关")
async def tenant_feature_update(
    feature_code: str,
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await TenantService(session).set_feature(feature_code, payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 能力矩阵
@router.get("/features", tags=["系统-能力"], summary="能力目录与开启状态")
async def feature_catalog(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await TenantService(session).feature_matrix()


@router.post("/feature-requests", tags=["系统-能力"], summary="提交能力开通申请")
async def feature_request(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:update")),
):
    result = await TenantService(session).request_feature(payload)
    await session.commit()
    return result


@router.get("/industry-matrix", tags=["系统-能力"], summary="行业能力矩阵")
async def industry_matrix(
    industry_code: str | None = Query(default=None, alias="industryCode"),
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await TenantService(session).industry_matrix(industry_code)


# ------------------------------------------------------------------ 初始化向导
@router.get("/init-status", tags=["系统-初始化"], summary="初始化进度")
async def init_status(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await InitService(session).status()


# ------------------------------------------------------------------ 日志与通知
@router.get("/audit-logs", tags=["系统-日志"], summary="操作日志")
async def audit_logs(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await AuditLogService(session).list_page(dict(request.query_params))


@router.get("/login-logs", tags=["系统-日志"], summary="登录日志")
async def login_logs(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await AuditLogService(session).login_logs(dict(request.query_params))


@router.get("/notifications", tags=["系统-通知"], summary="我的通知")
async def notifications(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    return await NotificationService(session).list_page(dict(request.query_params))


@router.get("/notifications/unread-count", tags=["系统-通知"], summary="未读通知数")
async def unread_count(session: AsyncSession = Depends(get_db),
                       ctx: RequestContext = Depends(current_ctx)):
    return await NotificationService(session).unread_count()


@router.put("/notifications/read", tags=["系统-通知"], summary="标记已读")
async def mark_read(payload: dict, session: AsyncSession = Depends(get_db),
                    ctx: RequestContext = Depends(current_ctx)):
    result = await NotificationService(session).mark_read(payload.get("ids"))
    await session.commit()
    return result


# ------------------------------------------------------------------ 大模型配置
@router.get("/ai-config", tags=["系统-大模型"], summary="大模型接入配置")
async def ai_config_detail(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await AiConfigService(session).get()


@router.put("/ai-config", tags=["系统-大模型"], summary="保存大模型接入配置")
async def ai_config_save(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:ai-config")),
):
    return await AiConfigService(session).save(payload)


@router.post("/ai-config/test", tags=["系统-大模型"], summary="测试大模型连通性")
async def ai_config_test(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_all("system:ai-config")),
):
    return await AiConfigService(session).test(payload)


@router.get("/ai-config/resolve", tags=["系统-大模型"], summary="大模型调用参数（不含密钥）")
async def ai_config_resolve(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("system:view")),
):
    return await AiConfigService(session).resolve()
