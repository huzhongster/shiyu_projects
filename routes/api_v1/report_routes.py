# -*- coding: utf-8 -*-
"""routes.api_v1.report_routes —— 分析报告（``finalize_report`` 产出）。

工具 ``finalize_report(title, markdown)`` 落盘的 Markdown 在 ``data/log/reports/``，
元数据落 ``jac_agent.jac_report``（``db_schema/sql/archive.sql``）。

Phase A 现状：``finalize_report`` 只写文件 + 返回路径，**未写 jac_report**，
所以 ``GET /reports`` 现在只能扫目录倒推。Phase D 接 ``archive_dao`` 后转为
「表为准、目录为证」。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import nyi

router = APIRouter(prefix="/reports", tags=["v1 · report"])


@router.get("", summary="报告列表（标题/类型/生成时间/关联会话/文件大小）")
def report_list(
    keyword: str | None = Query(None, description="标题模糊匹配"),
    thread_id: str | None = Query(None, description="按来源会话过滤"),
    start: str | None = Query(None, description="生成起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="生成结束日 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    return nyi("GET /api/v1/reports", phase="D")


@router.get("/{report_id}", summary="报告详情（Markdown 正文 + 元数据）")
def report_detail(
    report_id: str,
    fmt: str = Query("markdown", description="markdown / html"),
):
    return nyi("GET /api/v1/reports/{id}", phase="D")


@router.get("/{report_id}/download", summary="下载报告文件（.md / .html）")
def report_download(
    report_id: str,
    fmt: str = Query("md", description="md / html"),
    inline: int = Query(0, ge=0, le=1, description="1 = 浏览器内联预览，0 = 附件下载"),
):
    return nyi("GET /api/v1/reports/{id}/download", phase="D")
