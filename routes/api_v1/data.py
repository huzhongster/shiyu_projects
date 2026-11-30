# -*- coding: utf-8 -*-
"""``/api/v1/data`` —— 结构化取数（本项目第一批**返回真数据**的接口）。

## 与工具层的分工

==========================  ==============================================
``/tools/{name}``            拼 SQL、静态校验、审查、执行（返回**文本**，给人看）
``/data/*``                  执行并返回 ``{columns, column_types, rows}``（给程序看）
==========================  ==============================================

原来的 ``/api/v1/sql/{build,validate,review,run}`` 页面接口已随 SQL 工作台下线；
同样的能力仍在工具层（``build_mes_select`` / ``validate_mes_sql`` /
``review_mes_sql`` / ``run_readonly_sql``），agent 与调试照旧可用它的 Markdown 输出。
要出数请走 ``/data/*``，因为它能直接喂给 ECharts、表格排序、CSV 导出。

## 三个层次的入口

* ``POST /data/query``  —— 我自己写好 SQL，执行它
* ``POST /data/bundle`` —— 让 ``build_*`` 生成器替我拼 SQL，并**把结果取回来**
* ``GET  /data/sample/{table}`` —— 我不写 SQL，就看看这张表长什么样

``POST /data/bundle`` 是本次改动里杠杆最大的一条：它把已有的 54 个
「只会拼 SQL」的工具一次性变成「能出数」的接口，前端不必为每个业务场景单独
写一个端点。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from core.api_errors import ApiError, ErrorCode
from services import data_service

from .envelope import ok

router = APIRouter(prefix="/data", tags=["data"])


class QueryBody(BaseModel):
    sql: str = Field(..., min_length=1, description="单条 SELECT / WITH（只读守卫会校验）")
    max_rows: int = Field(
        data_service.MAX_ROWS_DEFAULT, ge=1, le=data_service.MAX_ROWS_CAP,
        description="最多返回行数（超出会截断并置 truncated=true）",
    )
    title: str = Field("", max_length=120, description="给结果起个名字，回传给前端做标题")


class BundleBody(BaseModel):
    """两种用法：给 ``tool`` 让它生成，或直接给 ``sqls``。"""

    tool: str = Field("", max_length=80, description="build_* 生成器名，如 build_glue_query")
    args: dict[str, Any] = Field(default_factory=dict, description="透传给生成器的参数")
    sqls: list[str] = Field(default_factory=list, description="直接给语句列表（与 tool 二选一）")
    max_rows: int = Field(
        data_service.MAX_ROWS_DEFAULT, ge=1, le=data_service.MAX_ROWS_CAP,
        description="每条语句最多返回行数",
    )
    stop_on_error: bool = Field(False, description="True 则首条失败即停（默认逐条容错）")


class ProfileBody(BaseModel):
    sql: str = Field(..., min_length=1, description="单条 SELECT / WITH")
    max_rows: int = Field(
        data_service.MAX_ROWS_CAP, ge=1, le=data_service.MAX_ROWS_CAP,
        description="画像需要全量，默认放到上限",
    )
    top_values: int = Field(5, ge=1, le=50, description="每个列返回多少个取值样本")


class ExportBody(BaseModel):
    sql: str = Field(..., min_length=1, description="单条只读 SELECT")
    tag: str = Field("", max_length=40, description="批次标签，会进目录名")
    filename: str = Field("", max_length=80, description="CSV 文件名（不含扩展名）")
    max_rows: int = Field(20000, ge=1, le=20000, description="最多导出多少行")


@router.get("/health", summary="数据库可用性（不含口令）")
def health() -> dict[str, Any]:
    """驱动是否装好、口令是否配置、连不上时为什么。

    与 ``/health?deep=1`` 的区别：这里**不做实际连接**，只回答「配置层面能否连」，
    所以它可以被前端频繁轮询而不会打库。
    """
    return ok(data_service.available())


@router.post("/query", summary="执行只读 SELECT，返回结构化结果")
def run_query(body: QueryBody) -> dict[str, Any]:
    payload = data_service.query(body.sql, max_rows=body.max_rows, title=body.title)
    return ok(payload, row_count=payload["row_count"], truncated=payload["truncated"])


@router.post("/bundle", summary="调用生成器（或直接给语句）并执行，返回多段结果")
def run_bundle(body: BundleBody) -> dict[str, Any]:
    if body.tool:
        payload = data_service.run_tool_bundle(
            body.tool,
            body.args,
            max_rows=body.max_rows,
            stop_on_error=body.stop_on_error,
        )
    elif body.sqls:
        payload = data_service.run_bundle(
            body.sqls,
            max_rows=body.max_rows,
            stop_on_error=body.stop_on_error,
        )
    else:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "必须提供 tool 或 sqls 之一",
            hint="GET /api/v1/tools 可列出全部 build_* 生成器",
        )
    return ok(payload, ok_count=payload["ok_count"], failed_count=payload["failed_count"])


@router.post("/profile", summary="逐列画像（非空率/去重数/常量列/数值范围）")
def profile(body: ProfileBody) -> dict[str, Any]:
    """回答「这张表里到底有没有数据」。

    ``constant_columns`` 与 ``all_null_columns`` 要显式看 —— 它们代表数据源根本
    没采集，而不是真实的 0。
    """
    payload = data_service.profile_columns(
        body.sql, max_rows=body.max_rows, top_values=body.top_values
    )
    return ok(
        payload,
        constant_columns=payload["constant_columns"],
        all_null_columns=payload["all_null_columns"],
    )


@router.get("/sample/{table}", summary="取样本行 + 列元信息")
def sample(
    table: str,
    n: int = Query(20, ge=1, le=500, description="返回行数"),
    order_by: str = Query("", max_length=200, description="排序子句，如 CreateTime DESC"),
) -> dict[str, Any]:
    payload = data_service.sample(table, n=n, order_by=order_by)
    return ok(payload, table=table, row_count=payload["row_count"])


@router.post("/export", summary="一条 SQL 导出一份 CSV（便捷入口）")
def export(body: ExportBody) -> dict[str, Any]:
    """单文件的导出。要一次导多份请用 ``POST /api/v1/exports``（带 manifest）。"""
    from services import export_service

    payload = export_service.create_single(
        body.sql,
        tag=body.tag,
        filename=body.filename,
        max_rows=body.max_rows,
    )
    return ok(payload, batch=payload["batch"])


__all__ = ["router"]
