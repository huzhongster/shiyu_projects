# -*- coding: utf-8 -*-
"""``/api/v1/exports`` —— CSV 批次的创建 / 列举 / 清单 / 下载 / 删除。

## 为什么要有批次

一次「导出涂胶 + 拧紧 + OCV 三张表」如果各导各的，事后没人说得清这三份文件
是不是同一时刻、同一口径的数据。所以一次请求落一个目录，目录里带
``manifest.json``（列名、行数、sha256、生成 SQL）。校验与复现都靠它。

## 下载走独立路径而不是 ``/download``

``GET /api/v1/exports/{batch}/files/{name}`` 会把文件名限制在批次目录内
（``_safe_segment`` + ``relative_to``），比通用的 ``/download?path=`` 更严；
两者都保留，前者给前端点按钮，后者给手工调试。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from services import export_service

from .envelope import ok

router = APIRouter(prefix="/exports", tags=["exports"])


class ExportItem(BaseModel):
    name: str = Field("", max_length=80, description="文件名（不含扩展名），留空则按 SQL 推导")
    sql: str = Field("", description="单条只读 SELECT")
    tool: str = Field("", max_length=80, description="或给 build_* 生成器名（取它生成的第一条 SQL）")
    args: dict[str, Any] = Field(default_factory=dict, description="透传给生成器的参数")
    max_rows: int = Field(20000, ge=1, le=20000, description="该项最多导出多少行")
    table: str = Field("", max_length=120, description="仅用于元信息标注")


class ExportBody(BaseModel):
    items: list[ExportItem] = Field(
        ..., min_length=1, max_length=export_service.MAX_ITEMS,
        description="要导出的项，每项一份 CSV",
    )
    tag: str = Field("", max_length=40, description="批次标签，会进目录名，如 涂胶分析")


@router.post("", summary="创建导出批次（每项一份 CSV）")
def create(body: ExportBody) -> dict[str, Any]:
    payload = export_service.create_batch(
        [item.model_dump() for item in body.items],
        tag=body.tag,
    )
    return ok(payload, file_count=payload["file_count"], batch=payload["batch"])


@router.get("", summary="列出导出批次（最新在前）")
def list_batches(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    items = export_service.list_batches(limit=limit)
    return ok(items, total=len(items))


@router.get("/{batch}", summary="单批次清单（文件/行数/sha256/下载链接）")
def detail(batch: str) -> dict[str, Any]:
    payload = export_service.batch_detail(batch)
    return ok(payload, batch=batch, file_count=payload["file_count"])


@router.get("/{batch}/files/{filename}", summary="下载批次内的文件")
def download(batch: str, filename: str) -> FileResponse:
    path = export_service.resolve_file(batch, filename)
    media = "text/csv" if path.suffix.lower() == ".csv" else "application/octet-stream"
    return FileResponse(path=path, media_type=media, filename=path.name)


@router.delete("/{batch}", summary="删除整个批次")
def delete(batch: str) -> dict[str, Any]:
    return ok(export_service.delete_batch(batch), batch=batch)


__all__ = ["router"]
