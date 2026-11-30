# -*- coding: utf-8 -*-
"""质量中心（长城口径）服务层 —— ``/api/quality/*``。

## 和 ``quality_service`` 的分工

``quality_service`` 是**华翔原生**的质量层，签名是 ``(table, column)`` ——
它直接面对 MES 表，是给「AI 问答 / 技能」用的。

这一层是**长城口径**的适配层：对外一律 ``(device_id, metric_field)``，
内部再翻译成 ``(table, column)`` 去查规格限、取数。之所以不在
``quality_service`` 里加一层参数翻译，是因为两边的语义不一样：

* 长城把「设备 + 点位」当主键，一个点位必然属于一台设备；
* 华翔的 ``Pack_RouteProcessLifeCycle.CycleSeconds`` 同时属于 4 个工位。

强行合并会让 ``CycleSeconds`` 的规格限在四个工位之间互相覆盖。因此规格限仍
按 ``(table, column)`` 存（同一条限值被多个工位共享是**业务事实**），而接口层
负责把 ``(device, metric)`` 解析到那一条。

## σ 的三个口径

===================  ==========================================  ============
符号                 算法                                        用途
===================  ==========================================  ============
``sigma_short``      ``MR̄ / 1.128``（I-MR 的组内 σ）             Cp / Cpk
``sigma_long``       样本标准差（n-1）                          Pp / Ppk
``sigma_study``      前 50 点的样本标准差                       Cm / Cmk
===================  ==========================================  ============

``sigma_short`` 在恒定点位会算成 0，此时**必须**退回 ``sigma_long`` 并置
``sigma_degraded=true``，否则 Cp 会变成 ``inf`` —— 前端拿到 ``Infinity`` 会
直接把 JSON 序列化炸掉。
"""

from __future__ import annotations

import math
import time
from typing import Any

from core import device_map, spc_rules, sqlite_store, ts_source
from core.api_errors import ApiError, ErrorCode
from services import quality_store, spec_store

__all__ = [
    "INDEX_TYPES",
    "spec_record",
    "list_specs",
    "create_spec",
    "update_spec",
    "delete_spec",
    "overview",
    "coverage",
    "describe",
    "capability",
    "capability_dashboard",
    "capability_trend",
    "distribution",
    "point_profile",
    "spc_rules_payload",
    "spc_control_limits",
    "spc_chart_data",
    "spc_calculate",
    "spc_history",
    "bootstrap_preview",
    "bootstrap_apply",
]

#: 最少样本数。少于这个数算出来的 Cpk 只是噪声 —— 和 ``quality_service`` 对齐。
MIN_SAMPLES = 30

#: CMK 短时研究所用的样本数（行业惯例 50 件连续件）。
STUDY_SIZE = 50

#: I-MR 的 d2 常数（n=2）。
D2 = 1.128

#: 能力等级：(下限, 代码, 中文)。从高到低匹配。
GRADES: tuple[tuple[float, str, str], ...] = (
    (1.67, "excellent", "优秀"),
    (1.33, "capable", "合格"),
    (1.0, "marginal", "临界"),
    (-math.inf, "insufficient", "不足"),
)

LIMIT_CLASS_LABEL = {
    "engineering": "工程限",
    "provisional": "试运行限",
    "none": "未配置",
}

INDEX_TYPES = ("CPK", "CMK")


# --------------------------------------------------------------------------- #
# 基础工具                                                                     #
# --------------------------------------------------------------------------- #


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None or math.isnan(value) or math.isinf(value):
        return None
    return round(value, digits)


def _stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _grade(cpk: float | None) -> tuple[str, str]:
    if cpk is None:
        return ("unknown", "不可评")
    for floor, code, label in GRADES:
        if cpk >= floor:
            return (code, label)
    return ("insufficient", "不足")


def _origin(device_id: str, metric: str) -> dict[str, Any]:
    """``(device, metric)`` → ``(table, column)`` + 来源描述。"""
    try:
        return device_map.origin_of(device_id, metric)
    except ApiError as exc:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"未知点位：{device_id}/{metric}",
            hint=exc.hint,
        ) from None


def _spec_of(origin: dict[str, Any]) -> dict[str, Any] | None:
    return spec_store.spec_for(origin["table"], origin["column"])


def _limits(spec: dict[str, Any] | None) -> tuple[float | None, float | None, float | None]:
    if not spec:
        return (None, None, None)
    return (_num(spec.get("lsl")), _num(spec.get("usl")), _num(spec.get("target")))


def _requirement(origin: dict[str, Any], spec: dict[str, Any] | None) -> dict[str, Any]:
    """点位 + 限值的「能不能判定」结论，所有接口共用。"""
    lsl, usl, target = _limits(spec)
    has_spec = lsl is not None or usl is not None
    has_both = lsl is not None and usl is not None
    limit_class = str((spec or {}).get("limit_class") or ("engineering" if has_both else ("provisional" if has_spec else "none")))
    if limit_class not in LIMIT_CLASS_LABEL:
        limit_class = "none"
    return {
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "has_spec": has_spec,
        "has_both_limits": has_both,
        "has_target": target is not None,
        "limit_class": limit_class,
        "limit_class_label": LIMIT_CLASS_LABEL[limit_class],
        "requires_review": limit_class != "engineering",
        "acceptance_allowed": limit_class == "engineering",
        "spec_source": str((spec or {}).get("source") or ("ledger" if has_spec else "")),
        "spec_source_label": "规格限账本" if has_spec else "",
        "unit": str((spec or {}).get("unit") or origin.get("unit") or ""),
        "revision": int((spec or {}).get("revision") or 0),
    }


