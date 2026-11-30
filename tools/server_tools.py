# -*- coding: utf-8 -*-
"""tools.server_tools — Agent 可调用的业务工具集（本项目唯一合法的分析写入口）。

设计原则
--------
1. **薄包装**：每个工具都只是对既有服务层函数的一层「参数归一 + JSON 序列化」，
   不重新实现取数或统计。取数 → :mod:`core.ts_source`；统计 → :mod:`core.samples` +
   ``skills/**``；能力/控制限 → :mod:`quality_control.*`；规范限 → :mod:`quality_control.quality_repo`。
2. **不抛异常**：工具异常一律转成 ``{"success": false, "status": "...", "error": ...}``
   的 JSON 返回，让 Agent 能读到错误并自行纠正，而不是让整条 SSE 流崩成 500。
   唯一例外是参数严重缺失时的 ``ValueError``（LangChain 会包成 ToolMessage，
   Agent 同样能读到）。
3. **口径如实**：服务层返回的 ``status`` / ``caveats`` / ``confidence`` / ``guard``
   原样透传，工具层**不做**任何"看起来更好"的修饰。
4. **可追溯**：返回体统一带 ``tool`` / ``device`` / ``param`` / ``range``，
   便于 SSE ``tool_end`` 事件与报告归档时回溯。

与 deepagent_plc 版本的差异
---------------------------
源项目有 12 个工具，其中 5 个用 ``interrupt`` 做人工确认（HITL）。本项目**没有 HITL**、
没有写业务库的需求，因此：
* 删除 ``run_aps_stage`` / ``delete_influxdb_bucket`` / ``mysql_delete_data`` /
  ``mysql_write_data`` / ``influxdb_delete_data`` / ``influxdb_write_data`` /
  ``send_alert_notification`` / ``run_company_analysis`` / ``run_aps_stage``；
* 新增 ``ts_aggregate`` / ``ts_stats`` / ``capability_index`` / ``capability_all`` /
  ``spc_control_limits`` / ``spc_chart_data`` / ``spec_limits_upsert`` /
  ``describe_point`` / ``finalize_report``。
"""
from __future__ import annotations

import html
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from langchain_core.tools import tool

from core.paths import OUTPUT_DIR, PROJECT_ROOT

logger = logging.getLogger("changcheng_agent")

#: 单个工具返回给模型的文本上限（防爆上下文）
_MAX_JSON_CHARS = 60_000
#: 明细预览条数上限（完整数据由 CSV 落盘承载）
_PREVIEW_ROWS = 30


