#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — REST API 路由
=================================
用户手动设置某个设备、某个指标字段的告警阈值；时序参数越界超过
10%/20%/30%（可配）时由调度器触发分级告警。本路由提供规则的增删查改、
干跑评估、事件历史与字段元数据查询。

端点前缀: /api/thresholds

  规则管理:
    POST   /api/thresholds                    创建规则（409 重复 / 404 设备 / 422 字段）
    GET    /api/thresholds                    分页列表（device_id/metric_field/enabled/keyword）
    GET    /api/thresholds/meta/{device_id}   设备可用指标字段（拓扑 key_fields + Influx 实测）
    GET    /api/thresholds/{rule_id}          查询单条
    PUT    /api/thresholds/{rule_id}          全量/部分更新（阈值变更自动复位运行态）
    PATCH  /api/thresholds/{rule_id}/enabled  启用/停用
    DELETE /api/thresholds/{rule_id}          删除（事件历史保留）

  评估与事件:
    POST   /api/thresholds/{rule_id}/evaluate 干跑评估（给定值/读实时值）
    GET    /api/thresholds/events             告警事件历史（分页 + 过滤）

依赖:
  - device_alarm/threshold_repo.py        规则/事件 CRUD
  - skills/metric-threshold-monitor/scripts/engine_metric_threshold.py  评估引擎
  - device_alarm/metric_reader.py         InfluxDB 取值
  - skills/_shared/seat_topology.py       设备合法性 + key_fields
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/thresholds", tags=["指标阈值告警"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    DEFAULT_BUCKET,
    DEFAULT_LINE,
    LINE_CONFIG,
    SeatTopology,
    evaluate as engine_evaluate,
    should_notify as engine_should_notify,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 后端自有包：按正式包路径导入（P1-5，不再依赖 device_alarm 目录的 sys.path 注入）
from device_alarm.metric_reader import fetch_metric_value, get_seat_query  # noqa: E402
from device_alarm.threshold_repo import (  # noqa: E402
    create_rule,
    delete_rule,
    get_rule,
    list_events,
    list_rules,
    set_enabled,
    update_rule,
)

# 与 notify_service 对齐的渠道白名单
_VALID_CHANNELS = {"email", "sms", "webhook"}
_VALID_AGG_FNS = {"last", "mean", "max", "min"}
_DEFAULT_TENANT = "default"

# ── 拓扑缓存（按产线名缓存，惰性初始化） ──
_topo_cache: Dict[str, SeatTopology] = {}


def get_topo(line: str = DEFAULT_LINE) -> SeatTopology:
    """获取指定产线的 SeatTopology 实例（按产线缓存）。"""
    if line not in LINE_CONFIG:
        raise HTTPException(status_code=400, detail=f"未知产线: '{line}'，可选: {sorted(LINE_CONFIG)}")
    if line not in _topo_cache:
        _topo_cache[line] = SeatTopology(topology_path=LINE_CONFIG[line]["topology_path"])
    return _topo_cache[line]


