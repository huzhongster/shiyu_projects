"""播种画像：在会话级基础数据之上追加测试专用数据。

- :func:`ensure_second_tenant` 造出租户 B（同名编码的产品、同名账号），
  用于横向越权断言：跨租户访问必须统一返回 ``40401``（不暴露存在性）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

from sqlalchemy import select

from app.core.context import RequestContext, reset_ctx, set_ctx
from app.core.security import hash_password
from app.infra.db import dispose_engine, get_session_factory
from app.models.master import Product, Unit
from app.models.org import Role, RolePermission, User, UserRole
from app.models.tenant import Subscription, Tenant, TenantFeature

SECOND_TENANT_CODE = "F002"
SECOND_TENANT_ADMIN = "admin_b"
SECOND_TENANT_PASSWORD = "Admin@123"

#: 与主租户完全相同的业务编码，用于验证唯一性只在本租户内生效
DUPLICATE_PRODUCT_CODE = "P001"


async def _ensure_second_tenant() -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        tenant = (await session.execute(
            select(Tenant).where(Tenant.code == SECOND_TENANT_CODE)
        )).scalars().first()
        if tenant is None:
            tenant = Tenant(code=SECOND_TENANT_CODE, name="对照工厂", industry="金属加工",
                            timezone="Asia/Shanghai", status="ACTIVE")
            session.add(tenant)
            await session.flush()
        tid = tenant.id
        token = set_ctx(RequestContext(tenant_id=tid, user_id=None, device="CLI",
                                       trace_id="test-seed-b", is_admin=True))
        try:
            role = (await session.execute(
                select(Role).where(Role.tenant_id == tid, Role.code == "R1")
            )).scalars().first()
            if role is None:
                role = Role(tenant_id=tid, code="R1", name="厂长/管理员", is_builtin=1,
                            is_admin=1, status="ACTIVE")
                session.add(role)
                await session.flush()
                session.add(RolePermission(tenant_id=tid, role_id=role.id,
                                           module="*", action="*"))

            user = (await session.execute(
                select(User).where(User.tenant_id == tid, User.account == SECOND_TENANT_ADMIN)
            )).scalars().first()
            if user is None:
                user = User(tenant_id=tid, account=SECOND_TENANT_ADMIN, name="对照管理员",
                            password_hash=hash_password(SECOND_TENANT_PASSWORD),
                            identity="ADMIN", login_scope="WEB", default_device="WEB",
                            status="ACTIVE")
                session.add(user)
                await session.flush()
                session.add(UserRole(tenant_id=tid, user_id=user.id, role_id=role.id))

            unit = (await session.execute(
                select(Unit).where(Unit.tenant_id == tid, Unit.code == "PCS")
            )).scalars().first()
            if unit is None:
                unit = Unit(tenant_id=tid, code="PCS", name="件", dimension="COUNT",
                            decimal_places=0, status="ACTIVE")
                session.add(unit)
                await session.flush()

            product = (await session.execute(
                select(Product).where(Product.tenant_id == tid,
                                      Product.code == DUPLICATE_PRODUCT_CODE)
            )).scalars().first()
            if product is None:
                product = Product(tenant_id=tid, code=DUPLICATE_PRODUCT_CODE,
                                  name="金属外壳", spec="T2.0×200", unit_id=unit.id,
                                  category="FINISHED", status="ACTIVE")
                session.add(product)
                await session.flush()

            if (await session.execute(
                select(Subscription).where(Subscription.tenant_id == tid)
            )).scalars().first() is None:
                session.add(Subscription(
                    tenant_id=tid, plan_code="FLAGSHIP", status="ACTIVE",
                    start_date=dt.date.today(),
                    end_date=dt.date.today() + dt.timedelta(days=365),
                ))
            existing = {row.feature_code for row in (await session.execute(
                select(TenantFeature).where(TenantFeature.tenant_id == tid)
            )).scalars().all()}
            for code in ("batch_enabled", "expiry_enabled", "multi_unit", "rework_enabled"):
                if code not in existing:
                    session.add(TenantFeature(tenant_id=tid, feature_code=code, enabled=1))

            await session.commit()
            result = {"tenantId": tid, "productId": product.id, "userId": user.id}
        finally:
            reset_ctx(token)
    await dispose_engine()
    return result


def ensure_second_tenant() -> dict[str, Any]:
    """同步入口（供同步用例调用）。"""
    return asyncio.run(_ensure_second_tenant())


__all__ = [
    "DUPLICATE_PRODUCT_CODE",
    "SECOND_TENANT_ADMIN",
    "SECOND_TENANT_CODE",
    "SECOND_TENANT_PASSWORD",
    "ensure_second_tenant",
]
