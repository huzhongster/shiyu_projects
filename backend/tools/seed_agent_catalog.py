"""补齐 Agent 市场的种子数据：目录卡片 + 角色权限。

两件事都是**可重复执行**的（按 ``(tenant, code)`` / ``(role, module, action)`` 去重）：

1. ``agent_catalog``：给每个租户写 6 行卡片（``AgentService.ensure_catalog``）；
2. ``role_permission``：老租户的角色是在 ``agent`` 模块加入 ``PERMISSION_CATALOG``
   之前建的，缺 ``agent:*`` 行。按 ``tenant_specs.ROLE_PERMISSIONS`` 补全
   （管理员按目录全量授予）。

用法::

    python -m tools.seed_agent_catalog                # 全部租户
    python -m tools.seed_agent_catalog --tenant 1
    python -m tools.seed_agent_catalog --dry-run      # 只看要补什么
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import dispose_engine, get_engine, session_scope


def _actions(code: str) -> list[str]:
    from app.services.system_service import PERMISSION_CATALOG
    from app.services.tenant_specs import ROLE_PERMISSIONS

    if code == "R1":
        raw = PERMISSION_CATALOG.get("agent", {}).get("actions", "")
    else:
        raw = ROLE_PERMISSIONS.get(code, {}).get("agent", "")
    return [item.strip() for item in str(raw).split(",") if item.strip()]


async def _tenants(only: int | None) -> list[int]:
    from app.models.org import User

    async with session_scope() as session:
        stmt = select(User.tenant_id).where(User.is_deleted == 0).distinct()
        if only:
            stmt = stmt.where(User.tenant_id == only)
        rows = (await session.execute(stmt)).scalars().all()
    return sorted({int(row) for row in rows if row is not None})


async def seed_catalog(tenant_id: int, *, dry_run: bool) -> int:
    from app.agents.registry import AGENT_LIST
    from app.models.agent import AgentCatalog
    from app.services.agent_service import AgentService

    token = set_ctx(RequestContext(tenant_id=tenant_id, is_admin=True,
                                 trace_id="seed:agent"))
    try:
        async with session_scope() as session:
            existing = set(
                (await session.scalars(
                    select(AgentCatalog.code).where(
                        AgentCatalog.tenant_id == tenant_id
                    )
                )).all()
            )
            missing = [spec for spec in AGENT_LIST if spec.code not in existing]
            if dry_run or not missing:
                return len(missing)
            await AgentService(session).ensure_catalog()
            await session.commit()
            return len(missing)
    finally:
        reset_ctx(token)


async def seed_permissions(tenant_id: int, *, dry_run: bool) -> int:
    from app.models.org import Role, RolePermission

    added = 0
    async with session_scope() as session:
        roles = (
            await session.execute(
                select(Role.id, Role.code).where(
                    Role.tenant_id == tenant_id, Role.is_deleted == 0
                )
            )
        ).all()
        if not roles:
            return 0
        existing = {
            (int(role_id), str(module), str(action))
            for role_id, module, action in (
                await session.execute(
                    select(RolePermission.role_id, RolePermission.module,
                           RolePermission.action).where(
                        RolePermission.tenant_id == tenant_id,
                        RolePermission.module == "agent",
                    )
                )
            ).all()
        }
        for role_id, code in roles:
            for action in _actions(str(code)):
                if (int(role_id), "agent", action) in existing:
                    continue
                added += 1
                if dry_run:
                    continue
                session.add(RolePermission(tenant_id=tenant_id,
                                           role_id=int(role_id),
                                           module="agent", action=action))
        if not dry_run:
            await session.flush()
            await session.commit()
    if added and not dry_run:
        from app.infra.redis import get_cache

        await get_cache().delete_prefix(f"perm:{tenant_id}:")
    return added


async def amain(tenant: int | None, dry_run: bool) -> int:
    get_engine()
    try:
        tenants = await _tenants(tenant)
        if not tenants:
            print("no tenant found")
            return 1
        for tenant_id in tenants:
            created = await seed_catalog(tenant_id, dry_run=dry_run)
            granted = await seed_permissions(tenant_id, dry_run=dry_run)
            flag = "would " if dry_run else ""
            print(f"tenant {tenant_id}: {flag}create catalog {created}, "
                  f"{flag}grant agent perms {granted}")
    finally:
        await dispose_engine()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent 市场种子数据")
    parser.add_argument("--tenant", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    return asyncio.run(amain(args.tenant, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
