"""技能市场端点。

读接口用「可选认证」：未登录也能浏览，登录后会带上 installed 标记。
写接口强制认证，并叠加每个用户的写限流。
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession, OptionalUser
from app.core.config import settings
from app.core.ratelimit import limiter
from app.schemas import (
    InstallAllResponse,
    MutationResponse,
    RemoveAllResponse,
    SkillDetailResponse,
    SkillListResponse,
    SkillPublic,
    StatsResponse,
)
from app.services.market_service import MarketService
from app.services.skill_detail_service import SkillDetailService

router = APIRouter(prefix="/skills", tags=["skills"])

Scope = Literal["all", "installed", "available"]
Sort = Literal["sequence", "name", "priority", "metrics"]


@router.get("", response_model=SkillListResponse)
def list_skills(
    db: DbSession,
    user: OptionalUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category: Annotated[str | None, Query(max_length=60)] = None,
    priority: Annotated[str | None, Query(max_length=4)] = None,
    scope: Scope = "all",
    sort: Sort = "sequence",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
) -> SkillListResponse:
    return MarketService(db).list_skills(
        user_id=user.id if user else None,
        q=q,
        category=category,
        priority=priority,
        scope=scope,
        offset=offset,
        limit=limit,
        sort=sort,
    )


@router.get("/stats", response_model=StatsResponse)
def stats(db: DbSession, user: OptionalUser) -> StatsResponse:
    return MarketService(db).stats(user_id=user.id if user else None)


@router.get("/installed", response_model=list[SkillPublic])
def list_installed(
    db: DbSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[SkillPublic]:
    return MarketService(db).list_installed(user_id=user.id, limit=limit)


@router.post("/install-all", response_model=InstallAllResponse)
def install_all(db: DbSession, user: CurrentUser) -> InstallAllResponse:
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    installed, skipped, total, activation = MarketService(db).install_all(user_id=user.id)
    return InstallAllResponse(
        installed=installed, skipped=skipped, installed_total=total, activation=activation
    )


@router.delete("/installed", response_model=RemoveAllResponse)
def uninstall_all(db: DbSession, user: CurrentUser) -> RemoveAllResponse:
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    removed, total, activation = MarketService(db).uninstall_all(user_id=user.id)
    return RemoveAllResponse(removed=removed, installed_total=total, activation=activation)


@router.get("/{slug}/detail", response_model=SkillDetailResponse)
def skill_detail(slug: str, db: DbSession, user: OptionalUser) -> SkillDetailResponse:
    """技能详情：说明书全文 + 指标窗口 + 根因规则 + 文件清单。"""
    return SkillDetailResponse(**SkillDetailService(db).detail(slug, user_id=user.id if user else None))


@router.get("/{slug}", response_model=SkillPublic)
def get_skill(slug: str, db: DbSession, user: OptionalUser) -> SkillPublic:
    return MarketService(db).get_skill(slug, user_id=user.id if user else None)


@router.post("/{slug}/install", response_model=MutationResponse)
def install(slug: str, db: DbSession, user: CurrentUser) -> MutationResponse:
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    changed, total, activation = MarketService(db).install(user_id=user.id, slug=slug)
    return MutationResponse(
        slug=slug, installed=True, changed=changed, installed_total=total, activation=activation
    )


@router.delete("/{slug}/install", response_model=MutationResponse)
def uninstall(slug: str, db: DbSession, user: CurrentUser) -> MutationResponse:
    limiter.check(f"write:{user.id}", settings.rate_limit_write_per_minute)
    _, total, activation = MarketService(db).uninstall(user_id=user.id, slug=slug)
    return MutationResponse(
        slug=slug, installed=False, changed=True, installed_total=total, activation=activation
    )
