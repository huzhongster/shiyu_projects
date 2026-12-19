# -*- coding: utf-8 -*-
"""
数据源管理 API 路由
====================
提供数据源的注册、查询、Schema 发现、健康检查等管理接口。

端点列表：
  GET    /admin/datasources                    - 列出所有数据源
  POST   /admin/datasources                    - 注册新数据源
  DELETE /admin/datasources/{source_id}        - 注销数据源
  POST   /admin/datasources/{source_id}/test   - 测试连接
  GET    /admin/datasources/{source_id}/schema  - 获取数据源 Schema
  GET    /admin/datasources/{source_id}/sample  - 获取表样例数据
  POST   /admin/datasources/refresh-schema     - 刷新所有 Schema
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from core.connector_registry import get_default_registry
from core.connector_base import DataSourceConfig
from core.schema_registry import get_schema_registry

logger = logging.getLogger("deepagent_plc.admin.datasources")

router = APIRouter(prefix="/admin/datasources", tags=["数据源管理"])


# ── 请求/响应模型 ──

class RegisterSourceRequest(BaseModel):
    source_id: str = Field(..., description="数据源唯一 ID", examples=["enterprise_a_main"])
    tenant_id: str = Field(default="default", description="所属租户 ID")
    source_type: str = Field(
        ...,
        description="数据源类型",
        examples=["mysql", "postgresql", "mongodb", "file", "api", "opcua"],
    )
    label: str = Field(default="", description="数据源中文名称")
    description: str = Field(default="", description="数据源描述")
    connection_params: dict[str, Any] = Field(
        default_factory=dict,
        description="连接参数",
        examples=[{"db_config_name": "default"}],
    )


class TestConnectionResponse(BaseModel):
    success: bool
    source_id: str
    source_type: str
    message: str
    elapsed_ms: float = 0.0


class DataSourceInfo(BaseModel):
    source_id: str
    tenant_id: str
    source_type: str
    label: str
    description: str
    connection_params: dict[str, Any]


class SchemaInfo(BaseModel):
    table_name: str
    column_count: int
    business_description: str
    row_count_estimate: int
    columns: list[dict[str, Any]]


class SampleDataResponse(BaseModel):
    table_name: str
    columns: list[str]
    rows: list[dict[str, Any]]
    total_rows: int


# ── 路由 ──

@router.get("")
async def list_datasources(
    tenant_id: str | None = Query(None, description="按租户过滤"),
    source_type: str = Query(default="", description="按数据源类型过滤: mysql/postgresql/mongodb/file/api/opcua"),
    keyword: str = Query(default="", description="关键字搜索（匹配 source_id / label / description）"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=200, description="每页条数"),
):
    """列出已注册的数据源，支持分页和多维筛选。"""
    registry = get_default_registry()
    sources = registry.list_sources(tenant_id)

    # 多维筛选（在路由层处理，不破坏 Registry 接口）
    filtered = sources
    if source_type:
        filtered = [s for s in filtered if s.source_type == source_type]
    if keyword:
        kw_lower = keyword.lower()
        filtered = [
            s for s in filtered
            if kw_lower in s.source_id.lower()
            or kw_lower in s.label.lower()
            or kw_lower in s.description.lower()
        ]

    # 分页
    total = len(filtered)
    total_pages = (total + page_size - 1) // page_size if total > 0 else 0
    start = (page - 1) * page_size
    end = start + page_size
    paged_sources = filtered[start:end]

    return {
        "success": True,
        "count": len(paged_sources),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "sources": [
            DataSourceInfo(
                source_id=s.source_id,
                tenant_id=s.tenant_id,
                source_type=s.source_type,
                label=s.label,
                description=s.description,
                connection_params={
                    k: v for k, v in s.connection_params.items()
                    if k not in ("password", "secret")
                },
            )
            for s in paged_sources
        ],
    }


@router.get("/supported-types")
async def get_supported_types():
    """返回当前运行时支持的数据源类型列表。

    前端可用此接口动态渲染注册向导中的类型选择卡片，
    只展示已成功注册工厂的数据源类型。
    """
    registry = get_default_registry()
    return {
        "success": True,
        "supported_types": registry.supported_types(),
    }


@router.post("")
async def register_datasource(req: RegisterSourceRequest):
    """注册新数据源。"""
    registry = get_default_registry()

    # ── 预校验：source_type 必须被当前运行时支持 ──
    supported_types = registry.supported_types()
    if req.source_type not in supported_types:
        raise HTTPException(
            status_code=400,
            detail=(
                f"不支持的数据源类型 '{req.source_type}'。"
                f"当前运行时支持的类型: {supported_types}。"
                f"请检查对应连接器模块是否正确安装。"
            ),
        )

    config = DataSourceConfig(
        source_id=req.source_id,
        tenant_id=req.tenant_id,
        source_type=req.source_type,
        connection_params=req.connection_params,
        label=req.label or req.source_id,
        description=req.description,
    )

    # ── 检测 source_id 是否已存在（主动提示，不阻塞覆盖） ──
    existing = registry.list_sources(req.tenant_id)
    is_overwrite = any(
        s.source_id == req.source_id and s.tenant_id == req.tenant_id
        for s in existing
    )

    try:
        registry.register_source(config)
        logger.info("数据源已注册 | tenant=%s source=%s type=%s%s",
                    req.tenant_id, req.source_id, req.source_type,
                    " (覆盖已有配置)" if is_overwrite else "")

        # 尝试连接并自动发现 Schema
        schema_summary = []
        try:
            connector = await registry.get_connector(req.tenant_id, req.source_id)
            schemas = await connector.discover_schema()
            schema_summary = [
                {"table": s.table_name, "columns": len(s.columns)}
                for s in schemas
            ]
            # 合并到 SchemaRegistry
            schema_reg = get_schema_registry()
            schema_reg.merge_discovered_schemas(req.tenant_id, schemas)
            logger.info("Schema 自动发现完成 | tenant=%s source=%s tables=%d",
                        req.tenant_id, req.source_id, len(schemas))
        except Exception as e:
            logger.warning("Schema 自动发现失败（数据源可能暂时不可用）| error=%s", e)

        return {
            "success": True,
            "message": f"数据源 {req.source_id} 注册成功",
            "source_id": req.source_id,
            "schema_discovered": schema_summary,
        }
    except Exception as e:
        logger.exception("数据源注册失败")
        raise HTTPException(status_code=500, detail=f"数据源注册失败: {e}")


@router.delete("/{source_id:path}")
async def unregister_datasource(
    source_id: str,
    tenant_id: str = Query(default="default", description="租户 ID"),
):
    """注销数据源。"""
    registry = get_default_registry()
    try:
        registry.unregister_source(tenant_id, source_id)
        return {"success": True, "message": f"数据源 {source_id} 已注销"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"注销失败: {e}")


@router.post("/{source_id:path}/test", response_model=TestConnectionResponse)
async def test_connection(
    source_id: str,
    tenant_id: str = Query(default="default", description="租户 ID"),
):
    """测试数据源连接。"""
    import time
    registry = get_default_registry()
    t0 = time.monotonic()

    try:
        connector = await registry.get_connector(tenant_id, source_id)
        healthy = await connector.health_check()
        elapsed = (time.monotonic() - t0) * 1000

        return TestConnectionResponse(
            success=healthy,
            source_id=source_id,
            source_type=connector.source_type,
            message="连接成功" if healthy else "连接失败",
            elapsed_ms=round(elapsed, 2),
        )
    except Exception as e:
        elapsed = (time.monotonic() - t0) * 1000
        return TestConnectionResponse(
            success=False,
            source_id=source_id,
            source_type="unknown",
            message=f"连接失败: {e}",
            elapsed_ms=round(elapsed, 2),
        )


@router.get("/{source_id:path}/schema")
async def get_source_schema(
    source_id: str,
    tenant_id: str = Query(default="default", description="租户 ID"),
    table: str | None = Query(None, description="指定表名"),
):
    """获取数据源的 Schema 信息。"""
    registry = get_default_registry()
    try:
        connector = await registry.get_connector(tenant_id, source_id)
        table_names = [table] if table else None
        schemas = await connector.discover_schema(table_names)

        return {
            "success": True,
            "source_id": source_id,
            "tables": [
                SchemaInfo(
                    table_name=s.table_name,
                    column_count=len(s.columns),
                    business_description=s.business_description,
                    row_count_estimate=s.row_count_estimate,
                    columns=[
                        {
                            "name": c.column_name,
                            "type": c.data_type,
                            "nullable": c.nullable,
                            "is_primary_key": c.is_primary_key,
                            "business_meaning": c.business_meaning,
                        }
                        for c in s.columns
                    ],
                )
                for s in schemas
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取 Schema 失败: {e}")


@router.get("/{source_id:path}/sample")
async def get_table_sample(
    source_id: str,
    table: str = Query(..., description="表名"),
    limit: int = Query(default=5, ge=1, le=100, description="返回行数"),
    tenant_id: str = Query(default="default", description="租户 ID"),
):
    """获取表的样例数据。"""
    registry = get_default_registry()
    try:
        connector = await registry.get_connector(tenant_id, source_id)
        samples = await connector.get_sample_data(table, limit)

        columns = list(samples[0].keys()) if samples else []
        return SampleDataResponse(
            table_name=table,
            columns=columns,
            rows=samples,
            total_rows=len(samples),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取样例数据失败: {e}")


@router.post("/refresh-schema")
async def refresh_all_schemas(
    tenant_id: str = Query(default="default", description="租户 ID"),
):
    """刷新所有数据源的 Schema（重新自动发现）。"""
    registry = get_default_registry()
    schema_reg = get_schema_registry()
    results = []

    sources = registry.list_sources(tenant_id)
    for source_config in sources:
        try:
            connector = await registry.get_connector(
                source_config.tenant_id, source_config.source_id
            )
            schemas = await connector.discover_schema()
            new_tables = schema_reg.merge_discovered_schemas(
                source_config.tenant_id, schemas
            )
            results.append({
                "source_id": source_config.source_id,
                "success": True,
                "tables_found": len(schemas),
                "new_tables": [t.table_name for t in new_tables],
            })
        except Exception as e:
            results.append({
                "source_id": source_config.source_id,
                "success": False,
                "error": str(e),
            })

    # 清除 Prompt 缓存
    from core.prompt_generator import get_prompt_generator
    get_prompt_generator().invalidate_cache()

    return {
        "success": True,
        "message": f"已刷新 {len(sources)} 个数据源",
        "results": results,
    }
