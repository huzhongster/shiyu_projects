# -*- coding: utf-8 -*-
"""routes.api_v1.report_routes —— 分析报告（``finalize_report`` 产出）。

链路：Agent 调工具 ``finalize_report(title, markdown)`` →

1. 落盘 ``log/reports/<yyyyMMdd-HHMMSS>-<title>.md``；
2. 登记一行 ``jac_paint_agent.jac_report``（``thread_id`` 由上下文变量带过来）；
3. 前端在气泡里渲染「报告卡片」，点下载走 ``/reports/{id}/download``。

读取侧统一走 ``services.report``：**表为准、目录为证** —— 列表以表为入口，
正文按 ``md_path`` 去磁盘取，文件被清理时如实标 ``fileMissing``，不伪造内容。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response

from core.api_errors import ApiError, not_found, store_unavailable
from core.permissions import require_permission
from routes.api_v1.envelope import Timer, new_trace_id, ok, ok_page
from services import report as report_service

router = APIRouter(prefix="/reports", tags=["v1 · report"])


def _guard(fn, *args, **kwargs):
    """把归档库异常翻译成 503 ``STORE_UNAVAILABLE``（而不是裸 500）。"""
    try:
        return fn(*args, **kwargs)
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001
        raise store_unavailable(
            f"报告归档库不可用：{type(e).__name__}: {e}",
            hint="确认 MySQL 已启动、jac_paint_agent 库已初始化（服务启动日志 init_databases）。",
        ) from e


@router.get("", summary="报告列表（标题/类型/生成时间/关联会话/文件大小）")
def report_list(
    keyword: str | None = Query(None, description="标题模糊匹配"),
    thread_id: str | None = Query(None, description="按来源会话过滤"),
    start: str | None = Query(None, description="生成起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="生成结束日 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        data = _guard(
            report_service.list_reports,
            keyword=keyword, thread_id=thread_id, start=start, end=end,
            page=page, page_size=page_size,
        )
    return ok_page(
        data["items"],
        page=data["page"],
        page_size=data["pageSize"],
        total=data["total"],
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/{report_id}", summary="报告详情（Markdown 正文 + 元数据）")
def report_detail(
    report_id: str,
    fmt: str = Query("markdown", description="markdown / html"),
):
    with Timer() as t:
        data = _guard(report_service.get_report, report_id, fmt=fmt)
    if data is None:
        raise not_found(f"报告不存在：{report_id}")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{report_id}/download", summary="下载报告文件（.md / .html）")
def report_download(
    request: Request,
    report_id: str,
    fmt: str = Query("md", description="md / html"),
    inline: int = Query(0, ge=0, le=1, description="1 = 浏览器内联预览，0 = 附件下载"),
):
    require_permission(request, "data:export")
    with Timer() as t:
        data = _guard(report_service.report_file, report_id, fmt=fmt)
    if data is None:
        raise not_found(f"报告不存在：{report_id}")
    disposition = "inline" if int(inline) else "attachment"
    suffix = data["filename"].rsplit(".", 1)[-1]
    # RFC 5987：中文文件名放 filename*，同时给 ASCII 兜底，老客户端也能落盘
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"report-{report_id}.{suffix}\"; "
            f"filename*=UTF-8''{quote(data['filename'])}"
        ),
        "Content-Length": str(data["bytes"]),
        "X-Query-Ms": f"{t.ms:.2f}",
        "X-Trace-Id": new_trace_id(),
        # 磁盘文件被清理时前端提示「文件已清理」，而不是误导用户点下载拿到空文件
        "X-Report-Missing": "1" if data["missing"] else "0",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    }
    return Response(
        content=data["content"],
        media_type=data["contentType"],
        headers=headers,
    )

