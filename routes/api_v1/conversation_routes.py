# -*- coding: utf-8 -*-
"""routes.api_v1.conversation_routes —— 会话与消息管理（落 ``jac_paint_agent``）。

**路由声明顺序**：``/batch-delete`` 必须在 ``/{thread_id}`` 之前。

数据来源 ``db_schema/sql/archive.sql`` 的三张表：

  * ``jac_conversation`` —— 会话头（thread_id / title / 起止时间 / 轮次数 / 软删标记）
  * ``jac_message`` —— 消息体（role / content / tool_calls / subagents / created_at）
  * ``jac_report`` —— ``finalize_report`` 产出（由 ``/reports`` 模块提供读取）

写入侧来自 ``services/qa.py``：``/qa/ask`` 与 ``/qa/stream`` 都调
``services.conversation`` 落库（best-effort，归档库不可用不影响问答）。
本模块只做读 + 管理（改名 / 删除 / 导出）。

无登录体系，因此**会话是全局共享的**（``jac_conversation`` 没有 user_id 列）。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, Query, Request, Response

from core.api_errors import ApiError, bad_param, not_found, store_unavailable
from core.permissions import require_permission
from routes.api_v1._leak_guard import actor_of
from routes.api_v1.envelope import Timer, new_trace_id, ok, ok_page
from services import conversation as conversation_service

router = APIRouter(prefix="/conversations", tags=["v1 · conversation"])


def _guard(fn, *args, **kwargs):
    """把归档库异常翻译成 503 ``STORE_UNAVAILABLE``（而不是裸 500）。"""
    try:
        return fn(*args, **kwargs)
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001
        raise store_unavailable(
            f"会话归档库不可用：{type(e).__name__}: {e}",
            hint="确认 MySQL 已启动、jac_paint_agent 库已初始化（服务启动日志 init_databases）。",
        ) from e


@router.get("", summary="会话列表（按最近活跃倒序，含轮次数与首问摘要）")
def conversation_list(
    keyword: str | None = Query(None, description="标题/首问模糊匹配"),
    start: str | None = Query(None, description="起始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        data = _guard(
            conversation_service.list_conversations,
            keyword=keyword, start=start, end=end, page=page, page_size=page_size,
        )
    return ok_page(
        data["items"],
        page=data["page"],
        page_size=data["pageSize"],
        total=data["total"],
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.post("/batch-delete", summary="批量删除会话（连同 jac_message 级联清理）")
def conversation_batch_delete(
    request: Request,
    thread_ids: list[str] = Body(..., embed=True, description="待删除的 thread_id 列表"),
    hard: int = Body(1, embed=True, description="1 = 物理删除；0 = 软删"),
):
    with Timer() as t:
        result = _guard(conversation_service.batch_delete, thread_ids, hard=bool(int(hard)))
    return ok(
        {**result, "operator": actor_of(request)},
        query_ms=t.ms,
        trace_id=new_trace_id(),
        message="批量删除完成",
    )


@router.get("/{thread_id}", summary="会话详情（消息全文 + 工具调用）")
def conversation_detail(
    thread_id: str,
    include_messages: int = Query(1, ge=0, le=1),
    limit: int = Query(200, ge=1, le=1000, description="消息条数上限"),
):
    with Timer() as t:
        data = _guard(
            conversation_service.get_conversation,
            thread_id, include_messages=bool(int(include_messages)), limit=limit,
        )
    if data is None:
        raise not_found(f"会话不存在：{thread_id}")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/{thread_id}", summary="重命名会话（首问截断标题可由用户改写）")
def conversation_rename(
    thread_id: str,
    title: str = Body(..., embed=True, description="新标题（≤120 字）"),
):
    if not str(title or "").strip():
        raise bad_param("标题不能为空")
    with Timer() as t:
        renamed = _guard(conversation_service.rename, thread_id, title)
    if not renamed:
        raise not_found(f"会话不存在：{thread_id}")
    return ok(
        {"threadId": thread_id, "title": str(title).strip()[:120]},
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/{thread_id}/trace", summary="会话执行过程回放（逐轮工具/推理步骤 + 耗时）")
def conversation_trace(
    thread_id: str,
    limit: int = Query(200, ge=1, le=500, description="回放的消息条数上限"),
):
    with Timer() as t:
        data = _guard(conversation_service.thread_trace, thread_id, limit=limit)
    if data is None:
        raise not_found(f"会话不存在：{thread_id}")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{thread_id}/stats", summary="会话用量摘要（轮次 / 工具调用 / 耗时 / tokens）")
def conversation_stats(thread_id: str):
    with Timer() as t:
        data = _guard(conversation_service.thread_stats, thread_id)
    if data is None:
        raise not_found(f"会话不存在：{thread_id}")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/{thread_id}", summary="删除单个会话（默认物理删除，连同消息）")
def conversation_delete(
    thread_id: str,
    request: Request,
    hard: int = Query(1, ge=0, le=1, description="1 = 物理删除；0 = 软删（保留审计）"),
):
    with Timer() as t:
        result = _guard(conversation_service.delete, thread_id, hard=bool(int(hard)))
    if int(result.get("conversations") or 0) <= 0:
        raise not_found(f"会话不存在：{thread_id}")
    return ok(
        {**result, "threadId": thread_id, "operator": actor_of(request)},
        query_ms=t.ms,
        trace_id=new_trace_id(),
        message="会话已删除",
    )


@router.get("/{thread_id}/export", summary="导出会话（Markdown / JSON，可下载）")
def conversation_export(
    request: Request,
    thread_id: str,
    fmt: str = Query("md", description="md / json"),
    download: int = Query(1, ge=0, le=1, description="1 = 以附件形式下载"),
):
    require_permission(request, "data:export")
    with Timer() as t:
        data = _guard(conversation_service.export, thread_id, fmt=fmt)
    if data is None:
        raise not_found(f"会话不存在：{thread_id}")
    suffix = "json" if str(fmt or "").lower() == "json" else "md"
    disposition = "attachment" if int(download) else "inline"
    # RFC 5987：中文文件名放 filename*，同时给 ASCII 兜底，老客户端也能落盘
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"conversation-{thread_id[:12]}.{suffix}\"; "
            f"filename*=UTF-8''{quote(data['filename'])}"
        ),
        "Content-Length": str(len(data["content"].encode("utf-8"))),
        "X-Query-Ms": f"{t.ms:.2f}",
        "X-Trace-Id": new_trace_id(),
        "Cache-Control": "no-store",
    }
    return Response(
        content=data["content"],
        media_type=data["contentType"],
        headers=headers,
    )
