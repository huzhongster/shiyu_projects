# -*- coding: utf-8 -*-
"""routes.api_v1.datahub_routes —— 数据中台自描述与治理（docx 1.2）。

前端 ``DataHub.vue`` 目前是**纯静态硬编码**（零 API 调用，页面里的
``19 张表 / 75,000+ 行``、``/api/v1/tightening/result`` 等 5 个"端点"都是假的）。
Phase C 把这些端点真正做出来之后，DataHub 页改为实时数据，
这是唯一需要**改前端逻辑**（而非仅换数据源）的页面。

治理口径（docx 1.2.3）：
  * 一致性 **≥99.5%** —— ``/consistency`` 的 ``pass`` 由实测比值判定
  * 必填非空 —— 核心 8 字段（见 ``jac-release-eval`` 的 ``CORE_FIELDS``）
  * BOM 与供应商层级完整性 —— ``/bom-integrity``
  * 时序连续性断点告警 —— ``/ts-continuity``

本组端点全部为**只读**（``/import`` 只做登记与校验，不写 MES 库）。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, nyi, ok
from services import datahub as datahub_service

router = APIRouter(prefix="/datahub", tags=["v1 · datahub"])


@router.get("/ingest", summary="数据接入概览（四源：MySQL / InfluxDB / Neo4j / 文件，含连接与规模）")
def datahub_ingest(refresh: int = Query(0, ge=0, le=1)):
    drop_cache(refresh)
    with Timer() as t:
        data = datahub_service.ingest()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/govern", summary="数据治理总览（四类规则各自通过率与不达标明细）")
def datahub_govern(
    refresh: int = Query(0, ge=0, le=1),
    detail: int = Query(0, ge=0, le=1, description="1 = 返回不达标行样例（最多 20 条）"),
):
    drop_cache(refresh)
    with Timer() as t:
        data = datahub_service.govern()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/consistency", summary="跨库一致性校验（同名实体在 MySQL/Influx/Neo4j 的计数比对）")
def datahub_consistency(
    entity: str | None = Query(None, description="vehicle / tightening / equipment / point / supplier"),
    tolerance_pct: float = Query(99.5, ge=0, le=100, description="达标阈值，docx 要求 ≥99.5"),
):
    with Timer() as t:
        data = datahub_service.consistency()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/bom-integrity", summary="BOM 层级完整性（T1→T2→T3 缺层/孤儿料号/版本冲突）")
def datahub_bom_integrity(
    level_code: str | None = Query(None, description="T1 / T2 / T3"),
    orphan_only: int = Query(0, ge=0, le=1, description="1 = 只看孤儿料号（父件不存在）"),
):
    with Timer() as t:
        data = datahub_service.bom_integrity()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/ts-continuity", summary="时序连续性（按设备×参数找断点与缺采样窗口）")
def datahub_ts_continuity(
    equipment: str | None = Query(None, description="设备编码，缺省全部 26 台"),
    param: str | None = Query(None, description="参数码，如 TQ"),
    start: str | None = Query(None, description="UTC 窗口起始，缺省全窗口"),
    end: str | None = Query(None),
    gap_minutes: int = Query(30, ge=1, le=1440, description="超过该间隔判为断点"),
):
    with Timer() as t:
        data = datahub_service.ts_continuity()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/service", summary="能力服务清单（已登记端点 + 用途 + 鉴权要求）")
def datahub_service_list(
    domain: str | None = Query(None, description="overview/spc/alarm/trace/... 只列某域"),
    implemented_only: int = Query(0, ge=0, le=1, description="1 = 只列已实现（非 501）的端点"),
):
    with Timer() as t:
        data = datahub_service.service()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/catalog", summary="数据资产目录（表/测量/标签 的字段、行数、字典枚举）")
def datahub_catalog(
    kind: str = Query("mysql", description="mysql / influx / neo4j / dict"),
    name: str | None = Query(None, description="只看某张表/某个 measurement 的字段明细"),
):
    with Timer() as t:
        data = datahub_service.catalog()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/import", summary="批量导入登记（校验 CSV 表头/类型后写入 landing 区，不碰 MES 库）")
def datahub_import(
    source: str = Body(..., embed=True, description="csv / excel 的文件在 UPLOAD_DIR 下的相对路径"),
    target: str = Body(..., embed=True, description="目标逻辑表名"),
    dry_run: int = Body(1, embed=True, description="1 = 只校验不落地（默认）"),
    mapping: dict | None = Body(None, embed=True, description="列名映射 {源列: 目标列}"),
):
    return nyi("POST /api/v1/datahub/import", phase="C")
