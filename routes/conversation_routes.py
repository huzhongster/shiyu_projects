# -*- coding: utf-8 -*-
"""routes.conversation_routes — 会话历史的查询 / 导出 / 删除。

对齐源项目 ``deepagent_plc/routes/conversation_routes.py``，差异只有两处：

1. **无鉴权**。源项目每个接口先 ``_extract_user_id_from_request(request)``
   做用户隔离；本项目单租户，``user_id`` 恒为 ``None``（``db_archive`` 里
   ``user_id is not None`` 才追加过滤条件，传 ``None`` 即「不过滤」）。
2. **删除会连带清目录**。删会话时同时清掉 ``log/output/{tid}/``（产物）与
   ``data/uploads/{tid}/``（附件），否则磁盘上会留下永远没人引用的孤儿文件。
   清理是 best-effort，失败只记日志，不影响删除接口成功。

接口一览
--------
======================================  ==================================
``GET  /conversations``                 分页会话列表（按最近活跃降序）
``GET  /conversations/{tid}``           单会话消息（按时间正序，分页）
``GET  /conversations/{tid}/export``    导出 json / markdown
``DELETE /conversations/{tid}``         删除单会话
``POST /conversations/batch-delete``    批量删除
======================================  ==================================

注意路由声明顺序：``/conversations/{thread_id}`` 与
``/conversations/batch-delete`` 的路径段数不同（2 vs 2，但后者字面量优先），
FastAPI 按声明顺序匹配，所以 ``batch-delete`` 的 POST 必须先声明的风险不存在
（方法不同），但为可读性仍把固定路径放前面。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from core.artifacts import cleanup_conversation_dirs
from db_archive import (
    batch_delete_conversations as archive_batch_delete,
    delete_conversation as archive_delete,
    export_conversation as archive_export,
    get_conversation_messages as archive_get_messages,
    list_conversations as archive_list_conversations,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["会话历史"])

# 本项目单租户：恒为 None（传 None = 不按用户过滤）
_USER_ID: Optional[int] = None


def _fail(exc: Exception, action: str) -> HTTPException:
    """把内部异常统一转成 500，并把原始消息透出（便于前端排查）。"""
    logger.exception("%s 异常 | error=%s", action, exc)
    return HTTPException(status_code=500, detail=str(exc))


# ============================================================
# 列表
# ============================================================

@router.get("/conversations", summary="会话列表（分页）")
async def get_conversations(
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=200, description="每页条数"),
    keyword: Optional[str] = Query(None, description="关键词（匹配会话内容）"),
) -> Dict[str, Any]:
    """按最近活跃时间降序返回会话列表。

    每条含 ``conversation_id`` / 首条用户提问 / 最后一条消息时间 / 消息数，
    前端据此渲染历史侧边栏。
    """
    logger.info("GET /conversations | page=%s page_size=%s keyword=%s", page, page_size, keyword)
    try:
        result = archive_list_conversations(
            page=page, page_size=page_size, keyword=keyword, user_id=_USER_ID
        )
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "查询失败"))
        return result
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc, "GET /conversations")


# ============================================================
# 详情
# ============================================================

@router.get("/conversations/{thread_id}", summary="会话消息（分页，正序）")
async def get_conversation_detail(
    thread_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
) -> Dict[str, Any]:
    """返回指定会话的消息列表（按时间正序）。

    每条 assistant 消息的 ``metadata_json`` 中已含 ``artifacts``（产物清单），
    前端从 ``data[i].artifacts`` 读取即可 —— 同一会话可能有多个 assistant
    消息，各有各的产物，所以**不在根层级汇总**。
    """
    logger.info("GET /conversations/%s | page=%s page_size=%s", thread_id, page, page_size)
    try:
        result = archive_get_messages(
            conversation_id=thread_id, page=page, page_size=page_size, user_id=_USER_ID
        )
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "查询失败"))
        if result.get("total", 0) == 0:
            raise HTTPException(status_code=404, detail=f"会话 '{thread_id}' 不存在")
        return result
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc, f"GET /conversations/{thread_id}")


# ============================================================
# 导出
# ============================================================

@router.get("/conversations/{thread_id}/export", summary="导出会话（json / markdown）")
async def export_conversation(
    thread_id: str,
    format: str = Query("json", description="json 或 markdown"),
) -> PlainTextResponse:
    """导出指定会话为纯文本内容。

    用 ``Content-Disposition: attachment`` 让浏览器直接下载；
    ``markdown`` 便于贴进报告，``json`` 便于二次处理。
    """
    logger.info("GET /conversations/%s/export | format=%s", thread_id, format)
    if format not in ("json", "markdown"):
        raise HTTPException(status_code=400, detail="format 参数仅支持 'json' 或 'markdown'")
    try:
        result = archive_export(conversation_id=thread_id, format=format, user_id=_USER_ID)
        if not result.get("success"):
            raise HTTPException(status_code=404, detail=result.get("error", "导出失败"))
        content = result["data"]
        if format == "json":
            return PlainTextResponse(
                content=content,
                media_type="application/json; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="conversation_{thread_id}.json"'},
            )
        return PlainTextResponse(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="conversation_{thread_id}.md"'},
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc, f"GET /conversations/{thread_id}/export")


# ============================================================
# 删除
# ============================================================

class BatchDeleteConversationsRequest(BaseModel):
    thread_ids: List[str] = Field(
        ...,
        description="待删除的会话 ID 列表",
        examples=[["thread-1", "thread-2"]],
        min_length=1,
    )


@router.post("/conversations/batch-delete", summary="批量删除会话")
async def batch_delete_conversations(req: BatchDeleteConversationsRequest) -> Dict[str, Any]:
    """批量删除多个会话的全部消息，并清理各自的产物/附件目录。"""
    logger.info("POST /conversations/batch-delete | count=%d", len(req.thread_ids))
    try:
        result = archive_batch_delete(conversation_ids=req.thread_ids, user_id=_USER_ID)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "批量删除失败"))
        for tid in req.thread_ids:
            cleanup_conversation_dirs(tid)
        return result
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc, "POST /conversations/batch-delete")


@router.delete("/conversations/{thread_id}", summary="删除单个会话")
async def delete_conversation(thread_id: str) -> Dict[str, Any]:
    """删除指定会话的全部消息，并清理会话专属目录。"""
    logger.info("DELETE /conversations/%s", thread_id)
    try:
        result = archive_delete(conversation_id=thread_id, user_id=_USER_ID)
        if not result.get("success"):
            raise HTTPException(status_code=500, detail=result.get("error", "删除失败"))
        removed = cleanup_conversation_dirs(thread_id)
        if removed:
            result["removed_dirs"] = removed
        return result
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc, f"DELETE /conversations/{thread_id}")
