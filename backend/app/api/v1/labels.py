"""标签与条码接口（WM-036~038）。

打印相关的几何计算放在服务端，前端只负责按毫米坐标涂色；这样同一份模板
在屏幕预览、A4 套打、标签机三种出口下的走位完全一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.services import barcode as barcode_service
from app.services.label_service import LabelService

router = APIRouter(prefix="/labels", tags=["标签打印"], route_class=EnvelopeRoute)

#: 打印是生产的延伸动作：能看工单 / 能打印的人都能调模板
view = require_any("work_order:view", "work_order:print", "master:view", "stock:view")


def _svc(session: AsyncSession) -> LabelService:
    return LabelService(session)


@router.get("/templates", summary="标签模板目录")
async def templates(scene: str | None = None, ctx=Depends(view)):
    return {"list": LabelService.template_list(scene)}


@router.get("/barcode", summary="生成条码 / 二维码几何")
async def barcode(
    text: str = Query("", description="编码内容"),
    symbology: str = Query("CODE128", description="CODE128 / QR"),
    errorCorrection: str = Query("M", description="QR 纠错级别 L/M/Q/H"),
    ctx=Depends(view),
):
    return barcode_service.encode(
        text, symbology, errorCorrection=errorCorrection
    )


@router.get("/work-orders", summary="批量工单标签（套打）")
async def work_order_labels(
    request: Request,
    ids: str = Query("", description="工单 ID，逗号分隔"),
    template: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    raw = ids or dict(request.query_params).get("woIds") or ""
    wo_ids = [item for item in str(raw).replace(";", ",").split(",") if item.strip()]
    return await _svc(session).work_order_labels(wo_ids, template)


@router.get("/work-orders/{wo_id}", summary="单个工单标签 / 流转卡")
async def work_order_label(
    wo_id: int,
    template: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _svc(session).work_order_label(wo_id, template)


@router.get("/products/{product_id}", summary="产品 / 批次标签")
async def product_label(
    product_id: int,
    template: str | None = None,
    batchNo: str | None = None,
    qty: float | None = None,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _svc(session).product_label(
        product_id, template_code=template, batch_no=batchNo, qty=qty
    )


# ------------------------------------------------------- 标签机直连（INV-013）
#: 发送到标签机是打印动作本身：能打印工单/库存的人都能发
send = require_any("work_order:print", "stock:view", "work_order:view")


@router.post("/print", summary="渲染并发送标签打印任务")
async def print_label(payload: dict, session: AsyncSession = Depends(get_db),
                      ctx=Depends(send)):
    result = await _svc(session).print_label(payload)
    await session.commit()
    return result


@router.get("/print-jobs", summary="打印任务历史")
async def print_jobs(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).print_jobs(dict(request.query_params))


@router.post("/print-jobs/{job_id}/reprint", summary="重打历史任务")
async def reprint(job_id: int, payload: dict | None = None,
                  session: AsyncSession = Depends(get_db),
                  ctx=Depends(send)):
    result = await _svc(session).reprint(job_id, payload or {})
    await session.commit()
    return result
