#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
汽车座椅产线 — 本体层 REST API 路由
====================================
在拓扑/时序数据层之上提供语义查询能力：

  1) 本体模式（schema）：类、对象属性、字段语义字典
  2) SPARQL 查询：SELECT-only 语义查询（安全护栏 + limit）
  3) 字段语义：全部字段的 semantics/storage_class/unit/aggregation
  4) 影响传播：设备/工位故障 → 受影响工位 + 停机估算 + 产能损失估算
  5) 图数据：JSON-LD 全量导出（前端 ECharts 图谱可视化）

端点前缀: /api/ontology/*

  GET  /api/ontology/schema                本体词汇（命名空间/类/属性/字段语义）
  GET  /api/ontology/query?q=<sparql>      执行 SPARQL 查询（SELECT-only）
  GET  /api/ontology/fields                字段语义字典
  GET  /api/ontology/impact/{device_id}    影响传播（?lookback=1h）
  GET  /api/ontology/graph                 JSON-LD 全量图导出

依赖:
  - skills/ontology/scripts/ontology_graph.py  本体图单例（OntologyGraph）
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ontology", tags=["本体层"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    CLASSES,
    EDGE_LABELS,
    FIELD_PROPS,
    PROPERTIES,
    SEAT,
    SEATID,
    OntologyGraph,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ── 单例（惰性初始化，不阻塞服务启动） ──
_ontology: Optional[OntologyGraph] = None

# PFMEA 图谱快照路径
_PFMEA_JSONLD = _PROJECT_ROOT / "skills" / "ontology" / "data" / "pfmea_knowledge.jsonld"

# PFMEA 词汇表（/schema 增补）
PFMEA_VOCAB = {
    "namespaces": {
        "pfmea": "http://shiyu.local/pfmea#",
        "pfmeaid": "http://shiyu.local/pfmea-id#",
    },
    "classes": {
        "ProcessStep": "过程步骤（OP010/OP100/110/OP120/OP130/50R 等）",
        "FailureMode": "失效模式",
        "FailureCause": "失效原因/机理",
        "FailureEffect": "失效后果",
        "ProductVariant": "产品变体（3rd_IB/3rd_OB/2nd_60OB/2nd_60IB/2nd_40IB/2nd_40OB）",
        "ControlCharacteristic": "控制特性（Control Plan）",
        "Device": "设备/工位（FS01-FS11/A02）",
        "Defect": "缺陷码（ERR01/ERR02/ERR03）",
    },
    "properties": {
        "causes": "原因 → 失效模式（因果链核心）",
        "resultsIn": "失效模式 → 失效后果",
        "occursAt": "失效模式 → 过程步骤",
        "controlledBy": "过程步骤 → 控制特性",
        "preventedBy": "失效模式 → 预防控制",
        "detectedBy": "失效模式 → 探测控制",
        "appliesTo": "失效模式 → 产品变体",
        "mappedToStation": "过程步骤 → 工位（与拓扑本体衔接）",
        "mappedToDefect": "失效模式 → 缺陷码（与报警联动）",
    },
    "entityTypes": [
        "step", "variant", "failure_mode", "cause", "effect",
        "device", "defect", "parameter",
    ],
    "causeLayers": {
        "hardware": "硬件层", "parameter": "参数层",
        "condition": "工况层", "operation": "运维层",
    },
    "defectCodes": {"ERR01": "焊接", "ERR02": "尺寸", "ERR03": "装配"},
}


def _load_pfmea_jsonld() -> Optional[Dict[str, Any]]:
    """读取 PFMEA JSON-LD 快照；缺失时尝试从服务层重建。"""
    if _PFMEA_JSONLD.exists():
        try:
            return json.loads(_PFMEA_JSONLD.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            logger.warning("PFMEA JSON-LD 读取失败: %s", e)
    try:
        from ontology_control import ontology_service as _svc

        res = _svc.rebuild_snapshots()
        if res.get("success") and _PFMEA_JSONLD.exists():
            return json.loads(_PFMEA_JSONLD.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        logger.warning("PFMEA 图谱重建失败: %s", e)
    return None


def _merge_jsonld(a: Any, b: Any) -> Dict[str, Any]:
    """合并两张 JSON-LD 图（支持 dict 包装 或 平铺 node 列表 两种形态）。"""
    ctx: Dict[str, Any] = {}
    for doc in (a, b):
        if isinstance(doc, dict):
            c = doc.get("@context")
            if isinstance(c, dict):
                ctx.update(c)

    def _nodes(x: Any) -> List[Any]:
        if isinstance(x, list):
            return x
        if isinstance(x, dict):
            g = x.get("@graph")
            return g if isinstance(g, list) else ([x] if x else [])
        return []

    return {"@context": ctx, "@graph": list(_nodes(a)) + list(_nodes(b))}


def get_ontology() -> OntologyGraph:
    """获取 OntologyGraph 单例（首次调用时才构建 RDF 图 + InfluxDB 客户端）。"""
    global _ontology
    if _ontology is None:
        _ontology = OntologyGraph()
    return _ontology


# ── 1) 本体模式 ──
@router.get("/schema", summary="本体模式（类/属性/字段语义）")
def get_schema() -> Dict[str, Any]:
    """返回本体词汇表：命名空间、类、对象属性、关系标签、字段语义 + PFMEA 词汇。"""
    og = get_ontology()
    return {
        "namespaces": {
            "seat": str(SEAT),
            "seatid": str(SEATID),
        },
        "classes": {k: str(v) for k, v in CLASSES.items()},
        "properties": {k: str(v) for k, v in PROPERTIES.items()},
        "field_properties": {k: str(v) for k, v in FIELD_PROPS.items()},
        "edge_labels": EDGE_LABELS,
        "field_semantics": {
            "output_fields": og.topo_data.get("field_semantics", {}).get("output_fields", {}),
            "fields": og.topo_data.get("field_semantics", {}).get("fields", {}),
        },
        "meta": og.topo_data.get("_meta", {}),
        "pfmea": PFMEA_VOCAB,
    }


# ── 2) SPARQL 查询 ──
@router.get("/query", summary="执行 SPARQL 查询（SELECT-only）")
def sparql_query(
    q: str = Query(..., description="SPARQL SELECT 查询语句"),
    limit: int = Query(100, ge=1, le=500, description="结果行数上限"),
) -> Dict[str, Any]:
    """执行 SELECT-only SPARQL 查询。

    护栏：禁止 INSERT/DELETE/CONSTRUCT/DESCRIBE/ASK；未写 LIMIT 时自动注入。
    示例:
      PREFIX seat: <http://shiyu.local/seat-line/>
      SELECT ?st WHERE { ?st a seat:Station }
    """
    og = get_ontology()
    result = og.query_sparql(q, limit=limit)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result)
    return result


# ── 3) 字段语义 ──
@router.get("/fields", summary="字段语义字典")
def field_semantics() -> Dict[str, Any]:
    """全部字段的语义定义（semantics/storage_class/unit/aggregation）。"""
    og = get_ontology()
    return {
        "count": len(og.all_fields()),
        "output_fields": og.topo_data.get("field_semantics", {}).get("output_fields", {}),
        "fields": og.all_fields(),
    }


# ── 4) 影响传播 ──
@router.get("/impact/{device_id}", summary="设备故障影响传播")
def impact_propagation(
    device_id: str,
    lookback: str = Query("1h", description="回溯窗口，如 5m/1h/24h"),
) -> Dict[str, Any]:
    """设备/工位故障影响传播：受影响工位 + 停机估算 + 下游链 + 产能损失估算。

    lost_output_est 为估算值（est=true），基于窗口内非 RUNNING 记录占比推算。
    """
    og = get_ontology()
    try:
        result = og.impact_propagation(device_id, lookback)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if "error" in result:
        raise HTTPException(status_code=404, detail=result)
    return result


# ── 5) 图数据导出 ──
@router.get("/graph", summary="JSON-LD 全量图导出（可按命名空间筛选）")
def graph_export(
    namespace: str = Query("seat", pattern="^(seat|pfmea|all)$"),
) -> Dict[str, Any]:
    """返回 JSON-LD 全量图（前端可用 ECharts graph 渲染）。

    namespace:
      seat  - 座椅产线拓扑本体（默认，seat: 命名空间）
      pfmea - PFMEA 因果知识图谱（pfmea: 命名空间，来自 pfmea_knowledge.jsonld）
      all   - 合并两张图
    """
    seat_data = None
    pfmea_data = None

    if namespace in ("seat", "all"):
        og = get_ontology()
        seat_data = {"stats": og.graph_stats(), "graph": og.graph_jsonld_dict()}

    if namespace in ("pfmea", "all"):
        pfmea_graph = _load_pfmea_jsonld()
        if pfmea_graph is None:
            if namespace == "pfmea":
                raise HTTPException(
                    status_code=404,
                    detail="PFMEA 图谱快照不存在：请先导入并确认 PFMEA 文档"
                    "（POST /api/ontology/import/documents + confirm）",
                )
        else:
            try:
                from ontology_control import ontology_service as _svc

                pf_stats = _svc.query_pfmea("stats")
            except Exception as e:  # noqa: BLE001
                logger.warning("PFMEA 统计获取失败: %s", e)
                pf_stats = {"stats": {}}
            pfmea_data = {"stats": pf_stats, "graph": pfmea_graph}

    if namespace == "all":
        merged_graph = seat_data["graph"]
        if pfmea_data:
            merged_graph = _merge_jsonld(seat_data["graph"], pfmea_data["graph"])
        return {
            "stats": {"seat": seat_data["stats"], "pfmea": pfmea_data["stats"] if pfmea_data else None},
            "graph": merged_graph,
            "namespaces": ["seat", "pfmea"],
        }
    if namespace == "pfmea":
        return {"stats": pfmea_data["stats"], "graph": pfmea_data["graph"], "namespaces": ["pfmea"]}
    return {"stats": seat_data["stats"], "graph": seat_data["graph"], "namespaces": ["seat"]}
