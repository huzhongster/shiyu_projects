"""元数据接口（F-PLT-009）。

前端不再为每个业务对象硬编码字段清单：拿到 ``GET /meta/{entity}`` 就能渲染
列表列、表单控件、必填校验与权限（隐藏/只读）交集。

只读、无需配置权限，登录即可用——它描述的是「你能看到什么」而非「你能改什么」。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_perm
from app.api.envelope import EnvelopeRoute
from app.services import cf_registry
from app.services.custom_field_service import CustomFieldService

router = APIRouter(prefix="/meta", tags=["元数据"], route_class=EnvelopeRoute)

#: 登录即可访问（不带权限码即「只要 ctx 有效」）
auth = require_perm()


def _svc(session: AsyncSession) -> CustomFieldService:
    return CustomFieldService(session)


@router.get("/entities", summary="支持自定义字段的业务对象清单")
async def entities(request: Request, ctx=Depends(auth)):
    return {"list": cf_registry.entities()}


@router.get("/{entity}", summary="实体元数据（系统字段+自定义字段+表单布局）")
async def entity_meta(
    entity: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(auth),
):
    return await _svc(session).meta(entity)
