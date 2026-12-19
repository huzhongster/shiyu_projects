# -*- coding: utf-8 -*-
"""routes.conversation_routes — 会话历史查询/导出/批量删除（P1-4 抽取）。"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.artifacts import _cleanup_conversation_dirs
from core.request_context import _extract_user_id_from_request
from db_archive import (
    batch_delete_conversations as archive_batch_delete,
    delete_conversation as archive_delete,
    export_conversation as archive_export,
    get_conversation_messages as archive_get_messages,
    list_conversations as archive_list_conversations,
)

router = APIRouter(tags=["会话历史"])
logger = logging.getLogger("deepagent_plc")

@router.get("/conversations")
async def get_conversations(
    request: Request,
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
):
    """
    获取对话会话列表（分页，按用户隔离）。

    - **page**: 页码，从 1 开始
    - **page_size**: 每页条数，默认 20
    - **keyword**: 搜索关键词（可选），匹配对话内容

    返回按最近活跃时间降序排列的会话列表（仅返回当前用户的会话）。
    """
    user_id = _extract_user_id_from_request(request)
    logger.info("GET /conversations | page=%s page_size=%s keyword=%s user_id=%s", page, page_size, keyword, user_id)
    try:
        result = archive_list_conversations(page=page, page_size=page_size, keyword=keyword, user_id=user_id)
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "查询失败"))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("GET /conversations 异常 | error=%s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations/{thread_id}")
async def get_conversation_detail(
    thread_id: str,
    request: Request,
    page: int = 1,
    page_size: int = 100,
):
    """
    获取指定会话的详细消息列表（分页，按时间正序，用户隔离）。

    - **thread_id**: 会话 ID
    - **page**: 页码
    - **page_size**: 每页条数，默认 100
    """
    user_id = _extract_user_id_from_request(request)
    logger.info("GET /conversations/%s | page=%s page_size=%s user_id=%s", thread_id, page, page_size, user_id)
    try:
        result = archive_get_messages(conversation_id=thread_id, page=page, page_size=page_size, user_id=user_id)
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "查询失败"))
        if result.get("total", 0) == 0:
            raise HTTPException(status_code=404, detail=f"会话 '{thread_id}' 不存在")

        # ── 每条 assistant 消息的 metadata_json 中已包含 artifacts ──
        # 前端从 data[i].artifacts（顶层提取）或 metadata_json.artifacts 读取产物清单，
        # 无需在根层级汇总（同一会话可能有多个 assistant 消息，各有不同的产物）

        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("GET /conversations/%s 异常 | error=%s", thread_id, e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations/{thread_id}/export")
async def export_conversation(
    thread_id: str,
    request: Request,
    format: str = "json",
):
    """
    导出指定会话为 JSON 或 Markdown 格式（用户隔离）。

    - **thread_id**: 会话 ID
    - **format**: 导出格式，可选 "json" 或 "markdown"，默认 "json"

    返回纯文本内容，JSON 格式返回 application/json，Markdown 返回 text/markdown。
    """
    user_id = _extract_user_id_from_request(request)
    logger.info("GET /conversations/%s/export | format=%s user_id=%s", thread_id, format, user_id)

    if format not in ("json", "markdown"):
        raise HTTPException(status_code=400, detail="format 参数仅支持 'json' 或 'markdown'")

    try:
        result = archive_export(conversation_id=thread_id, format=format, user_id=user_id)
        if not result.get("success"):
            raise HTTPException(status_code=404, detail=result.get("error", "导出失败"))

        content = result["data"]
        if format == "json":
            from fastapi.responses import PlainTextResponse
            return PlainTextResponse(
                content=content,
                media_type="application/json; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="conversation_{thread_id}.json"',
                },
            )
        else:
            from fastapi.responses import PlainTextResponse
            return PlainTextResponse(
                content=content,
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="conversation_{thread_id}.md"',
                },
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("GET /conversations/%s/export 异常 | error=%s", thread_id, e)
        raise HTTPException(status_code=500, detail=str(e))


class BatchDeleteConversationsRequest(BaseModel):
    thread_ids: list[str] = Field(
        ...,
        description="待删除的会话 ID 列表",
        examples=[["thread-1", "thread-2"]],
        min_length=1,
    )


@router.post("/conversations/batch-delete")
async def batch_delete_conversations(req: BatchDeleteConversationsRequest, request: Request):
    """
    批量删除多个会话的全部消息（用户隔离，仅删除当前用户的会话）。

    - **thread_ids**: 待删除的会话 ID 列表
    """
    user_id = _extract_user_id_from_request(request)
    logger.info("POST /conversations/batch-delete | count=%d user_id=%s", len(req.thread_ids), user_id)
    try:
        result = archive_batch_delete(conversation_ids=req.thread_ids, user_id=user_id)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "批量删除失败"))
        # ── 清理会话专属目录（产物 + 附件，best-effort）──
        for _tid in req.thread_ids:
            _cleanup_conversation_dirs(_tid)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("POST /conversations/batch-delete 异常 | error=%s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/conversations/{thread_id}")
async def delete_conversation(thread_id: str, request: Request):
    """
    删除指定会话的全部消息（用户隔离，仅可删除自己的会话）。

    - **thread_id**: 会话 ID
    """
    user_id = _extract_user_id_from_request(request)
    logger.info("DELETE /conversations/%s | user_id=%s", thread_id, user_id)
    try:
        result = archive_delete(conversation_id=thread_id, user_id=user_id)
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "删除失败"))
        # ── 清理会话专属目录（log/output/{tid}/ 产物 + data/uploads/{tid}/ 附件）──
        _cleanup_conversation_dirs(thread_id)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("DELETE /conversations/%s 异常 | error=%s", thread_id, e)
        raise HTTPException(status_code=500, detail=str(e))

