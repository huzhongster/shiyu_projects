# -*- coding: utf-8 -*-
"""``/api/v1/conversations`` —— 会话历史的列表 / 明细 / 导出 / 删除。

放在 ``routes/api_v1/`` 而不是 ``routes/`` 顶层，是为了让
``routes/api_v1/__init__.py`` 继续作为 **``/api/v1`` 的唯一注册点** ——
所有新接口都从那里挂载，契约测试（``REQUIRED_ENDPOINTS`` ↔ OpenAPI）才管得住。

``/chat/sessions`` 那份早期极简接口保留不动（前端还在用），本模块是它的超集。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from services import conversation_service

from .envelope import ok, ok_page

router = APIRouter(prefix="/conversations", tags=["conversations"])


class RenameBody(BaseModel):
    title: str = Field("", max_length=80, description="空字符串 = 恢复自动取首句")


class BatchDeleteBody(BaseModel):
    thread_ids: list[str] = Field(..., min_length=1, max_length=100)


def _page(payload: dict[str, Any]) -> dict[str, Any]:
    """列表统一走 ``ok_page``，与其它分页接口保持一致。"""
    return ok_page(
        payload["items"],
        total=payload["total"],
        page=payload["offset"] // max(1, payload["limit"]) + 1,
        size=payload["limit"],
        offset=payload["offset"],
    )


@router.get("", summary="会话列表（标题/预览/轮数/附件数）")
def list_threads(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    return _page(conversation_service.list_threads(limit=limit, offset=offset))


@router.get("/{thread_id}", summary="会话消息（时间正序，可分页）")
def get_thread(
    thread_id: str,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    return ok(conversation_service.get_thread(thread_id, limit=limit, offset=offset))


@router.get("/{thread_id}/stats", summary="会话统计（轮数/附件/时间范围）")
def stats(thread_id: str) -> dict[str, Any]:
    return ok(conversation_service.thread_stats(thread_id))


@router.get("/{thread_id}/trace", summary="会话执行过程（每轮的模型/工具/子代理步骤）")
def trace(
    thread_id: str,
    limit: int = Query(50, ge=1, le=500, description="取最近多少轮（有轨迹的答复）"),
) -> dict[str, Any]:
    payload = conversation_service.trace_of(thread_id, limit=limit)
    return ok(payload, thread_id=thread_id, turns=payload["count"])


@router.get("/{thread_id}/export", summary="导出为 Markdown")
def export(thread_id: str) -> dict[str, Any]:
    payload = conversation_service.export_markdown(thread_id)
    return ok(payload, thread_id=thread_id, chars=payload["chars"])


@router.put("/{thread_id}", summary="重命名会话（存 sidecar，不改 jsonl）")
def rename(thread_id: str, body: RenameBody) -> dict[str, Any]:
    return ok(conversation_service.rename_thread(thread_id, body.title))


@router.post("/batch-delete", summary="批量删除会话")
def batch_delete(body: BatchDeleteBody) -> dict[str, Any]:
    payload = conversation_service.delete_many(body.thread_ids)
    return ok(payload, message=f"已删除 {payload['count']} 个会话", failed=len(payload["failed"]))


@router.delete("/{thread_id}", summary="删除会话历史（附件另计）")
def delete(thread_id: str) -> dict[str, Any]:
    return ok(conversation_service.delete_thread(thread_id), thread_id=thread_id)


__all__ = ["router"]
