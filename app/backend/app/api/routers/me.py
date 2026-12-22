"""当前用户的生效设置。

生效目录 = Agent 运行时真正去读技能的地方。
默认值来自 .env（ACTIVATION_ROOT / ACTIVATION_MODE），
用户可在界面上改成任意路径，改动立刻落库并立即重新同步已装技能。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.ratelimit import limiter
from app.repositories import InstallationRepository
from app.schemas import (
    ActivationStatusResponse,
    ActivationSyncResponse,
    ActivationUpdateRequest,
)
from app.services.activation_service import ActivationService

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/activation", response_model=ActivationStatusResponse)
def get_activation(db: DbSession, user: CurrentUser) -> ActivationStatusResponse:
    return ActivationStatusResponse(**ActivationService(db).status(user_id=user.id))


@router.put("/activation", response_model=ActivationStatusResponse)
def update_activation(
    payload: ActivationUpdateRequest, db: DbSession, user: CurrentUser
) -> ActivationStatusResponse:
    """改生效目录/模式，并立即把已装技能同步到新位置。"""
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)

    service = ActivationService(db)
    old_root, _ = service.current_root()
    service.update_config(root=payload.root, mode=payload.mode)
    new_root, _ = service.current_root()

    # 换了目录就把旧位置的产物清掉，否则会留下一份不再生效的副本
    moved = new_root != old_root
    if moved:
        service.purge_at(old_root, user.id)

    installed = InstallationRepository(db).list_skills(user.id, limit=500)
    service.sync(user_id=user.id, skills=installed)

    return ActivationStatusResponse(**service.status(user_id=user.id))


@router.post("/activation/sync", response_model=ActivationSyncResponse)
def sync_activation(db: DbSession, user: CurrentUser) -> ActivationSyncResponse:
    """按当前安装记录重建生效目录（修好了被手工删掉的产物用这个）。"""
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    installed = InstallationRepository(db).list_skills(user.id, limit=500)
    result = ActivationService(db).sync(user_id=user.id, skills=installed)
    return ActivationSyncResponse(**result)


@router.delete("/activation", response_model=ActivationSyncResponse)
def purge_activation(db: DbSession, user: CurrentUser) -> ActivationSyncResponse:
    """清空本人生效目录（只删落地产物，不动安装记录）。"""
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    service = ActivationService(db)
    result = service.purge(user_id=user.id)
    root, _ = service.current_root()
    warnings = [] if result["ok"] else ["部分文件被运行环境的批量删除策略拦下，安装记录未受影响"]
    return ActivationSyncResponse(
        ok=bool(result["ok"]),
        synced=0,
        removed=int(result["removed"]),
        active_count=service.status(user_id=user.id)["active_count"],
        root=str(root),
        mode=service.current_mode()[0],
        warnings=warnings,
    )