def _values(
    device_id: str,
    metric: str,
    *,
    start: str = "",
    stop: str = "",
    window: str = "",
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """取一段窗口内的读数，同时回传窗口元信息（含回落标记）。"""
    begin = ts_source._parse_time(start) if start else None  # noqa: SLF001 - 同项目内部工具
    end = ts_source._parse_time(stop) if stop else None
    fallback = False
    if begin is None and end is None and window:
        begin, end = ts_source.resolve_window(window=window)
        fallback = False
    # 关键：把解析后的 begin/end 真正传给取数。以前只把原始 start/stop 传下去，
    # window=-30d 实际没有过滤，Cpk 会混入窗口外历史数据。
    start_arg = start or (ts_source._fmt(begin) if begin else "")  # noqa: SLF001
    stop_arg = stop or (ts_source._fmt(end) if end else "")  # noqa: SLF001
    rows = ts_source.values(device_id, metric, start=start_arg, stop=stop_arg, limit=limit)
    if not rows and window and not start and not stop:
        # 请求的窗口在库内没数据 → 回落到该点位全区间，并在响应里标出来。
        rows = ts_source.values(device_id, metric, limit=limit)
        fallback = True
    return rows, {
        "start": ts_source._fmt(begin) if begin else (rows[0]["t"] if rows else ""),  # noqa: SLF001
        "end": ts_source._fmt(end) if end else (rows[-1]["t"] if rows else ""),  # noqa: SLF001
        "n": len(rows),
        "window_fallback": fallback,
    }


def _meslib_cpk(
    values: list[float],
    lsl: float | None,
    usl: float | None,
    target: float | None,
) -> dict[str, Any]:
    """复用技能层同一套 Cpk 实现 —— 和 ``/api/v1/quality/capability`` 必须同源。"""
    from services import quality_service  # 延迟导入，避免循环

    if lsl is None and usl is None:
        return {}
    try:
        return quality_service._meslib().cpk(values, lsl=lsl, usl=usl, target=target)  # noqa: SLF001
    except Exception:  # pragma: no cover - 技能层不可用时降级为本地实现
        return {}


def _acf1(values: list[float]) -> float:
    """lag-1 自相关系数。接近 1 说明读数在缓慢游走，I-MR 的 σ 会被严重低估。"""
    n = len(values)
    if n < 8:
        return 0.0
    mean = sum(values) / n
    den = sum((value - mean) ** 2 for value in values)
    if den <= 0:
        return 0.0
    num = sum((values[index] - mean) * (values[index - 1] - mean) for index in range(1, n))
    return num / den


def _sigma_pair(values: list[float]) -> tuple[float, float, float, str, bool, str]:
    """``(sigma_short, sigma_long, mr_bar, sigma_method, degraded, note)``。

    ``sigma_short`` 取的是**引擎真正用到的那个 σ**（``meslib`` 用样本标准差一起
    算 Cp 和 Cpk），因为它必须和 ``cp/cpk`` 对得上 —— 否则前端同时显示
    ``Cpk=1.08`` 和 ``σ=0.39``，谁也不知道该信哪个。

    ``MR̄/1.128`` 仍然算，但**只作为参考值**放进 ``sigma_mr``：这批数据是按分钟
    采样的连续量，lag-1 自相关在 0.85 左右，拿 MR̄ 当 σ 会把控制限压到 ±1.2
    —— 每一点都「超限」，毫无信息量。
    """
    sigma_long = _stdev(values)
    diffs = [abs(values[index] - values[index - 1]) for index in range(1, len(values))]
    mr_bar = sum(diffs) / len(diffs) if diffs else 0.0
    sigma_mr = mr_bar / D2 if mr_bar > 0 else 0.0
    note = ""
    if sigma_mr > 0 and sigma_long > 0 and sigma_mr < sigma_long * 0.5:
        note = (
            "读数自相关明显（MR̄/1.128 仅为整体 σ 的 %.0f%%），"
            "控制图请用分组子组口径，Cp/Cpk 按整体标准差计算" % (sigma_mr / sigma_long * 100)
        )
    if sigma_long > 0:
        return (sigma_long, sigma_long, mr_bar, "sample_stdev", False, note)
    return (0.0, 0.0, mr_bar, "none", True, "全部读数完全相同，无法估计过程波动")


def _block(values: list[float], spec: dict[str, Any] | None, origin: dict[str, Any]) -> dict[str, Any]:
    """一组样本 → ``PointCapabilityBlock``（CPK 与 CMK 共用这个形状）。"""
    lsl, usl, target = _limits(spec)
    n = len(values)
    caveats: list[str] = []
    if n == 0:
        return _empty_block("窗口内没有数据")
    mean = sum(values) / n
    sigma_short, sigma_long, mr_bar, sigma_method, degraded, sigma_note = _sigma_pair(values)
    if degraded and sigma_note:
        caveats.append(sigma_note)
    if n < MIN_SAMPLES:
        caveats.append(f"样本 {n} 个，少于 {MIN_SAMPLES} 个，指数仅供参考")

    raw = _meslib_cpk(values, lsl, usl, target)
    cp = _round(raw.get("cp")) if raw else _ratio(usl, lsl, 6, sigma_short)
    cpk = _round(raw.get("cpk")) if raw else _ratio_cpk(mean, lsl, usl, sigma_short)
    pp = _round(raw.get("pp")) if raw else _ratio(usl, lsl, 6, sigma_long)
    ppk = _round(raw.get("ppk")) if raw else _ratio_cpk(mean, lsl, usl, sigma_long)

    cpu = _round((usl - mean) / (3 * sigma_short)) if (usl is not None and sigma_short > 0) else None
    cpl = _round((mean - lsl) / (3 * sigma_short)) if (lsl is not None and sigma_short > 0) else None
    ppu = _round((usl - mean) / (3 * sigma_long)) if (usl is not None and sigma_long > 0) else None
    ppl = _round((mean - lsl) / (3 * sigma_long)) if (lsl is not None and sigma_long > 0) else None

    cpm = None
    if target is not None and cp is not None and sigma_long > 0:
        cpm = _round(cp / math.sqrt(1 + ((mean - target) / sigma_long) ** 2))

    study = values[:STUDY_SIZE]
    sigma_study = _stdev(study)
    # Cmk 的研究窗口必须用同一批样本的均值；拿全样本均值配前 50 件 σ 会把
    # 短时能力算高（实测 P0170A：全样本均值给 12.53，研究窗口均值约 10.74）。
    study_mean = sum(study) / len(study) if study else mean
    cm = _ratio(usl, lsl, 6, sigma_study)
    cmk = _ratio_cpk(study_mean, lsl, usl, sigma_study)
    if len(study) < MIN_SAMPLES:
        caveats.append(f"CMK 短时研究只有 {len(study)} 件，至少需要 {MIN_SAMPLES} 件")

    grade_code, grade_label = _grade(cpk)
    requirement = _requirement(origin, spec)
    verdict_allowed = requirement["acceptance_allowed"] and cmk is not None
    if cmk is None:
        cmk_verdict = None
    elif not requirement["acceptance_allowed"]:
        cmk_verdict = None
        caveats.append("规范限不是工程限，不能据此判定设备验收结论")
    else:
        cmk_verdict = "可接受" if cmk >= 1.67 else ("有条件接受" if cmk >= 1.33 else "不可接受")

    return {
        "cp": cp,
        "cpk": cpk,
        "cpu": cpu,
        "cpl": cpl,
        "pp": pp,
        "ppk": ppk,
        "ppu": ppu,
        "ppl": ppl,
        "cpm": cpm,
        "cm": cm,
        "cmk": cmk,
        "mean": _round(mean),
        "sigma_short": _round(sigma_short),
        "sigma_long": _round(sigma_long),
        "sigma_mr": _round(mr_bar / D2 if mr_bar > 0 else 0.0),
        "sigma_method_short": sigma_method,
        "sigma_method_long": "sample_stdev",
        "sigma_degraded": degraded,
        "sigma_note": sigma_note or None,
        "subgroup_size": None,
        "n_subgroups": None,
        "n": n,
        "level": grade_code,
        "level_label": grade_label,
        "grade": grade_label,
        "computable": cpk is not None,
        "caveats": caveats,
        "checks": {
            "min_samples": MIN_SAMPLES,
            "has_both_limits": requirement["has_both_limits"],
            "mr_bar": _round(mr_bar),
            "engine": "meslib" if raw else "local",
        },
        "confidence": "high" if n >= 100 else ("medium" if n >= MIN_SAMPLES else "low"),
        "short_term": {
            "n": len(study),
            "sigma": _round(sigma_study),
            "window": "前 %d 件" % STUDY_SIZE,
        },
        "status": "ok",
        "cmk_acceptance": 1.67 if requirement["acceptance_allowed"] else None,
        "cmk_verdict": cmk_verdict,
        "verdict_allowed": verdict_allowed,
    }


def _empty_block(note: str) -> dict[str, Any]:
    return {
        "cp": None,
        "cpk": None,
        "cpu": None,
        "cpl": None,
        "pp": None,
        "ppk": None,
        "ppu": None,
        "ppl": None,
        "cpm": None,
        "cm": None,
        "cmk": None,
        "mean": None,
        "sigma_short": None,
        "sigma_long": None,
        "sigma_method_short": None,
        "sigma_method_long": None,
        "sigma_degraded": False,
        "sigma_note": None,
        "n": 0,
        "level": "unknown",
        "level_label": "不可评",
        "grade": None,
        "computable": False,
        "caveats": [note],
        "checks": {},
        "confidence": None,
        "short_term": None,
        "status": "not_analyzable",
        "cmk_acceptance": None,
        "cmk_verdict": None,
        "verdict_allowed": False,
    }


def _ratio(usl: float | None, lsl: float | None, k: float, sigma: float) -> float | None:
    if usl is None or lsl is None or sigma <= 0:
        return None
    return _round((usl - lsl) / (k * sigma))


def _ratio_cpk(mean: float, lsl: float | None, usl: float | None, sigma: float) -> float | None:
    if sigma <= 0:
        return None
    sides = []
    if usl is not None:
        sides.append((usl - mean) / (3 * sigma))
    if lsl is not None:
        sides.append((mean - lsl) / (3 * sigma))
    if not sides:
        return None
    return _round(min(sides))


# --------------------------------------------------------------------------- #
# 规格限                                                                       #
# --------------------------------------------------------------------------- #


def spec_record(device_id: str, metric: str) -> dict[str, Any]:
    """单个点位的规格限（账本有就用账本的，没有就用目录里的单位回落）。"""
    origin = _origin(device_id, metric)
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    return {
        "device_id": device_id,
        "device_name": device_map.require_device(device_id).get("deviceName"),
        "param": metric,
        "metric_field": metric,
        "property_name": origin.get("propertyName"),
        "table": origin["table"],
        "column": origin["column"],
        "lsl": requirement["lsl"],
        "usl": requirement["usl"],
        "target": requirement["target"],
        "unit": requirement["unit"],
        "enabled": bool((spec or {}).get("enabled", True)),
        "limit_class": requirement["limit_class"],
        "limit_class_label": requirement["limit_class_label"],
        "requires_review": requirement["requires_review"],
        "acceptance_allowed": requirement["acceptance_allowed"],
        "has_spec": requirement["has_spec"],
        "has_both_limits": requirement["has_both_limits"],
        "source": str((spec or {}).get("source") or ""),
        "source_type": str((spec or {}).get("source_type") or "manual"),
        "remark": str((spec or {}).get("remark") or ""),
        "material_batch": str((spec or {}).get("material_batch") or ""),
        "drawing_no": str((spec or {}).get("drawing_no") or ""),
        "note": str((spec or {}).get("note") or ""),
        "revision": requirement["revision"],
        "updated_at": str((spec or {}).get("updated_at") or ""),
    }


def _records(device: str = "") -> list[dict[str, Any]]:
    """把账本里的 ``(table, column)`` 规格映射回 ``(device, metric)``。

    同一条规格可能被多个工位共享（``CycleSeconds``）—— 那就每个工位出一条，
    前端「规范限」列表按工位过滤才有意义。
    """
    out: list[dict[str, Any]] = []
    for item in device_map.iter_points():
        dev, point = item
        device_id = str(dev.get("deviceId"))
        if device and device_id.lower() != device.lower():
            continue
        spec = spec_store.get(str(point.get("table")), str(point.get("column")))
        if spec is None:
            continue
        out.append(_record_from(device_id, point, spec))
    out.sort(key=lambda row: (row["device_id"], row["metric_field"]))
    return out


def _record_from(device_id: str, point: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    lsl, usl, target = _limits(spec)
    limit_class = str(spec.get("limit_class") or ("engineering" if lsl is not None and usl is not None else "provisional"))
    if limit_class not in LIMIT_CLASS_LABEL:
        limit_class = "none"
    return {
        "device_id": device_id,
        "param": str(point.get("param")),
        "metric_field": str(point.get("param")),
        "property_name": str(point.get("propertyName") or point.get("param")),
        "table": str(point.get("table")),
        "column": str(point.get("column")),
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "unit": str(spec.get("unit") or point.get("unit") or ""),
        "enabled": bool(spec.get("enabled", True)),
        "limit_class": limit_class,
        "limit_class_label": LIMIT_CLASS_LABEL[limit_class],
        "requires_review": limit_class != "engineering",
        "acceptance_allowed": limit_class == "engineering",
        "has_spec": lsl is not None or usl is not None,
        "has_both_limits": lsl is not None and usl is not None,
        "source": str(spec.get("source") or ""),
        "source_type": str(spec.get("source_type") or "manual"),
        "remark": str(spec.get("remark") or ""),
        "material_batch": str(spec.get("material_batch") or ""),
        "drawing_no": str(spec.get("drawing_no") or ""),
        "note": str(spec.get("note") or ""),
        "revision": int(spec.get("revision") or 0),
        "updated_at": str(spec.get("updated_at") or ""),
    }


def list_specs(
    *,
    device: str = "",
    param: str = "",
    enabled_only: bool = False,
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    rows = _records(device)
    if param:
        needle = param.lower()
        rows = [row for row in rows if needle in row["metric_field"].lower()]
    if enabled_only:
        rows = [row for row in rows if row["enabled"]]
    if keyword:
        needle = keyword.lower()
        rows = [
            row
            for row in rows
            if needle in row["metric_field"].lower()
            or needle in str(row["property_name"]).lower()
            or needle in row["device_id"].lower()
            or needle in row["table"].lower()
        ]
    total = len(rows)
    size = max(1, min(int(page_size or 20), 500))
    current = max(1, int(page or 1))
    start = (current - 1) * size
    return {
        "items": rows[start: start + size],
        "total": total,
        "page": current,
        "page_size": size,
        "total_pages": max(1, math.ceil(total / size)) if total else 0,
        "revision": spec_store.revision(),
    }


def create_spec(body: dict[str, Any]) -> dict[str, Any]:
    device_id = str(body.get("device_id") or body.get("deviceId") or "").strip()
    metric = str(body.get("metric_field") or body.get("param") or "").strip()
    if not device_id or not metric:
        raise ApiError(ErrorCode.BAD_PARAM, "device_id 和 metric_field 都不能为空")
    origin = _origin(device_id, metric)
    result = spec_store.upsert(
        origin["table"],
        origin["column"],
        lsl=_num(body.get("lsl")),
        usl=_num(body.get("usl")),
        target=_num(body.get("target")),
        unit=str(body.get("unit") or origin.get("unit") or ""),
        note=str(body.get("note") or ""),
        source=str(body.get("source") or "manual"),
        limit_class=str(body.get("limit_class") or ""),
        enabled=body.get("enabled"),
        source_type=str(body.get("source_type") or ""),
        remark=str(body.get("remark") or ""),
        material_batch=str(body.get("material_batch") or ""),
        drawing_no=str(body.get("drawing_no") or ""),
    )
    return {
        "success": True,
        "action": result["action"],
        "revision": result["revision"],
        "item": spec_record(device_id, metric),
    }


def update_spec(device_id: str, metric: str, body: dict[str, Any]) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    current = spec_store.get(origin["table"], origin["column"]) or {}
    merged = {**current, **{key: value for key, value in body.items() if value is not None}}
    result = spec_store.upsert(
        origin["table"],
        origin["column"],
        lsl=_num(merged.get("lsl")),
        usl=_num(merged.get("usl")),
        target=_num(merged.get("target")),
        unit=str(merged.get("unit") or origin.get("unit") or ""),
        note=str(merged.get("note") or ""),
        source=str(merged.get("source") or "manual"),
        limit_class=str(merged.get("limit_class") or ""),
        enabled=merged.get("enabled"),
        source_type=str(merged.get("source_type") or ""),
        remark=str(merged.get("remark") or ""),
        material_batch=str(merged.get("material_batch") or ""),
        drawing_no=str(merged.get("drawing_no") or ""),
    )
    return {
        "success": True,
        "action": result["action"],
        "revision": result["revision"],
        "item": spec_record(device_id, metric),
    }


def delete_spec(device_id: str, metric: str) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    try:
        result = spec_store.delete(origin["table"], origin["column"])
    except ApiError as exc:
        if exc.code == ErrorCode.NOT_FOUND:
            # 幂等删除：删一个本来就不存在的限值不算错误（前端会重复点）。
            return {"success": True, "deleted": None, "revision": spec_store.revision()}
        raise
    return {"success": True, "deleted": result.get("deleted"), "revision": result.get("revision")}


# --------------------------------------------------------------------------- #
# 概览 / 覆盖率                                                                #
# --------------------------------------------------------------------------- #


def overview() -> dict[str, Any]:
    devices: list[dict[str, Any]] = []
    total_points = 0
    total_analyzable = 0
    total_configured = 0
    for item in device_map.devices():
        device_id = str(item.get("deviceId"))
        points = item.get("points") or []
        analyzable = [point for point in points if point.get("analyzable", True)]
        configured = [
            point
            for point in analyzable
            if _spec_of({"table": point.get("table"), "column": point.get("column")})
        ]
        total_points += len(points)
        total_analyzable += len(analyzable)
        total_configured += len(configured)
        devices.append(
            {
                "device_id": device_id,
                "device_name": item.get("deviceName"),
                "kind": item.get("deviceKind"),
                "point_count": len(points),
                "analyzable_point_count": len(analyzable),
                "spec_configured": len(configured),
                "spec_coverage": round(len(configured) / len(analyzable), 4) if analyzable else 0.0,
            }
        )
    return {
        "success": True,
        "line": ts_source.line_info(),
        "device_count": len(devices),
        "point_count": total_points,
        "analyzable_point_count": total_analyzable,
        "spec_configured": total_configured,
        "spec_coverage": round(total_configured / total_analyzable, 4) if total_analyzable else 0.0,
        "devices": devices,
        "capability_snapshot_count": quality_store.count(),
        "note": "" if total_configured else "当前没有任何点位配置工程规范限，能力指数不可用",
    }


def coverage(device: str = "") -> dict[str, Any]:
    devices: list[dict[str, Any]] = []
    totals = {
        "point_count": 0,
        "analyzable_count": 0,
        "engineering_count": 0,
        "provisional_count": 0,
        "missing_count": 0,
        "has_spec_count": 0,
        "coverage": 0.0,
    }
    for item in device_map.devices():
        device_id = str(item.get("deviceId"))
        if device and device_id.lower() != device.lower():
            continue
        points = [point for point in item.get("points") or [] if point.get("analyzable", True)]
        engineering = provisional = 0
        for point in points:
            spec = _spec_of({"table": point.get("table"), "column": point.get("column")})
            if not spec:
                continue
            lsl, usl, _ = _limits(spec)
            if lsl is not None and usl is not None and str(spec.get("limit_class") or "engineering") == "engineering":
                engineering += 1
            else:
                provisional += 1
        row = {
            "device_id": device_id,
            "device_name": item.get("deviceName"),
            "kind": item.get("deviceKind"),
            "point_count": len(item.get("points") or []),
            "analyzable_count": len(points),
            "engineering_count": engineering,
            "provisional_count": provisional,
            "missing_count": max(0, len(points) - engineering - provisional),
            "has_spec_count": engineering + provisional,
            "coverage": round((engineering + provisional) / len(points), 4) if points else 0.0,
        }
        devices.append(row)
        for key in ("point_count", "analyzable_count", "engineering_count", "provisional_count", "missing_count", "has_spec_count"):
            totals[key] += int(row[key])
    totals["coverage"] = (
        round(totals["has_spec_count"] / totals["analyzable_count"], 4) if totals["analyzable_count"] else 0.0
    )
    return {"success": True, "devices": devices, "totals": totals}


# --------------------------------------------------------------------------- #
# 能力指数                                                                     #
# --------------------------------------------------------------------------- #


def describe(device_id: str, metric: str, *, start: str = "", stop: str = "") -> dict[str, Any]:
    origin = _origin(device_id, metric)
    rows, window = _values(device_id, metric, start=start, stop=stop)
    values = [row["v"] for row in rows]
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    n = len(values)
    if not n:
        return {
            "success": True,
            "device_id": device_id,
            "param": metric,
            "metric_field": metric,
            "status": "empty",
            "n": 0,
            "window": window,
            "requirement": requirement,
            "note": "窗口内没有可用读数",
        }
    mean = sum(values) / n
    sorted_values = sorted(values)
    sigma_long = _stdev(values)
    sigma_short, _, mr_bar, sigma_method, degraded, sigma_note = _sigma_pair(values)
    diffs = [values[index] - values[index - 1] for index in range(1, n)]
    return {
        "success": True,
        "device_id": device_id,
        "param": metric,
        "metric_field": metric,
        "table": origin["table"],
        "column": origin["column"],
        "unit": requirement["unit"],
        "status": "ok",
        "n": n,
        "window": window,
        "requirement": requirement,
        "stats": {
            "n": n,
            "mean": _round(mean),
            "stdev": _round(sigma_long),
            "sigma_short": _round(sigma_short),
            "sigma_method": sigma_method,
            "sigma_degraded": degraded,
            "sigma_note": sigma_note,
            "min": sorted_values[0],
            "max": sorted_values[-1],
            "p50": _round(_quantile(sorted_values, 0.5)),
            "p95": _round(_quantile(sorted_values, 0.95)),
            "p99": _round(_quantile(sorted_values, 0.99)),
            "cv": _round(sigma_long / mean) if mean else None,
            "mr_bar": _round(mr_bar),
            "range": _round(sorted_values[-1] - sorted_values[0]),
            "mean_diff": _round(sum(diffs) / len(diffs)) if diffs else None,
        },
    }


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, round(q * (len(sorted_values) - 1))))
    return sorted_values[index]


def capability(
    device_id: str,
    metric: str,
    *,
    index_type: str = "CPK",
    phase: str = "current",
    window: str = "",
    start: str = "",
    stop: str = "",
    persist: bool = False,
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    rows, window_info = _values(device_id, metric, start=start, stop=stop, window=window)
    values = [row["v"] for row in rows]
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    block = _block(values, spec, origin)
    block["capability"] = None
    status = block["status"]
    if not values:
        status = "empty"
    elif len(values) < MIN_SAMPLES:
        status = "insufficient_samples"
    elif block["sigma_degraded"] and not block["sigma_long"]:
        status = "constant_column"
    elif not requirement["has_both_limits"]:
        status = "spec_missing"
    block["status"] = status

    payload = {
        "success": True,
        "device_id": device_id,
        "param": metric,
        "metric_field": metric,
        "table": origin["table"],
        "column": origin["column"],
        "index_type": str(index_type or "CPK").upper(),
        "phase": phase or "current",
        "status": status,
        "cp_value": block["cp"],
        "cpk_value": block["cpk"],
        "cpu_value": block["cpu"],
        "cpl_value": block["cpl"],
        "pp_value": block["pp"],
        "ppk_value": block["ppk"],
        "cpm_value": block["cpm"],
        "cm_value": block["cm"],
        "cmk_value": block["cmk"],
        "mean_value": block["mean"],
        "sigma_value": block["sigma_short"],
        "sigma_short": block["sigma_short"],
        "sigma_long": block["sigma_long"],
        "sigma_method": block["sigma_method_short"],
        "lsl": requirement["lsl"],
        "usl": requirement["usl"],
        "target": requirement["target"],
        "spec_source": requirement["spec_source"],
        "spec_has_spec": requirement["has_spec"],
        "limit_class": requirement["limit_class"],
        "limit_class_label": requirement["limit_class_label"],
        "acceptance_allowed": requirement["acceptance_allowed"],
        "capability_level": block["level"],
        "capability_level_label": block["level_label"],
        "sample_size": block["n"],
        "window_start": window_info["start"],
        "window_end": window_info["end"],
        "reference_only": not requirement["acceptance_allowed"],
        "suggested_limits": _suggested(values, spec),
        "caveats": block["caveats"],
        "note": "",
        "window_fallback": window_info["window_fallback"],
        "block": block,
    }
    if persist and status == "ok" and block["cpk"] is not None:
        try:
            payload["snapshot_id"] = quality_store.save(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "table_name": origin["table"],
                    "column_name": origin["column"],
                    "group_key": f"{device_id}",
                    "n": block["n"],
                    "mean": block["mean"],
                    "stdev": block["sigma_long"],
                    "minimum": min(values),
                    "maximum": max(values),
                    "lsl": requirement["lsl"],
                    "usl": requirement["usl"],
                    "target": requirement["target"],
                    "cp": block["cp"],
                    "cpk": block["cpk"],
                    "pp": block["pp"],
                    "ppk": block["ppk"],
                    "ooc": None,
                    "ooc_ppm": None,
                    "window_start": window_info["start"],
                    "window_end": window_info["end"],
                    "status": status,
                    "note": f"revision={spec_store.revision()}",
                }
            )
        except Exception:  # pragma: no cover - 落库失败不该让接口 500
            payload["note"] = "能力已算出，但快照落库失败"
    return payload


def _suggested(values: list[float], spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """没有工程限时给一组**试运行**建议值（只作参考，不能判定合格）。"""
    if spec and _limits(spec)[0] is not None and _limits(spec)[1] is not None:
        return None
    if len(values) < MIN_SAMPLES:
        return None
    mean = sum(values) / len(values)
    sigma = _stdev(values)
    if sigma <= 0:
        return None
    return {
        "lsl": _round(mean - 4.5 * sigma),
        "usl": _round(mean + 4.5 * sigma),
        "target": _round(mean),
        "basis": "mean ± 4.5σ（目标 Cpk≈1.5）",
        "acceptance_allowed": False,
        "note": "试运行建议值，需工艺确认后才能作为工程限",
    }


def capability_trend(
    device_id: str,
    metric: str,
    *,
    index_type: str = "CPK",
    phase: str = "current",
    start: str = "",
    stop: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    snapshots = quality_store.series(table=origin["table"], column=origin["column"], limit=limit)
    points = [
        {
            "ts": row.get("ts"),
            "cp": row.get("cp"),
            "cpk": row.get("cpk"),
            "pp": row.get("pp"),
            "ppk": row.get("ppk"),
            "cpk_value": row.get("cpk"),
            "n": row.get("n"),
            "lsl": row.get("lsl"),
            "usl": row.get("usl"),
            "status": row.get("status"),
        }
        for row in snapshots
    ]
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric,
        "index_type": str(index_type or "CPK").upper(),
        "phase": phase or "current",
        "points": points,
        "items": points,
        "total": len(points),
        "start": start,
        "stop": stop,
    }


def capability_dashboard(
    *,
    device: str = "",
    index_type: str = "CPK",
    phase: str = "current",
    include_missing: bool = True,
) -> dict[str, Any]:
    latest = {}
    for row in quality_store.latest_by_key(limit=500):
        latest[(row.get("table_name"), row.get("column_name"))] = row
    rows: list[dict[str, Any]] = []
    for item in device_map.devices():
        device_id = str(item.get("deviceId"))
        if device and device_id.lower() != device.lower():
            continue
        for point in item.get("points") or []:
            if not point.get("analyzable", True):
                continue
            spec = _spec_of({"table": point.get("table"), "column": point.get("column")})
            snapshot = latest.get((point.get("table"), point.get("column")))
            requirement = _requirement({"table": point.get("table"), "column": point.get("column"), "param": point.get("param"), "unit": point.get("unit")}, spec)
            configured = bool(spec)
            if not configured and not include_missing:
                continue
            index_code = str(index_type or "CPK").upper()
            index_value = {
                "CPK": (snapshot or {}).get("cpk"),
                "CP": (snapshot or {}).get("cp"),
                "PPK": (snapshot or {}).get("ppk"),
                "PP": (snapshot or {}).get("pp"),
                # 旧快照没有存 CMK；返回 None 让前端显示 —，不能拿 CPK 冒充。
                "CMK": None,
            }.get(index_code)
            grade_code, grade_label = _grade(index_value)
            rows.append(
                {
                    "device_id": device_id,
                    "device_name": item.get("deviceName"),
                    "param": point.get("param"),
                    "metric_field": point.get("param"),
                    "property_name": point.get("propertyName"),
                    "table": point.get("table"),
                    "column": point.get("column"),
                    "unit": requirement["unit"],
                    "has_spec": requirement["has_spec"],
                    "limit_class": requirement["limit_class"],
                    "lsl": requirement["lsl"],
                    "usl": requirement["usl"],
                    "spec_configured": configured,
                    "status": (snapshot or {}).get("status") or ("spec_missing" if not configured else "not_calculated"),
                    "index_type": index_code,
                    "index_value": index_value,
                    "cpk_value": (snapshot or {}).get("cpk"),
                    "cp_value": (snapshot or {}).get("cp"),
                    "ppk_value": (snapshot or {}).get("ppk"),
                    "pp_value": (snapshot or {}).get("pp"),
                    "capability_level": grade_code,
                    "capability_level_label": grade_label,
                    "sample_size": (snapshot or {}).get("n"),
                    "calculated_at": (snapshot or {}).get("ts"),
                    "n": (snapshot or {}).get("n"),
                    "ts": (snapshot or {}).get("ts"),
                }
            )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "success": True,
        "index_type": str(index_type or "CPK").upper(),
        "phase": phase or "current",
        "items": rows,
        "total": len(rows),
        "status_counts": counts,
        "snapshot_count": quality_store.count(),
    }


def distribution(
    device_id: str,
    metric: str,
    *,
    window: str = "-30d",
    bins: int | None = None,
    start: str = "",
    stop: str = "",
    index_type: str = "CPK",
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    rows, window_info = _values(device_id, metric, start=start, stop=stop, window=window)
    values = [row["v"] for row in rows]
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    hist = _histogram(values, bins)
    block = _block(values, spec, origin)
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric,
        "index_type": str(index_type or "CPK").upper(),
        "status": block["status"] if values else "empty",
        "window": window_info,
        "spec": requirement,
        "distribution": hist,
        "capability": block,
        "lsl": requirement["lsl"],
        "usl": requirement["usl"],
        "target": requirement["target"],
    }


def _histogram(values: list[float], bins: int | None = None) -> dict[str, Any]:
    n = len(values)
    if not n:
        return {
            "histogram": {"edges": [], "counts": [], "centers": [], "bin_width": 0},
            "fit": {"mu": 0.0, "sigma": 0.0, "pdf": []},
            "normality": {"normal": False, "method": "none"},
            "stats": {"n": 0},
        }
    low, high = min(values), max(values)
    mean = sum(values) / n
    sigma = _stdev(values)
    if high <= low:
        high = low + 1.0
    count = int(bins) if bins else _fd_bins(values)
    count = max(2, min(200, count))
    width = (high - low) / count
    edges = [low + width * index for index in range(count + 1)]
    counts = [0] * count
    for value in values:
        index = int((value - low) / width)
        if index >= count:
            index = count - 1
        if index < 0:
            index = 0
        counts[index] += 1
    centers = [round((edges[index] + edges[index + 1]) / 2, 6) for index in range(count)]
    pdf: list[list[float]] = []
    if sigma > 0:
        step = (high - low) / 200 or 1.0
        for index in range(201):
            x = low + step * index
            density = math.exp(-0.5 * ((x - mean) / sigma) ** 2) / (sigma * math.sqrt(2 * math.pi))
            # 转成「同样本量纲」以便和柱高叠加：密度 × n × 组宽
            pdf.append([round(x, 6), round(density * n * width, 6)])
    return {
        "histogram": {
            "edges": [round(edge, 6) for edge in edges],
            "counts": counts,
            "centers": centers,
            "bin_width": round(width, 6),
        },
        "fit": {"mu": _round(mean) or 0.0, "sigma": _round(sigma) or 0.0, "pdf": pdf},
        "normality": _normality(values, mean, sigma),
        "stats": {
            "n": n,
            "mean": _round(mean),
            "stdev": _round(sigma),
            "std": _round(sigma),
            "min": low,
            "max": high,
            "p50": _round(_quantile(sorted(values), 0.5)),
            "median": _round(_quantile(sorted(values), 0.5)),
            "p1": _round(_quantile(sorted(values), 0.01)),
            "p99": _round(_quantile(sorted(values), 0.99)),
            "iqr": _round(
                _quantile(sorted(values), 0.75) - _quantile(sorted(values), 0.25)
            ),
            "cv": _round(sigma / mean) if mean else None,
        },
    }


def _fd_bins(values: list[float]) -> int:
    """Freedman–Diaconis 分箱（对偏态/离群比 Sturges 稳）。"""
    n = len(values)
    if n < 4:
        return max(2, n)
    ordered = sorted(values)
    iqr = _quantile(ordered, 0.75) - _quantile(ordered, 0.25)
    if iqr <= 0:
        return max(2, int(math.sqrt(n)))
    width = 2 * iqr / (n ** (1 / 3))
    if width <= 0:
        return max(2, int(math.sqrt(n)))
    return max(2, min(200, int(math.ceil((ordered[-1] - ordered[0]) / width))))


def _normality(values: list[float], mean: float, sigma: float) -> dict[str, Any]:
    """偏度/峰度粗判正态性（不做 K-S / Shapiro —— 需要额外依赖）。"""
    n = len(values)
    if n < 8 or sigma <= 0:
        return {"normal": False, "method": "insufficient", "note": "样本不足，未做正态性判断"}
    m3 = sum((value - mean) ** 3 for value in values) / n / (sigma ** 3)
    m4 = sum((value - mean) ** 4 for value in values) / n / (sigma ** 4)
    skew_ok = abs(m3) < 1.0
    kurt_ok = abs(m4 - 3.0) < 1.5
    return {
        "normal": bool(skew_ok and kurt_ok),
        "statistic": _round(m3),
        "p_value": None,
        "method": "skewness/kurtosis",
        "skewness": _round(m3),
        "kurtosis": _round(m4),
        "note": "" if (skew_ok and kurt_ok) else "分布偏斜或尖峰，Cpk 的可信度下降",
    }


def point_profile(
    device_id: str,
    metric: str,
    *,
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    bins: int | None = None,
    with_series: bool = True,
    series_limit: int = 500,
    index_types: str = "CPK,CMK",
    persist: bool = False,
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    rows, window_info = _values(device_id, metric, start=start, stop=stop, window=window)
    values = [row["v"] for row in rows]
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    block = _block(values, spec, origin)

    status = "ok"
    notes: list[str] = []
    if not values:
        status = "empty"
        notes.append("窗口内没有可用读数")
    elif len(values) < MIN_SAMPLES:
        status = "insufficient_samples"
        notes.append(f"只有 {len(values)} 个样本，至少需要 {MIN_SAMPLES} 个")
    elif not requirement["has_spec"]:
        status = "spec_missing"
        notes.append("未配置规范限，只能看趋势与波动，不能判定能力")
    if window_info["window_fallback"]:
        notes.append("请求的窗口在库内没有数据，已回落到实际可用区间")

    sigma_short, sigma_long, mr_bar, sigma_method, degraded, sigma_note = _sigma_pair(values)
    center = (sum(values) / len(values)) if values else None
    if center is not None and sigma_short > 0:
        control = {
            "cl": _round(center),
            "ucl": _round(center + 3 * sigma_short),
            "lcl": _round(center - 3 * sigma_short),
            "sigma": _round(sigma_short),
            "kind": "I-MR",
            "label": "3σ 控制限（样本标准差）",
            "chart_kind": "I",
        }
    else:
        control = {"cl": _round(center) if center is not None else None, "ucl": None, "lcl": None, "sigma": None, "kind": None, "label": None, "chart_kind": None}

    above = below = 0
    if values:
        for value in values:
            if requirement["usl"] is not None and value > requirement["usl"]:
                above += 1
            elif requirement["lsl"] is not None and value < requirement["lsl"]:
                below += 1
    total = len(values)
    if requirement["lsl"] is None and requirement["usl"] is None:
        # 没有规范限就没有「超规格」这个概念；0 会被读成「全部合格」。
        out_of_spec = {
            "count": None,
            "above": None,
            "below": None,
            "ratio": None,
            "lsl": None,
            "usl": None,
        }
    else:
        out_of_spec = {
            "count": above + below,
            "above": above,
            "below": below,
            "ratio": _round((above + below) / total) if total else None,
            "lsl": requirement["lsl"],
            "usl": requirement["usl"],
        }

    series = None
    stride = 1
    if with_series and rows:
        stride = max(1, math.ceil(len(rows) / max(1, int(series_limit or 500))))
        series = [
            {"t": ts_source._ms(ts_source._parse_time(row["t"])) or 0, "v": row["v"]}  # noqa: SLF001
            for row in rows[::stride]
        ]

    requested = ",".join(
        str(part).strip().upper() for part in str(index_types or "CPK,CMK").split(",") if str(part).strip()
    )
    # 取数上限是 20,000 行；如果点位全量比样本多，必须把“只是样本”说清楚，
    # 不能让页面把 20,000 当全窗口。
    try:
        full_count = int(
            (ts_source.point_stats(device_id).get(metric) or {}).get("count") or 0
        )
    except Exception:  # noqa: BLE001
        full_count = 0
    sample_meta = {
        "totalCount": full_count or None,
        "sampled": bool(full_count and full_count > len(values)),
        "sampleCoverage": (
            _round(len(values) / full_count, 4) if full_count else None
        ),
    }
    payload = {
        "success": True,
        "device_id": device_id,
        "param": metric,
        "metric_field": metric,
        "point": ts_source.point_meta(device_id, metric) if status != "empty" else None,
        "window": {
            **window_info,
            **sample_meta,
            "requested": {"window": window, "start": start, "stop": stop},
        },
        "spec": spec or None,
        "requirement": requirement,
        "status": status,
        "capability": block if "CPK" in requested or not requested else None,
        "capability_cmk": block if "CMK" in requested else None,
        "distribution": _histogram(values, bins),
        "control_limits": control,
        "out_of_spec": out_of_spec,
        "suggested_limits": _suggested(values, spec),
        "series": series,
        "series_stride": stride,
        "notes": notes,
        "violations": [],
    }
    if "CMK" in requested:
        payload["capability_cmk"] = {**block, "level": _grade(block.get("cmk"))[0], "level_label": _grade(block.get("cmk"))[1]}
    if persist and status == "ok":
        sqlite_store.execute(
            "INSERT INTO spc_limits (ts, table_name, column_name, chart_type, center, ucl, lcl, sigma, mr_bar, k, n, window_start, window_end, source, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                time.strftime("%Y-%m-%dT%H:%M:%S"),
                origin["table"],
                origin["column"],
                "I-MR",
                control["cl"],
                control["ucl"],
                control["lcl"],
                control["sigma"],
                _round(mr_bar),
                3.0,
                total,
                window_info["start"],
                window_info["end"],
                "point_profile",
                "",
            ],
        )
    return payload


# --------------------------------------------------------------------------- #
# SPC                                                                          #
# --------------------------------------------------------------------------- #


def spc_rules_payload() -> dict[str, Any]:
    return spc_rules.catalog()


#: 有理子组的候选容量。从小到大试，第一个让子组均值**自相关消失**的容量即为答案。
SUBGROUP_CANDIDATES = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 24, 30, 40, 60, 80, 120, 160, 240, 360, 480, 720)

