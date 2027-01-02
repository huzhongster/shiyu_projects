# -*- coding: utf-8 -*-
"""全量供应商画像五维实时口径（与 upstream_etl/profile/metrics.py 保持一致）。

本模块只做纯计算，不访问数据库；供 Web 实时明细服务（summary / records / export）
在活库上重算 19 个画像指标，并为每个原始行生成 ``_drilldown`` 事实与指标筛选标签。

维度与指标：
- incoming: iqc_pass_rate / iqc_ppm / iqc_critical_cnt / iqc_repeat_rate（由
  ``supplier_profile_rules.analyze_incoming`` 负责，本模块只做映射）
- process: cpk_min / spc_red / spc_judge / cpk_ok_pct
- delivery: otd_rate / avg_delay_days / shortage_rate
- rectify: rw_close_rate / rw_overdue / rw_8d_ontime_rate / rw_recurrence
- change_claim: chg_cnt / chg_material_cnt / claim_cnt / claim_amount
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from typing import Any

from services import supplier_profile_rules as rules

DIMENSIONS = ("incoming", "process", "delivery", "rectify", "change_claim")

DIMENSION_LABELS = {
    "incoming": "来料合格率",
    "process": "过程能力",
    "delivery": "交付履约",
    "rectify": "整改及时率",
    "change_claim": "变更与索赔",
}

DIMENSION_KEYS: dict[str, tuple[str, ...]] = {
    "incoming": (
        "iqc_pass_rate", "iqc_ppm", "iqc_critical_cnt", "iqc_repeat_rate",
    ),
    "process": ("cpk_min", "spc_red", "spc_judge", "cpk_ok_pct"),
    "delivery": ("otd_rate", "avg_delay_days", "shortage_rate"),
    "rectify": (
        "rw_close_rate", "rw_overdue", "rw_8d_ontime_rate", "rw_recurrence",
    ),
    "change_claim": ("chg_cnt", "chg_material_cnt", "claim_cnt", "claim_amount"),
}

ALL_METRIC_KEYS: tuple[str, ...] = tuple(
    key for dim in DIMENSIONS for key in DIMENSION_KEYS[dim]
)

# key -> (显示名, 单位)
INDICATOR_META: dict[str, tuple[str, str]] = {
    "iqc_pass_rate": ("批次合格率", "%"),
    "iqc_ppm": ("不合格 PPM", "PPM"),
    "iqc_critical_cnt": ("致命缺陷数", "项"),
    "iqc_repeat_rate": ("重复不合格率", "%"),
    "cpk_min": ("最小 Cpk", ""),
    "spc_red": ("SPC 红灯数", "次"),
    "spc_judge": ("判异次数", "次"),
    "cpk_ok_pct": ("Cpk 达标特性占比", "%"),
    "otd_rate": ("准时交付率", "%"),
    "avg_delay_days": ("平均延迟天数", "天"),
    "shortage_rate": ("缺件率", "%"),
    "rw_close_rate": ("闭环率", "%"),
    "rw_overdue": ("超期工单数", "张"),
    "rw_8d_ontime_rate": ("8D 及时率", "%"),
    "rw_recurrence": ("复发次数", "次"),
    "chg_cnt": ("变更/让步接收批次", "批"),
    "chg_material_cnt": ("涉及物料种类", "种"),
    "claim_cnt": ("退货批次", "批"),
    "claim_amount": ("质量损失金额", "万元"),
}

DIMENSION_DEFAULT_METRIC = {
    "incoming": "iqc_pass_rate",
    "process": "cpk_min",
    "delivery": "otd_rate",
    "rectify": "rw_close_rate",
    "change_claim": "chg_cnt",
}

DIMENSION_DEFAULT_DATASET = {
    "incoming": "inspection",
    "process": "process_detail",
    "delivery": "delivery",
    "rectify": "quality_issue",
    "change_claim": "reject",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _contains_any(texts: list[Any], keywords: list[Any]) -> bool:
    kws = [str(k) for k in (keywords or []) if str(k)]
    if not kws:
        return False
    joined = " ".join("" if t is None else str(t) for t in texts).lower()
    return any(k.lower() in joined for k in kws)


def _to_date(value: Any) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _deleted(row: dict[str, Any]) -> bool:
    v = row.get("del_flag")
    if v is None:
        return False
    return str(v).strip().lower() in {"1", "true", "y", "yes"}


def _is_closed(row: dict[str, Any], closed_values: set[str]) -> bool:
    if row.get("actual_completion_time") not in (None, ""):
        return True
    status = row.get("status")
    return status is not None and str(status).strip() in closed_values


def _flag(value: Any) -> bool:
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "y", "yes", "是", "有", "on"}


def _normalize_level(raw_level: Any, level_map: dict[str, str]) -> str:
    lv = _text(raw_level)
    return level_map.get(lv.upper(), lv)


# ══════════════════════════════════════════════════════════════════════
# 过程能力
# ══════════════════════════════════════════════════════════════════════
class ProcessAnalysis:
    def __init__(self) -> None:
        self.metrics: dict[str, dict[str, Any]] = {}
        self.names: dict[str, str] = {}
        self.counts: dict[str, dict[str, Any]] = {}
        self.param_meta: dict[str, dict[str, Any]] = {}
        self.detail_facts: list[dict[str, Any] | None] = []
        self.group_stats: dict[str, dict[str, dict[str, Any]]] = {}

    def display_name(self, code: str) -> str | None:
        return self.names.get(code) or None

    def metric_value(self, code: str, key: str) -> Any:
        return (self.metrics.get(code) or {}).get(key)


def analyze_process(
    params: list[dict[str, Any]],
    details: list[dict[str, Any]],
    resolver: rules.SupplierResolver,
    weights: dict[str, Any],
) -> ProcessAnalysis:
    cfg = rules.profile_section(weights, "process")
    min_points = int(cfg.get("min_points") or 5)
    cpk_threshold = float(cfg.get("cpk_ok_threshold") or 1.33)
    ng_kw = cfg.get("ng_conclusion_keywords") or ["不合格", "NG", "FAIL"]
    require_both = bool(cfg.get("require_both_limits_for_cpk", True))

    result = ProcessAnalysis()
    param_supplier: dict[str, tuple[str, str | None]] = {}
    for row in params:
        if not isinstance(row, dict):
            continue
        pid = row.get("id")
        if pid is None:
            continue
        code, name = resolver.resolve(row, table="ods_srm_process_param")
        if not code:
            continue
        param_supplier[str(pid)] = (code, name)
        result.param_meta[str(pid)] = {
            "supplierCode": code,
            "supplierName": name or resolver.name_for(code) or "",
            "paramId": pid,
            "processParamNo": row.get("process_param_no"),
            "bomCode": row.get("bom_code"),
            "bomName": row.get("bom_name"),
            "checkDate": row.get("check_date"),
            "status": row.get("status"),
        }
        if name:
            result.names.setdefault(code, str(name))

    # 解析明细所属供应商，并按（供应商, bom, 检项）分组
    groups: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    facts: list[dict[str, Any] | None] = [None] * len(details)
    for idx, row in enumerate(details):
        if not isinstance(row, dict):
            continue
        pid = row.get("process_param_id")
        hit = param_supplier.get(str(pid)) if pid is not None else None
        if not hit:
            continue
        code, name = hit
        meta = result.param_meta.get(str(pid)) or {}
        bom = _text(meta.get("bomCode") or meta.get("bomName"))
        item = _text(row.get("check_item_name") or row.get("check_item_type"))
        val = rules.to_num(row.get("detect_value"))
        lo = rules.to_num(row.get("lower_limit"))
        hi = rules.to_num(row.get("upper_limit"))
        conclusion = row.get("check_conclusion")
        ng = _contains_any([conclusion], ng_kw) if conclusion not in (None, "") else False
        point = {
            "idx": idx,
            "v": val,
            "lo": lo,
            "hi": hi,
            "ng": ng,
            "isRed": False,
            "isJudge": False,
            "groupMean": None,
            "groupSd": None,
            "groupCpk": None,
            "groupN": 0,
        }
        groups[code][f"{bom}\u0001{item}"].append(point)
        facts[idx] = {
            "dataset": "process_detail",
            "rawTable": "ods_srm_process_param_detail",
            "supplierCode": code,
            "supplierName": name or resolver.name_for(code) or "",
            "paramId": pid,
            "processParamNo": meta.get("processParamNo"),
            "bomCode": meta.get("bomCode"),
            "bomName": meta.get("bomName"),
            "checkDate": meta.get("checkDate"),
            "checkItemName": row.get("check_item_name"),
            "checkItemType": row.get("check_item_type"),
            "unit": row.get("check_unit"),
            "lowerLimit": row.get("lower_limit"),
            "upperLimit": row.get("upper_limit"),
            "standardValue": row.get("standard_value"),
            "detectValue": row.get("detect_value"),
            "checkConclusion": row.get("check_conclusion"),
            "groupKey": f"{bom} / {item}" if bom or item else item,
            "sampleCount": 0,
            "mean": None,
            "sd": None,
            "cpk": None,
            "isRed": False,
            "isJudge": False,
            "isCpkOk": None,
            "isWorstCpkGroup": False,
            "metricTags": [],
        }

    for code, group_map in groups.items():
        red = 0
        judge_cnt = 0
        cpks: list[float] = []
        any_limit = False
        has_points = any(any(p["v"] is not None for p in pts) for pts in group_map.values())
        group_stats_out: dict[str, dict[str, Any]] = {}

        for group_key, points in group_map.items():
            nums = [p for p in points if p["v"] is not None]
            for p in points:
                v, lo, hi = p["v"], p["lo"], p["hi"]
                is_red = False
                if lo is not None or hi is not None:
                    any_limit = True
                    if v is not None:
                        if (lo is not None and v < lo) or (hi is not None and v > hi):
                            is_red = True
                    elif p["ng"]:
                        is_red = True
                elif p["ng"]:
                    is_red = True
                p["isRed"] = is_red
                if is_red:
                    red += 1

            mean = sd = cpk = None
            judge_idx: set[int] = set()
            if len(nums) >= min_points:
                vals = [float(p["v"]) for p in nums]
                n = len(vals)
                mean = sum(vals) / n
                var = sum((x - mean) ** 2 for x in vals) / (n - 1)
                sd = math.sqrt(var)
                if sd > 0:
                    for p in nums:
                        if abs(float(p["v"]) - mean) > 3 * sd:
                            p["isJudge"] = True
                            judge_idx.add(p["idx"])
                    judge_cnt += len(judge_idx)
                los = [p["lo"] for p in nums if p["lo"] is not None]
                his = [p["hi"] for p in nums if p["hi"] is not None]
                has_lo = len(los) == len(nums)
                has_hi = len(his) == len(nums)
                if (has_lo and has_hi) if require_both else (has_lo or has_hi):
                    if sd > 0:
                        candidates = []
                        if has_lo:
                            candidates.append((mean - los[0]) / (3 * sd))
                        if has_hi:
                            candidates.append((his[0] - mean) / (3 * sd))
                        if candidates:
                            cpk = min(candidates)
                            cpks.append(cpk)
            for p in points:
                p["groupMean"] = mean
                p["groupSd"] = sd
                p["groupCpk"] = cpk
                p["groupN"] = len(nums)
            group_stats_out[group_key] = {
                "key": group_key,
                "sampleCount": len(nums),
                "mean": round(mean, 6) if mean is not None else None,
                "sd": round(sd, 6) if sd is not None else None,
                "cpk": round(cpk, 6) if cpk is not None else None,
                "redCount": sum(1 for p in points if p["isRed"]),
                "judgeCount": len(judge_idx),
            }

        cpk_min_raw = min(cpks) if cpks else None
        cpk_min = round(cpk_min_raw, 3) if cpk_min_raw is not None else None
        cpk_ok_pct = (
            round(sum(1 for c in cpks if c >= cpk_threshold) / len(cpks) * 100.0, 2)
            if cpks else None
        )
        result.metrics[code] = {
            "cpk_min": cpk_min,
            "spc_red": float(red) if (has_points or any_limit or red) else None,
            "spc_judge": float(judge_cnt) if has_points else None,
            "cpk_ok_pct": cpk_ok_pct,
        }
        result.group_stats[code] = group_stats_out
        result.counts[code] = {
            "groups": len(group_map),
            "evaluableGroups": len(cpks),
            "cpkOkGroups": sum(1 for c in cpks if c >= cpk_threshold),
            "redCount": red,
            "judgeCount": judge_cnt,
            "cpkThreshold": cpk_threshold,
        }

        for group_key, points in group_map.items():
            group_cpk = points[0].get("groupCpk") if points else None
            is_worst = (
                cpk_min_raw is not None
                and group_cpk is not None
                and round(group_cpk, 3) == cpk_min
            )
            is_cpk_ok = (
                group_cpk is not None and group_cpk >= cpk_threshold
            )
            for p in points:
                fact = facts[p["idx"]]
                if not fact:
                    continue
                fact.update({
                    "groupKey": group_key.replace("\u0001", " / "),
                    "sampleCount": p.get("groupN") or 0,
                    "mean": round(p["groupMean"], 6) if p.get("groupMean") is not None else None,
                    "sd": round(p["groupSd"], 6) if p.get("groupSd") is not None else None,
                    "cpk": round(group_cpk, 6) if group_cpk is not None else None,
                    "isRed": bool(p.get("isRed")),
                    "isJudge": bool(p.get("isJudge")),
                    "isCpkOk": bool(is_cpk_ok) if group_cpk is not None else None,
                    "isWorstCpkGroup": bool(is_worst),
                })
                tags: list[str] = []
                if p.get("isRed"):
                    tags.append("spc_red")
                if p.get("isJudge"):
                    tags.append("spc_judge")
                if is_worst:
                    tags.append("cpk_min")
                if group_cpk is not None and not is_cpk_ok:
                    tags.append("cpk_ok_pct")
                fact["metricTags"] = tags

    result.detail_facts = facts
    return result


# ══════════════════════════════════════════════════════════════════════
# 交付履约
# ══════════════════════════════════════════════════════════════════════
class DeliveryAnalysis:
    def __init__(self) -> None:
        self.metrics: dict[str, dict[str, Any]] = {}
        self.counts: dict[str, dict[str, Any]] = {}
        self.facts: list[dict[str, Any] | None] = []

    def metric_value(self, code: str, key: str) -> Any:
        return (self.metrics.get(code) or {}).get(key)


def analyze_delivery(rows: list[dict[str, Any]]) -> DeliveryAnalysis:
    result = DeliveryAnalysis()
    agg: dict[str, dict[str, float]] = defaultdict(
        lambda: {"n": 0.0, "ontime": 0.0, "delay": 0.0, "shortage": 0.0, "order": 0.0}
    )
    facts: list[dict[str, Any] | None] = [None] * len(rows)
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        code = rules.norm_code(row.get("supplier_code"))
        if not code:
            continue
        delay = rules.to_num(row.get("delay_days"))
        shortage = rules.to_num(row.get("shortage_qty")) or 0.0
        order = rules.to_num(row.get("order_qty")) or 0.0
        ontime = True if delay is None else delay <= 0
        a = agg[code]
        a["n"] += 1.0
        if delay is not None:
            a["delay"] += delay
            if delay <= 0:
                a["ontime"] += 1.0
        else:
            a["ontime"] += 1.0
        a["shortage"] += shortage
        a["order"] += order
        tags: list[str] = []
        if not ontime:
            tags.extend(["otd_rate", "avg_delay_days"])
        if shortage > 0:
            tags.append("shortage_rate")
        facts[idx] = {
            "dataset": "delivery",
            "rawTable": "mes_supplier_delivery",
            "supplierCode": code,
            "deliveryNo": row.get("delivery_no"),
            "materialNo": row.get("material_no"),
            "batchNo": row.get("batch_no"),
            "orderNo": row.get("order_no"),
            "orderQty": order,
            "receivedQty": rules.to_num(row.get("received_qty")),
            "promisedDate": row.get("promised_date"),
            "actualDate": row.get("actual_date"),
            "delayDays": delay,
            "shortageQty": shortage,
            "status": row.get("status"),
            "isOnTime": ontime,
            "isLate": not ontime,
            "hasShortage": shortage > 0,
            "lotKey": str(row.get("delivery_no") or row.get("id") or ""),
            "metricTags": tags,
        }
    for code, a in agg.items():
        n = a["n"]
        if n <= 0:
            continue
        result.metrics[code] = {
            "otd_rate": round(a["ontime"] / n * 100.0, 2),
            "avg_delay_days": round(a["delay"] / n, 2),
            "shortage_rate": (
                round(a["shortage"] / a["order"] * 100.0, 2)
                if a["order"] > 0 else None
            ),
        }
        result.counts[code] = {
            "rows": int(n),
            "onTimeRows": int(a["ontime"]),
            "lateRows": int(n - a["ontime"]),
            "delaySum": round(a["delay"], 2),
            "shortageQty": round(a["shortage"], 2),
            "orderQty": round(a["order"], 2),
        }
    result.facts = facts
    return result


# ══════════════════════════════════════════════════════════════════════
# 整改及时率
# ══════════════════════════════════════════════════════════════════════
class RectifyAnalysis:
    def __init__(self) -> None:
        self.metrics: dict[str, dict[str, Any]] = {}
        self.names: dict[str, str] = {}
        self.counts: dict[str, dict[str, Any]] = {}
        self.facts: list[dict[str, Any] | None] = []

    def display_name(self, code: str) -> str | None:
        return self.names.get(code) or None

    def metric_value(self, code: str, key: str) -> Any:
        return (self.metrics.get(code) or {}).get(key)


def analyze_rectify(
    issues: list[dict[str, Any]],
    resolver: rules.SupplierResolver,
    as_of: dt.date,
    weights: dict[str, Any],
) -> RectifyAnalysis:
    cfg = rules.profile_section(weights, "rectify")
    closed_values = {str(s) for s in (cfg.get("closed_status_values") or ["2"])}
    rec_min = int(cfg.get("recurrence_min_count") or 2)

    result = RectifyAnalysis()
    by_supplier: dict[str, list[int]] = defaultdict(list)
    facts: list[dict[str, Any] | None] = [None] * len(issues)
    for idx, row in enumerate(issues):
        if not isinstance(row, dict):
            continue
        code, name = resolver.resolve(row, table="ods_srm_quality_issue")
        if not code:
            continue
        by_supplier[code].append(idx)
        if name:
            result.names.setdefault(code, str(name))
        facts[idx] = {
            "dataset": "quality_issue",
            "rawTable": "ods_srm_quality_issue",
            "supplierCode": code,
            "supplierName": name or resolver.name_for(code) or "",
            "supplierId": row.get("supplier_id"),
            "applyNo": row.get("apply_no"),
            "issueDate": row.get("issue_date"),
            "severity": row.get("severity"),
            "status": row.get("status"),
            "isClosed": False,
            "closeBasis": None,
            "overdueDueDate": None,
            "isOverdue": False,
            "ontimeDueDate": None,
            "is8dOntime": None,
            "recurrenceKey": None,
            "recurrenceGroupCount": 0,
            "isRecurrence": False,
            "isRecurringFlag": _flag(row.get("is_recurring")),
            "metricTags": [],
        }

    for code, idxs in by_supplier.items():
        rows = [issues[i] for i in idxs if isinstance(issues[i], dict)]
        total = len(rows)
        closed_flags = [_is_closed(r, closed_values) for r in rows]
        overdue_flags: list[bool] = []
        ontime_flags: list[bool | None] = []
        for r, is_closed in zip(rows, closed_flags):
            overdue = False
            if not is_closed:
                due = _to_date(r.get("required_date")) or _to_date(r.get("d8_summary_date"))
                overdue = bool(due and due < as_of)
            overdue_flags.append(overdue)
            if is_closed:
                done = _to_date(r.get("actual_completion_time"))
                due = _to_date(r.get("d8_summary_date")) or _to_date(r.get("required_date"))
                ontime = True if due is None else bool(done is not None and done <= due)
                ontime_flags.append(ontime)
            else:
                ontime_flags.append(None)

        closed_n = sum(1 for f in closed_flags if f)
        overdue_n = sum(1 for f in overdue_flags if f)
        ontime_n = sum(1 for f in ontime_flags if f is True)
        close_rate = round(closed_n / total * 100.0, 2) if total else None
        ontime_rate = round(ontime_n / closed_n * 100.0, 2) if closed_n else 100.0

        groups: dict[str, list[int]] = defaultdict(list)
        for local_idx, r in enumerate(rows):
            key = _text(r.get("problem_code") or r.get("bom_code"))
            if key:
                groups[key].append(local_idx)
        recurrence_groups = [k for k, v in groups.items() if len(v) >= rec_min]
        recurrence = len(recurrence_groups)
        recurring_local = {i for k in recurrence_groups for i in groups[k]}

        result.metrics[code] = {
            "rw_close_rate": close_rate,
            "rw_overdue": float(overdue_n),
            "rw_8d_ontime_rate": ontime_rate,
            "rw_recurrence": float(recurrence),
        }
        result.counts[code] = {
            "total": total,
            "closed": closed_n,
            "overdue": overdue_n,
            "closedWithDue": sum(
                1 for r, f in zip(rows, closed_flags)
                if f and (
                    _to_date(r.get("d8_summary_date")) or _to_date(r.get("required_date"))
                ) is not None
            ),
            "ontime8d": ontime_n,
            "recurrenceGroups": recurrence,
            "recurrenceMinCount": rec_min,
        }

        for local_idx, global_idx in enumerate(idxs):
            fact = facts[global_idx]
            row = rows[local_idx]
            if not fact:
                continue
            is_closed = closed_flags[local_idx]
            overdue = overdue_flags[local_idx]
            ontime = ontime_flags[local_idx]
            key = _text(row.get("problem_code") or row.get("bom_code"))
            fact.update({
                "isClosed": is_closed,
                "closeBasis": (
                    "actual_completion_time"
                    if row.get("actual_completion_time") not in (None, "")
                    else ("status" if is_closed else None)
                ),
                "overdueDueDate": (
                    None if is_closed else str(
                        _to_date(row.get("required_date"))
                        or _to_date(row.get("d8_summary_date"))
                        or ""
                    ) or None
                ),
                "isOverdue": overdue,
                "ontimeDueDate": (
                    str(
                        _to_date(row.get("d8_summary_date"))
                        or _to_date(row.get("required_date"))
                        or ""
                    ) or None
                ) if is_closed else None,
                "is8dOntime": ontime if is_closed else None,
                "recurrenceKey": key or None,
                "recurrenceGroupCount": len(groups.get(key, [])) if key else 0,
                "isRecurrence": local_idx in recurring_local,
            })
            tags: list[str] = []
            if not is_closed:
                tags.append("rw_close_rate")
            if overdue:
                tags.append("rw_overdue")
            if is_closed and ontime is False:
                tags.append("rw_8d_ontime_rate")
            if local_idx in recurring_local:
                tags.append("rw_recurrence")
            fact["metricTags"] = tags

    result.facts = facts
    return result


# ══════════════════════════════════════════════════════════════════════
# 变更频次 & 索赔
# ══════════════════════════════════════════════════════════════════════
class ChangeClaimAnalysis:
    def __init__(self) -> None:
        self.metrics: dict[str, dict[str, Any]] = {}
        self.names: dict[str, str] = {}
        self.counts: dict[str, dict[str, Any]] = {}
        self.reject_facts: list[dict[str, Any] | None] = []
        self.issue_facts: list[dict[str, Any] | None] = []

    def display_name(self, code: str) -> str | None:
        return self.names.get(code) or None

    def metric_value(self, code: str, key: str) -> Any:
        return (self.metrics.get(code) or {}).get(key)


def analyze_change_claim(
    reject_rows: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    inspections: list[dict[str, Any]],
    resolver: rules.SupplierResolver,
    as_of: dt.date,
    weights: dict[str, Any],
) -> ChangeClaimAnalysis:
    del as_of  # 变更/索赔口径不依赖评估日，保留参数与上游函数签名对齐
    change_cfg = rules.profile_section(weights, "change")
    claim_cfg = rules.profile_section(weights, "claim")
    change_kw = change_cfg.get("keywords") or ["让步"]
    change_fields = change_cfg.get("fields") or [
        "final_mode", "decision_opinion", "disposal_opinion",
    ]
    issue_change_kw = change_cfg.get("change_issue_keywords") or ["变更", "ECN", "ECR"]
    claim_kw = claim_cfg.get("keywords") or ["退货", "退运"]
    claim_fields = claim_cfg.get("fields") or [
        "final_mode", "decision_opinion", "disposal_opinion",
    ]
    unit_by_level = {
        str(k): float(v) for k, v in (claim_cfg.get("unit_amount_by_level") or {}).items()
    }
    default_unit = float(claim_cfg.get("default_unit_amount") or 50)
    level_map = {
        str(k).upper(): str(v)
        for k, v in (rules.profile_section(weights, "incoming").get("defect_level_map") or {}).items()
    }

    result = ChangeClaimAnalysis()
    insp_by_form: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in inspections:
        if not isinstance(row, dict):
            continue
        fn = row.get("form_no")
        if fn not in (None, ""):
            insp_by_form[str(fn)].append(row)

    def unit_for(level_raw: Any) -> float:
        lv = _normalize_level(level_raw, level_map)
        return unit_by_level.get(lv, default_unit)

    reject_facts: list[dict[str, Any] | None] = [None] * len(reject_rows)
    reject_by_supplier: dict[str, list[int]] = defaultdict(list)
    for idx, row in enumerate(reject_rows):
        if not isinstance(row, dict):
            continue
        deleted = _deleted(row)
        code, name = resolver.resolve(row, table="ods_qms_reject_disposition")
        if not code:
            continue
        if name:
            result.names.setdefault(code, str(name))
        if not deleted:
            reject_by_supplier[code].append(idx)
        is_concession = (
            not deleted
            and _contains_any([row.get(f) for f in change_fields], change_kw)
        )
        is_return = (
            not deleted
            and _contains_any([row.get(f) for f in claim_fields], claim_kw)
        )
        poor = rules.to_num(row.get("poor_number"))
        level = _text(row.get("defect_level"))
        fallback_poor = None
        if poor is None and is_return:
            ref = row.get("checkout_number")
            matches = insp_by_form.get(str(ref), []) if ref not in (None, "") else []
            fallback_poor = sum(
                rules.to_num(m.get("poor_number")) or 0.0 for m in matches
            )
            if not level and matches:
                level = _text(
                    matches[0].get("defect_level") or matches[0].get("final_judgment")
                )
        return_poor = poor if poor is not None else fallback_poor
        estimated_yuan = round((return_poor or 0.0) * unit_for(level), 2) if is_return else None
        reject_facts[idx] = {
            "dataset": "reject",
            "rawTable": "ods_qms_reject_disposition",
            "supplierCode": code,
            "supplierName": name or resolver.name_for(code) or "",
            "isDeleted": deleted,
            "lotKey": str(row.get("form_no") or row.get("inspection_number") or row.get("id") or ""),
            "material": row.get("code") or row.get("name"),
            "materialCode": row.get("code"),
            "materialName": row.get("name"),
            "defectLevel": row.get("defect_level"),
            "poorNumber": return_poor,
            "isConcession": is_concession,
            "isReturn": is_return,
            "estimatedClaimYuan": estimated_yuan,
            "metricTags": [],
        }
        if deleted:
            continue
        tags: list[str] = []
        if is_concession:
            tags.extend(["chg_cnt", "chg_material_cnt"])
        if is_return:
            tags.extend(["claim_cnt", "claim_amount"])
        reject_facts[idx]["metricTags"] = tags

    issue_facts: list[dict[str, Any] | None] = [None] * len(issues)
    srm_claim_by_supplier: dict[str, float] = defaultdict(float)
    for idx, row in enumerate(issues):
        if not isinstance(row, dict):
            continue
        code, name = resolver.resolve(row, table="ods_srm_quality_issue")
        if not code:
            continue
        if name:
            result.names.setdefault(code, str(name))
        is_change_ref = _contains_any(
            [row.get("problem_scenario"), row.get("title"), row.get("problem_code")],
            issue_change_kw,
        )
        amt = rules.to_num(row.get("claim_amount"))
        is_srm_claim = amt is not None and amt > 0
        if is_srm_claim:
            srm_claim_by_supplier[code] += float(amt)
        tags: list[str] = []
        if is_srm_claim:
            tags.append("claim_amount")
        issue_facts[idx] = {
            "dataset": "quality_issue",
            "rawTable": "ods_srm_quality_issue",
            "supplierCode": code,
            "supplierName": name or resolver.name_for(code) or "",
            "isChangeReference": is_change_ref,
            "changeReferenceDocNo": row.get("problem_code") or row.get("apply_no") or row.get("id"),
            "srmClaimAmountYuan": amt if is_srm_claim else None,
            "isSrmClaim": is_srm_claim,
            "metricTags": tags,
        }

    # 变更指标
    for code, idxs in reject_by_supplier.items():
        rows = [reject_rows[i] for i in idxs if isinstance(reject_rows[i], dict)]
        concession = [
            r for r in rows
            if _contains_any([r.get(f) for f in change_fields], change_kw)
        ]
        batches = {str(r.get("form_no") or r.get("id")) for r in concession}
        materials = {
            str(r.get("code") or r.get("name") or "").strip()
            for r in concession if (r.get("code") or r.get("name"))
        }
        result.metrics.setdefault(code, {})
        result.metrics[code]["chg_cnt"] = float(len(batches))
        result.metrics[code]["chg_material_cnt"] = float(len(materials))
        result.counts.setdefault(code, {})["chgBatches"] = len(batches)
        result.counts[code]["chgMaterials"] = len(materials)

        # 索赔指标
        return_rows = [
            r for r in rows
            if _contains_any([r.get(f) for f in claim_fields], claim_kw)
        ]
        return_batches = {str(r.get("form_no") or r.get("id")) for r in return_rows}
        reject_yuan = 0.0
        for r in return_rows:
            poor = rules.to_num(r.get("poor_number"))
            level = r.get("defect_level")
            if poor is None:
                ref = r.get("checkout_number")
                matches = insp_by_form.get(str(ref), []) if ref not in (None, "") else []
                poor = sum(rules.to_num(m.get("poor_number")) or 0.0 for m in matches)
                if not level and matches:
                    level = matches[0].get("defect_level") or matches[0].get("final_judgment")
            reject_yuan += (poor or 0.0) * unit_for(level)
        srm_yuan = srm_claim_by_supplier.get(code, 0.0)
        amount_yuan = srm_yuan if srm_yuan > 0 else reject_yuan
        result.metrics[code]["claim_cnt"] = float(len(return_batches))
        result.metrics[code]["claim_amount"] = round(amount_yuan / 10000.0, 4)
        result.counts[code].update({
            "claimBatches": len(return_batches),
            "srmClaimYuan": round(srm_yuan, 2),
            "rejectClaimYuan": round(reject_yuan, 2),
            "claimAmountSource": "srm" if srm_yuan > 0 else ("reject" if return_rows else None),
        })

    # 仅有 SRM 索赔金额、无处理单的供应商
    for code, srm_yuan in srm_claim_by_supplier.items():
        if code not in result.metrics or "claim_amount" not in result.metrics[code]:
            result.metrics.setdefault(code, {})
            result.metrics[code]["claim_cnt"] = float(
                (result.metrics.get(code) or {}).get("claim_cnt", 0.0)
            )
            result.metrics[code]["claim_amount"] = round(srm_yuan / 10000.0, 4)
        result.counts.setdefault(code, {}).update({
            "claimBatches": result.counts.get(code, {}).get("claimBatches", 0),
            "srmClaimYuan": round(srm_yuan, 2),
            "rejectClaimYuan": result.counts.get(code, {}).get("rejectClaimYuan", 0.0),
            "claimAmountSource": "srm",
        })

    result.reject_facts = reject_facts
    result.issue_facts = issue_facts
    return result


# ══════════════════════════════════════════════════════════════════════
# 口径定义
# ══════════════════════════════════════════════════════════════════════
def _dimension_indicators(weights: dict[str, Any], dimension: str) -> list[dict[str, Any]]:
    dim_codes = (
        ("change", "claim") if dimension == "change_claim" else (dimension,)
    )
    out: list[dict[str, Any]] = []
    for dim in weights.get("dims") or []:
        if not isinstance(dim, dict) or dim.get("code") not in dim_codes:
            continue
        for ind in dim.get("indicators") or []:
            if not isinstance(ind, dict):
                continue
            out.append({
                "key": ind.get("key"),
                "name": ind.get("name"),
                "unit": ind.get("unit"),
                "weight": ind.get("weight"),
            })
    return out


def dimension_definitions(dimension: str, weights: dict[str, Any]) -> dict[str, Any]:
    """生成前端口径面板可渲染的 fields + formulas（来料保留旧字段兼容）。"""
    base = {
        "dimension": dimension,
        "weightsVersion": (weights or {}).get("version"),
        "snapshotDays": ((weights or {}).get("window") or {}).get("snapshot_days"),
        "indicators": _dimension_indicators(weights, dimension),
        "fields": [],
        "formulas": [],
    }
    if dimension == "incoming":
        incoming = rules.incoming_definitions(weights)
        base.update(incoming)
        base["dimension"] = "incoming"
        base["fields"] = [
            {"label": "合格判定关键字", "value": " / ".join(incoming.get("okKeywords") or []) or "—"},
            {"label": "不合格判定关键字", "value": " / ".join(incoming.get("ngKeywords") or []) or "—"},
            {"label": "致命等级", "value": incoming.get("criticalLevel") or "—"},
            {"label": "重复阈值（批）", "value": str(incoming.get("repeatMinLots") or "—")},
            {"label": "无检验数量时使用 AOG", "value": "是" if incoming.get("useAogWhenZero") else "否"},
        ]
        return base

    if dimension == "process":
        cfg = rules.profile_section(weights, "process")
        base["fields"] = [
            {"label": "最少样本点数", "value": str(cfg.get("min_points") or 5)},
            {"label": "Cpk 达标阈值", "value": str(cfg.get("cpk_ok_threshold") or 1.33)},
            {"label": "Cpk 需同时具备上下限", "value": "是" if cfg.get("require_both_limits_for_cpk", True) else "否"},
            {"label": "不合格结论关键字", "value": " / ".join(cfg.get("ng_conclusion_keywords") or []) or "—"},
        ]
        base["formulas"] = [
            {"key": "cpk_min", "name": "最小 Cpk", "formula": "Cpk = min((USL - μ) / 3σ, (μ - LSL) / 3σ)，取所有可评分组的最小值", "rule": "按供应商 + BOM + 检项分组；样本标准差用 n-1；样本数≥最少样本点数且具备规定限值时参与计算。"},
            {"key": "spc_red", "name": "SPC 红灯数", "formula": "超出规格上下限的实测点数（无实测值时按不合格结论计数）", "rule": "有上下限时按超限判定；无上下限时按 check_conclusion 不合格关键字判定。"},
            {"key": "spc_judge", "name": "判异次数", "formula": "分组内 |实测值 - 均值| > 3σ 的点数", "rule": "仅对达到最少样本点数的分组计算；σ 为样本标准差。"},
            {"key": "cpk_ok_pct", "name": "Cpk 达标特性占比", "formula": "Cpk ≥ 阈值的分组数 / 可评分组数 × 100", "rule": "仅统计可计算 Cpk 的分组。"},
        ]
        return base

    if dimension == "delivery":
        base["fields"] = [
            {"label": "准时判定", "value": "delay_days ≤ 0（无延迟天数按准时处理）"},
            {"label": "平均延迟", "value": "延迟天数合计 / 记录数"},
            {"label": "缺件率", "value": "缺件数量合计 / 订单数量合计 × 100"},
        ]
        base["formulas"] = [
            {"key": "otd_rate", "name": "准时交付率", "formula": "准时记录数 / 总记录数 × 100", "rule": "delay_days ≤ 0 或为空时记为准时。"},
            {"key": "avg_delay_days", "name": "平均延迟天数", "formula": "延迟天数合计 / 总记录数", "rule": "仅累加非空 delay_days。"},
            {"key": "shortage_rate", "name": "缺件率", "formula": "缺件数量合计 / 订单数量合计 × 100", "rule": "订单数量合计≤0 时为空。"},
        ]
        return base

    if dimension == "rectify":
        cfg = rules.profile_section(weights, "rectify")
        base["fields"] = [
            {"label": "已闭环状态值", "value": " / ".join(cfg.get("closed_status_values") or []) or "—"},
            {"label": "复发最少次数", "value": str(cfg.get("recurrence_min_count") or 2)},
        ]
        base["formulas"] = [
            {"key": "rw_close_rate", "name": "闭环率", "formula": "已闭环问题单 / 总问题单 × 100", "rule": "actual_completion_time 非空或 status 命中已闭环状态值记为闭环。"},
            {"key": "rw_overdue", "name": "超期工单数", "formula": "未闭环且要求完成日期早于评估日的问题单数", "rule": "要求完成日期取 required_date，缺失回退 d8_summary_date。"},
            {"key": "rw_8d_ontime_rate", "name": "8D 及时率", "formula": "按期完成的问题单 / 已闭环问题单 × 100", "rule": "完成时间≤d8_summary_date（缺失回退 required_date）记为按期；无截止日期记按期；无闭环记录记 100。"},
            {"key": "rw_recurrence", "name": "复发次数", "formula": "窗口内出现≥复发阈值的问题编码/BOM分组数", "rule": "按 problem_code（回退 bom_code）分组，组内问题单数≥阈值记为一次复发。"},
        ]
        return base

    if dimension == "change_claim":
        change_cfg = rules.profile_section(weights, "change")
        claim_cfg = rules.profile_section(weights, "claim")
        base["fields"] = [
            {"label": "变更关键词", "value": " / ".join(change_cfg.get("keywords") or []) or "—"},
            {"label": "变更判断字段", "value": " / ".join(change_cfg.get("fields") or []) or "—"},
            {"label": "变更参考关键词（仅参考事件）", "value": " / ".join(change_cfg.get("change_issue_keywords") or []) or "—"},
            {"label": "索赔关键词", "value": " / ".join(claim_cfg.get("keywords") or []) or "—"},
            {"label": "缺陷等级单价（元）", "value": ", ".join(f"{k}={v}" for k, v in (claim_cfg.get("unit_amount_by_level") or {}).items()) or "—"},
        ]
        base["formulas"] = [
            {"key": "chg_cnt", "name": "变更/让步接收批次", "formula": "命中变更关键词的不合格品处置单去重批次数", "rule": "字段 final_mode/decision_opinion/disposal_opinion 含让步类关键词；已删除记录不计。"},
            {"key": "chg_material_cnt", "name": "涉及物料种类", "formula": "让步批次涉及的物料去重数", "rule": "物料取 code（缺失回退 name）。"},
            {"key": "claim_cnt", "name": "退货批次", "formula": "命中退货/退运关键词的不合格品处置单去重批次数", "rule": "已删除记录不计。"},
            {"key": "claim_amount", "name": "质量损失金额", "formula": "优先取 SRM质量问题 claim_amount 合计，否则按不合格数量×等级单价推导，单位万元", "rule": "SRM 索赔金额>0 时以 SRM 合计为准；否则按处置单不良数×缺陷等级单价计算并除以 10000。"},
        ]
        return base

    return base


__all__ = [
    "DIMENSIONS",
    "DIMENSION_LABELS",
    "DIMENSION_KEYS",
    "ALL_METRIC_KEYS",
    "INDICATOR_META",
    "DIMENSION_DEFAULT_METRIC",
    "DIMENSION_DEFAULT_DATASET",
    "ProcessAnalysis",
    "DeliveryAnalysis",
    "RectifyAnalysis",
    "ChangeClaimAnalysis",
    "analyze_process",
    "analyze_delivery",
    "analyze_rectify",
    "analyze_change_claim",
    "dimension_definitions",
]