def _normalize_or_404(device_id: str, line: str = DEFAULT_LINE) -> str:
    try:
        return get_topo(line).normalize_device_id(device_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


def _resolve_device(device_id: str, line: str = DEFAULT_LINE) -> Tuple[str, str]:
    """跨产线解析设备 ID：优先指定产线，未命中自动搜索其它产线。

    解决前端不带 line 参数调用（如 /api/thresholds/.../ST10）时 404 的问题。
    Returns: (normalized_id, resolved_line)
    """
    try:
        return get_topo(line).normalize_device_id(device_id), line
    except ValueError:
        pass
    for alt_line in LINE_CONFIG:
        if alt_line == line:
            continue
        try:
            nid = get_topo(alt_line).normalize_device_id(device_id)
            return nid, alt_line
        except ValueError:
            continue
    raise HTTPException(
        status_code=404,
        detail=(
            f"未知设备 ID: '{device_id}'（标准化: '{device_id.strip().upper()}'）。"
            f" 已在产线 {sorted(LINE_CONFIG.keys())} 中全部查找，均未找到"
        ),
    )


def _discover_numeric_fields(device_id: str, bucket: Optional[str] = None, lookback: str = "1h") -> List[str]:
    """探测设备 InfluxDB 中实际存在的数值字段（网络异常时返回空表）。"""
    try:
        records = get_seat_query(bucket).query_device_latest(device_id, lookback)
        fields: List[str] = []
        for r in records:
            if isinstance(r.get("_value"), (int, float)) and r.get("_field") not in fields:
                fields.append(r["_field"])
        return fields
    except Exception as e:  # noqa: BLE001
        logger.warning("探测字段失败 device=%s err=%s", device_id, e)
        return []


def _validate_device_field(device_id: str, metric_field: str, force: bool, line: str = DEFAULT_LINE) -> None:
    """设备合法 + 指标字段白名单校验。

    - 设备必须在指定产线拓扑中（否则 404，自动跨产线解析）；
    - 校验候选 = 拓扑 key_fields ∪ InfluxDB 实测数值字段；
    - 候选为空（如设备未定义 key_fields 且 Influx 不可达）时跳过字段校验；
    - metric_field 不在候选且未 force=true → 422。
    """
    nid, line = _resolve_device(device_id, line)
    if force:
        return
    bucket = LINE_CONFIG[line]["bucket"]
    candidates = set(get_topo(line).get_station_key_fields(nid))
    candidates.update(_discover_numeric_fields(nid, bucket))
    if candidates and metric_field not in candidates:
        raise HTTPException(
            status_code=422,
            detail=(
                f"指标字段 '{metric_field}' 不在设备 {nid} 的已知字段列表中。"
                f" 可用字段（部分）: {sorted(candidates)[:20]}。"
                f" 若确认字段存在，请携带 ?force=true 强制创建。"
            ),
        )


# ============================================================
# Pydantic 模型
# ============================================================
class ThresholdRuleBase(BaseModel):
    tenant_id: str = Field(_DEFAULT_TENANT, max_length=64, description="租户ID（预留）")
    created_by: Optional[int] = Field(None, description="创建人用户ID（预留）")
    device_id: str = Field(..., min_length=1, max_length=32, description="设备/工位ID，如 FS02")
    measurement: Optional[str] = Field(None, max_length=64, description="Influx measurement，留空按设备推导")
    bucket: Optional[str] = Field(None, max_length=64, description="InfluxDB bucket；留空按 ?line= 产线推导（默认 seat_line_data）")
    metric_field: str = Field(..., min_length=1, max_length=64, description="指标字段名，如 weld_current_a")
    metric_label: Optional[str] = Field(None, max_length=128, description="指标中文名（告警文案用）")
    mode: str = Field("range", pattern="^(range|target)$", description="range=上下限 target=目标值双向偏离")
    upper_limit: Optional[float] = Field(None, description="上限（range模式）")
    lower_limit: Optional[float] = Field(None, description="下限（range模式）")
    target_value: Optional[float] = Field(None, description="目标值（target模式）")
    deviation_base: Optional[float] = Field(None, description="偏离百分比分母覆盖值（阈值接近0时必填）")
    pct_warning: float = Field(10, ge=0, le=100, description="warning 偏离百分比")
    pct_major: float = Field(20, ge=0, le=100, description="major 偏离百分比")
    pct_severe: float = Field(30, ge=0, le=100, description="severe 偏离百分比")
    agg_fn: str = Field("last", pattern="^(last|mean|max|min)$", description="取数聚合函数")
    window_sec: int = Field(300, ge=30, le=86400, description="取数回溯窗口（秒）")
    consecutive_required: int = Field(1, ge=1, le=100, description="连续命中次数（去抖）")
    throttle_sec: Optional[int] = Field(None, ge=10, le=86400, description="覆盖节流窗口（秒）")
    notify_channels: Optional[List[str]] = Field(None, description="覆盖渠道，如 [email,sms]")
    notify_groups: Optional[List[str]] = Field(None, description="覆盖收件人分组")
    enabled: bool = Field(True, description="是否启用")
    remark: Optional[str] = Field(None, max_length=255, description="备注")

    @model_validator(mode="after")
    def _check_cross_fields(self) -> "ThresholdRuleBase":
        mode = self.mode
        # 分档递进
        if not (0 <= self.pct_warning <= self.pct_major <= self.pct_severe <= 100):
            raise ValueError("分档需满足 0 <= pct_warning <= pct_major <= pct_severe <= 100")
        # 渠道白名单
        if self.notify_channels is not None:
            bad = set(self.notify_channels) - _VALID_CHANNELS
            if bad:
                raise ValueError(f"不支持的渠道: {sorted(bad)}（仅支持 {sorted(_VALID_CHANNELS)}）")
        if mode == "range":
            has_upper = self.upper_limit is not None
            has_lower = self.lower_limit is not None
            if not has_upper and not has_lower:
                raise ValueError("range 模式至少需要 upper_limit 或 lower_limit 之一")
            if has_upper and has_lower and self.lower_limit >= self.upper_limit:
                raise ValueError("lower_limit 必须小于 upper_limit")
            if self.target_value is not None:
                raise ValueError("range 模式不应携带 target_value")
        else:  # target
            if self.target_value is None:
                raise ValueError("target 模式必须提供 target_value")
            if self.upper_limit is not None or self.lower_limit is not None:
                raise ValueError("target 模式不应携带 upper_limit/lower_limit")
        return self


class ThresholdRuleCreate(ThresholdRuleBase):
    pass


class ThresholdRuleUpdate(BaseModel):
    """部分更新：只更新显式传入的字段（exclude_unset）。"""

    device_id: Optional[str] = Field(None, min_length=1, max_length=32)
    measurement: Optional[str] = Field(None, max_length=64)
    bucket: Optional[str] = Field(None, max_length=64, description="InfluxDB bucket")
    metric_field: Optional[str] = Field(None, min_length=1, max_length=64)
    metric_label: Optional[str] = Field(None, max_length=128)
    mode: Optional[str] = Field(None, pattern="^(range|target)$")
    upper_limit: Optional[float] = None
    lower_limit: Optional[float] = None
    target_value: Optional[float] = None
    deviation_base: Optional[float] = None
    pct_warning: Optional[float] = Field(None, ge=0, le=100)
    pct_major: Optional[float] = Field(None, ge=0, le=100)
    pct_severe: Optional[float] = Field(None, ge=0, le=100)
    agg_fn: Optional[str] = Field(None, pattern="^(last|mean|max|min)$")
    window_sec: Optional[int] = Field(None, ge=30, le=86400)
    consecutive_required: Optional[int] = Field(None, ge=1, le=100)
    throttle_sec: Optional[int] = Field(None, ge=10, le=86400)
    notify_channels: Optional[List[str]] = None
    notify_groups: Optional[List[str]] = None
    enabled: Optional[bool] = None
    remark: Optional[str] = Field(None, max_length=255)

    @model_validator(mode="after")
    def _check_update(self) -> "ThresholdRuleUpdate":
        if self.notify_channels is not None:
            bad = set(self.notify_channels) - _VALID_CHANNELS
            if bad:
                raise ValueError(f"不支持的渠道: {sorted(bad)}")
        # 分档递进（仅对同时显式设置的相邻档位做一致性检查）
        pairs = [
            (self.pct_warning, self.pct_major, "pct_warning<=pct_major"),
            (self.pct_major, self.pct_severe, "pct_major<=pct_severe"),
        ]
        for lo, hi, msg in pairs:
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"分档需满足 {msg}")
        if self.mode == "range":
            if self.target_value is not None:
                raise ValueError("range 模式不应携带 target_value")
        if self.mode == "target":
            if self.upper_limit is not None or self.lower_limit is not None:
                raise ValueError("target 模式不应携带 upper_limit/lower_limit")
        return self