#: 少于这么多子组，控制限没有统计意义。
MIN_SUBGROUPS = 20

#: 子组均值的 lag-1 自相关低于这个阈值才算「组内独立」。
ACF_THRESHOLD = 0.3


def _rational_subgroup(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, float]:
    """把逐点序列合并成**有理子组均值**序列，返回 ``(rows, 子组大小, 合并后 acf1)``。

    ## 为什么非做不可

    ``WeldSpeed`` 这类点位是按分钟采的连续量，实测 lag-1 自相关 **0.876** ——
    相邻两点几乎一样，相邻极差只有 0.44，于是 ``MR̄/1.128`` 算出 σ=0.39，而整体
    σ 是 3.07。用 0.39 画 3σ 控制限就是 ±1.2，5608 个点里 5610 次违规，图完全
    没有信息量。

    按子组（每 24 个相邻点取均值）合并后自相关掉到 0.05，子组均值近似独立，
    ``MR̄/1.128`` 与子组均值的标准差也对得上（1.22 vs 1.18）—— 这时候控制限才是
    控制限。

    ## 为什么取「第一个达标的 g」

    子组越大，控制限越迟钝（小偏移看不出来）。所以要**最小可行子组**，而不是
    固定 g=5 —— 固定 g=5 在这批数据上 acf 还有 0.47，仍然不够。
    """
    n = len(rows)
    values = [row["v"] for row in rows]
    if n <= MIN_SUBGROUPS:
        return (rows, 1, _acf1(values))

    chosen: tuple[list[dict[str, Any]], int, float] | None = None
    fallback: tuple[list[dict[str, Any]], int, float] | None = None
    for size in SUBGROUP_CANDIDATES:
        if n // size < MIN_SUBGROUPS:
            break
        thinned = [
            {"t": rows[index + size - 1]["t"], "v": sum(row["v"] for row in rows[index: index + size]) / size}
            for index in range(0, n - size + 1, size)
        ]
        correlation = _acf1([row["v"] for row in thinned])
        candidate = (thinned, size, correlation)
        fallback = candidate
        if correlation <= ACF_THRESHOLD:
            chosen = candidate
            break
    return chosen or fallback or (rows, 1, _acf1(values))


