#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
质量指标（SPC / CPK / CMK）— REST API 路由
===========================================
为前端提供实时/准实时的质量指标数据接口，覆盖：

  1) 规格限配置 CRUD（device_parameter_specifications）
  2) SPC 控制限查询与手动重算（spc_control_limits）
  3) 控制图数据（原始点 + 控制限 + 判异标记）
  4) CPK / CMK 能力指数（最新值 / 趋势 / 分布拟合 / 手动计算 / 整线看板）
  5) SPC 判异告警（列表 / 确认）
  6) 统一告警聚合（SPC 判异 + 阈值越限）
  7) 质量汇总与单设备报告

多产线支持：所有端点均支持 `?line=` 指定产线（seat_line 默认 / seat_rail），
通过 skills/_shared/seat_lines_config.py 解析 bucket 与拓扑。

端点前缀: /api/quality/*
"""
from __future__ import annotations

import logging
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/quality", tags=["质量管理"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    DEFAULT_LINE,
    LINE_CONFIG,
    SeatDeviceQuery,
    SeatTopology,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from quality_control import quality_repo  # noqa: E402
from quality_control.stat_utils import (  # noqa: E402
    LEVEL_LABELS,
    capability_indices,
    fit_normal,
    histogram_counts,
    histogram_bins,
    normality_test,
)
from quality_control.spc_calculator import (  # noqa: E402
    calculate_control_limits as _calc_spc_limits,
    build_stabilized_series as _build_stabilized_series,
    split_subgroups as _split_subgroups,
    DEFAULT_SUBGROUP_SIZE as _DEFAULT_SUBGROUP_SIZE,
)
from quality_control.capability_calculator import (  # noqa: E402
    calculate_capability_index as _calc_capability,
)
from quality_control.spc_rule_engine import _check_rules  # noqa: E402
from quality_control.spc_tier_rules import (  # noqa: E402
    TIER_RULES as _TIER_RULES,
    check_tier_rules as _check_tier_rules,
    tier_of_alarm_type as _tier_of_alarm_type,
)
from quality_control.gap_analysis import (  # noqa: E402
    LEVEL_COLORS as _GAP_LEVEL_COLORS,
    classify_level as _classify_level,
    compute_gap as _compute_gap,
    compute_gap_summary as _compute_gap_summary,
    DEFAULT_SAFETY_THRESHOLD as _SAFETY_THRESHOLD,
    DEFAULT_QUALIFIED_THRESHOLD as _QUALIFIED_THRESHOLD,
)

# ── 单例缓存（按产线名缓存，惰性初始化，不阻塞服务启动） ──
_topo_cache: Dict[str, SeatTopology] = {}
_query_cache: Dict[str, SeatDeviceQuery] = {}


def _resolve_line_cfg(line: str) -> Dict[str, str]:
    """解析产线名 → {bucket, topology_path, description}；未知产线抛 400。"""
    try:
        return LINE_CONFIG[line]
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


def get_topo(line: str = DEFAULT_LINE) -> SeatTopology:
    """获取指定产线的 SeatTopology 实例（按产线缓存）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _topo_cache:
        _topo_cache[line] = SeatTopology(topology_path=cfg["topology_path"])
    return _topo_cache[line]


def get_device_query(line: str = DEFAULT_LINE) -> SeatDeviceQuery:
    """获取指定产线的 SeatDeviceQuery 实例（按产线缓存）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _query_cache:
        _query_cache[line] = SeatDeviceQuery(bucket=cfg["bucket"], topo=get_topo(line))
    return _query_cache[line]


def _normalize_or_404(device_id: str, topo: SeatTopology) -> str:
    """标准化设备 ID，未知设备抛 404。"""
    try:
        return topo.normalize_device_id(device_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


def _extract_points(
    records: List[Dict[str, Any]], field: str
) -> List[Dict[str, Any]]:
    """从 InfluxDB 记录提取 [{t, value}] 序列（时间正序）。"""
    points: List[Dict[str, Any]] = []
    for r in records:
        if r.get("_field") == field:
            v = r.get("_value")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                points.append({"t": str(r.get("_time", "")), "value": float(v)})
    return points


def _values_of(points: List[Dict[str, Any]]) -> List[float]:
    return [p["value"] for p in points]


# ══════════════════════════════════════════════════════════════
# 一、规格限配置 CRUD
# ══════════════════════════════════════════════════════════════

@router.get("/specifications")
def list_specifications(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    bucket: Optional[str] = None,
    enabled_only: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """分页查询规格限配置（USL/LSL/目标值/来源）。"""
    _resolve_line_cfg(line)
    rows, total = quality_repo.list_specifications(
        device_id=device_id,
        metric_field=metric_field,
        bucket=bucket,
        enabled_only=enabled_only,
        page=page,
        page_size=page_size,
    )
    return {
        "total": total, "page": page, "page_size": page_size, "items": rows,
        # ── 丰富字段：汇总（页内口径） ──
        "summary": {
            "n_devices": len({r.get("device_id") for r in rows if r.get("device_id")}),
            "n_metrics": len(rows),
            "enabled_count": sum(1 for r in rows if r.get("enabled")),
        },
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/specifications/meta/{device_id}")
def specification_meta(
    device_id: str, line: str = DEFAULT_LINE
) -> Dict[str, Any]:
    """获取设备可配置规格限的指标字段元数据（复用拓扑 key_fields + 最新实测值）。"""
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)
    key_fields = topo.get_station_key_fields(nid)

    # 尝试拉取各字段最新值，辅助用户填写规格
    query = get_device_query(line)
    latest = query.query_device_latest(nid, lookback="1d")
    latest_values: Dict[str, Any] = {}
    for r in latest:
        latest_values[r.get("_field")] = r.get("_value")

    # 补充已配置的规格（避免重复创建）
    configured = quality_repo.list_specifications(device_id=nid, page_size=200)[0]
    configured_fields = {
        c["metric_field"]: c
        for c in configured
    }

    return {
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "key_fields": key_fields,
        "latest_values": latest_values,
        "configured": configured_fields,
    }


@router.get("/specifications/{spec_id}")
def get_specification(spec_id: int) -> Dict[str, Any]:
    """查询单条规格限配置。"""
    row = quality_repo.get_specification(spec_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"规格限配置 {spec_id} 不存在")
    return row


@router.post("/specifications")
def create_specification(body: Dict[str, Any], line: str = DEFAULT_LINE) -> Dict[str, Any]:
    """创建规格限配置。

    Body:
        device_id, metric_field, bucket(可选, 默认按 line),
        usl, lsl, target_value(可选), unit, source_type, remark, enabled
    """
    bucket = body.get("bucket") or _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    device_id = _normalize_or_404(body.get("device_id", ""), topo)
    if not body.get("metric_field"):
        raise HTTPException(status_code=400, detail="metric_field 不能为空")

    result = quality_repo.create_specification({
        "tenant_id": body.get("tenant_id", 1),
        "device_id": device_id,
        "metric_field": body["metric_field"],
        "metric_label": body.get("metric_label") or body["metric_field"],
        "bucket": bucket,
        "usl": body.get("usl"),
        "lsl": body.get("lsl"),
        "target_value": body.get("target_value"),
        "unit": body.get("unit"),
        "source_type": body.get("source_type", "manual"),
        "requires_review": body.get("requires_review", 0),
        "enabled": body.get("enabled", 1),
        "remark": body.get("remark"),
        "created_by": body.get("created_by", 0),
    })
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "创建失败"))
    return result


@router.put("/specifications/{spec_id}")
def update_specification(spec_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
    """更新规格限配置（仅更新传入字段）。"""
    result = quality_repo.update_specification(spec_id, body)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "更新失败"))
    return result


@router.delete("/specifications/{spec_id}")
def delete_specification(spec_id: int) -> Dict[str, Any]:
    """删除规格限配置。"""
    result = quality_repo.delete_specification(spec_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    return result


# ══════════════════════════════════════════════════════════════
# 二、SPC 控制限
# ══════════════════════════════════════════════════════════════

@router.get("/spc/control-limits/{device_id}/{metric_field}")
def get_spc_control_limits(
    device_id: str,
    metric_field: str,
    line: str = DEFAULT_LINE,
    history: bool = False,
) -> Dict[str, Any]:
    """获取设备参数的最新 SPC 控制限（history=true 时附历史记录）。"""
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    latest = quality_repo.get_latest_spc_control_limit(nid, metric_field, bucket)
    result: Dict[str, Any] = {"device_id": nid, "metric_field": metric_field,
                              "bucket": bucket, "latest": latest}
    if history:
        result["history"] = quality_repo.list_spc_control_limits(
            device_id=nid, metric_field=metric_field, bucket=bucket, limit=30
        )
    return result


@router.post("/spc/calculate/{device_id}/{metric_field}")
def calculate_spc_control_limits(
    device_id: str,
    metric_field: str,
    body: Optional[Dict[str, Any]] = None,
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """手动触发 SPC 控制限计算（CL=μ, UCL=μ+3σ, LCL=μ-3σ）。

    Body(可选): {"window": "-30d"} 指定计算窗口
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)
    body = body or {}
    window = body.get("window", "-30d")

    try:
        result = _calc_spc_limits(nid, metric_field, bucket, window=window, source="manual")
    except Exception as e:  # noqa: BLE001
        logger.exception("SPC 控制限手动计算失败 | %s.%s", nid, metric_field)
        raise HTTPException(status_code=500, detail=f"计算失败: {e}")

    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "计算失败"))
    return result


@router.get("/spc/chart-data/{device_id}/{metric_field}")
def get_spc_chart_data(
    device_id: str,
    metric_field: str,
    start: str = Query("-24h", description="回溯窗口，如 -24h / -7d"),
    chart_type: str = Query(
        "individual",
        description="控制图类型: individual=单值图(默认) xbar_r=Xbar-R子组图 stabilized=Z值稳定图",
    ),
    subgroup_size: int = Query(
        _DEFAULT_SUBGROUP_SIZE, ge=2, le=10, description="Xbar-R / 稳定图子组大小 n"
    ),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """获取控制图数据（支持三种图型）。

    chart_type:
      - individual: 原始点序列 + 单值控制限 + 判异标记（兼容原有响应）
      - xbar_r:     子组均值/极差序列 + Xbar/R 双控制限（优先用最新落库限值）
      - stabilized: Z 值稳定控制图（z=(x̄-μ)/(σ/√n)，限值恒定 ±3/±2）
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    if chart_type not in ("individual", "xbar_r", "stabilized"):
        raise HTTPException(
            status_code=400,
            detail=f"chart_type 仅支持 individual / xbar_r / stabilized（收到: {chart_type}）",
        )

    query = get_device_query(line)
    records = query.query_device_timerange(
        nid, start=start, fields=[metric_field], limit=5000
    )
    points = _extract_points(records, metric_field)
    values = _values_of(points)
    limit = quality_repo.get_latest_spc_control_limit(nid, metric_field, bucket)

    base = {
        "device_id": nid,
        "metric_field": metric_field,
        "bucket": bucket,
        "start": start,
        "sample_count": len(points),
    }

    # ── xbar_r：子组均值/极差双图 ──
    if chart_type == "xbar_r":
        groups = _split_subgroups(values, subgroup_size)
        subgroups = []
        for i, g in enumerate(groups):
            subgroups.append({
                "index": i + 1,
                "n": len(g),
                "xbar": round(sum(g) / len(g), 6),
                "r": round(max(g) - min(g), 6),
                "t": points[i * subgroup_size]["t"] if i * subgroup_size < len(points) else "",
            })
        xbar_limits = quality_repo.get_latest_spc_xbar_r_limit(
            nid, metric_field, bucket
        )
        return {
            **base,
            "chart_type": "xbar_r",
            "subgroup_size": subgroup_size,
            "subgroups": subgroups[-500:],
            "xbar_limits": xbar_limits,   # 最新落库限值（CL/UCL/LCL，Xbar 与 R 双组）
            "control_limits": limit,      # 单值限值（供对比，可能为 None）
            "violations": [],
        }

    # ── stabilized：Z 值稳定控制图（实时计算，不落库）──
    if chart_type == "stabilized":
        result = _build_stabilized_series(
            nid, metric_field, bucket, window=start, subgroup_size=subgroup_size
        )
        return {
            **base,
            "chart_type": "stabilized",
            "subgroup_size": subgroup_size,
            "points": result["points"][-500:],
            "limits": result["limits"],
            "limits_2sigma": result["limits_2sigma"],
            "baseline": result["baseline"],
            "error": result.get("error"),
            "violations": [],
        }

    # ── individual（默认）：单值控制图 ──
    violations: List[Dict[str, Any]] = []
    if limit and len(values) >= 2:
        cl = float(limit["cl"])
        sigma = (float(limit["ucl"]) - cl) / 3.0
        hits = _check_rules(
            values,
            cl=cl,
            ucl=float(limit["ucl"]),
            lcl=float(limit["lcl"]),
        )
        hits.extend(_check_tier_rules(values, cl=cl, sigma=sigma))
        # 将命中规则标注到最新点
        for h in hits:
            violations.append({
                "point_index": len(points) - 1,
                "rule_index": h["rule_index"],
                "alarm_type": h["alarm_type"],
                "tier": _tier_of_alarm_type(h["alarm_type"]),
                "severity": h["severity"],
                "detail": h["detail"],
                "value": points[-1]["value"] if points else None,
            })

    return {
        **base,
        "chart_type": "individual",
        "points": points[-1000:],          # 前端图表最多展示最近 1000 点
        "control_limits": limit,
        "violations": violations,
    }


# ══════════════════════════════════════════════════════════════
# 三、CPK / CMK 能力指数
# ══════════════════════════════════════════════════════════════

@router.get("/capability/index/{device_id}/{metric_field}")
def get_capability_index(
    device_id: str,
    metric_field: str,
    type: str = Query("CPK", alias="index_type"),
    phase: Optional[str] = None,
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """获取设备参数最新的 CPK/CMK 能力指数。"""
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    row = quality_repo.get_latest_capability_index(
        nid, metric_field, index_type=type.upper(), phase=phase, bucket=bucket
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"{nid}.{metric_field} 暂无 {type.upper()} 计算结果")
    row["capability_level_label"] = LEVEL_LABELS.get(
        row.get("capability_level"), row.get("capability_level")
    )
    return row


@router.get("/capability/trend/{device_id}/{metric_field}")
def get_capability_trend(
    device_id: str,
    metric_field: str,
    type: str = Query("CPK", alias="index_type"),
    phase: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    limit: int = Query(90, ge=1, le=365),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """获取能力指数历史趋势（时间升序，供前端绘制折线图）。

    在原有 items 基础上（完全向后兼容），新增面向 CPK 趋势图的字段：
      - reference: 安全件阈值 1.67 与一般件合格线 1.33（IATF16949）
      - items[].gap: 每条与安全件阈值的差距（cpk − 1.67，可为负）
      - items[].level / level_label / color: 每条能力等级与配色
      - summary: 最新值/极值/均值/低于阈值统计/连续低于次数/趋势方向

    前端 ECharts 直接消费 reference + items + summary 即可完成：
    1.67 参考虚线、阴影填充、逐点 gap 标注与汇总卡片。
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    rows = quality_repo.list_capability_trend(
        nid, metric_field, index_type=type.upper(), phase=phase,
        start=start, end=end, limit=limit, bucket=bucket,
    )

    # 逐条补充 gap / level / 配色（不改动原有字段，向后兼容）
    enriched: List[Dict[str, Any]] = []
    for r in rows:
        cpk = r.get("cpk_value")
        level = _classify_level(cpk)
        item: Dict[str, Any] = dict(r)
        item["gap"] = _compute_gap(cpk)
        item["level"] = level
        item["level_label"] = LEVEL_LABELS.get(level, level)
        item["color"] = _GAP_LEVEL_COLORS.get(level, _GAP_LEVEL_COLORS["unknown"])
        enriched.append(item)

    summary = _compute_gap_summary(rows)

    return {
        "device_id": nid,
        "metric_field": metric_field,
        "index_type": type.upper(),
        "phase": phase,
        "reference": {
            "safety_threshold": _SAFETY_THRESHOLD,
            "qualified_threshold": _QUALIFIED_THRESHOLD,
            "safety_label": "安全件要求 CPK≥1.67",
            "qualified_label": "一般件合格线 CPK≥1.33",
        },
        "items": enriched,
        "summary": summary,
    }


@router.get("/capability/distribution/{device_id}/{metric_field}")
def get_capability_distribution(
    device_id: str,
    metric_field: str,
    start: str = Query("-30d", description="样本窗口"),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """获取直方图 + 正态分布拟合（能力分析图）。

    返回直方图分箱数据、正态拟合 PDF、规格限与过程统计量，
    前端可直接绘制直方图叠加正态曲线。
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    spec = quality_repo.get_specification_for_calc(nid, metric_field, bucket)
    if not spec:
        raise HTTPException(status_code=404, detail=f"{nid}.{metric_field} 未配置规格限")

    query = get_device_query(line)
    records = query.query_device_timerange(
        nid, start=start, fields=[metric_field], limit=10000
    )
    values = _values_of(_extract_points(records, metric_field))
    if len(values) < 3:
        raise HTTPException(status_code=400, detail=f"窗口 {start} 内样本不足（{len(values)} 个）")

    usl, lsl = spec.get("usl"), spec.get("lsl")
    result = capability_indices(values, usl=usl, lsl=lsl)
    norm = normality_test(values)
    fit = fit_normal(values)
    hist = histogram_counts(values, histogram_bins(values))

    return {
        "device_id": nid,
        "metric_field": metric_field,
        "bucket": bucket,
        "sample_size": len(values),
        "spec": {"usl": usl, "lsl": lsl, "target": spec.get("target_value")},
        "statistics": result,
        "normality": norm,
        "histogram": hist,
        "normal_fit": fit,
    }


@router.post("/capability/calculate/{device_id}/{metric_field}")
def calculate_capability(
    device_id: str,
    metric_field: str,
    body: Optional[Dict[str, Any]] = None,
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """手动触发能力指数计算。

    Body(可选):
        {
            "index_type": "CPK"|"CMK"（默认 CPK）,
            "phase": "production"|"commissioning"（默认 production）,
            "window": "-30d"（CMK 默认 -24h）,
            "sample_size": 50（仅 CMK 有效，取最近 N 个连续样本）,
            "material_batch": "B20260701",   # CMK 验收记录物料批次
            "operator_id": "op_zhangsan"     # CMK 验收记录操作员
        }
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)
    body = body or {}

    index_type = (body.get("index_type") or "CPK").upper()
    phase = (body.get("phase") or ("commissioning" if index_type == "CMK" else "production")).lower()
    window = body.get("window") or ("-24h" if index_type == "CMK" else "-30d")

    try:
        result = _calc_capability(
            nid, metric_field, bucket,
            index_type=index_type,
            phase=phase,
            window=window,
            sample_size=body.get("sample_size"),
            material_batch=body.get("material_batch"),
            operator_id=body.get("operator_id"),
            source="manual",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("能力指数手动计算失败 | %s.%s", nid, metric_field)
        raise HTTPException(status_code=500, detail=f"计算失败: {e}")

    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "计算失败"))
    result["capability_level_label"] = LEVEL_LABELS.get(
        result.get("capability_level"), result.get("capability_level")
    )
    return result


@router.get("/capability/dashboard")
def capability_dashboard(
    type: str = Query("CPK", alias="index_type"),
    phase: str = Query("production"),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """整线能力指数看板：各设备关键参数的最新 CPK/CMK 快照。"""
    bucket = _resolve_line_cfg(line)["bucket"]
    rows = quality_repo.list_capability_dashboard(
        bucket=bucket, index_type=type.upper(), phase=phase
    )
    # 汇总统计
    total = len(rows)
    by_level: Dict[str, int] = {}
    for r in rows:
        lv = r.get("capability_level") or "unknown"
        by_level[lv] = by_level.get(lv, 0) + 1
    cpk_values = [float(r["cpk_value"]) for r in rows if r.get("cpk_value") is not None]
    avg_cpk = round(sum(cpk_values) / len(cpk_values), 4) if cpk_values else None
    min_cpk = round(min(cpk_values), 4) if cpk_values else None
    max_cpk = round(max(cpk_values), 4) if cpk_values else None
    # 最差 TOP3（能力最低的设备参数）
    worst_rows = sorted(
        (r for r in rows if r.get("cpk_value") is not None),
        key=lambda r: float(r["cpk_value"]),
    )[:3]
    worst_items = [
        {"device_id": r.get("device_id"), "metric_field": r.get("metric_field"),
         "cpk_value": r.get("cpk_value"),
         "capability_level": r.get("capability_level")}
        for r in worst_rows
    ]
    return {
        "line": line,
        "bucket": bucket,
        "index_type": type.upper(),
        "phase": phase,
        "total": total,
        "by_level": by_level,
        "items": rows,
        # ── 丰富字段 ──
        "avg_cpk": avg_cpk,
        "min_cpk": min_cpk,
        "max_cpk": max_cpk,
        "worst_items": worst_items,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/overview")
def quality_overview(
    type: str = Query("CPK", alias="index_type"),
    phase: str = Query("production"),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """整线设备质量总览（前端看板首页聚合接口）。

    一次请求返回全部信息，前端无需多次调用即可渲染整页：
      - summary：设备数 / 规格参数数 / 能力指数数 / 分级分布 / 平均 Cpk / 未确认告警数
      - devices：按设备聚合的指标质量状态（规格限、最新控制限、最新能力指数、
                 24h 未确认告警数、设备级最差等级与状态色）
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)

    # 1) 全部启用规格限（含各设备）
    specs, _ = quality_repo.list_specifications(
        bucket=bucket, enabled_only=True, page=1, page_size=500
    )

    # 2) 整线最新能力指数快照（一次 SQL）
    dash_rows = quality_repo.list_capability_dashboard(
        bucket=bucket, index_type=type.upper(), phase=phase
    )
    cap_by_key = {f"{r['device_id']}|{r['metric_field']}": r for r in dash_rows}

    # 3) 24h 内未确认 SPC 告警计数
    since24 = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    alarms, _ = quality_repo.list_spc_alarms(
        bucket=bucket, acknowledged=0, start=since24, page=1, page_size=500
    )
    alarm_count: Dict[str, int] = {}
    for a in alarms:
        k = f"{a['device_id']}|{a['metric_field']}"
        alarm_count[k] = alarm_count.get(k, 0) + 1

    # 4) 按设备聚合
    # 等级权重：unqualified(最差) > qualified > excellent > unknown(未计算，不参与判定)
    level_rank = {"excellent": 0, "qualified": 1, "unqualified": 2, "unknown": -1}
    color_map = {
        "excellent": "green", "qualified": "green",
        "unqualified": "red", "unknown": "gray",
    }
    devices: Dict[str, Dict[str, Any]] = {}
    for s in specs:
        did = s["device_id"]
        key = f"{did}|{s['metric_field']}"
        cap = cap_by_key.get(key) or {}
        dev = devices.setdefault(did, {
            "device_id": did, "device_name": None,
            "metrics": [], "worst_level": "unknown", "status_color": "gray",
        })
        if dev["device_name"] is None:
            try:
                dev["device_name"] = topo.get_name(did)
            except Exception:  # noqa: BLE001
                dev["device_name"] = did

        metric: Dict[str, Any] = {
            "metric_field": s["metric_field"],
            "metric_label": s.get("metric_label") or s["metric_field"],
            "unit": s.get("unit"),
            "spec": {"usl": s.get("usl"), "lsl": s.get("lsl"),
                     "target": s.get("target_value")},
            "control_limit": None,
            "capability": None,
            "recent_alarm_count": alarm_count.get(key, 0),
        }
        if cap:
            lv = cap.get("capability_level") or "unknown"
            metric["capability"] = {
                "cpk": cap.get("cpk_value"),
                "cp": cap.get("cp_value"),
                "mean": cap.get("mean"),
                "sigma": cap.get("sigma"),
                "sample_size": cap.get("sample_size"),
                "level": lv,
                "level_label": LEVEL_LABELS.get(lv, lv),
                "calculated_at": str(cap.get("calculated_at")),
            }
            # 设备级取最差等级（unqualified > qualified > excellent）
            if level_rank.get(lv, 3) >= level_rank.get(dev["worst_level"], 3):
                dev["worst_level"] = lv
        cl = quality_repo.get_latest_spc_control_limit(did, s["metric_field"], bucket)
        if cl:
            metric["control_limit"] = {
                "cl": cl.get("cl"), "ucl": cl.get("ucl"), "lcl": cl.get("lcl"),
                "sigma": cl.get("sigma"), "sample_size": cl.get("sample_size"),
                "calculated_at": str(cl.get("calculated_at")),
            }
        dev["metrics"].append(metric)

    # 5) 设备状态色 + 排序
    device_list = []
    for dev in devices.values():
        dev["status_color"] = color_map.get(dev["worst_level"], "gray")
        device_list.append(dev)
    device_list.sort(key=lambda d: d["device_id"])

    # 6) 汇总统计
    by_level: Dict[str, int] = {}
    cpk_values: List[float] = []
    for r in dash_rows:
        lv = r.get("capability_level") or "unknown"
        by_level[lv] = by_level.get(lv, 0) + 1
        if r.get("cpk_value") is not None:
            cpk_values.append(float(r["cpk_value"]))
    avg_cpk = round(sum(cpk_values) / len(cpk_values), 4) if cpk_values else None

    # 最差设备 TOP3（能力最低）
    worst_devices = sorted(
        (
            {"device_id": d["device_id"], "device_name": d["device_name"],
             "worst_level": d["worst_level"], "status_color": d["status_color"],
             "min_cpk": min(
                 (m.get("capability") or {}).get("cpk")
                 for m in d["metrics"]
                 if (m.get("capability") or {}).get("cpk") is not None
             ) if any((m.get("capability") or {}).get("cpk") is not None
                      for m in d["metrics"]) else None}
            for d in device_list
        ),
        key=lambda x: (x["min_cpk"] is None, x["min_cpk"] if x["min_cpk"] is not None else float("inf")),
    )[:3]

    return {
        "line": line,
        "bucket": bucket,
        "index_type": type.upper(),
        "phase": phase,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "device_count": len(device_list),
            "spec_count": len(specs),
            "capability_count": len(dash_rows),
            "by_level": by_level,
            "avg_cpk": avg_cpk,
            "open_alarm_count": sum(alarm_count.values()),
            # ── 丰富字段 ──
            "worst_devices": worst_devices,
            "red_device_count": sum(
                1 for d in device_list if d.get("status_color") == "red"
            ),
        },
        "devices": device_list,
    }


# ── 实时健康状态常量（line/health 用） ──
_LIVE_TIER_RANK = {"red": 3, "yellow": 2, "we8": 1, "ok": 0, "unknown": -1}
_LIVE_TIER_LABEL = {
    "red": "红灯", "yellow": "黄灯", "we8": "WE8判异",
    "ok": "正常", "unknown": "未评估",
}
_LIVE_TIER_COLOR = {
    "red": "#F44336", "yellow": "#FFC107",
    "we8": "#9E9E9E", "ok": "#4CAF50", "unknown": "#9E9E9E",
}


def _evaluate_live_health(
    values: List[float],
    limit: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """对窗口内样本执行实时 SPC 判异，聚合为单指标健康状态。

    判异规则与 /spc/chart-data 完全一致（WE8 8 准则 + 黄灯/红灯两级规则），
    针对最新点判定；无控制限 / 样本不足时返回 unknown（不误报）。

    Returns:
        {"tier": red/yellow/we8/ok/unknown, "severity", "violation_count",
         "violations": [{rule_index, alarm_type, tier, severity, detail,
                         actual_value, limit_value}, ...]}
    """
    if not values or len(values) < 2 or not limit:
        return {"tier": "unknown", "severity": None,
                "violation_count": 0, "violations": []}
    try:
        cl = float(limit["cl"])
        ucl = float(limit["ucl"])
        lcl = float(limit["lcl"])
        sigma = (ucl - cl) / 3.0
    except (KeyError, TypeError, ValueError):
        return {"tier": "unknown", "severity": None,
                "violation_count": 0, "violations": []}
    if sigma <= 0:
        return {"tier": "unknown", "severity": None,
                "violation_count": 0, "violations": []}

    hits = _check_rules(values, cl=cl, ucl=ucl, lcl=lcl)
    hits.extend(_check_tier_rules(values, cl=cl, sigma=sigma))

    if not hits:
        return {"tier": "ok", "severity": None,
                "violation_count": 0, "violations": []}

    violations = []
    for h in hits:
        tier = _tier_of_alarm_type(h.get("alarm_type", "")) or "we8"
        violations.append({
            "rule_index": h.get("rule_index"),
            "alarm_type": h.get("alarm_type"),
            "tier": tier,
            "severity": h.get("severity"),
            "detail": h.get("detail"),
            "actual_value": h.get("actual_value"),
            "limit_value": h.get("limit_value"),
        })

    sev_rank = {"severe": 3, "major": 2, "warning": 1}
    worst_tier = max(
        violations, key=lambda v: _LIVE_TIER_RANK.get(v["tier"], 1)
    )["tier"]
    worst_sev = max(
        violations, key=lambda v: sev_rank.get(v["severity"], 0)
    )["severity"]
    return {
        "tier": worst_tier,
        "severity": worst_sev,
        "violation_count": len(violations),
        "violations": violations,
    }


@router.get("/line/health")
def line_health(
    type: str = Query("CPK", alias="index_type"),
    phase: str = Query("production"),
    start: str = Query(
        "-24h", description="实时判异数据窗口（InfluxDB 相对语法，如 -1h / -24h）"
    ),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """整线设备实时健康总览（看板增强版）。

    在 /overview（规格/控制限/能力/告警快照）基础上，为每个设备参数叠加：
      - latest: 窗口内最新实测值 + 时间（InfluxDB 实时）
      - health: 实时 SPC 判异状态（复用 WE8 8 准则 + 黄灯/红灯两级规则），
                tier ∈ red / yellow / we8 / ok / unknown
    一次请求即可渲染大屏首页：设备状态矩阵 + 实时健康指示灯 + 能力与告警快照。
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)

    # ── 1) MySQL 快照（与 /overview 一致）──
    specs, _ = quality_repo.list_specifications(
        bucket=bucket, enabled_only=True, page=1, page_size=500
    )
    dash_rows = quality_repo.list_capability_dashboard(
        bucket=bucket, index_type=type.upper(), phase=phase
    )
    cap_by_key = {f"{r['device_id']}|{r['metric_field']}": r for r in dash_rows}

    since24 = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    alarms, _ = quality_repo.list_spc_alarms(
        bucket=bucket, acknowledged=0, start=since24, page=1, page_size=500
    )
    alarm_count: Dict[str, int] = {}
    for a in alarms:
        k = f"{a['device_id']}|{a['metric_field']}"
        alarm_count[k] = alarm_count.get(k, 0) + 1

    # ── 2) 实时原始数据：每设备一次 InfluxDB 查询（fields=该设备全部已配置指标）──
    fields_by_device: Dict[str, List[str]] = {}
    for s in specs:
        fields_by_device.setdefault(s["device_id"], []).append(s["metric_field"])

    query = get_device_query(line)
    live_data: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for did, fields in fields_by_device.items():
        try:
            records = query.query_device_timerange(
                did, start=start, fields=fields, limit=10000
            )
            live_data[did] = {f: _extract_points(records, f) for f in fields}
        except Exception as e:  # noqa: BLE001
            logger.warning("line/health 实时数据查询失败 | %s: %s", did, e)
            live_data[did] = {f: [] for f in fields}

    # ── 3) 按设备聚合（等级/配色规则与 /overview 一致）──
    level_rank = {"excellent": 0, "qualified": 1, "unqualified": 2, "unknown": -1}
    color_map = {
        "excellent": "green", "qualified": "green",
        "unqualified": "red", "unknown": "gray",
    }
    devices: Dict[str, Dict[str, Any]] = {}
    health_by_tier: Dict[str, int] = {
        t: 0 for t in ("red", "yellow", "we8", "ok", "unknown")
    }

    for s in specs:
        did = s["device_id"]
        key = f"{did}|{s['metric_field']}"
        cap = cap_by_key.get(key) or {}
        dev = devices.setdefault(did, {
            "device_id": did, "device_name": None,
            "metrics": [], "worst_level": "unknown", "status_color": "gray",
            "health_tier": "unknown",
            "health_color": _LIVE_TIER_COLOR["unknown"],
        })
        if dev["device_name"] is None:
            try:
                dev["device_name"] = topo.get_name(did)
            except Exception:  # noqa: BLE001
                dev["device_name"] = did

        metric: Dict[str, Any] = {
            "metric_field": s["metric_field"],
            "metric_label": s.get("metric_label") or s["metric_field"],
            "unit": s.get("unit"),
            "spec": {"usl": s.get("usl"), "lsl": s.get("lsl"),
                     "target": s.get("target_value")},
            "control_limit": None,
            "capability": None,
            "recent_alarm_count": alarm_count.get(key, 0),
            "latest": None,
            "health": {"tier": "unknown", "severity": None,
                       "violation_count": 0, "violations": []},
        }
        if cap:
            lv = cap.get("capability_level") or "unknown"
            metric["capability"] = {
                "cpk": cap.get("cpk_value"),
                "cp": cap.get("cp_value"),
                "mean": cap.get("mean"),
                "sigma": cap.get("sigma"),
                "sample_size": cap.get("sample_size"),
                "level": lv,
                "level_label": LEVEL_LABELS.get(lv, lv),
                "calculated_at": str(cap.get("calculated_at")),
            }
            # 设备级取最差等级（unqualified > qualified > excellent）
            if level_rank.get(lv, 3) >= level_rank.get(dev["worst_level"], 3):
                dev["worst_level"] = lv

        cl = quality_repo.get_latest_spc_control_limit(did, s["metric_field"], bucket)
        if cl:
            metric["control_limit"] = {
                "cl": cl.get("cl"), "ucl": cl.get("ucl"), "lcl": cl.get("lcl"),
                "sigma": cl.get("sigma"), "sample_size": cl.get("sample_size"),
                "calculated_at": str(cl.get("calculated_at")),
            }

        # 实时部分：最新值 + 实时判异健康状态
        pts = (live_data.get(did) or {}).get(s["metric_field"]) or []
        if pts:
            metric["latest"] = {"value": pts[-1]["value"], "time": pts[-1]["t"]}
        health = _evaluate_live_health(_values_of(pts), cl)
        metric["health"] = health
        health_by_tier[health["tier"]] = health_by_tier.get(health["tier"], 0) + 1
        # 设备级健康取最差 tier（red > yellow > we8 > ok > unknown）
        if (_LIVE_TIER_RANK.get(health["tier"], -1)
                > _LIVE_TIER_RANK.get(dev["health_tier"], -1)):
            dev["health_tier"] = health["tier"]
        dev["metrics"].append(metric)

    # ── 4) 设备状态色 + 排序 ──
    device_list = []
    for dev in devices.values():
        dev["status_color"] = color_map.get(dev["worst_level"], "gray")
        dev["health_color"] = _LIVE_TIER_COLOR.get(
            dev["health_tier"], _LIVE_TIER_COLOR["unknown"]
        )
        dev["n_metrics"] = len(dev.get("metrics") or [])
        dev["n_violations"] = sum(
            (m.get("health") or {}).get("violation_count", 0)
            for m in dev.get("metrics") or []
        )
        device_list.append(dev)
    device_list.sort(key=lambda d: d["device_id"])

    # ── 5) 汇总统计 ──
    by_level: Dict[str, int] = {}
    cpk_values: List[float] = []
    for r in dash_rows:
        lv = r.get("capability_level") or "unknown"
        by_level[lv] = by_level.get(lv, 0) + 1
        if r.get("cpk_value") is not None:
            cpk_values.append(float(r["cpk_value"]))
    avg_cpk = round(sum(cpk_values) / len(cpk_values), 4) if cpk_values else None

    return {
        "line": line,
        "bucket": bucket,
        "index_type": type.upper(),
        "phase": phase,
        "window": start,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "device_count": len(device_list),
            "spec_count": len(specs),
            "capability_count": len(dash_rows),
            "by_level": by_level,
            "avg_cpk": avg_cpk,
            "open_alarm_count": sum(alarm_count.values()),
            "health_by_tier": health_by_tier,
            "red_count": health_by_tier.get("red", 0),
            "yellow_count": health_by_tier.get("yellow", 0),
            # ── 丰富字段 ──
            "device_tier_counts": {
                t: sum(1 for d in device_list if d.get("health_tier") == t)
                for t in ("red", "yellow", "we8", "ok", "unknown")
            },
            "n_devices_with_violations": sum(
                1 for d in device_list if (d.get("n_violations") or 0) > 0
            ),
        },
        "tier_labels": _LIVE_TIER_LABEL,
        "tier_colors": _LIVE_TIER_COLOR,
        "devices": device_list,
    }


# ══════════════════════════════════════════════════════════════
# 四、SPC 判异告警
# ══════════════════════════════════════════════════════════════

@router.get("/spc/alarms")
def list_spc_alarms(
    device_id: Optional[str] = None,
    alarm_type: Optional[str] = None,
    severity: Optional[str] = None,
    tier: Optional[str] = Query(
        None, description="业务层级筛选: yellow=黄灯 red=红灯 we8=西部电气8准则"
    ),
    acknowledged: Optional[int] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """分页查询 SPC 判异告警事件（附派生 tier 业务层级字段）。"""
    bucket = _resolve_line_cfg(line)["bucket"]

    # tier 筛选 → alarm_type 集合（tier 由 alarm_type 派生，不额外落库）
    tier_alarm_types = {t: [at for at, m in _TIER_RULES.items() if m["tier"] == t]
                        for t in ("yellow", "red")}
    alarm_types, exclude_alarm_types = None, None
    if tier == "yellow" or tier == "red":
        alarm_types = tier_alarm_types[tier]
    elif tier == "we8":
        exclude_alarm_types = list(_TIER_RULES.keys())

    rows, total = quality_repo.list_spc_alarms(
        device_id=device_id,
        alarm_type=alarm_type,
        severity=severity,
        bucket=bucket,
        start=start,
        end=end,
        acknowledged=acknowledged,
        page=page,
        page_size=page_size,
        alarm_types=alarm_types,
        exclude_alarm_types=exclude_alarm_types,
    )
    for r in rows:
        r["tier"] = _tier_of_alarm_type(r.get("alarm_type", ""))
        r["tier_label"] = _LIVE_TIER_LABEL.get(r["tier"], r["tier"])
    summary = {
        "by_tier": dict(Counter(r.get("tier") for r in rows if r.get("tier"))),
        "by_severity": dict(
            Counter(r.get("severity") for r in rows if r.get("severity"))
        ),
        "unacknowledged": sum(1 for r in rows if not r.get("acknowledged")),
    }
    return {
        "total": total, "page": page, "page_size": page_size, "items": rows,
        "summary": summary,
    }


@router.post("/spc/alarms/{event_id}/ack")
def acknowledge_alarm(event_id: int, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """确认 SPC 判异告警。"""
    body = body or {}
    result = quality_repo.acknowledge_spc_alarm(event_id, ack_by=body.get("ack_by", "system"))
    if not result.get("success") or not result.get("changed"):
        raise HTTPException(status_code=404, detail=f"告警事件 {event_id} 不存在")
    return result


# ══════════════════════════════════════════════════════════════
# 五、统一告警聚合（SPC 判异 + 阈值越限）
# ══════════════════════════════════════════════════════════════

@router.get("/alarms/unified")
def unified_alarms(
    device_id: Optional[str] = None,
    severity: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    acknowledged: Optional[int] = None,
    limit: int = Query(50, ge=1, le=200),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """统一告警聚合：合并 SPC 判异告警 + 设备阈值越限告警。

    返回两类告警按时间倒序合并后的列表，每条带 source 字段
    （'spc' / 'threshold'）区分来源，前端可在同一告警列表展示。
    """
    bucket = _resolve_line_cfg(line)["bucket"]

    # 1) SPC 判异告警
    spc_rows, spc_total = quality_repo.list_spc_alarms(
        device_id=device_id,
        severity=severity,
        bucket=bucket,
        start=start,
        end=end,
        acknowledged=acknowledged,
        page=1,
        page_size=limit,
    )
    spc_items = []
    for r in spc_rows:
        spc_items.append({
            "source": "spc",
            "id": r["id"],
            "device_id": r["device_id"],
            "metric_field": r["metric_field"],
            "alarm_type": r["alarm_type"],
            "tier": _tier_of_alarm_type(r.get("alarm_type", "")),
            "severity": r["severity"],
            "title": f"SPC判异-{r['alarm_type']}",
            "message": r.get("detail"),
            "actual_value": r.get("actual_value"),
            "limit_value": r.get("limit_value"),
            "event_time": str(r.get("event_time")),
            "acknowledged": r.get("acknowledged"),
        })

    # 2) 阈值越限告警（复用现有表）
    threshold_items = []
    try:
        from device_alarm import threshold_repo  # noqa: E402

        t_result = threshold_repo.list_events(
            device_id=device_id,
            level=severity,
            start=start,
            end=end,
            page=1,
            page_size=limit,
        )
        for r in (t_result.get("items") or []):
            threshold_items.append({
                "source": "threshold",
                "id": r["id"],
                "device_id": r["device_id"],
                "metric_field": r["metric_field"],
                "alarm_type": "threshold_breach",
                "severity": r.get("level"),
                "title": r.get("title"),
                "message": r.get("message"),
                "actual_value": r.get("actual_value"),
                "limit_value": r.get("limit_value"),
                "event_time": str(r.get("event_time")),
                "acknowledged": r.get("notified"),
            })
    except Exception as e:  # noqa: BLE001
        logger.warning("阈值告警聚合失败（跳过）: %s", e)

    merged = sorted(
        spc_items + threshold_items,
        key=lambda x: x["event_time"],
        reverse=True,
    )[:limit]
    all_items = spc_items + threshold_items
    summary = {
        "by_source": dict(Counter(x.get("source") for x in all_items)),
        "by_severity": dict(
            Counter(x.get("severity") for x in all_items if x.get("severity"))
        ),
        "by_tier": dict(
            Counter(x.get("tier") for x in spc_items if x.get("tier"))
        ),
        "unacknowledged": sum(1 for x in all_items if not x.get("acknowledged")),
        "n_devices": len({x.get("device_id") for x in all_items if x.get("device_id")}),
    }
    return {
        "line": line,
        "bucket": bucket,
        "total": len(merged),
        "spc_count": len(spc_items),
        "threshold_count": len(threshold_items),
        "items": merged,
        # ── 丰富字段 ──
        "summary": summary,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ══════════════════════════════════════════════════════════════
# 六、质量汇总与单设备报告
# ══════════════════════════════════════════════════════════════

@router.get("/summary")
def quality_summary(
    line: str = DEFAULT_LINE,
    index_type: str = Query("CPK"),
) -> Dict[str, Any]:
    """整线质量指标汇总（前端首页卡片）。

    返回：规格限参数数、已计算能力指数数、能力分级分布、
    最新未确认告警数、产线级平均 Cpk。
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    specs, spec_total = quality_repo.list_specifications(
        bucket=bucket, enabled_only=True, page=1, page_size=1
    )

    dashboard = quality_repo.list_capability_dashboard(
        bucket=bucket, index_type=index_type.upper(), phase="production"
    )
    by_level: Dict[str, int] = {}
    cpk_values: List[float] = []
    for r in dashboard:
        lv = r.get("capability_level") or "unknown"
        by_level[lv] = by_level.get(lv, 0) + 1
        if r.get("cpk_value") is not None:
            cpk_values.append(float(r["cpk_value"]))
    avg_cpk = round(sum(cpk_values) / len(cpk_values), 4) if cpk_values else None

    # 最差设备参数（CPK 最低）
    worst = None
    if dashboard:
        rows_with_cpk = [r for r in dashboard if r.get("cpk_value") is not None]
        if rows_with_cpk:
            w = min(rows_with_cpk, key=lambda r: float(r["cpk_value"]))
            worst = {
                "device_id": w.get("device_id"),
                "metric_field": w.get("metric_field"),
                "cpk_value": w.get("cpk_value"),
                "capability_level": w.get("capability_level"),
            }

    # 未确认告警（SPC + 阈值）
    _, spc_open = quality_repo.list_spc_alarms(
        bucket=bucket, acknowledged=0, page=1, page_size=1
    )
    threshold_open = 0
    try:
        from device_alarm import threshold_repo

        t_result = threshold_repo.list_events(page=1, page_size=1)
        threshold_open = int(t_result.get("total") or 0)
    except Exception:  # noqa: BLE001
        pass

    return {
        "line": line,
        "bucket": bucket,
        "spec_count": spec_total,
        "capability_count": len(dashboard),
        "capability_by_level": by_level,
        "avg_cpk": avg_cpk,
        "open_alarms": {"spc": spc_open, "threshold": threshold_open},
        # ── 丰富字段 ──
        "min_cpk": round(min(cpk_values), 4) if cpk_values else None,
        "max_cpk": round(max(cpk_values), 4) if cpk_values else None,
        "worst_device_id": worst["device_id"] if worst else None,
        "worst_metric_field": worst["metric_field"] if worst else None,
        "n_unqualified": by_level.get("unqualified", 0),
        "n_excellent": by_level.get("excellent", 0),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/report/{device_id}/{metric_field}")
def quality_report(
    device_id: str,
    metric_field: str,
    type: str = Query("CPK", alias="index_type"),
    line: str = DEFAULT_LINE,
) -> Dict[str, Any]:
    """单设备参数质量综合报告。

    聚合：规格限、最新控制限、最新能力指数、能力趋势、直方图分布、
    最近告警，前端可渲染为完整报告卡片。
    """
    bucket = _resolve_line_cfg(line)["bucket"]
    topo = get_topo(line)
    nid = _normalize_or_404(device_id, topo)

    spec = quality_repo.get_specification_for_calc(nid, metric_field, bucket)
    control_limit = quality_repo.get_latest_spc_control_limit(nid, metric_field, bucket)
    capability = quality_repo.get_latest_capability_index(
        nid, metric_field, index_type=type.upper(), bucket=bucket
    )
    # 与 /overview、/capability/dashboard 保持一致：补派生字段 level/level_label，
    # 否则前端 capability?.level_label 为 undefined → 兜底显示"未计算"（误判）。
    if capability:
        capability = dict(capability)
        lv = capability.get("capability_level") or "unknown"
        capability["level"] = lv
        capability["level_label"] = LEVEL_LABELS.get(lv, lv)
    trend = quality_repo.list_capability_trend(
        nid, metric_field, index_type=type.upper(), bucket=bucket, limit=30
    )
    alarms, alarm_total = quality_repo.list_spc_alarms(
        device_id=nid, metric_field=metric_field, bucket=bucket, page=1, page_size=10
    )

    # 分布数据（尽力而为，样本不足时跳过）
    distribution = None
    query = get_device_query(line)
    records = query.query_device_timerange(
        nid, start="-30d", fields=[metric_field], limit=10000
    )
    values = _values_of(_extract_points(records, metric_field))
    if len(values) >= 3 and spec:
        result = capability_indices(values, usl=spec.get("usl"), lsl=spec.get("lsl"))
        distribution = {
            "statistics": result,
            "histogram": histogram_counts(values, histogram_bins(values)),
            "normal_fit": fit_normal(values),
        }

    return {
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "metric_field": metric_field,
        "bucket": bucket,
        "specification": spec,
        "control_limit": control_limit,
        "capability": capability,
        "capability_trend": trend,
        "recent_alarms": alarms,
        "alarm_total": alarm_total,
        "distribution": distribution,
    }
