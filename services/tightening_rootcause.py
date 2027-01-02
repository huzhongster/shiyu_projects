# -*- coding: utf-8 -*-
"""services.tightening_rootcause —— 车门拧紧判异根因分析（知识图谱 + PFMEA + LLM）。

输入是一条拧紧判异（``jac_tightening_anomaly`` 中已落库的异常，或
``/tightening/spc`` 返回的判异行快照）。服务在服务端完成三件事：

1. 汇总触发事实：设备、时间、规则/指标、峰值与阈值，生成确定性描述；
2. 读取与知识图谱页同源的本体子图（``services.knowledge.package``）和
   PFMEA 失效模式库/原因库（``services.fmea.list_records``），按枪号/规则
   关键词匹配可引用的失效模式、原因与控制措施；
3. 调用配置的大模型输出结构化结论；模型输出非法或调用失败时，返回基于
   规则与知识库的确定性兜底结论（``llmStatus='fallback'``），不让页面白屏。

本服务只读：不写异常、关联、工单或通知表。已有的 ``rootcause`` 占位接口
（供应商穿透，501）与这里无关。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from core.api_errors import bad_param, not_found
from dao import base as dao_base
from prompts import tightening_rootcause as prompt_mod
from routes.api_v1.envelope import fmt_time, now
from services import fmea as fmea_service
from services import knowledge as knowledge_service
from services import tightening_alerts as alerts_service
from services import tightening_correlation as corr_service

logger = logging.getLogger("jac_s800.services.tightening_rootcause")

__all__ = ["analyze", "resolve_anomaly"]

_LIMITS_FILE = Path(__file__).resolve().parents[1] / "conf" / "tightening_limits.json"
_FALLBACK_METRICS: dict[str, dict[str, Any]] = {
    "torque": {"label": "终拧扭矩", "unit": "Nm", "decimals": 2},
    "angle": {"label": "终拧角度", "unit": "°", "decimals": 2},
    "rundown": {"label": "拧入角度", "unit": "°", "decimals": 1},
}
_VALID_DIMS = ("参数层", "硬件层", "运维层", "工况层")
_VALID_RISKS = ("高", "中", "低")
_MAX_GRAPH_HOPS = 3


# ============================================================
# 基础工具
# ============================================================
def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _clip(value: Any, limit: int = 1000) -> str:
    text = _s(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return round(float(value), 6)
    except (TypeError, ValueError):
        return None


def _int(value: Any, default: int = 0) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return _s(value).lower() in ("1", "true", "yes", "y", "on")


def _list_value(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, list) else []
            except ValueError:
                return []
        return [raw] if raw else []
    return [value]


def _string_list(value: Any, *, max_items: int = 12, max_len: int = 300) -> list[str]:
    items = value if isinstance(value, list) else ([value] if value not in (None, "") else [])
    out: list[str] = []
    for item in items:
        if isinstance(item, dict):
            text = _s(item.get("text") or item.get("title") or item.get("description") or item.get("cause"))
        else:
            text = _s(item)
        text = _clip(text, max_len)
        if text and text not in out:
            out.append(text)
        if len(out) >= max_items:
            break
    return out


def _dedupe(items: list[str], limit: int = 12) -> list[str]:
    out: list[str] = []
    for item in items:
        text = _s(item)
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _metric_meta(metric: str) -> dict[str, Any]:
    meta = dict(_FALLBACK_METRICS.get(metric) or {"label": metric or "指标", "unit": "", "decimals": 2})
    try:
        raw = json.loads(_LIMITS_FILE.read_text(encoding="utf-8"))
        item = ((raw.get("metrics") or {}).get(metric) or {})
        if isinstance(item, dict):
            if _s(item.get("label")):
                meta["label"] = _s(item.get("label"))
            if _s(item.get("unit")):
                meta["unit"] = _s(item.get("unit"))
            if item.get("decimals") is not None:
                meta["decimals"] = _int(item.get("decimals"), meta.get("decimals", 2))
    except Exception:  # noqa: BLE001 - 配置读不到时用内置标签/单位
        pass
    return meta


def _time_value(value: Any) -> str | None:
    if value in (None, ""):
        return None
    formatted = fmt_time(value)
    return formatted or _s(value) or None


def _safe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    text = re.sub(r"sk-[A-Za-z0-9_-]+", "sk-***", text)
    text = re.sub(r"(?i)(api[_-]?key|authorization|token)\s*[:=]\s*\S+", r"\1=***", text)
    return _clip(text, 360)


# ============================================================
# 异常解析
# ============================================================
def _resolve_anomaly(payload: dict[str, Any]) -> dict[str, Any]:
    """解析已落库异常或请求快照；不调用会写关联建议的 anomaly_detail。"""
    raw = payload if isinstance(payload, dict) else {}
    aid = _s(raw.get("anomalyId") or raw.get("anomaly_id"))
    row: dict[str, Any] | None = None
    if aid:
        try:
            row = dao_base.query_one(
                "SELECT * FROM jac_tightening_anomaly WHERE anomaly_id=%s", [aid]
            )
        except Exception:  # noqa: BLE001 - 数据库短暂不可用时仍尝试用快照
            logger.warning("读取拧紧异常失败，尝试使用请求快照 | anomaly_id=%s", aid)
            row = None
    base = alerts_service._anomaly_dto(row) if row else {}  # noqa: SLF001

    def pick(*keys: str, default: Any = None) -> Any:
        for source in (base, raw):
            for key in keys:
                value = source.get(key)
                if value not in (None, ""):
                    return value
        return default

    anomaly_id = _s(pick("anomalyId", "anomaly_id") or aid)
    serial = _s(pick("serial"))
    metric = _s(pick("metric")).lower()
    rule_code = _s(pick("ruleCode", "rule_code", "rule"))
    rule_name = _s(pick("ruleName", "rule_name", "details"))

    if not serial and not metric and not rule_code and not rule_name:
        if aid:
            raise not_found(f"拧紧异常 {aid} 不存在")
        raise bad_param("缺少拧紧判异信息", hint="请传 anomalyId 或判异行快照（serial / metric / ruleCode）")
    if not serial:
        raise bad_param("缺少拧紧枪序列号 serial")
    if metric not in _FALLBACK_METRICS:
        raise bad_param(
            f"不支持的拧紧指标：{metric or '(空)'}",
            detail={"supported": list(_FALLBACK_METRICS)},
        )
    if not rule_code and not rule_name:
        raise bad_param("缺少判异规则编码或规则名称")

    tool: dict[str, Any] = {}
    raw_tool = raw.get("tool")
    base_tool = base.get("tool")
    if isinstance(raw_tool, dict):
        tool.update(raw_tool)
    if isinstance(base_tool, dict):
        tool.update(base_tool)
    if serial and not tool.get("serial"):
        tool["serial"] = serial

    indices = _list_value(pick("indices"))
    indices = [i for i in (_int(x, -1) for x in indices[:100]) if i >= 0]
    job_nos = [str(x) for x in _list_value(pick("jobNos", "job_nos"))[:30] if _s(x)]
    point_count = _int(pick("pointCount", "point_count", "count"), len(indices))
    if point_count <= 0 and indices:
        point_count = len(indices)

    return {
        "anomalyId": anomaly_id,
        "serial": serial,
        "metric": metric,
        "ruleCode": rule_code,
        "ruleName": rule_name,
        "level": _s(pick("level", "alarmLevel")),
        "status": _s(pick("status")),
        "startTs": _time_value(pick("startTs", "start_ts")),
        "endTs": _time_value(pick("endTs", "end_ts")),
        "windowStart": _time_value(pick("windowStart", "window_start")),
        "windowEnd": _time_value(pick("windowEnd", "window_end")),
        "peakValue": _float_or_none(pick("peakValue", "peak_value")),
        "threshold": _float_or_none(pick("threshold")),
        "pointCount": point_count,
        "indices": indices,
        "jobNos": job_nos,
        "tool": tool,
        "dedupeKey": _s(pick("dedupeKey", "dedupe_key")),
        "alarmId": _s(pick("alarmId", "alarm_id")) or None,
        "ticketNo": _s(pick("ticketNo", "ticket_no")) or None,
        "suppressed": _bool(pick("suppressed", default=False)),
        "detectedAt": _time_value(pick("detectedAt", "detected_at")),
        "recoveredAt": _time_value(pick("recoveredAt", "recovered_at")),
    }


# ============================================================
# 知识图谱子图
# ============================================================
def _empty_graph(serial: str, *, available: bool, found: bool) -> dict[str, Any]:
    return {
        "available": available,
        "source": "车门拧紧知识图谱（/api/v1/knowledge/package）",
        "found": found,
        "serial": serial,
        "tool": {},
        "processes": [],
        "stations": [],
        "points": [],
        "programs": [],
        "parameters": [],
        "failureModes": [],
        "controls": [],
        "paths": [],
        "failureModeChains": [],
        "stats": {"nodes": 0, "links": 0},
    }


def _node_ref(node: dict[str, Any], fields: tuple[str, ...] = ()) -> dict[str, Any]:
    category = _s(node.get("category"))
    key = _s(node.get("key") or node.get("code") or node.get("serial") or node.get("id"))
    ref: dict[str, Any] = {
        "id": _s(node.get("id")),
        "key": key,
        "name": _s(node.get("name") or key),
        "category": category,
    }
    for field in fields:
        value = node.get(field)
        if value not in (None, ""):
            ref[field] = value
    return ref


def _build_graph_context(serial: str) -> tuple[dict[str, Any], list[str]]:
    """从知识图谱接口取拧紧枪 3 跳内的本体子图、路径与失效模式链。"""
    gaps: list[str] = []
    try:
        pkg = knowledge_service.package(include_fmea=0, limit_nodes=600)
    except Exception:  # noqa: BLE001 - 图谱失败不能阻断根因分析
        logger.warning("读取知识图谱失败，降级为仅 FMEA 上下文 | serial=%s", serial, exc_info=True)
        gaps.append("车门拧紧知识图谱读取失败，未能引用图谱关系")
        return _empty_graph(serial, available=False, found=False), gaps

    nodes = [
        n for n in (pkg.get("nodes") or [])
        if isinstance(n, dict) and _s(n.get("id"))
    ]
    links = [
        lk for lk in (pkg.get("links") or [])
        if isinstance(lk, dict) and _s(lk.get("source")) and _s(lk.get("target"))
    ]
    node_map = {_s(n.get("id")): n for n in nodes}

    tool_id = ""
    for node in nodes:
        category = _s(node.get("category"))
        if category != "拧紧枪":
            continue
        key = _s(node.get("key") or node.get("serial"))
        if key == serial or _s(node.get("serial")) == serial or _s(node.get("id")) == f"拧紧枪:{serial}":
            tool_id = _s(node.get("id"))
            break

    if not tool_id:
        gaps.append(f"车门拧紧知识图谱未收录拧紧枪 {serial}")
        return _empty_graph(serial, available=True, found=False), gaps

    adj: dict[str, set[str]] = {}
    for link in links:
        src = _s(link.get("source"))
        dst = _s(link.get("target"))
        if src not in node_map or dst not in node_map:
            continue
        adj.setdefault(src, set()).add(dst)
        adj.setdefault(dst, set()).add(src)

    visited: set[str] = {tool_id}
    frontier: set[str] = {tool_id}
    for _ in range(_MAX_GRAPH_HOPS):
        nxt: set[str] = set()
        for current in frontier:
            for neighbour in adj.get(current, set()):
                if neighbour not in visited:
                    visited.add(neighbour)
                    nxt.add(neighbour)
        frontier = nxt
        if not frontier:
            break

    sub_links = [
        lk for lk in links
        if _s(lk.get("source")) in visited and _s(lk.get("target")) in visited
    ]

    by_category: dict[str, list[dict[str, Any]]] = {}
    for node_id in visited:
        node = node_map[node_id]
        by_category.setdefault(_s(node.get("category")), []).append(node)

    by_type: dict[str, list[dict[str, Any]]] = {}
    for link in sub_links:
        by_type.setdefault(_s(link.get("type")), []).append(link)

    def refs(
        category: str,
        fields: tuple[str, ...] = (),
        limit: int = 24,
        only_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for node in sorted(by_category.get(category, []), key=lambda n: _s(n.get("name"))):
            if only_ids is not None and _s(node.get("id")) not in only_ids:
                continue
            ref = _node_ref(node, fields)
            marker = (ref["id"], ref["name"])
            if marker in seen:
                continue
            seen.add(marker)
            out.append(ref)
            if len(out) >= limit:
                break
        return out

    tool_node = node_map[tool_id]
    tool_ref = _node_ref(tool_node, ("serial", "model", "maxTorque"))
    tool_ref["serial"] = _s(tool_ref.get("serial") or serial)

    # 只保留直接 AFFECTS 该拧紧枪的失效模式；3 跳子图里通过共享工序串进来的
    # 其他枪失效模式不能算作本枪的失效模式（否则会把别的枪 FMEA 也当直连证据）。
    direct_fm_ids: set[str] = set()
    for link in by_type.get("AFFECTS", []):
        src = _s(link.get("source"))
        dst = _s(link.get("target"))
        if dst == tool_id and _s((node_map.get(src) or {}).get("category")) == "失效模式":
            direct_fm_ids.add(src)
        if src == tool_id and _s((node_map.get(dst) or {}).get("category")) == "失效模式":
            direct_fm_ids.add(dst)

    direct_control_ids: set[str] = set()
    for link in by_type.get("MITIGATED_BY", []):
        src = _s(link.get("source"))
        dst = _s(link.get("target"))
        if src in direct_fm_ids and dst in node_map:
            direct_control_ids.add(dst)

    processes = refs("工序", ("code",))
    stations = refs("工位", ("process",))
    points = refs("拧紧点", ())
    programs = refs("拧紧程序", ("strategy",))
    parameters = refs("工艺参数", ("unit",))
    failure_modes = refs("失效模式", ("dim", "rpn"), only_ids=direct_fm_ids)
    controls = refs("控制措施", (), only_ids=direct_control_ids)

    # 失效模式链：失效模式 → 工序 / 控制措施
    failure_chains: list[dict[str, Any]] = []
    for fm in by_category.get("失效模式", []):
        fm_node_id = _s(fm.get("id"))
        if fm_node_id not in direct_fm_ids:
            continue
        fm_ref = _node_ref(fm, ("dim", "rpn"))
        proc_names: list[str] = []
        control_names: list[str] = []
        for link in by_type.get("OCCURS_IN", []):
            if _s(link.get("source")) != fm_node_id:
                continue
            target = node_map.get(_s(link.get("target"))) or {}
            if _s(target.get("name")):
                proc_names.append(_s(target.get("name")))
        for link in by_type.get("MITIGATED_BY", []):
            if _s(link.get("source")) != fm_node_id:
                continue
            target = node_map.get(_s(link.get("target"))) or {}
            if _s(target.get("name")):
                control_names.append(_s(target.get("name")))
        failure_chains.append({
            "fmId": fm_ref["key"],
            "nodeId": fm_node_id,
            "mode": fm_ref["name"],
            "dim": _s(fm.get("dim")),
            "rpn": _int(fm.get("rpn"), 0),
            "processes": _dedupe(proc_names, 6),
            "controls": _dedupe(control_names, 6),
        })
    failure_chains.sort(key=lambda x: (-_int(x.get("rpn")), x.get("fmId") or ""))

    # 可读路径：工序 → 工位 → 拧紧点 → 拧紧枪
    paths: list[str] = []
    for point in by_category.get("拧紧点", []):
        point_id = _s(point.get("id"))
        point_name = _s(point.get("name") or point.get("key"))
        station_ids = [
            _s(link.get("source")) for link in by_type.get("HAS_POINT", [])
            if _s(link.get("target")) == point_id
        ]
        if not station_ids:
            paths.append(f"拧紧点 {point_name} → 拧紧枪 {serial}")
            continue
        for station_id in _dedupe(station_ids, 6):
            station = node_map.get(station_id) or {}
            station_name = _s(station.get("name") or station.get("key")) or station_id
            process_ids = [
                _s(link.get("source")) for link in by_type.get("HAS_STATION", [])
                if _s(link.get("target")) == station_id
            ]
            process_names = _dedupe([
                _s((node_map.get(pid) or {}).get("name") or (node_map.get(pid) or {}).get("key"))
                for pid in process_ids
            ], 4)
            prefix = f"工序 {' / '.join(process_names)} → " if process_names else ""
            paths.append(
                f"{prefix}工位 {station_name} → 拧紧点 {point_name} → 拧紧枪 {serial}"
            )

    for chain in failure_chains:
        line = f"失效模式 {chain['fmId']} {chain['mode']} —[AFFECTS]→ 拧紧枪 {serial}"
        if chain.get("processes"):
            line += f"（发生于 {' / '.join(chain['processes'])}）"
        if chain.get("controls"):
            line += f"；控制措施：{'；'.join(chain['controls'])}"
        paths.append(line)

    paths = _dedupe(paths, 16)
    if not paths:
        gaps.append("知识图谱中未找到该拧紧枪的工序/拧紧点/失效模式路径")
    if not failure_chains:
        gaps.append("知识图谱中未找到该拧紧枪关联的失效模式")

    return {
        "available": True,
        "source": "车门拧紧知识图谱（/api/v1/knowledge/package）",
        "found": True,
        "serial": serial,
        "tool": tool_ref,
        "processes": processes,
        "stations": stations,
        "points": points,
        "programs": programs,
        "parameters": parameters,
        "failureModes": failure_modes,
        "controls": controls,
        "paths": paths,
        "failureModeChains": failure_chains[:12],
        "stats": {"nodes": len(visited), "links": len(sub_links)},
    }, gaps


# ============================================================
# PFMEA 失效模式 / 原因库匹配
# ============================================================
_METRIC_TERMS: dict[str, tuple[str, ...]] = {
    "torque": ("扭矩", "终拧扭矩", "欠拧", "过拧", "滑牙", "标定", "摩擦"),
    "angle": ("角度", "终拧角度", "偏斜", "打滑", "假拧", "夹具", "程序"),
    "rundown": ("拧入角度", "旋入角", "旋入", "拧入", "角度", "螺纹", "假拧", "浮高", "套筒", "夹具"),
}
_RULE_TERMS: tuple[str, ...] = (
    "上限", "下限", "规格", "超差", "控制限", "趋势", "漂移", "标定",
    "程序", "打滑", "套筒", "夹具", "磨损", "滑牙", "欠拧", "过拧", "漏拧",
)


def _match_terms(metric: str, rule_code: str, rule_name: str) -> list[str]:
    terms: list[str] = []
    for term in _METRIC_TERMS.get(metric, ()):
        if term not in terms:
            terms.append(term)
    rule_text = f"{rule_code} {rule_name}".upper()
    if any(tok in rule_text for tok in ("HIGH", "上限", "高于", "超上限")):
        for term in ("上限", "超差", "过拧", "滑牙", "偏斜", "程序", "标定"):
            if term not in terms:
                terms.append(term)
    if any(tok in rule_text for tok in ("LOW", "下限", "低于", "欠")):
        for term in ("下限", "超差", "欠拧", "打滑", "假拧", "漏拧", "螺纹", "套筒"):
            if term not in terms:
                terms.append(term)
    if "SPC" in rule_text or "控制限" in rule_text or "趋势" in rule_text or "偏移" in rule_text:
        for term in ("控制限", "趋势", "漂移", "标定", "程序", "均值", "偏移", "磨损"):
            if term not in terms:
                terms.append(term)
    for term in _RULE_TERMS:
        if term in rule_text and term not in terms:
            terms.append(term)
    return terms[:12]


def _fmea_record(row: dict[str, Any], *, score: int, reasons: list[str]) -> dict[str, Any]:
    fm_id = _s(row.get("id") or row.get("fmId"))
    return {
        "fmId": fm_id,
        "process": _s(row.get("process") or row.get("processName")),
        "equipment": _s(row.get("equipment") or row.get("equipmentId")),
        "mode": _s(row.get("mode") or row.get("failureMode")),
        "cause": _s(row.get("cause") or row.get("failureCause")),
        "dim": _s(row.get("dim") or row.get("dimCategory")),
        "effect": _s(row.get("effect")),
        "effectTarget": _s(row.get("effectTarget")),
        "s": _int(row.get("s") if row.get("s") is not None else row.get("severityS"), 0),
        "o": _int(row.get("o") if row.get("o") is not None else row.get("occurrenceO"), 0),
        "d": _int(row.get("d") if row.get("d") is not None else row.get("detectionD"), 0),
        "rpn": _int(row.get("rpn"), 0),
        "detect": _s(row.get("detect") or row.get("detectMethod")),
        "control": _s(row.get("control") or row.get("controlMeasure")),
        "matchReasons": _dedupe(reasons, 6),
        "score": int(score),
    }


def _build_fmea_context(
    serial: str,
    anomaly: dict[str, Any],
    graph: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    gaps: list[str] = []
    try:
        rows = fmea_service.list_records()
    except Exception:  # noqa: BLE001 - FMEA 不可用时继续用图谱与规则
        logger.warning("读取 PFMEA 失败，降级为仅图谱上下文 | serial=%s", serial, exc_info=True)
        gaps.append("车门拧紧失效模式库 / 原因库读取失败")
        return {
            "available": False,
            "source": "车门拧紧失效模式库 / 原因库（PFMEA）",
            "total": 0,
            "matchedCount": 0,
            "records": [],
            "matchTerms": [],
        }, gaps
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        gaps.append("车门拧紧失效模式库 / 原因库为空")

    terms = _match_terms(
        anomaly.get("metric") or "",
        anomaly.get("ruleCode") or "",
        anomaly.get("ruleName") or "",
    )
    graph_fm_ids = {
        _s(fm.get("key") or fm.get("id"))
        for fm in (graph.get("failureModes") or [])
        if isinstance(fm, dict)
    }
    graph_fm_ids = {fid for fid in graph_fm_ids if fid}
    graph_processes = {
        _s(proc.get("name") or proc.get("key"))
        for proc in (graph.get("processes") or [])
        if isinstance(proc, dict)
    }
    graph_processes = {p for p in graph_processes if p}

    scored: list[tuple[int, list[str], dict[str, Any], bool]] = []
    for row in rows:
        fm_id = _s(row.get("id") or row.get("fmId"))
        if not fm_id:
            continue
        reasons: list[str] = []
        score = 0
        equipment = _s(row.get("equipment") or row.get("equipmentId"))
        direct = False
        if serial and equipment == serial:
            score += 50
            reasons.append(f"同枪号 {serial}")
            direct = True
        if fm_id in graph_fm_ids:
            score += 20
            reasons.append("知识图谱 AFFECTS 关联")
            direct = True
        process = _s(row.get("process") or row.get("processName"))
        if process and process in graph_processes:
            score += 10
            reasons.append(f"同工序 {process}")
        hay = " ".join(
            _s(row.get(k))
            for k in ("mode", "cause", "effect", "detect", "control")
        )
        hits = [term for term in terms if term and term in hay]
        if hits:
            score += min(30, 12 * len(hits))
            reasons.append(f"命中关键词：{'、'.join(hits[:4])}")
        if score > 0:
            scored.append((score, reasons, row, direct))

    def _order(item: tuple[int, list[str], dict[str, Any], bool]) -> tuple[int, int, str]:
        score, _, row, _ = item
        return (-score, -_int(row.get("rpn"), 0), _s(row.get("id") or row.get("fmId")))

    scored.sort(key=_order)
    direct_matches = [item for item in scored if item[3]]
    # 同枪号/图谱直连的失效模式优先；没有直连记录时才退回到跨设备关键词匹配
    selected = direct_matches[:8] if direct_matches else scored[:8]
    matched = [
        _fmea_record(row, score=score, reasons=reasons)
        for score, reasons, row, _ in selected
    ]
    if not matched:
        gaps.append(f"失效模式库/原因库未匹配到与 {serial} / {anomaly.get('ruleCode') or anomaly.get('ruleName')} 直接相关的记录")

    return {
        "available": True,
        "source": "车门拧紧失效模式库 / 原因库（PFMEA）",
        "total": len(rows),
        "matchedCount": len(matched),
        "records": matched,
        "matchTerms": terms,
    }, gaps


def _existing_cases(anomaly_id: str) -> list[dict[str, Any]]:
    if not anomaly_id:
        return []
    try:
        links = corr_service.links_for_anomaly(anomaly_id)
    except Exception:  # noqa: BLE001 - 关联只是辅助证据
        return []
    out: list[dict[str, Any]] = []
    for link in links[:5]:
        if _s(link.get("relation")) == "rejected":
            continue
        case = link.get("case") if isinstance(link.get("case"), dict) else {}
        out.append({
            "corrId": _s(link.get("corrId")),
            "caseId": _s(link.get("caseId")),
            "title": _s(case.get("title")),
            "summary": _s(case.get("summary")),
            "relation": _s(link.get("relation")),
            "reason": _s(link.get("reason")),
        })
    return out


# ============================================================
# 触发事实
# ============================================================
def _direction(rule_code: str, rule_name: str, peak: float | None, threshold: float | None) -> str:
    text = f"{rule_code} {rule_name}".upper()
    if "RHIGH" in text or "SPEC-HIGH" in text or "上限" in text or "高于" in text:
        return "高于上限"
    if "LOW" in text or "下限" in text or "低于" in text or "欠" in text:
        return "低于下限"
    if "R1" in text:
        return "超出 3σ 控制限"
    if peak is not None and threshold is not None:
        return "高于阈值" if peak >= threshold else "低于阈值"
    return rule_name or rule_code or "判异"


def _build_trigger(
    anomaly: dict[str, Any],
    graph: dict[str, Any],
) -> dict[str, Any]:
    serial = anomaly.get("serial") or ""
    metric = anomaly.get("metric") or ""
    meta = _metric_meta(metric)
    tool_snapshot = anomaly.get("tool") if isinstance(anomaly.get("tool"), dict) else {}
    graph_tool = graph.get("tool") if isinstance(graph.get("tool"), dict) else {}
    name = (
        _s(graph_tool.get("name"))
        or _s(tool_snapshot.get("toolName"))
        or _s(tool_snapshot.get("toolIdentifier"))
        or _s(tool_snapshot.get("primaryLabel"))
        or f"拧紧枪 {serial}"
    )
    device = {
        "serial": serial,
        "name": name,
        "model": _s(graph_tool.get("model") or tool_snapshot.get("model")),
        "maxTorque": graph_tool.get("maxTorque") if graph_tool.get("maxTorque") is not None else tool_snapshot.get("maxTorque"),
        "ip": _s(tool_snapshot.get("ip")),
        "unitName": _s(tool_snapshot.get("unitName")),
        "processes": graph.get("processes") or [],
        "stations": graph.get("stations") or [],
        "points": graph.get("points") or [],
        "programs": graph.get("programs") or [],
        "parameters": graph.get("parameters") or [],
    }
    time_info = {
        "startTs": anomaly.get("startTs"),
        "endTs": anomaly.get("endTs"),
        "windowStart": anomaly.get("windowStart"),
        "windowEnd": anomaly.get("windowEnd"),
        "detectedAt": anomaly.get("detectedAt"),
        "jobNos": anomaly.get("jobNos") or [],
    }
    peak = anomaly.get("peakValue")
    threshold = anomaly.get("threshold")
    unit = meta.get("unit") or ""
    rule_code = _s(anomaly.get("ruleCode"))
    rule_name = _s(anomaly.get("ruleName"))
    direction = _direction(rule_code, rule_name, peak, threshold)
    prefix = f"{rule_code} {rule_name}".strip()
    parts = [
        f"拧紧枪 {serial} 的{meta['label']}（{meta['unit']}）"
        + (f"在 {anomaly['startTs'] or '—'} 至 {anomaly['endTs'] or '—'} " if anomaly.get("startTs") or anomaly.get("endTs") else " ")
        + f"命中规则 {prefix or '—'}"
    ]
    if peak is not None:
        parts.append(f"，峰值 {peak}{(' ' + unit) if unit else ''}")
    if threshold is not None:
        parts.append(f"，阈值 {threshold}{(' ' + unit) if unit else ''}")
    if anomaly.get("pointCount"):
        parts.append(f"，共 {anomaly['pointCount']} 个判异点")
    if anomaly.get("jobNos"):
        parts.append(f"，涉及 Job {', '.join(anomaly['jobNos'][:6])}")
    description = "".join(parts) + "。"

    phenomenon = {
        "level": anomaly.get("level") or "",
        "ruleCode": anomaly.get("ruleCode") or "",
        "ruleName": anomaly.get("ruleName") or "",
        "metric": metric,
        "metricLabel": meta.get("label") or metric,
        "metricUnit": unit,
        "value": peak,
        "threshold": threshold,
        "direction": direction,
        "pointCount": anomaly.get("pointCount") or 0,
        "jobNos": anomaly.get("jobNos") or [],
        "description": description,
    }
    return {
        "device": device,
        "time": time_info,
        "phenomenon": phenomenon,
        "description": description,
    }


# ============================================================
# LLM 调用与结果清洗
# ============================================================
def _content_text(resp: Any) -> str:
    content = getattr(resp, "content", resp)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(_s(item.get("text") or item.get("content")))
            else:
                parts.append(_s(getattr(item, "text", "")))
        return "".join(parts)
    return _s(content)


def _invoke_llm(llm: Any, system: str, user: str) -> str:
    if hasattr(llm, "invoke"):
        from langchain_core.messages import HumanMessage, SystemMessage

        resp = llm.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        return _content_text(resp)
    if callable(llm):
        return _content_text(llm(system, user))
    raise RuntimeError("LLM 实例不可调用")


def _parse_json_object(text: str) -> dict[str, Any]:
    raw = _s(text)
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("响应中没有 JSON 对象")
    payload = json.loads(raw[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("响应顶层不是 JSON 对象")
    if "summary" not in payload and isinstance(payload.get("analysis"), dict):
        payload = payload["analysis"]
    return payload


def _confidence_label(score: int) -> str:
    if score >= 75:
        return "高"
    if score >= 50:
        return "中"
    return "低"


def _normalize_dim(value: Any, fallback: str = "") -> str:
    text = _s(value)
    return text if text in _VALID_DIMS else (fallback if fallback in _VALID_DIMS else "")


def _normalize_risk(value: Any, fallback: str = "中") -> str:
    text = _s(value)
    if text in _VALID_RISKS:
        return text
    low = text.lower()
    if low in ("high", "red", "危险", "严重"):
        return "高"
    if low in ("medium", "mid", "warning", "warning_level"):
        return "中"
    if low in ("low", "normal"):
        return "低"
    return fallback if fallback in _VALID_RISKS else "中"


def _score_int(value: Any, fallback: int = 60) -> int:
    n = _int(value, -1)
    if n < 0:
        return max(0, min(100, fallback))
    return max(0, min(100, n))


def _extract_fm_ids(*texts: Any) -> list[str]:
    found: list[str] = []
    for text in texts:
        for match in re.findall(r"\bFM-\d+\b", _s(text)):
            if match not in found:
                found.append(match)
    return found[:8]


def _risk_from_anomaly(anomaly: dict[str, Any], top: dict[str, Any] | None) -> str:
    level = _s(anomaly.get("level"))
    if level == "红灯":
        return "高"
    if top and _int(top.get("rpn"), 0) >= 200:
        return "高"
    if level in ("判异", "预警") or top:
        return "中"
    return "低"


def _fallback_analysis(
    anomaly: dict[str, Any],
    trigger: dict[str, Any],
    fmea_block: dict[str, Any],
    graph: dict[str, Any],
    base_gaps: list[str],
) -> dict[str, Any]:
    records = [r for r in (fmea_block.get("records") or []) if isinstance(r, dict)]
    top = records[0] if records else None
    metric_label = (trigger.get("phenomenon") or {}).get("metricLabel") or anomaly.get("metric") or ""
    rule_code = _s(anomaly.get("ruleCode"))
    rule_name = _s(anomaly.get("ruleName"))
    serial = _s(anomaly.get("serial"))

    if top:
        summary = f"初步判断与失效模式 {top['fmId']}「{top['mode']}」相关：{top['cause'] or top['mode']}。"
        title = top["mode"] or top["fmId"]
        cause = top["cause"] or top["mode"] or "暂无详细失效原因"
        dimension = _normalize_dim(top.get("dim"))
        confidence = 45
    else:
        summary = f"{serial} 的{metric_label}命中 {rule_code} {rule_name}，知识库暂无直接匹配失效模式，需现场复核。"
        title = f"{rule_code} {rule_name}".strip() or f"{metric_label}判异"
        cause = "暂无直接匹配的失效模式/失效原因，建议优先复核拧紧程序、规格限、枪标定及执行部件状态。"
        dimension = ""
        confidence = 20

    evidence = [trigger.get("description") or ""]
    evidence.extend((graph.get("paths") or [])[:3])
    if top:
        evidence.extend(top.get("matchReasons") or [])
        if top.get("control"):
            evidence.append(f"控制措施：{top['control']}")
    evidence = _dedupe(evidence, 8)

    mechanism_parts = [trigger.get("description") or ""]
    if top:
        mechanism_parts.append(
            f"知识库匹配失效模式 {top['fmId']}（{top['dim'] or '未分类'}，RPN {top['rpn']}）："
            f"失效模式为「{top['mode']}」，失效原因为「{top['cause'] or '—'}」。"
        )
        if top.get("detect"):
            mechanism_parts.append(f"探测方式：{top['detect']}。")
    else:
        mechanism_parts.append("当前知识库未匹配到直接失效模式，根因需现场确认。")
    mechanism = "".join(part for part in mechanism_parts if part)

    root_cause = {
        "title": title,
        "cause": cause,
        "mechanism": _clip(mechanism, 1600),
        "dimension": dimension,
        "confidence": confidence,
        "confidenceLabel": _confidence_label(confidence),
        "evidence": evidence,
    }

    causes: list[dict[str, Any]] = []
    for idx, record in enumerate(records[:3], start=1):
        causes.append({
            "rank": idx,
            "title": record.get("mode") or record.get("fmId") or "",
            "dimension": _normalize_dim(record.get("dim")),
            "cause": record.get("cause") or record.get("mode") or "",
            "confidence": max(20, confidence - (idx - 1) * 10),
            "evidence": _dedupe(record.get("matchReasons") or [], 6),
            "fmIds": [record["fmId"]] if record.get("fmId") else [],
        })
    if not causes:
        causes = [{
            "rank": 1,
            "title": root_cause["title"],
            "dimension": root_cause["dimension"],
            "cause": root_cause["cause"],
            "confidence": root_cause["confidence"],
            "evidence": root_cause["evidence"][:4],
            "fmIds": [],
        }]

    suggestions: list[dict[str, Any]] = []
    if top and top.get("control"):
        suggestions.append({
            "priority": "P0",
            "title": "执行已有 PFMEA 控制措施",
            "action": top["control"],
            "owner": "工艺 / 设备 / 质量",
            "timeline": "立即",
            "acceptance": "完成现场确认并留存验证记录",
            "rationale": f"来自失效模式 {top['fmId']} 的现行控制措施",
        })
    suggestions.extend([
        {
            "priority": "P0",
            "title": "复核拧紧程序与规格限",
            "action": "核对当前 Job 对应拧紧程序、规格上下限及程序切换记录，排除程序选错或限值配置异常。",
            "owner": "工艺 / 设备",
            "timeline": "立即",
            "acceptance": "程序与规格限核对记录一致",
            "rationale": "判异直接涉及程序限值与控制规则",
        },
        {
            "priority": "P1",
            "title": "检查枪标定与执行部件",
            "action": f"检查拧紧枪 {serial} 标定状态、套筒磨损、夹具定位与连接状态，必要时复检或隔离。",
            "owner": "设备 / 维保",
            "timeline": "24 小时内",
            "acceptance": "完成点检并确认标定有效",
            "rationale": "硬件、标定漂移与执行部件磨损是拧紧异常的常见来源",
        },
        {
            "priority": "P1",
            "title": "复核同批 Job 与首件/巡检记录",
            "action": "调取异常时段前后的 Job 结果、首件确认和巡检记录，确认影响范围与是否需要返修复检。",
            "owner": "质量 / 工艺",
            "timeline": "24 小时内",
            "acceptance": "形成影响范围与处置结论",
            "rationale": "确认单点判异是否扩展为批次/过程风险",
        },
    ])

    gaps = _dedupe(list(base_gaps) + ["当前结论为规则/知识库兜底，未使用大模型生成"], 12)
    return {
        "source": "fallback",
        "summary": summary,
        "description": trigger.get("description") or "",
        "rootCause": root_cause,
        "causes": causes,
        "suggestions": suggestions,
        "impact": (top.get("effect") if top and top.get("effect") else "可能影响拧紧连接质量，需结合现场检查进一步确认。"),
        "riskLevel": _risk_from_anomaly(anomaly, top),
        "dataGaps": gaps,
    }


def _normalize_causes(raw: Any, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    if not items:
        return fallback
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items[:6], start=1):
        if isinstance(item, str):
            item = {"cause": item}
        if not isinstance(item, dict):
            continue
        title = _clip(item.get("title") or item.get("cause") or "", 300)
        cause = _clip(item.get("cause") or item.get("description") or title, 1200)
        if not title and not cause:
            continue
        confidence = _score_int(item.get("confidence"), 50)
        fm_ids = _string_list(item.get("fmIds") or item.get("fm_ids") or item.get("fmId"), max_items=6, max_len=40)
        if not fm_ids:
            fm_ids = _extract_fm_ids(title, cause, item.get("evidence"))
        out.append({
            "rank": _int(item.get("rank"), idx) or idx,
            "title": title or cause[:80],
            "dimension": _normalize_dim(item.get("dimension") or item.get("dim")),
            "cause": cause or title,
            "confidence": confidence,
            "evidence": _string_list(item.get("evidence") or item.get("basis"), max_items=8, max_len=400),
            "fmIds": fm_ids,
        })
        if len(out) >= 5:
            break
    return out or fallback


def _normalize_suggestions(raw: Any, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    if not items:
        return fallback
    out: list[dict[str, Any]] = []
    for item in items[:6]:
        if isinstance(item, str):
            item = {"action": item}
        if not isinstance(item, dict):
            continue
        action = _clip(item.get("action") or item.get("measure") or item.get("description") or "", 1200)
        title = _clip(item.get("title") or "", 200)
        if not action and not title:
            continue
        priority = _s(item.get("priority") or item.get("level")).upper()
        if priority not in ("P0", "P1", "P2"):
            priority = "P1"
        out.append({
            "priority": priority,
            "title": title or action[:80],
            "action": action or title,
            "owner": _clip(item.get("owner") or item.get("responsible") or "", 120),
            "timeline": _clip(item.get("timeline") or item.get("due") or item.get("deadline") or "", 120),
            "acceptance": _clip(item.get("acceptance") or item.get("acceptanceCriteria") or item.get("verification") or "", 500),
            "rationale": _clip(item.get("rationale") or item.get("basis") or "", 500),
        })
        if len(out) >= 5:
            break
    return out or fallback


def _normalize_analysis(
    raw: dict[str, Any],
    *,
    anomaly: dict[str, Any],
    trigger: dict[str, Any],
    fmea_block: dict[str, Any],
    graph: dict[str, Any],
    base_gaps: list[str],
) -> dict[str, Any]:
    fallback = _fallback_analysis(anomaly, trigger, fmea_block, graph, base_gaps)
    raw = raw if isinstance(raw, dict) else {}

    summary = _clip(raw.get("summary") or fallback["summary"], 600)
    description = _clip(raw.get("description") or fallback["description"], 2000)

    root_raw = raw.get("rootCause") or raw.get("root_cause") or {}
    if isinstance(root_raw, str):
        root_raw = {"cause": root_raw}
    if not isinstance(root_raw, dict):
        root_raw = {}
    root_fb = fallback["rootCause"]
    confidence = _score_int(root_raw.get("confidence"), root_fb["confidence"])
    root_cause = {
        "title": _clip(root_raw.get("title") or root_raw.get("headline") or root_fb["title"], 300),
        "cause": _clip(root_raw.get("cause") or root_raw.get("triggerCause") or root_raw.get("reason") or root_fb["cause"], 1400),
        "mechanism": _clip(root_raw.get("mechanism") or root_fb["mechanism"], 1600),
        "dimension": _normalize_dim(root_raw.get("dimension") or root_raw.get("dim"), root_fb["dimension"]),
        "confidence": confidence,
        "confidenceLabel": _clip(root_raw.get("confidenceLabel") or _confidence_label(confidence), 20),
        "evidence": _string_list(root_raw.get("evidence") or root_raw.get("basis"), max_items=10, max_len=500) or root_fb["evidence"],
    }

    causes = _normalize_causes(raw.get("causes"), fallback["causes"])
    suggestions = _normalize_suggestions(raw.get("suggestions"), fallback["suggestions"])
    raw_gaps = _string_list(raw.get("dataGaps") or raw.get("data_gaps"), max_items=10, max_len=500)
    gaps = _dedupe(list(base_gaps) + raw_gaps, 12)

    return {
        "source": "llm",
        "summary": summary,
        "description": description,
        "rootCause": root_cause,
        "causes": causes,
        "suggestions": suggestions,
        "impact": _clip(raw.get("impact") or fallback["impact"], 1000),
        "riskLevel": _normalize_risk(raw.get("riskLevel") or raw.get("risk_level"), fallback["riskLevel"]),
        "dataGaps": gaps,
    }


# ============================================================
# 对外入口
# ============================================================
def resolve_anomaly(payload: dict[str, Any]) -> dict[str, Any]:
    """只读解析拧紧判异（已落库行或请求快照），供队列/worker 复用。"""
    return _resolve_anomaly(payload if isinstance(payload, dict) else {})


def analyze(payload: dict[str, Any], llm: Any = None) -> dict[str, Any]:
    """结合知识图谱与 PFMEA 生成一条拧紧判异的结构化根因分析。

    Args:
        payload: 判异快照或 ``{"anomalyId": ...}``。
        llm: 可选注入的 LLM（测试用）；缺省使用 ``core.llm_runtime.get_llm()``。
    """
    started = time.perf_counter()
    anomaly = resolve_anomaly(payload)
    serial = anomaly["serial"]

    graph, graph_gaps = _build_graph_context(serial)
    fmea_block, fmea_gaps = _build_fmea_context(serial, anomaly, graph)
    base_gaps = _dedupe(list(graph_gaps) + list(fmea_gaps), 12)
    existing_cases = _existing_cases(anomaly.get("anomalyId") or "")
    trigger = _build_trigger(anomaly, graph)

    context = {
        "anomaly": anomaly,
        "trigger": trigger,
        "knowledgeGraph": graph,
        "failureModeLibrary": fmea_block,
        "existingCases": existing_cases,
        "dataGaps": base_gaps,
    }

    model_name = ""
    try:
        from core import llm_runtime

        model_name = _s(getattr(llm_runtime, "LLM_MODEL", ""))
    except Exception:  # noqa: BLE001
        model_name = ""

    llm_status = "ok"
    llm_error: str | None = None
    analysis: dict[str, Any]
    try:
        active_llm = llm
        if active_llm is None:
            if not model_name:
                from core import llm_runtime

                model_name = _s(getattr(llm_runtime, "LLM_MODEL", ""))
            # 后台根因分析使用短超时、无客户端重试的专用实例：大模型网关
            # 慢/不可达时尽快进入兜底，不等主会话 120s×3 的长尾。
            rca_getter = getattr(llm_runtime, "get_rca_llm", None)
            active_llm = rca_getter() if callable(rca_getter) else llm_runtime.get_llm()
        user_prompt = prompt_mod.build_user_prompt(context)
        raw_text = _invoke_llm(active_llm, prompt_mod.SYSTEM_PROMPT, user_prompt)
        try:
            parsed = _parse_json_object(raw_text)
        except Exception as exc:  # noqa: BLE001 - 一次修复重试
            repair_user = (
                user_prompt
                + "\n\n"
                + prompt_mod.REPAIR_PROMPT.format(error=str(exc))
                + "\n上一轮输出：\n"
                + _s(raw_text)[:6000]
            )
            repaired = _invoke_llm(active_llm, prompt_mod.SYSTEM_PROMPT, repair_user)
            parsed = _parse_json_object(repaired)
        analysis = _normalize_analysis(
            parsed,
            anomaly=anomaly,
            trigger=trigger,
            fmea_block=fmea_block,
            graph=graph,
            base_gaps=base_gaps,
        )
    except Exception as exc:  # noqa: BLE001 - LLM 失败时给出确定性兜底
        logger.warning(
            "拧紧判异根因分析 LLM 调用失败，使用兜底结论 | serial=%s anomaly_id=%s err=%s",
            serial, anomaly.get("anomalyId"), _safe_error(exc),
        )
        llm_status = "fallback"
        llm_error = _safe_error(exc)
        analysis = _fallback_analysis(anomaly, trigger, fmea_block, graph, base_gaps)
        analysis["source"] = "fallback"

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "anomaly": anomaly,
        "trigger": trigger,
        "evidence": {
            "graph": graph,
            "fmea": fmea_block,
            "existingCases": existing_cases,
            "dataGaps": base_gaps,
        },
        "analysis": analysis,
        "llmStatus": llm_status,
        "llmError": llm_error,
        "model": model_name,
        "generatedAt": fmt_time(now()),
        "durationMs": duration_ms,
    }