def _spc_payload(
    device_id: str,
    metric: str,
    *,
    chart_type: str,
    k: float,
    start: str,
    stop: str,
    with_violations: bool = True,
    save: bool = False,
    source: str = "calculated",
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    raw_rows, window_info = _values(device_id, metric, start=start, stop=stop, window="" if (start or stop) else "-30d")
    rows, subgroup_size, correlation = _rational_subgroup(raw_rows)
    values = [row["v"] for row in rows]
    spec = _spec_of(origin)
    requirement = _requirement(origin, spec)
    diffs = [abs(values[index] - values[index - 1]) for index in range(1, len(values))]
    mr_bar = sum(diffs) / len(diffs) if diffs else 0.0
    sigma = mr_bar / D2 if mr_bar > 0 else _stdev(values)
    center = sum(values) / len(values) if values else 0.0
    # 能力指数用**原始读数**算（Cp/Cpk 是过程能力，不能被子组合并放大 √g 倍）；
    # 控制限用**子组均值**算。两者本来就是两个问题。
    block = _block([row["v"] for row in raw_rows], spec, origin)
    caveats = list(block["caveats"])
    if subgroup_size > 1:
        caveats.append(
            f"逐点序列自相关明显（lag-1 ACF {_acf1([row['v'] for row in raw_rows]):.2f}），"
            f"已按每 {subgroup_size} 点合并成有理子组均值后再算控制限"
        )
    violations = (
        spc_rules.evaluate(
            values,
            center=center,
            sigma=sigma,
            lsl=requirement["lsl"],
            usl=requirement["usl"],
            target=requirement["target"],
            mr_values=diffs,
            cpk=block.get("cpk"),
        )
        if with_violations
        else []
    )
    points = [
        {
            "index": index,
            "ts": row["t"],
            "value": _round(row["v"]),
            "mr": _round(diffs[index - 1]) if index else None,
        }
        for index, row in enumerate(rows)
    ]
    payload = {
        "success": True,
        "device_id": device_id,
        "param": metric,
        "metric_field": metric,
        "chart_type": chart_type or "I-MR",
        "chart_kind": str(chart_type or "I-MR").split("-")[0],
        "source": source,
        "window": window_info,
        "n": len(values),
        "n_raw": len(raw_rows),
        "subgroup_size": subgroup_size,
        "acf1": _round(correlation),
        "center": _round(center),
        "cl": _round(center),
        "sigma": _round(sigma),
        "sigma_method": "MR_bar/1.128",
        "mr_bar": _round(mr_bar),
        "ucl": _round(center + k * sigma) if sigma > 0 else None,
        "lcl": _round(center - k * sigma) if sigma > 0 else None,
        "k": k,
        "lsl": requirement["lsl"],
        "usl": requirement["usl"],
        "target": requirement["target"],
        "spec": requirement,
        "points": points,
        "violations": violations,
        "violation_count": len(violations),
        "status": "ok" if len(values) >= MIN_SUBGROUPS else ("empty" if not values else "insufficient_samples"),
        "caveats": caveats,
    }
    if save:
        sqlite_store.execute(
            "INSERT INTO spc_limits (ts, table_name, column_name, chart_type, center, ucl, lcl, sigma, mr_bar, k, n, window_start, window_end, source, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                time.strftime("%Y-%m-%dT%H:%M:%S"),
                origin["table"],
                origin["column"],
                payload["chart_type"],
                payload["center"],
                payload["ucl"],
                payload["lcl"],
                payload["sigma"],
                payload["mr_bar"],
                float(k),
                payload["n"],
                window_info["start"],
                window_info["end"],
                source,
                "",
            ],
        )
        payload["saved"] = True
    return payload