class RuleEvaluateRequest(BaseModel):
    value: Optional[float] = Field(None, description="指定评估值；为空则实时读取 InfluxDB")
    current_level: Optional[str] = Field("normal", description="当前已知等级（用于通知判定）")
    streak: Optional[int] = Field(1, ge=1, description="当前连续命中次数")


class RuleEnabledPatch(BaseModel):
    enabled: bool = Field(..., description="true=启用 false=停用")


class EvaluateResponse(BaseModel):
    rule_id: int
    device_id: str
    metric_field: str
    level: str
    deviation_pct: float
    breach_side: Optional[str]
    limit_value: Optional[float]
    should_notify: bool
    notify_reason: str
    value: Optional[float] = None
    note: Optional[str] = None


# ============================================================
# 规则 CRUD
# ============================================================
@router.post("", status_code=201)
def create_threshold_rule(
    body: ThresholdRuleCreate,
    force: bool = Query(False, description="跳过指标字段白名单校验"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """创建告警阈值规则。"""
    _validate_device_field(body.device_id, body.metric_field, force, line)
    data = body.model_dump()
    # bucket 未显式指定时按产线推导（未知产线在 _validate_device_field 内已转 400）
    data["bucket"] = data.get("bucket") or LINE_CONFIG[line]["bucket"]
    result = create_rule(data)
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result["error"])
    rule = get_rule(result["rule_id"])
    return {"status": "ok", "rule": rule}


@router.get("")
def list_threshold_rules(
    device_id: Optional[str] = Query(None),
    metric_field: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    keyword: Optional[str] = Query(None, description="按设备/字段/备注模糊搜索"),
    bucket: Optional[str] = Query(None, description="按 InfluxDB bucket 过滤，如 seat_rail_line_data"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """分页查询规则列表。"""
    nid = _resolve_device(device_id, line)[0] if device_id else None
    return list_rules(
        device_id=nid,
        metric_field=metric_field,
        enabled=enabled,
        keyword=keyword,
        bucket=bucket,
        page=page,
        page_size=page_size,
    )


@router.get("/meta/{device_id}")
def threshold_device_meta(
    device_id: str,
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """设备可用指标字段：拓扑 key_fields + InfluxDB 实测数值字段。"""
    nid, line = _resolve_device(device_id, line)
    topo_fields = get_topo(line).get_station_key_fields(nid)
    live_fields = _discover_numeric_fields(nid, LINE_CONFIG[line]["bucket"])
    return {
        "status": "ok",
        "device_id": nid,
        "device_name": get_topo(line).get_name(nid),
        "key_fields": topo_fields,
        "live_fields": live_fields,
        "suggested": sorted(set(topo_fields) | set(live_fields)),
    }


@router.get("/events")
def list_threshold_events(
    rule_id: Optional[int] = Query(None),
    device_id: Optional[str] = Query(None),
    level: Optional[str] = Query(None, pattern="^(warning|major|severe)$"),
    start: Optional[str] = Query(None, description="起始时间，如 2026-08-01 00:00:00"),
    end: Optional[str] = Query(None, description="结束时间"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> Dict[str, Any]:
    """查询告警事件历史。"""
    nid = _resolve_device(device_id)[0] if device_id else None
    return list_events(
        rule_id=rule_id,
        device_id=nid,
        level=level,
        start=start,
        end=end,
        page=page,
        page_size=page_size,
    )


def _get_rule_or_404(rule_id: int) -> Dict[str, Any]:
    rule = get_rule(rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail=f"规则 {rule_id} 不存在")
    return rule


@router.get("/{rule_id}")
def get_threshold_rule(rule_id: int) -> Dict[str, Any]:
    """查询单条规则。"""
    return {"status": "ok", "rule": _get_rule_or_404(rule_id)}


@router.put("/{rule_id}")
def update_threshold_rule(
    rule_id: int,
    body: ThresholdRuleUpdate,
    force: bool = Query(False, description="跳过指标字段白名单校验"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """更新规则（仅更新显式传入字段；阈值字段变更自动复位运行态）。"""
    _get_rule_or_404(rule_id)
    data = body.model_dump(exclude_unset=True)

    # 设备/字段变更时重新校验
    new_device = data.get("device_id")
    new_field = data.get("metric_field")
    if new_device is not None or new_field is not None:
        cur = get_rule(rule_id)
        dev = _resolve_device(new_device or cur["device_id"], line)[0]
        fld = new_field or cur["metric_field"]
        _validate_device_field(dev, fld, force, line)
        data["device_id"] = dev

    result = update_rule(rule_id, data)
    return {"status": "ok", "updated": result.get("updated", 0), "rule": get_rule(rule_id)}


@router.patch("/{rule_id}/enabled")
def set_threshold_rule_enabled(rule_id: int, body: RuleEnabledPatch) -> Dict[str, Any]:
    """启用/停用规则（停用同时复位运行态）。"""
    _get_rule_or_404(rule_id)
    result = set_enabled(rule_id, body.enabled)
    return {"status": "ok", "updated": result.get("updated", 0), "enabled": body.enabled}


@router.delete("/{rule_id}")
def delete_threshold_rule(rule_id: int) -> Dict[str, Any]:
    """删除规则（运行态一并删除；事件历史保留）。"""
    _get_rule_or_404(rule_id)
    result = delete_rule(rule_id)
    return {"status": "ok", "deleted": result.get("deleted", 0)}


@router.post("/{rule_id}/evaluate")
def evaluate_threshold_rule(rule_id: int, body: RuleEvaluateRequest) -> EvaluateResponse:
    """干跑评估：给定值或实时读取 InfluxDB，输出等级与是否应通知。"""
    rule = _get_rule_or_404(rule_id)

    value = body.value
    value_source = "input"
    if value is None:
        try:
            fetched = fetch_metric_value(rule)
            value = fetched["value"]
            value_source = f"influx:{fetched.get('time')}"
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"实时取值失败: {e}")

    result = engine_evaluate(rule, value)
    prev_level = body.current_level or "normal"
    streak = body.streak or 1
    should, reason = engine_should_notify(prev_level, result["level"], streak, rule)

    return EvaluateResponse(
        rule_id=rule_id,
        device_id=rule["device_id"],
        metric_field=rule["metric_field"],
        level=result["level"],
        deviation_pct=result["deviation_pct"],
        breach_side=result["breach_side"],
        limit_value=result["limit_value"],
        should_notify=should,
        notify_reason=reason,
        value=value,
        note=f"{value_source}" if result.get("note") is None else f"{result['note']} ({value_source})",
    )
