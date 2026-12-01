"""导出任务接口（F-SYS-012 / SH-04）。

大数据量导出走异步任务：``POST /export-jobs`` 落任务并生成文件，
``GET /export-jobs/{jobId}`` 轮询进度，``/download`` 取文件。
小数据量仍然可以直接用 ``/reports/{code}/export`` 同步取行。
"""

from __future__ import annotations

import csv
import datetime as dt
import os
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode
from app.models.system import ExportJob
from app.services.numbering import NumberService
from app.services.report_service import REPORT_CODES, ReportService

router = APIRouter(prefix="/export-jobs", tags=["导入导出"],
                   route_class=EnvelopeRoute)

_EXPORT_ROOT = Path(os.environ.get("EXPORT_DIR", "var/exports"))
_MAX_ROWS = 200_000


def _job_dir(tenant_id: int) -> Path:
    path = _EXPORT_ROOT / f"t{tenant_id}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _view(job: ExportJob) -> dict:
    return {
        "id": job.id,
        "jobNo": job.job_no,
        "entity": job.entity,
        "status": job.status,
        "rowCount": job.row_count or 0,
        "fileName": job.file_name,
        "fileSize": (
            (int(job.params.get("fileSize", 0)) if job.params else 0)
        ),
        "createdAt": job.created_at.isoformat() if job.created_at else None,
        "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
        "expiresAt": job.expire_at.isoformat() if job.expire_at else None,
        "params": job.params or {},
    }


async def _write_csv(path: Path, rows: list[dict]) -> int:
    columns = list(rows[0].keys()) if rows else []
    with path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=columns or ["empty"])
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in columns})
    return len(rows)


@router.post("", summary="创建导出任务")
async def create(payload: dict, session: AsyncSession = Depends(get_db),
                 ctx: RequestContext = Depends(require_all("report:export"))):
    entity = str(payload.get("type") or payload.get("entity") or "").strip()
    if not entity:
        raise AppError(ErrorCode.VALIDATION, "缺少导出类型",
                       detail={"field": "type"})
    if entity not in REPORT_CODES:
        raise AppError(ErrorCode.NOT_FOUND, "不支持的导出类型",
                       detail={"type": entity, "supported": sorted(REPORT_CODES)})
    fmt = str(payload.get("format") or "CSV").upper()
    if fmt not in {"CSV"}:
        raise AppError(ErrorCode.VALIDATION, "暂只支持 CSV 格式",
                       detail={"format": fmt})
    params = dict(payload.get("params") or {})

    job_no = await NumberService(session).generate("export_job")
    job = ExportJob(
        tenant_id=ctx.tenant_id, job_no=job_no, entity=entity,
        params=dict(params), status="RUNNING", created_by=ctx.user_id,
    )
    session.add(job)
    await session.flush()

    exported = await ReportService(session).export_rows(entity, params)
    rows = exported["rows"]
    if len(rows) > _MAX_ROWS:
        rows = rows[:_MAX_ROWS]
    path = _job_dir(ctx.tenant_id) / f"{job_no}.csv"
    await _write_csv(path, rows)
    size = path.stat().st_size

    job.status = "DONE"
    job.row_count = len(rows)
    job.file_name = f"{entity}-{job_no}.csv"
    job.file_key = f"t{ctx.tenant_id}/{job_no}.csv"
    job.params = {**params, "fileSize": size, "columns": exported["columns"]}
    job.finished_at = dt.datetime.now()
    job.expire_at = dt.datetime.now() + dt.timedelta(days=7)
    await session.flush()
    await session.commit()
    return _view(job)


@router.get("", summary="导出任务列表")
async def list_jobs(request: Request, session: AsyncSession = Depends(get_db),
                    ctx: RequestContext = Depends(require_any("report:export"))):
    params = dict(request.query_params)
    page = max(int(params.get("page") or 1), 1)
    size = min(max(int(params.get("pageSize") or 20), 1), 200)
    clause = [ExportJob.tenant_id == ctx.tenant_id]
    if params.get("status"):
        clause.append(ExportJob.status == params["status"])
    if params.get("entity"):
        clause.append(ExportJob.entity == params["entity"])
    total = (await session.execute(
        select(func.count(ExportJob.id)).where(*clause)
    )).scalar() or 0
    rows = (await session.execute(
        select(ExportJob).where(*clause).order_by(ExportJob.id.desc())
        .offset((page - 1) * size).limit(size)
    )).scalars().all()
    return {
        "list": [_view(row) for row in rows],
        "total": int(total),
        "page": page,
        "pageSize": size,
    }


async def _require_job(session: AsyncSession, tenant_id: int, job_id: int) -> ExportJob:
    job = (await session.execute(
        select(ExportJob).where(
            ExportJob.tenant_id == tenant_id, ExportJob.id == job_id
        ).limit(1)
    )).scalars().first()
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "导出任务不存在",
                       detail={"jobId": job_id})
    return job


@router.get("/{job_id}", summary="导出任务详情")
async def detail(job_id: int, session: AsyncSession = Depends(get_db),
                 ctx: RequestContext = Depends(require_any("report:export"))):
    return _view(await _require_job(session, ctx.tenant_id, job_id))


@router.get("/{job_id}/download", summary="下载导出文件")
async def download(job_id: int, session: AsyncSession = Depends(get_db),
                   ctx: RequestContext = Depends(require_any("report:export"))):
    job = await _require_job(session, ctx.tenant_id, job_id)
    if job.status != "DONE" or not job.file_key:
        raise AppError(ErrorCode.INVALID_STATE, "导出任务尚未完成",
                       detail={"status": job.status})
    path = (_EXPORT_ROOT / job.file_key).resolve()
    root = _EXPORT_ROOT.resolve()
    if root not in path.parents or not path.is_file():
        raise AppError(ErrorCode.NOT_FOUND, "导出文件已过期或不存在",
                       detail={"jobId": job_id})
    return FileResponse(path, filename=job.file_name or path.name,
                        media_type="text/csv")


@router.delete("/{job_id}", summary="删除导出任务")
async def remove(job_id: int, session: AsyncSession = Depends(get_db),
                 ctx: RequestContext = Depends(require_all("report:export"))):
    job = await _require_job(session, ctx.tenant_id, job_id)
    if job.file_key:
        (_EXPORT_ROOT / job.file_key).unlink(missing_ok=True)
    await session.delete(job)
    await session.flush()
    await session.commit()
    return {"deleted": job_id}