def spc_control_limits(
    device_id: str,
    metric: str,
    *,
    source: str = "calculated",
    chart_type: str = "I-MR",
    k: float = 3.0,
    start: str = "",
    stop: str = "",
    save: bool = False,
    with_violations: bool = False,
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    if source == "history":
        rows = sqlite_store.query(
            "SELECT * FROM spc_limits WHERE table_name = ? AND column_name = ? "
            "ORDER BY id DESC LIMIT 1",
            [origin["table"], origin["column"]],
        )
        if rows:
            row = rows[0]
            return {
                "success": True,
                "device_id": device_id,
                "metric_field": metric,
                "source": "history",
                "chart_type": row.get("chart_type"),
                "cl": row.get("center"),
                "center": row.get("center"),
                "ucl": row.get("ucl"),
                "lcl": row.get("lcl"),
                "sigma": row.get("sigma"),
                "mr_bar": row.get("mr_bar"),
                "k": row.get("k"),
                "n": row.get("n"),
                "ts": row.get("ts"),
                "window": {"start": row.get("window_start"), "end": row.get("window_end")},
            }
    payload = _spc_payload(
        device_id,
        metric,
        chart_type=chart_type,
        k=float(k),
        start=start,
        stop=stop,
        with_violations=with_violations,
        save=save,
        source=source,
    )
    return payload


def spc_chart_data(
    device_id: str,
    metric: str,
    *,
    chart_type: str = "I-MR",
    k: float = 3.0,
    start: str = "",
    stop: str = "",
) -> dict[str, Any]:
    return _spc_payload(
        device_id,
        metric,
        chart_type=chart_type,
        k=float(k),
        start=start,
        stop=stop,
        with_violations=True,
    )


def spc_calculate(
    device_id: str,
    metric: str,
    *,
    chart_type: str = "I-MR",
    k: float = 3.0,
    start: str = "",
    stop: str = "",
    save: bool = False,
) -> dict[str, Any]:
    return _spc_payload(
        device_id,
        metric,
        chart_type=chart_type,
        k=float(k),
        start=start,
        stop=stop,
        with_violations=True,
        save=save,
        source="calculated",
    )


def spc_history(
    device_id: str,
    metric: str,
    *,
    chart_type: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    origin = _origin(device_id, metric)
    sql = (
        "SELECT * FROM spc_limits WHERE table_name = ? AND column_name = ?"
    )
    params: list[Any] = [origin["table"], origin["column"]]
    if chart_type:
        sql += " AND chart_type = ?"
        params.append(chart_type)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 50), 500)))
    rows = sqlite_store.query(sql, params)
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric,
        "items": rows,
        "total": len(rows),
    }