# ---------------------------------------------------------------------------
# 公共辅助
# ---------------------------------------------------------------------------
def _norm(v: Any) -> Optional[str]:
    """空串 / 纯空白 / ``"none"`` / ``"null"`` 一律视为 None。"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("none", "null", "undefined", "nan"):
        return None
    return s


def _split_params(params: Any) -> Optional[List[str]]:
    """把 ``"A,B"`` / ``["A","B"]`` / ``None`` 统一成 ``List[str] | None``。"""
    if params is None:
        return None
    if isinstance(params, (list, tuple, set)):
        items = [str(p).strip() for p in params]
    else:
        items = [p.strip() for p in str(params).replace("，", ",").split(",")]
    out = [p for p in items if p]
    return out or None


def _dumps(payload: Dict[str, Any]) -> str:
    """JSON 序列化（截断超长字段，保证不撑爆上下文）。"""
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= _MAX_JSON_CHARS:
        return text
    trimmed = dict(payload)
    if isinstance(trimmed.get("records"), list):
        trimmed["records"] = trimmed["records"][:_PREVIEW_ROWS]
        trimmed["records_truncated"] = True
    for key in ("data", "items", "points", "rows"):
        if isinstance(trimmed.get(key), list) and len(trimmed[key]) > 200:
            trimmed[key] = trimmed[key][:200]
            trimmed[f"{key}_truncated"] = True
    text = json.dumps(trimmed, ensure_ascii=False, default=str)
    if len(text) > _MAX_JSON_CHARS:
        text = text[:_MAX_JSON_CHARS] + '..."}'
    return text


def _range_label(start: Optional[str], stop: Optional[str]) -> Dict[str, Any]:
    return {"start": start, "stop": stop,
            "note": "空表示使用库内全量范围（不同点位范围可能不同）"}


def _fail(tool_name: str, exc: BaseException, **extra: Any) -> str:
    """把异常转成结构化失败返回。"""
    status = getattr(exc, "status", None)
    logger.warning("[%s] 失败 | %s: %s", tool_name, type(exc).__name__, exc)
    return _dumps({
        "success": False,
        "tool": tool_name,
        "status": "error",
        "error": f"{type(exc).__name__}: {exc}",
        "http_status": status,
        **extra,
    })


# ---------------------------------------------------------------------------
# 1. ts_query —— 按时间范围取原始读数
# ---------------------------------------------------------------------------
@tool
def ts_query(device: str, params: str = "", start: str = "", stop: str = "",
             limit: int = 3000) -> str:
    """按时间范围查询某台设备的原始时序读数。

    用于「库里到底有多少条」「把某段读数取出来看看」这类明细需求。
    只做取数，不做任何统计。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``；也接受「压铸机」等别名。
        params: 逗号分隔的点位码，如 ``"PW_T_CYC,PW_T_CYC2"``。
            留空 = 该设备全部点位。
        start: 起始时间。可用 ``2026-08-01T08:00:00+08:00``、``2026-08-01 08:00:00``、
            ``-24h``；留空 = 库内最早。
        stop: 结束时间，写法同 ``start``；留空 = 库内最晚。
        limit: **每个点位**的条数上限，默认 3000。注意不是总数上限。

    Returns:
        JSON 字符串：``{success, tool, device, device_pk, range, count, per_series,
        capped, truncated_params, empty_params, limit_scope, records[前30条],
        records_truncated}``。
    """
    from core import ts_source

    d, p = _norm(device), _split_params(params)
    s, e = _norm(start), _norm(stop)
    try:
        out = ts_source.data(d, p, s, e, limit=max(1, int(limit or 3000)))
    except Exception as exc:  # noqa: BLE001
        return _fail("ts_query", exc, device=d, params=p,
                     range=_range_label(s, e))
    records = out.get("records") or []
    return _dumps({
        "success": True,
        "tool": "ts_query",
        "device": out.get("device_id"),
        "device_name": out.get("device_name"),
        "params": p,
        "range": {"start": out.get("start"), "stop": out.get("stop")},
        "count": out.get("count"),
        "per_series": out.get("per_series"),
        "capped": out.get("capped"),
        "truncated_params": out.get("truncated_params"),
        "empty_params": out.get("empty_params") or [],
        "limit_scope": "per_param",
        "limit": limit,
        "records": records[:_PREVIEW_ROWS],
        "records_truncated": len(records) > _PREVIEW_ROWS,
        "total_records": len(records),
    })


# ---------------------------------------------------------------------------
# 2. ts_aggregate —— 窗口聚合
# ---------------------------------------------------------------------------
@tool
def ts_aggregate(device: str, window: str = "5m", fn: str = "mean",
                 params: str = "", start: str = "", stop: str = "") -> str:
    """按时间窗口聚合某台设备的时序数据（趋势 / 降采样）。

    字符串型、布尔型的点位无法聚合，会被单独丢弃并在 ``failed_params`` 里报告，
    不会连累其它点位。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        window: 窗口长度，形如 ``1m`` / ``5m`` / ``15m`` / ``1h`` / ``1d``。
        fn: 聚合函数，可选 ``mean`` / ``max`` / ``min`` / ``sum`` / ``count`` /
            ``std`` / ``first`` / ``last`` / ``median``。
        params: 逗号分隔的点位码；留空 = 全部点位。
        start / stop: 时间范围，留空 = 全量。

    Returns:
        JSON 字符串：``{success, tool, device, window, fn, count, records,
        failed_params, empty_params, degraded_params}``。
    """
    from core import ts_source

    d, p = _norm(device), _split_params(params)
    s, e = _norm(start), _norm(stop)
    try:
        out = ts_source.aggregate(d, start=s, stop=e,
                                  window=_norm(window) or "5m",
                                  fn=_norm(fn) or "mean", params=p)
    except Exception as exc:  # noqa: BLE001
        return _fail("ts_aggregate", exc, device=d, window=window, fn=fn,
                     params=p, range=_range_label(s, e))
    records = out.get("records") or []
    return _dumps({
        "success": True,
        "tool": "ts_aggregate",
        "device": out.get("device_id"),
        "device_name": out.get("device_name"),
        "window": out.get("window"),
        "fn": out.get("fn"),
        "range": {"start": out.get("start"), "stop": out.get("stop")},
        "count": out.get("count"),
        "failed_params": out.get("failed_params") or [],
        "empty_params": out.get("empty_params") or [],
        "degraded_params": out.get("degraded_params") or [],
        "records": records[:_PREVIEW_ROWS],
        "records_truncated": len(records) > _PREVIEW_ROWS,
        "total_records": len(records),
    })


# ---------------------------------------------------------------------------
# 3. ts_stats —— 描述统计 + 数据守卫
# ---------------------------------------------------------------------------
@tool
def ts_stats(device: str, params: str = "", start: str = "",
             stop: str = "") -> str:
    """计算某台设备若干点位的描述统计，并给出数据守卫结论。

    统计口径全部来自技能层 ``cc_stats``：count / min / max / mean / std / cv /
    p50 / p95 / distinct，外加 ``guard`` 判定（区分「没有波动」与「数据本身无效」）。

    返回里的两个计数含义不同，**不要混用、也不要自己累加**：
      * ``count``：本次参与统计的**点位个数**；
      * ``total_rows``：这些点位的**原始读数总条数**（已由工具算好）。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        params: 逗号分隔的点位码；留空 = 该设备全部点位。
        start / stop: 时间范围，留空 = 全量。

    Returns:
        JSON 字符串：``{success, tool, device, count, total_rows,
        stats: {点位: {...}}, guard_summary}``。
    """
    from core import ts_source

    d, p = _norm(device), _split_params(params)
    s, e = _norm(start), _norm(stop)
    try:
        out = ts_source.stats(d, start=s, stop=e, params=p, include_guard=True)
    except Exception as exc:  # noqa: BLE001
        return _fail("ts_stats", exc, device=d, params=p,
                     range=_range_label(s, e))

    stats_map = out.get("stats") or {}
    guards: Dict[str, str] = {}
    total_rows = 0
    if isinstance(stats_map, dict):
        for key, val in stats_map.items():
            if not isinstance(val, dict):
                continue
            try:
                total_rows += int(val.get("count") or 0)
            except (TypeError, ValueError):
                pass
            g = val.get("guard")
            if isinstance(g, dict):
                # 字典守卫判决：skip=True 表示该点位不可用于统计
                code = g.get("code") or ("skipped" if g.get("skip") else "usable")
                guards[key] = str(code)
            elif g:
                guards[key] = str(g)
    summary: Dict[str, int] = {}
    for verdict in guards.values():
        summary[verdict] = summary.get(verdict, 0) + 1
    return _dumps({
        "success": True,
        "tool": "ts_stats",
        "device": out.get("device_id"),
        "device_name": out.get("device_name"),
        "range": {"start": out.get("start"), "stop": out.get("stop")},
        "count": out.get("count"),
        "count_note": "count = 参与统计的点位个数；原始读数总条数见 total_rows",
        "total_rows": total_rows,
        "stats": stats_map,
        "guard_summary": summary,
        "empty_params": out.get("empty_params") or [],
        "note": out.get("note"),
    })


# ---------------------------------------------------------------------------
# 4. describe_point —— 点位档案
# ---------------------------------------------------------------------------
@tool
def describe_point(device: str, param: str) -> str:
    """查询单个点位（paramCode）的完整档案。

    任何统计之前都应该先调一次：确认 ``usableForStatistics``、规范限是否有值、
    采样口径与守卫结论。本场景 78 个点位里只有 22 个可测。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        param: 点位码，如 ``PW_T_CYC``。

    Returns:
        JSON 字符串：``{success, tool, device, param, meta: {...},
        describe: {...}, spec: {lsl,usl,target,has_spec,source,note}}``。
    """
    from core import samples, ts_source

    d, p = _norm(device), _norm(param)
    if not d or not p:
        return _dumps({"success": False, "tool": "describe_point",
                       "status": "bad_argument",
                       "error": "device 与 param 都必填"})
    payload: Dict[str, Any] = {"success": True, "tool": "describe_point",
                               "device": d, "param": p}
    try:
        payload["meta"] = ts_source.point_meta(d, p)
    except Exception as exc:  # noqa: BLE001
        return _fail("describe_point", exc, device=d, param=p)
    try:
        payload["describe"] = samples.describe(d, p)
    except Exception as exc:  # noqa: BLE001
        payload["describe"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        from core.skill_bridge import cc_specs
        payload["spec"] = cc_specs.resolve(d, p)
    except Exception as exc:  # noqa: BLE001
        payload["spec"] = {"error": f"{type(exc).__name__}: {exc}"}
    return _dumps(payload)


# ---------------------------------------------------------------------------
# 5. capability_index —— 单点位过程能力
# ---------------------------------------------------------------------------
@tool
def capability_index(device: str, param: str, index_type: str = "CPK",
                     start: str = "", stop: str = "") -> str:
    """计算单个点位的过程能力指数（Cp / Cpk 或 Cm / Cmk）并落库。

    重要：规范限以 ``conf/cc_spec_limits.json`` 为准，不要假设“全部为空”。
    配置里可能已有派生/试运行限（``sourceType=derived``、``requiresReview=true``、
    ``limitClass=provisional``）。缺可用限时返回 ``status="spec_missing"`` 且指数为
    ``null``——这是正确行为，不要用实测分布反推规范限再宣布合格；派生限只能报
    “算术结果（试运行限，不可用于合格判定）”。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        param: 点位码，如 ``PW_T_CYC``。
        index_type: ``CPK``（量产能力）或 ``CMK``（设备能力）。
        start / stop: 时间范围，留空 = 全量。

    Returns:
        JSON 字符串，含 ``status`` / ``cp_value`` / ``cpk_value`` / ``pp_value`` /
        ``ppk_value`` / ``cpm_value`` / ``grade`` / ``capability_level`` /
        ``confidence`` / ``caveats`` / ``checks`` / ``guard`` / ``note`` /
        ``sample_size`` / ``spec``。
        **注意字段名是 ``cpk_value`` 而不是 ``cpk``。**
    """
    from quality_control.capability_calculator import calculate_capability_index

    d, p = _norm(device), _norm(param)
    if not d or not p:
        return _dumps({"success": False, "tool": "capability_index",
                       "status": "bad_argument",
                       "error": "device 与 param 都必填"})
    s, e = _norm(start), _norm(stop)
    t0 = time.time()
    try:
        out = calculate_capability_index(
            d, p, index_type=(_norm(index_type) or "CPK").upper(),
            start=s, stop=e, source="subagent", persist=True,
        )
    except Exception as exc:  # noqa: BLE001
        return _fail("capability_index", exc, device=d, param=p,
                     range=_range_label(s, e))
    out = dict(out or {})
    out.setdefault("success", bool(out.get("calculated_ok")))
    out["tool"] = "capability_index"
    out["elapsed_sec"] = round(time.time() - t0, 3)
    return _dumps(out)


# ---------------------------------------------------------------------------
# 6. capability_all —— 批量能力指数
# ---------------------------------------------------------------------------
@tool
def capability_all(device: str = "", index_type: str = "CPK") -> str:
    """对**已配置规范限**的点位批量计算过程能力指数。

    本工具只统计 ``conf/cc_spec_limits.json`` 里已配置且启用的点位；
    可能包含派生/试运行限（``sourceType=derived``、``requiresReview=true``），
    这类结果只能按“算术结果（试运行限，不可用于合格判定）”解释。
    若返回 ``total=0``，才表示当前没有任何点位配置过规范限。

    Args:
        device: 限定设备号；留空 = 全部设备。
        index_type: ``CPK`` 或 ``CMK``。

    Returns:
        JSON 字符串：``{success, tool, total, ok, spec_missing, insufficient,
        not_analyzable, error, items, elapsed_sec}``。
    """
    from quality_control.capability_calculator import batch_calculate

    d = _norm(device)
    try:
        out = batch_calculate(device_id=d,
                              index_type=(_norm(index_type) or "CPK").upper(),
                              source="subagent", persist=True, limit=200)
    except Exception as exc:  # noqa: BLE001
        return _fail("capability_all", exc, device=d)
    out = dict(out or {})
    out["success"] = True
    out["tool"] = "capability_all"
    if not out.get("total"):
        out["hint"] = (
            "total=0 表示**当前没有任何点位在 conf/cc_spec_limits.json 里配置过"
            "启用的规范限**，不是没有点位。此时应回答「无法给出能力结论」并说明"
            "补救方式（用 spec_limits_upsert 录入规范限），不要把它解释成"
            "「全部合格」或「数据缺失」。"
        )
    return _dumps(out)


# ---------------------------------------------------------------------------
# 7. spc_control_limits —— 控制限 + 判异
# ---------------------------------------------------------------------------
@tool
def spc_control_limits(device: str, param: str, chart_type: str = "",
                       k: float = 0, start: str = "", stop: str = "") -> str:
    """计算某点位的控制限（CL/UCL/LCL）与判异结果。

    自动在 I-MR / 稳健图 / 残差图之间选口径并给出理由；同时返回自相关体检
    （``autocorr1`` / ``autocorr_warn`` / 可能的 ``autocorr_note``）。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        param: 点位码，如 ``PW_T_CYC``。
        chart_type: ``individual``（默认，自动选型）或 ``xbar-r``；留空用默认。
        k: 控制限倍数；留空或 0 = 取 ``conf/cc_thresholds.json`` 的默认值。
        start / stop: 时间范围，留空 = 全量。

    Returns:
        JSON 字符串：``{success, tool, status, chart_type, label, cl, ucl, lcl,
        sigma, autocorr1, autocorr_warn, violations, violation_count, note}``。
    """
    from quality_control.spc_calculator import calculate_control_limits

    d, p = _norm(device), _norm(param)
    if not d or not p:
        return _dumps({"success": False, "tool": "spc_control_limits",
                       "status": "bad_argument",
                       "error": "device 与 param 都必填"})
    try:
        out = calculate_control_limits(
            d, p, start=_norm(start), stop=_norm(stop),
            chart_type=_norm(chart_type), k=(float(k) if k else None),
            with_violations=True,
        )
    except Exception as exc:  # noqa: BLE001
        return _fail("spc_control_limits", exc, device=d, param=p)
    out = dict(out or {})
    viol = out.get("violations") or []
    out["success"] = out.get("status") == "ok"
    out["tool"] = "spc_control_limits"
    out["violation_count"] = len(viol)
    out["violations"] = viol[:_PREVIEW_ROWS]
    return _dumps(out)


# ---------------------------------------------------------------------------
# 8. spc_chart_data —— 控制线 + 汇总（不含判异明细）
# ---------------------------------------------------------------------------
@tool
def spc_chart_data(device: str, param: str, chart_type: str = "",
                   k: float = 0, start: str = "", stop: str = "") -> str:
    """取某点位的控制线与汇总数据（不含判异明细，给图表用）。

    与 ``spc_control_limits`` 的区别：返回体更小，适合前端画控制图。
    需要"哪些点超限"时用 ``spc_control_limits``。

    Args:
        device: 设备号。
        param: 点位码。
        chart_type: ``individual`` 或 ``xbar-r``；留空用默认。
        k: 控制限倍数；留空或 0 = 用配置默认值。
        start / stop: 时间范围。

    Returns:
        JSON 字符串：``{success, tool, status, cl, ucl, lcl, sigma, points, note}``。
    """
    from quality_control.spc_calculator import calculate_chart_data

    d, p = _norm(device), _norm(param)
    if not d or not p:
        return _dumps({"success": False, "tool": "spc_chart_data",
                       "status": "bad_argument",
                       "error": "device 与 param 都必填"})
    try:
        out = calculate_chart_data(
            d, p, start=_norm(start), stop=_norm(stop),
            chart_type=_norm(chart_type), k=(float(k) if k else None),
        )
    except Exception as exc:  # noqa: BLE001
        return _fail("spc_chart_data", exc, device=d, param=p)
    out = dict(out or {})
    out["success"] = out.get("status") == "ok"
    out["tool"] = "spc_chart_data"
    pts = out.get("points") or []
    if len(pts) > 200:
        out["points"] = pts[:200]
        out["points_truncated"] = True
    return _dumps(out)


# ---------------------------------------------------------------------------
# 9. spec_limits_upsert —— 规范限录入（唯一合法写入口）
# ---------------------------------------------------------------------------
@tool
def spec_limits_upsert(device: str, param: str, lsl: float = 0, usl: float = 0,
                       target: float = 0, unit: str = "",
                       remark: str = "") -> str:
    """录入或更新某个点位的规范限（LSL / USL / Target）。**这是唯一的规范限写入口。**

    只在用户**明确给出限值**时调用。绝对不要自己推算一个值填进来。
    ``lsl`` 与 ``usl`` 至少要有一个大于 0（本项目约定 0 表示"未提供"）；
    两者都给时必须 ``usl > lsl``。

    Args:
        device: 设备号，如 ``SP-YZ-JQ0443``。
        param: 点位码，如 ``PW_T_CYC``。
        lsl: 规格下限。0 = 不提供。
        usl: 规格上限。0 = 不提供。
        target: 目标值。0 = 不提供。
        unit: 单位（可选）。
        remark: 备注，例如工艺文件号或确认人。

    Returns:
        JSON 字符串：``{success, tool, created, key, spec}``。
    """
    from quality_control import quality_repo

    d, p = _norm(device), _norm(param)
    if not d or not p:
        return _dumps({"success": False, "tool": "spec_limits_upsert",
                       "status": "bad_argument",
                       "error": "device 与 param 都必填"})

    payload: Dict[str, Any] = {}
    low = float(lsl) if lsl else None
    high = float(usl) if usl else None
    tgt = float(target) if target else None
    if low is None and high is None:
        return _dumps({
            "success": False, "tool": "spec_limits_upsert",
            "status": "bad_argument",
            "error": "lsl 与 usl 至少要提供一个（0 视为未提供）；"
                     "两者都空等于没有规范限",
        })
    if low is not None and high is not None and high <= low:
        return _dumps({
            "success": False, "tool": "spec_limits_upsert",
            "status": "bad_argument",
            "error": f"usl({high}) 必须大于 lsl({low})",
        })

    payload["lsl"] = low
    payload["usl"] = high
    if tgt is not None:
        payload["target"] = tgt
    if _norm(unit):
        payload["unit"] = _norm(unit)
    if _norm(remark):
        payload["remark"] = _norm(remark)
    payload["sourceType"] = "manual"
    payload["requiresReview"] = True

    exists = quality_repo.get_specification(d, p) is not None
    payload["updatedBy"] = "agent"
    try:
        if exists:
            out = quality_repo.update_specification(d, p, payload)
        else:
            out = quality_repo.create_specification(
                {**payload, "device_id": d, "metric_field": p})
    except Exception as exc:  # noqa: BLE001
        return _fail("spec_limits_upsert", exc, device=d, param=p)
    result = dict(out or {})
    result["tool"] = "spec_limits_upsert"
    result.setdefault("created", not exists)
    result.setdefault("device", d)
    result.setdefault("param", p)
    if result.get("success"):
        result["next_step"] = (
            "规范限已写入 conf/cc_spec_limits.json，现在可以重新调用 "
            "capability_index 计算 Cp/Cpk；注意仍需检查 caveats 与 confidence。")
    return _dumps(result)


# ---------------------------------------------------------------------------
# 10. finalize_report —— 报告落盘 + HTML / PDF 转换
# ---------------------------------------------------------------------------
def _md_to_html(md_text: str, title: str) -> str:
    """Markdown → 自包含 HTML（markdown2 可用时用它，否则退化为 ``<pre>``）。

    **自包含**是关键：样式全部内联，HTML 单文件即可正确展示，也才能直接交给
    weasyprint 渲染成 PDF（外部 CSS 会让 PDF 丢样式）。
    """
    # 标题来自模型写的 Markdown 首行，必须转义后进 <title>，否则一个 `</title>`
    # 就能把整个文档结构撕开。
    safe_title = html.escape(title or "", quote=False)
    body: str
    try:
        import markdown2  # type: ignore
        body = markdown2.markdown(
            md_text,
            extras=["tables", "fenced-code-blocks", "break-on-newline",
                    "cuddled-lists", "strike"],
        )
    except Exception:  # noqa: BLE001 —— 无 markdown2 时退化为纯文本
        # 不要在这里 `import html`：那会把 html 变成整个函数的局部名，
        # 上面的 html.escape(...) 就会 UnboundLocalError。模块顶部已导入。
        body = f"<pre>{html.escape(md_text)}</pre>"
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{safe_title}</title>\n"
        "<style>body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',"
        "'Noto Sans CJK SC',sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;"
        "line-height:1.7;color:#1f2937}"
        "table{border-collapse:collapse;margin:1rem 0;width:100%}"
        "th,td{border:1px solid #d1d5db;padding:.4rem .6rem;text-align:left}"
        "th{background:#f3f4f6}"
        "code{background:#f3f4f6;padding:.1rem .3rem;border-radius:3px}"
        "pre{background:#f8fafc;border:1px solid #e5e7eb;padding:.8rem;"
        "overflow:auto;border-radius:6px}"
        "blockquote{border-left:4px solid #93c5fd;margin:1rem 0;"
        "padding:.2rem 1rem;color:#4b5563;background:#eff6ff}"
        "h1,h2{border-bottom:1px solid #e5e7eb;padding-bottom:.3rem}</style>"
        f"</head><body>\n{body}\n</body></html>\n"
    )


@tool
def finalize_report(md_path: str, title: str = "") -> str:
    """把已写好的 Markdown 报告转成可下载文件（HTML，有渲染器时再转 PDF），返回访问路径。

    用法：先用文件工具把报告写到 ``/log/output/<thread_id>/xxx.md``，
    再调用本工具。本工具**不生成内容**，只做格式转换与路径登记。

    调用后系统会自动把产物卡片（含下载按钮）展示给用户，你无需在正文里贴路径。

    Args:
        md_path: Markdown 文件的路径。接受虚拟路径 ``/log/output/...``、
            相对项目根的路径，或绝对路径（必须在 ``log/output`` 之下）。
        title: 报告标题（用于 HTML ``<title>``）；留空则取 Markdown 第一个标题。

    Returns:
        JSON 字符串：``{"result": true, "md": "/log/output/.../x.md",
        "html": "/log/output/.../x.html", "pdf": "/log/output/.../x.pdf",
        "title": "...", "size_bytes": N}``。
        ``pdf`` 键**可能不存在**（本机无 weasyprint 渲染器时）。
        失败时 ``{"result": false, "error": "..."}``。
    """
    virt = _norm(md_path)
    if not virt:
        return _dumps({"result": False, "tool": "finalize_report",
                       "error": "md_path 不能为空"})

    # ── 归一成真实路径：虚拟路径去掉前导 / 即为相对项目根 ──
    cleaned = virt.replace("\\", "/")
    if cleaned.startswith("/"):
        candidate = (PROJECT_ROOT / cleaned.lstrip("/")).resolve()
    else:
        candidate = (PROJECT_ROOT / cleaned).resolve()

    try:
        candidate.relative_to(OUTPUT_DIR.resolve())
    except ValueError:
        return _dumps({
            "result": False, "tool": "finalize_report",
            "error": "报告必须放在 log/output/ 目录下（含子目录），"
                     f"当前路径不在允许范围内：{virt}",
        })

    if candidate.suffix.lower() != ".md":
        return _dumps({"result": False, "tool": "finalize_report",
                       "error": f"只接受 .md 文件，当前是 {candidate.suffix}"})
    if not candidate.is_file():
        return _dumps({
            "result": False, "tool": "finalize_report",
            "error": f"文件不存在：{virt}。请先用 write_file 写入报告正文。",
        })

    try:
        md_text = candidate.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        md_text = candidate.read_text(encoding="utf-8", errors="replace")

    doc_title = _norm(title)
    if not doc_title:
        for line in md_text.splitlines():
            line = line.strip()
            if line.startswith("#"):
                doc_title = line.lstrip("#").strip()
                break
    doc_title = doc_title or candidate.stem

    html_path = candidate.with_suffix(".html")
    try:
        html_path.write_text(_md_to_html(md_text, doc_title), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        return _fail("finalize_report", exc, md=str(candidate))

    # ── PDF：尽力而为，失败不影响 md/html 交付 ──
    # 渲染器（weasyprint CLI）可能不存在（精简部署、容器缺字体），
    # 此时只回 md+html，前端会把 html 当作主报告（浏览器可直接打印成 PDF）。
    pdf_path = None
    try:
        from core.pdf import html_to_pdf

        pdf_path = html_to_pdf(html_path, candidate.with_suffix(".pdf"))
    except Exception as exc:  # noqa: BLE001 —— PDF 失败绝不能让工具报错
        logger.warning("[finalize_report] PDF 生成失败（忽略）| %s", exc)

    root = PROJECT_ROOT.resolve()
    rel_md = "/" + candidate.relative_to(root).as_posix()
    rel_html = "/" + html_path.relative_to(root).as_posix()
    payload: Dict[str, Any] = {
        "result": True,
        "tool": "finalize_report",
        "title": doc_title,
        "md": rel_md,
        "html": rel_html,
        "size_bytes": len(md_text.encode("utf-8")),
    }
    if pdf_path is not None:
        payload["pdf"] = "/" + pdf_path.relative_to(root).as_posix()
        payload["note"] = "md / html / pdf 都可以通过 GET /download?filename=<路径> 下载"
    else:
        payload["note"] = (
            "md 与 html 都可以通过 GET /download?filename=<路径> 下载"
            "（本机无 PDF 渲染器，未生成 pdf；html 可用浏览器直接打印/另存为 PDF）"
        )
    logger.info("[finalize_report] 转换完成 | md=%s | pdf=%s | bytes=%d",
                rel_md, payload.get("pdf") or "-", len(md_text.encode("utf-8")))
    return _dumps(payload)


@tool
def attachment_read(
    attachment_id: str,
    selector: str = "",
    offset: int = 0,
    limit: int = 80,
) -> str:
    """按行区间读取用户本轮上传附件的正文（长表格/长文档的精读入口）。

    用户在「AI 智能问答」里上传的附件，其解析结果已内联在提问里（只含表头 + 前
    若干行）。如果回答需要看更后面的数据，用本工具按区间取，**不要凭空推测**
    后面有什么。Excel/Word 会读取完整表格（不再受内联摘要 20 行限制），
    但仍受单次 400 行 / 40k 字符上限。

    Args:
        attachment_id: 附件 ID（形如 ``310dbbeb4009``，在提问的「附件 N」
            标题里以 ``attachment_id=...`` 给出）。
        selector: Excel 工作表名或 Word 表格名（如 ``表格1``）；给了就只看这张表。
            CSV/纯文本可省略。
        offset: 起始**文本行号**（0 开始），不是数据行号。
        limit: 返回行数，最大 400。
    """
    from core import attachment_parse as ap

    aid = _norm(attachment_id)
    if not aid:
        return _dumps({"result": False, "tool": "attachment_read",
                       "error": "attachment_id 不能为空"})
    try:
        res = ap.read_slice(
            aid,
            selector=(_norm(selector) or ""),
            offset=int(offset or 0),
            limit=int(limit or 80),
        )
    except Exception as exc:  # noqa: BLE001
        return _fail("attachment_read", exc, attachment_id=aid)
    if not res.get("ok"):
        return _dumps({
            "result": False,
            "tool": "attachment_read",
            "attachment_id": aid,
            "error": str(res.get("error") or "读取失败"),
            "hint": "附件可能过期（7 天 TTL）、已删除，或不属于当前会话，请让用户重新上传。",
        })
    return _dumps({
        "result": True,
        "tool": "attachment_read",
        "attachment_id": aid,
        "name": res.get("name"),
        "from_line": res.get("from"),
        "to_line": res.get("to"),
        "total_lines": res.get("total"),
        "truncated": bool(res.get("truncated")),
        "text": res.get("text"),
        "note": (
            "单次文本已达 40k 字符上限，按返回的 to_line 作为下一次 offset 继续读。"
            if res.get("truncated")
            else "若还需更多行，按返回的 to_line 作为下一次 offset 继续读。"
        ),
    })


#: 注入给主 Agent 与多步分析子 Agent 的工具集
CUSTOM_TOOLS: Sequence[Any] = (
    ts_query,
    ts_aggregate,
    ts_stats,
    describe_point,
    capability_index,
    capability_all,
    spc_control_limits,
    spc_chart_data,
    spec_limits_upsert,
    finalize_report,
    attachment_read,
)

#: 工具名 → 中文进度描述（供 SSE ``status`` 事件使用）
TOOL_LABELS: Dict[str, str] = {
    "ts_query": "正在取时序读数...",
    "ts_aggregate": "正在做窗口聚合...",
    "ts_stats": "正在做描述统计与守卫判定...",
    "describe_point": "正在核对点位档案与规范限...",
    "capability_index": "正在计算过程能力指数...",
    "capability_all": "正在批量计算能力指数...",
    "spc_control_limits": "正在计算控制限与判异...",
    "spc_chart_data": "正在准备控制图数据...",
    "spec_limits_upsert": "正在写入规范限...",
    "finalize_report": "正在生成报告文件...",
    "attachment_read": "正在读取附件内容...",
}

__all__ = [
    "CUSTOM_TOOLS",
    "TOOL_LABELS",
    "attachment_read",
    "capability_all",
    "capability_index",
    "describe_point",
    "finalize_report",
    "spc_chart_data",
    "spc_control_limits",
    "spec_limits_upsert",
    "ts_aggregate",
    "ts_query",
    "ts_stats",
]
