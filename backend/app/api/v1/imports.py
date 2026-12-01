"""模板化导入接口（F-PLT-005）。

- ``GET  /imports/templates``               模板目录（列定义、必填、枚举）
- ``GET  /imports/templates/{code}/download`` 下载导入模板 CSV
- ``POST /imports/precheck``                零写入预检
- ``POST /imports/execute``                 按 500 行分批落库
- ``GET  /imports/jobs``                    导入任务列表
- ``GET  /imports/jobs/{id}``               导入任务详情（含错误摘要）
- ``GET  /imports/jobs/{id}/errors``        全量错误清单 CSV
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services import feature_gate
from app.services.import_service import ImportService, template_csv, template_list

router = APIRouter(prefix="/imports", tags=["批量导入"], route_class=EnvelopeRoute)

view = require_any("master:view", "config:view", "system:view")
edit = require_any("master:create", "master:update", "config:update")


@router.get("/templates", tags=["批量导入"], summary="导入模板目录")
async def import_templates(
    ctx: RequestContext = Depends(view),
):
    return {"list": template_list(), "total": len(template_list())}


@router.post("/precheck", tags=["批量导入"], summary="导入预检（零写入）")
async def import_precheck(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    return await ImportService(session).precheck(payload)


@router.post("/execute", tags=["批量导入"], summary="执行导入")
async def import_execute(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    await feature_gate.require(session, "IMPORT_TEMPLATE")
    result = await ImportService(session).execute(payload)
    await session.commit()
    return result


@router.get("/jobs", tags=["批量导入"], summary="导入任务列表")
async def import_jobs(
    page: int = 1,
    pageSize: int = 20,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await ImportService(session).jobs(page=page, page_size=pageSize)


@router.get("/jobs/{job_id}", tags=["批量导入"], summary="导入任务详情")
async def import_job_detail(
    job_id: int,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await ImportService(session).job_detail(job_id)


@router.get("/templates/{code}/download", summary="下载导入模板 CSV")
async def import_template_download(
    code: str,
    ctx: RequestContext = Depends(view),
):
    filename, content = template_csv(code)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/jobs/{job_id}/errors", summary="导入错误清单 CSV")
async def import_job_errors(
    job_id: int,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    filename, content = await ImportService(session).job_errors_csv(job_id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


__all__ = ["router"]