# --------------------------------------------------------------------------- #
# 派生限（bootstrap）                                                          #
# --------------------------------------------------------------------------- #


def bootstrap_preview(body: dict[str, Any], *, dry_run: bool = True) -> dict[str, Any]:
    """由实测基准派生试运行限。

    ``LSL = 中心 - k·σ`` / ``USL = 中心 + k·σ``，其中 σ 用**稳健 σ（1.4826·MAD）**
    —— 有离群点时经典标准差会把限值拉得很宽，看上去「能力很好」但其实是假象。
    """
    device_id = str(body.get("device_id") or "").strip()
    wanted = body.get("params") or []
    if isinstance(wanted, str):
        wanted = [part.strip() for part in wanted.split(",") if part.strip()]
    target_cpk = float(body.get("target_cpk") or 1.33)
    raw_k = body.get("k")
    # 用户选的是目标 Cpk；未显式给 k 时必须按 k=3×target_cpk 派生，
    # 否则 target_cpk=1.33 实际仍按 3σ（约 Cpk 1.0）算限值。
    k = float(raw_k) if raw_k not in (None, "", 0) else 3.0 * target_cpk
    min_n = int(body.get("min_n") or MIN_SAMPLES)
    start = str(body.get("start") or "")
    stop = str(body.get("stop") or "")

    devices = [device_map.require_device(device_id)] if device_id else device_map.devices()
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for item in devices:
        for point in item.get("points") or []:
            param = str(point.get("param"))
            if wanted and param not in wanted:
                continue
            if not point.get("analyzable", True):
                skipped.append({"device_id": item.get("deviceId"), "param": param, "reason": "不可统计点位"})
                continue
            try:
                rows = ts_source.values(str(item.get("deviceId")), param, start=start, stop=stop, limit=20000)
            except ApiError as exc:
                skipped.append({"device_id": item.get("deviceId"), "param": param, "reason": exc.message})
                continue
            values = [row["v"] for row in rows]
            if len(values) < min_n:
                skipped.append({"device_id": item.get("deviceId"), "param": param, "reason": f"样本 {len(values)} < {min_n}"})
                continue
            stable = _mad_sigma(values)
            classic = _stdev(values)
            if stable <= 0:
                skipped.append({"device_id": item.get("deviceId"), "param": param, "reason": "读数无波动，无法派生限值"})
                continue
            center = _median(values)
            half = k * stable
            lsl = _round(center - half)
            usl = _round(center + half)
            items.append(
                {
                    "device_id": item.get("deviceId"),
                    "param": param,
                    "param_name": point.get("propertyName"),
                    "unit": point.get("unit") or None,
                    "decimals": 3,
                    "n": len(values),
                    "center": _round(center),
                    "sigma": _round(stable),
                    "sigma_method": "1.4826*MAD",
                    "sigma_classic": _round(classic),
                    "level_shift": bool(classic > 0 and abs(stable - classic) / classic > 0.3),
                    "k": k,
                    "target_cpk": target_cpk,
                    "lsl": lsl,
                    "usl": usl,
                    "target": _round(center),
                    "sided": "two",
                    "step": None,
                    "clamped_lsl": lsl,
                    "clamped_usl": usl,
                    "bounds_source": "mad",
                    "baseline_start": rows[0]["t"] if rows else "",
                    "baseline_end": rows[-1]["t"] if rows else "",
                    "baseline_out_ratio": None,
                    "baseline_out_above": 0,
                    "baseline_out_below": 0,
                    "baseline_cpk": None,
                    "baseline_cp": None,
                    "baseline_grade": None,
                    "modality": None,
                    "flags": ["level_shift"] if (classic > 0 and abs(stable - classic) / classic > 0.3) else [],
                    "review_hint": "限值由历史基准派生，必须工艺确认后才能转工程限",
                    "pipeline_info": {"table": point.get("table"), "column": point.get("column")},
                }
            )

    payload = {
        "success": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "k": k,
        "target_cpk": target_cpk,
        "min_n": min_n,
        "clamp": False,
        "window": {"start": start, "end": stop, "source": "explicit" if (start or stop) else "all"},
        "bounds_source": "mad",
        "total": len(items) + len(skipped),
        "analyzable": len(items),
        "items": items,
        "skipped": skipped,
        "dry_run": dry_run,
    }
    if not dry_run:
        keys = body.get("keys") or []
        force = bool(body.get("force"))
        applied: list[str] = []
        for row in items:
            key = f"{row['device_id']}/{row['param']}"
            if keys and key not in keys:
                continue
            origin = _origin(row["device_id"], row["param"])
            existing = spec_store.get(origin["table"], origin["column"])
            if existing and str(existing.get("limit_class") or "") == "engineering":
                payload.setdefault("config", {})
                continue
            if existing and not force:
                continue
            spec_store.upsert(
                origin["table"],
                origin["column"],
                lsl=row["lsl"],
                usl=row["usl"],
                target=row["target"],
                unit=row["unit"] or "",
                note="由历史基准派生（试运行限）",
                source="bootstrap",
                limit_class="provisional",
                source_type="derived",
            )
            applied.append(key)
        payload["applied"] = applied
        payload["applied_count"] = len(applied)
        payload["revision"] = spec_store.revision()
    return payload


def bootstrap_apply(body: dict[str, Any]) -> dict[str, Any]:
    return bootstrap_preview(body, dry_run=False)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _mad_sigma(values: list[float]) -> float:
    if len(values) < 3:
        return _stdev(values)
    center = _median(values)
    deviations = [abs(value - center) for value in values]
    return 1.4826 * _median(deviations)
