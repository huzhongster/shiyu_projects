# -*- coding: utf-8 -*-
"""services.ts_anomaly —— 设备时序异常检测编排层。

职责：
* 按任意时间区间取数（原始/小时聚合）并调用 ``jac_ts_anomaly`` 纯算法；
* 生成前端检测 payload（摘要 / 异常点 / 异常段 / 基线）；
* 生成巡检 Finding（``ts_limit`` / ``ts_anomaly`` 两种 kind）；
* 解析设备码 → 子表（支持子表名、``区域/系统/设备`` uid、device_code）。

口径红线：
* 检测只用 ``run_state=1`` 的运行样本；启停瞬态由 ``jac_ts_anomaly`` 的阈值配置兜底；
* 不按 ``quality=0`` 过滤（当前 ``quality=2`` 只表示 bearing_index 语义待确认）；
* 前端即时检测只读；写告警池只发生在巡检 scanner。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from core.api_errors import bad_param, not_found
from routes.api_v1.envelope import fmt_time, nn, now, parse_time
from services import production_mask as pm
from services import ts_tdengine as td

try:  # 包内相对导入
    from skills._shared import jac_dict, jac_ts_anomaly
except ImportError:  # pragma: no cover
    import jac_dict  # type: ignore[no-redef]
    import jac_ts_anomaly  # type: ignore[no-redef]

__all__ = [
    "DEFAULT_DAYS",
    "MAX_RAW_POINTS",
    "detect_point",
    "detect_device",
    "scan_window",
    "summary_window",
    "rule_catalog",
    "resolve_entities",
    "entity_meta",
]

DEFAULT_DAYS = 1
#: 单系列一次取原始读数的上限；超过后改走小时聚合（粗粒度）
MAX_RAW_POINTS = 20000

_RULE_NAMES = {
    "TS-LIMIT-HIGH": "越上限",
    "TS-LIMIT-LOW": "越下限",
    "TS-OUTLIER": "野值",
    "TS-JITTER": "抖动",
    "TS-JITTER-ABN": "异常抖动",
    "TS-DRIFT": "趋势漂移",
    "TS-STUCK": "卡滞/死值",
    "TS-MISSING": "缺测",
    "TS-SHIFT": "台阶突变",
}
_TYPE_TO_RULE = {
    "jitter": "TS-JITTER",
    "abnormal_jitter": "TS-JITTER-ABN",
    "drift": "TS-DRIFT",
    "stuck": "TS-STUCK",
    "missing": "TS-MISSING",
    "shift": "TS-SHIFT",
}
_SEVERITY_ORDER = {"预警": 1, "判异": 2, "红灯": 3}


# ============================================================
# 基础解析
# ============================================================
def _registry() -> dict[str, Any]:
    return td.registry()


def entity_meta(entity: str) -> dict[str, Any]:
    """子表名 → 设备元信息（uid/device_code/area/system_kind/columns）。"""
    item = (_registry().get("items") or {}).get(str(entity or "").strip()) or {}
    if not item:
        return {"entity": entity}
    return {
        "entity": entity,
        "uid": str(item.get("physical_key") or "").replace("|", "/"),
        "device_code": item.get("device_code"),
        "device_name": item.get("device_name"),
        "device_type": item.get("device_type"),
        "device_class": item.get("device_class"),
        "area_code": item.get("area_code"),
        "area_name": item.get("area_name"),
        "system_code": item.get("system_code"),
        "system_kind": item.get("system_kind"),
        "columns": list(item.get("columns") or []),
    }


def resolve_entities(code: str | None) -> list[str]:
    """设备码/uid/子表名 → 子表列表；找不到抛 404。

    匹配规则统一收在 :func:`jac_dict.resolve_equipment`，这里只负责把
    "空值/无命中"翻译成 HTTP 层可用的 400/404。
    """
    raw = str(code or "").strip()
    if not raw:
        raise bad_param("缺少设备标识", hint="传子表名、区域/系统/设备 uid 或 device_code")
    hits = jac_dict.resolve_equipment(raw)
    if hits:
        return sorted({str(item["subtable_name"]) for item in hits})
    raise not_found(f"设备 {raw} 不存在", hint="可用 /ts/points 查看子表名与设备编码")


def _metric_columns(rules: dict[str, Any] | None = None) -> dict[str, str]:
    cfg = rules or jac_ts_anomaly.load_rules()
    return dict(cfg.get("metric_columns") or {})


def _apply_production_mask(
    rows: list[dict[str, Any]],
    meta: dict[str, Any],
    metric: str,
    *,
    mask_rules: dict[str, Any],
    windows: list[dict[str, Any]],
    override: str | None = None,
) -> dict[str, Any]:
    if not rows:
        return {"kept": rows, "excluded": [], "decisions": [], "meta": None}
    def _calendar(dev: dict[str, Any], day):
        return pm.calendar_view(dev, day, rules=mask_rules)
    return pm.evaluate_series(
        rows, meta, metric=metric, rules=mask_rules, windows=windows,
        calendar=_calendar, mode_override=override,
    )


def _mask_context(
    params: dict[str, Any], start_ms: int, stop_ms: int,
) -> tuple[dict[str, Any], list[dict[str, Any]], str | None, bool]:
    mask_rules = pm.load_rules()
    override = "off" if params.get("nonprod_mask") is False else (
        str(params.get("nonprod_mode") or "") or None
    )
    global_enabled = bool(mask_rules.get("enabled", True))
    global_mode = str(mask_rules.get("mode") or "enforce").lower()
    active = global_enabled and global_mode != "off" and override != "off"
    windows: list[dict[str, Any]] = []
    if active:
        try:
            windows = pm.load_windows_in_range(start_ms, stop_ms)
        except Exception:  # noqa: BLE001 - 掩码窗口读取失败 fail-open
            windows = []
    return mask_rules, windows, override, active


def _parse_bounds(start: Any, end: Any, days: int, *, anchor: str = "data_end") -> tuple[int, int]:
    """解析时间窗为毫秒。

    ``anchor=data_end`` 时未给 start/end 以 TDengine 数据末端为锚（演示库不是今天）；
    ``anchor=now`` 用真实时钟（生产接入实时数据后使用）。
    """
    src = "equip"
    s = parse_time(start)
    e = parse_time(end, end_of_day=True)
    latest = td.latest_ts(src)
    if anchor == "data_end" and latest is None:
        latest = int(now().timestamp() * 1000)
    if e is None:
        e = datetime.fromtimestamp(latest / 1000) if latest else now()
    if s is None:
        n = max(1, int(days or DEFAULT_DAYS))
        # 与 /ts/samples 口径一致：days=7 表示完整 7×24 h，而不是 6 天 + 1 分钟
        s = e - timedelta(days=n)
    if s > e:
        raise bad_param("start 晚于 end", detail={"start": fmt_time(s), "end": fmt_time(e)})
    return int(s.timestamp() * 1000), int(e.timestamp() * 1000)


def _fmt_ms(ms: Any) -> str | None:
    if ms is None:
        return None
    try:
        return fmt_time(int(ms))
    except Exception:  # noqa: BLE001
        return None


def _param_meta(entity: str, param: str) -> dict[str, Any]:
    meta = entity_meta(entity)
    col = str(param or "").strip()
    return {
        "label": td.label_of(col) or col,
        "unit": td.unit_of(col) or "",
        "metric": jac_ts_anomaly.metric_of_column(col) or "",
        "device": meta,
    }


# ============================================================
# 单系列检测
# ============================================================
def detect_point(
    entity: str,
    param: str,
    *,
    start: Any = None,
    end: Any = None,
    days: int = DEFAULT_DAYS,
    run_state: int = 1,
    methods: list[str] | None = None,
    baseline_days: int = 1,
    include_samples: bool = False,
    anchor: str = "data_end",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """单系列检测（前端任意区间 + 技能/子 Agent 共用）。"""
    sub = str(entity or "").strip()
    col = str(param or "").strip()
    if sub not in (_registry().get("items") or {}):
        raise not_found(f"子表 {sub} 不存在")
    if col not in td.registry()["items"][sub].get("columns", []):
        raise bad_param(f"设备 {sub} 没有测点列 {col}", detail={"known": td.registry()["items"][sub].get("columns", [])})
    meta = _param_meta(sub, col)
    metric = meta["metric"]
    if not metric:
        raise bad_param(f"列 {col} 不是六测点白名单列")

    start_ms, stop_ms = _parse_bounds(start, end, days, anchor=anchor)
    span_ms = max(stop_ms - start_ms, 0)
    notes: list[str] = []
    # 用户选了比数据范围更大的区间（例如 4 个月）时，先裁到该曲线真实首末时间。
    # 否则「跨度 > 7 天」会误触发小时聚合，而当前实际数据窗口较短，越限的分钟级
    # 持续时长被压缩成 1~2 个小时点，dwell 判据会把注水异常漏掉。
    first_ms, last_ms = td.series_span("equip", sub, col)
    if first_ms is not None and last_ms is not None:
        clipped_start = max(start_ms, first_ms)
        clipped_stop = min(stop_ms, last_ms)
        if clipped_start <= clipped_stop:
            if clipped_start != start_ms or clipped_stop != stop_ms:
                notes.append(
                    f"请求窗口超出该曲线数据范围，已裁剪到 {_fmt_ms(clipped_start)} ~ {_fmt_ms(clipped_stop)}。"
                )
            start_ms, stop_ms = clipped_start, clipped_stop
            span_ms = max(stop_ms - start_ms, 0)
        else:
            notes.append(
                f"请求窗口与数据范围无重叠（数据 {_fmt_ms(first_ms)} ~ {_fmt_ms(last_ms)}）。"
            )
    coarse = span_ms > 7 * 86400000
    # run_state=1 会剔除班次停机段；缺测判定必须基于全量行，否则每个班次间隙都会被误报。
    if run_state is not None:
        methods = [m for m in (methods or ["limit", "jitter", "ajit", "outlier", "drift", "stuck"])
                   if m != "missing"]
        notes.append("按 run_state=1 过滤后不做缺测判定（班次停机不属于测点缺测）。")
    current = td.raw_window("equip", (start_ms, stop_ms), sub, col,
                            run_state=run_state, limit=MAX_RAW_POINTS + 1)
    if len(current) > MAX_RAW_POINTS:
        coarse = True
    if coarse:
        # 长窗口用小时聚合：只保留 limit/drift/stuck/missing，抖动/野值在小时均值上不可信
        hourly = td.hourly_window("equip", (start_ms, stop_ms), [col],
                                  run_state=run_state, entities=[sub])
        current = (hourly.get(sub, {}) or {}).get(col, [])
        methods = [m for m in (methods or ["limit", "drift", "stuck", "missing"])
                   if m in ("limit", "drift", "stuck", "missing")]
        notes.append("窗口超过 7 天或原始点超过 20000，已改用小时聚合；抖动/异常抖动/野值不参与判定。")

    b_start = start_ms - max(1, int(baseline_days or 1)) * 86400000
    b_stop = start_ms - 1000
    baseline = td.raw_window("equip", (b_start, b_stop), sub, col,
                             run_state=run_state, limit=MAX_RAW_POINTS)
    baseline_values = [r["value"] for r in baseline]
    if not baseline_values:
        notes.append("基线窗口无运行样本，本次以当前窗口自身作基线（相对结论）。")

    times = [int(r["tsMs"]) for r in current]
    values = [float(r["value"]) for r in current]
    out = jac_ts_anomaly.detect_series(
        times, values, metric=metric, rules=rules,
        baseline_values=baseline_values or None,
        system_kind=(meta.get("device") or {}).get("system_kind"),
        device_uid=(meta.get("device") or {}).get("uid"),
        options={"methods": methods} if methods is not None else None,
    )
    jac_ts_anomaly.format_payload(out, fmt_time=_fmt_ms)
    out.update({
        "source": "equip",
        "entity": sub,
        "param": col,
        "label": meta["label"],
        "unit": meta["unit"],
        "coarse": coarse,
        "window": {
            "startMs": start_ms, "stopMs": stop_ms,
            "start": _fmt_ms(start_ms), "stop": _fmt_ms(stop_ms),
            "spanHours": round(span_ms / 3600000.0, 2),
        },
        "baselineWindow": {
            "startMs": b_start, "stopMs": b_stop,
            "start": _fmt_ms(b_start), "stop": _fmt_ms(b_stop),
            "n": len(baseline_values),
        },
        "dataWindow": {
            "firstTsMs": times[0] if times else None,
            "lastTsMs": times[-1] if times else None,
            "firstAt": _fmt_ms(times[0]) if times else None,
            "lastAt": _fmt_ms(times[-1]) if times else None,
        },
        "notes": list(out.get("notes") or []) + notes,
        "device": meta.get("device"),
        "rulesNature": (jac_ts_anomaly.load_rules().get("_meta") or {}).get("nature", "建议"),
    })
    if include_samples:
        out["samples"] = [{"tsMs": t, "value": round(v, 4)} for t, v in zip(times, values)]
    return out


# ============================================================
# 设备级检测
# ============================================================
def detect_device(
    code: str,
    *,
    start: Any = None,
    end: Any = None,
    days: int = DEFAULT_DAYS,
    metrics: list[str] | None = None,
    run_state: int = 1,
    methods: list[str] | None = None,
    include_samples: bool = False,
    anchor: str = "data_end",
) -> dict[str, Any]:
    """设备级检测：对一台设备的所有可用六测点做单系列检测并汇总。"""
    entities = resolve_entities(code)
    rules = jac_ts_anomaly.load_rules()
    allowed = set(_metric_columns(rules).values())
    wanted = [str(m).strip() for m in (metrics or []) if str(m).strip()]
    results: list[dict[str, Any]] = []
    notes: list[str] = []
    seen_metrics: set[str] = set()
    for sub in entities:
        meta = entity_meta(sub)
        cols = [c for c in (meta.get("columns") or []) if c in allowed]
        if wanted:
            cols = [c for c in cols if c in wanted or jac_ts_anomaly.metric_of_column(c) in wanted]
        # 优先使用 bearing_temp_c；没有时用 bearing_index 作为 BRG_INDEX
        if "bearing_temp_c" in cols and "bearing_index" in cols:
            cols = [c for c in cols if c != "bearing_index"]
        for col in cols:
            try:
                item = detect_point(sub, col, start=start, end=end, days=days,
                                    run_state=run_state, methods=methods,
                                    include_samples=include_samples, anchor=anchor)
            except Exception as exc:  # noqa: BLE001 - 单测点失败不拖垮整机
                notes.append(f"{sub}|{col}: {type(exc).__name__}: {exc}")
                continue
            results.append(item)
            if item.get("metric"):
                seen_metrics.add(item["metric"])
    if not results:
        raise not_found(f"设备 {code} 没有可检测的六测点", hint="确认设备是否有 temp_c/current_a/speed_rpm/vib_mm_s/unbalance_um/bearing_temp_c")
    worst = max((r.get("summary", {}).get("verdict") for r in results),
                key=lambda v: {"insufficient": 0, "normal": 1, "warning": 2, "abnormal": 3}.get(v, 0))
    return {
        "code": code,
        "entities": [entity_meta(e) for e in entities],
        "metrics": sorted(seen_metrics),
        "results": results,
        "summary": {
            "nParams": len(results),
            "verdict": worst,
            "abnormal": sum(1 for r in results if r.get("summary", {}).get("verdict") == "abnormal"),
            "warning": sum(1 for r in results if r.get("summary", {}).get("verdict") == "warning"),
            "insufficient": sum(1 for r in results if r.get("summary", {}).get("insufficient")),
        },
        "notes": notes,
        "generatedAt": fmt_time(now()),
    }


# ============================================================
# 规则字典
# ============================================================
_RULE_CATALOG: list[dict[str, Any]] = [
    {
        "code": "TS-LIMIT-HIGH", "name": "越上限", "detector": "limit",
        "algorithm": "静态阈值（absolute）或相对基线阈值（relative，基线中位数 × 系数）；连续 dwell_min 分钟越限才记为越限段。",
    },
    {
        "code": "TS-LIMIT-LOW", "name": "越下限", "detector": "limit",
        "algorithm": "静态下限或相对基线下限；连续 dwell_min 分钟低于下限才记为越限段。",
    },
    {
        "code": "TS-JITTER", "name": "抖动", "detector": "jitter",
        "algorithm": "滚动窗口 MADF 波动指数 JI，相对基线 MADF 放大 ≥ ji；FR（翻转率）作辅助证据；持续 persist_points 点成段。",
    },
    {
        "code": "TS-JITTER-ABN", "name": "异常抖动", "detector": "ajit",
        "algorithm": "短窗标准差 / 长窗基线标准差 ≥ k_aji，且幅度 ≥ a_min（或相对值），连续 min_windows 个窗口才判异常抖动。",
    },
    {
        "code": "TS-OUTLIER", "name": "野值", "detector": "outlier",
        "algorithm": "稳健 Z（MAD）+ Hampel 邻域 + 绝对跳变三票中至少两票；单点/短簇报野值，连续 ≥3 点转 TS-SHIFT。",
    },
    {
        "code": "TS-DRIFT", "name": "漂移", "detector": "drift",
        "algorithm": "滑动窗口最小二乘线性拟合；|斜率| ≥ slope_per_hour 且 R² ≥ min_r2 才判漂移。",
    },
    {
        "code": "TS-STUCK", "name": "卡滞", "detector": "stuck",
        "algorithm": "连续 points 个点的极差 ≤ spread，且基线本身有波动（排除真实恒定值）。",
    },
    {
        "code": "TS-MISSING", "name": "缺测", "detector": "missing",
        "algorithm": "相邻采样间隔 > gap_factor × 中位间隔，或整窗缺失率 > max_missing_pct。",
    },
    {
        "code": "TS-SHIFT", "name": "台阶突变", "detector": "outlier",
        "algorithm": "野值检测连续 ≥3 点同向偏离，判定为真实台阶/突变，而不是单点野值。",
    },
]


def rule_catalog() -> dict[str, Any]:
    """返回前端“规则详情”弹窗所需的规则码、算法说明与各测点生效阈值。"""
    rules = jac_ts_anomaly.load_rules()
    defaults = rules.get("defaults") or {}
    out: list[dict[str, Any]] = []
    for meta in _RULE_CATALOG:
        metrics: dict[str, Any] = {}
        for metric, cfg in defaults.items():
            det = (cfg or {}).get(meta["detector"])
            if isinstance(det, dict):
                metrics[metric] = det
        out.append({**meta, "metrics": metrics})
    m = rules.get("_meta") or {}
    return {
        "source": "conf/ts_anomaly_rules.json",
        "version": m.get("version"),
        "nature": m.get("nature") or "建议",
        "tuningNote": m.get("tuning_note"),
        "rules": out,
    }


# ============================================================
# 巡检扫描
# ============================================================
def _dedupe_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 fingerprint 四元组去重；同键保留等级更高/时间更晚的一条。"""
    best: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for f in findings:
        key = (str(f.get("kind") or ""), str(f.get("subject") or ""),
               str(f.get("rule_code") or ""), str(f.get("bucket") or ""))
        cur = best.get(key)
        if cur is None:
            best[key] = f
            continue
        cur_rank = _SEVERITY_ORDER.get(str(cur.get("level")), 0)
        new_rank = _SEVERITY_ORDER.get(str(f.get("level")), 0)
        if new_rank > cur_rank or (new_rank == cur_rank and
                                   str(f.get("occurred_at") or "") > str(cur.get("occurred_at") or "")):
            best[key] = f
    return list(best.values())


def _finding(
    *,
    kind: str,
    entity: str,
    param: str,
    metric: str,
    label: str,
    unit: str,
    level: str,
    rule_code: str,
    value: Any,
    threshold: Any,
    bucket: str,
    occurred_at: str | None,
    detail: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    device = entity_meta(entity)
    name = device.get("device_name") or device.get("device_code") or entity
    return {
        "kind": kind,
        "level": level if level in ("红灯", "判异", "预警") else "预警",
        "source": "设备时序",
        "subject": f"{entity}|{param}"[:64],
        "title": f"{name} {label} {_RULE_NAMES.get(rule_code, rule_code)}"[:255],
        "detail": detail[:1000],
        "metric": metric or param,
        "value": value,
        "threshold": threshold,
        "rule_code": rule_code,
        "rule_name": _RULE_NAMES.get(rule_code, rule_code)[:64],
        "bucket": bucket,
        "occurred_at": occurred_at,
        "payload": payload,
    }


def scan_window(
    params: dict[str, Any] | None = None,
    *,
    anchor: str = "data_end",
) -> dict[str, Any]:
    """周期巡检扫描：返回 findings（不写库，写库由 services.inspect 做）。

    params:
        window_minutes / baseline_hours / metrics / entities / run_state /
        methods / max_series / max_findings / min_samples
    """
    p = dict(params or {})
    window_min = max(1, int(p.get("window_minutes") or 60))
    baseline_h = max(1, int(p.get("baseline_hours") or 24))
    run_state = int(p.get("run_state", 1))
    max_series = max(1, int(p.get("max_series") or 500))
    max_findings = max(1, int(p.get("max_findings") or 200))
    methods = p.get("methods") or ["limit", "jitter", "ajit", "outlier", "drift", "stuck"]
    series_detail = bool(p.get("series_detail"))
    if run_state is not None:
        methods = [m for m in methods if m != "missing"]
    rules = jac_ts_anomaly.load_rules()
    metric_cols = _metric_columns(rules)
    wanted_metrics = [str(m).strip() for m in (p.get("metrics") or list(metric_cols)) if str(m).strip()]
    wanted_cols = [metric_cols[m] for m in wanted_metrics if m in metric_cols]
    if not wanted_cols:
        wanted_cols = list(metric_cols.values())

    if p.get("start") or p.get("end"):
        start_ms, stop_ms = _parse_bounds(p.get("start"), p.get("end"), int(p.get("days") or 1), anchor=anchor)
    else:
        latest = td.latest_ts("equip", run_state=run_state)
        if latest is None:
            latest = td.latest_ts("equip")
        if latest is None:
            return {"findings": [], "scanned": 0, "watermark": None,
                    "note": "TDengine 无数据", "window": None}
        stop_ms = latest if anchor == "data_end" else int(now().timestamp() * 1000)
        start_ms = stop_ms - window_min * 60000
    b_stop = start_ms - 1000
    notes: list[str] = []
    # 快照响应要同时标注“最后样本”和“最后运行样本”，不能只拿请求右端冒充 dataEnd
    last_sample = td.latest_ts("equip")
    last_run = td.latest_ts("equip", run_state=run_state)
    # snapshot 任务同时含 limit 与事件型方法；只要方法里出现非 limit，基线就必须用原始点
    event_mode = (p.get("mode") or "") in ("event", "ts_anomaly", "snapshot") or any(
        str(m) != "limit" for m in methods
    )
    # 事件型（抖动/野值）的基线必须是原始点：小时均值会把分钟级抖动抹平，
    # 导致正常噪声的 robustZ/JI 被放大成大片误报。取最近 2h 原始点即可。
    baseline_used_h = max(1, min(baseline_h, 2)) if event_mode else baseline_h
    b_start = b_stop - baseline_used_h * 3600000
    entities = p.get("entities")
    if entities:
        entities = [sub for code in entities for sub in resolve_entities(code)]
    mask_rules, mask_windows, mask_override, mask_active = _mask_context(
        p, start_ms, stop_ms,
    )
    current = td.batch_raw_window("equip", (start_ms, stop_ms), wanted_cols,
                                  run_state=run_state, entities=entities,
                                  max_rows=max(50000, max_series * 200),
                                  with_context=mask_active)
    if event_mode:
        baseline = td.batch_raw_window("equip", (b_start, b_stop), wanted_cols,
                                       run_state=run_state, entities=entities,
                                       max_rows=max(20000, max_series * 300),
                                       with_context=mask_active)
        notes.append(f"事件型基线使用最近 {baseline_used_h}h 原始点（避免小时均值抹平抖动）。")
    else:
        baseline = td.hourly_window("equip", (b_start, b_stop), wanted_cols,
                                    run_state=run_state, entities=entities,
                                    max_rows=max(20000, max_series * 100))
    findings: list[dict[str, Any]] = []
    mask_stats = {
        "maskVersion": pm.mask_version(mask_rules),
        "mode": mask_override or str(mask_rules.get("mode") or "enforce"),
        "skippedNonProduction": 0,
        "maskedSamples": 0,
        "wouldExcludeSamples": 0,
        "seriesMasked": 0,
        "manualOverrides": [],
    }
    # 每个已扫描序列的轻量判定（实体/测点/结论/样本数）。默认不返回，
    # 只在前端要画「全厂测点矩阵」时通过 include_series=1 打开；
    # 这样 services.inspect 等既有调用方的响应形状完全不变。
    series_out: list[dict[str, Any]] = []
    scanned = 0
    for sub in sorted(current):
        if scanned >= max_series:
            notes.append(f"达到 max_series={max_series}，其余系列未扫描")
            break
        for col in wanted_cols:
            rows = (current.get(sub, {}) or {}).get(col) or []
            if not rows:
                continue
            scanned += 1
            metric = jac_ts_anomaly.metric_of_column(col) or ""
            meta = entity_meta(sub)
            mask_info = None
            if mask_active:
                masked = _apply_production_mask(
                    rows, meta, metric, mask_rules=mask_rules,
                    windows=mask_windows, override=mask_override,
                )
                mask_info = masked.get("meta")
                if mask_info:
                    mask_stats["maskedSamples"] += int(mask_info.get("excluded") or 0)
                    mask_stats["wouldExcludeSamples"] += int(mask_info.get("wouldExclude") or 0)
                    mask_stats["seriesMasked"] += 1 if int(mask_info.get("wouldExclude") or 0) else 0
                    for ov in (mask_info.get("manualOverrides") or []):
                        if isinstance(ov, dict) and ov.get("id") not in {
                            x.get("id") for x in mask_stats["manualOverrides"]
                        }:
                            mask_stats["manualOverrides"].append(ov)
                rows = masked.get("kept") or []
                if not rows:
                    mask_stats["skippedNonProduction"] += 1
                    if p.get("include_series") or series_detail:
                        series_out.append({
                            "entity": sub, "param": col, "metric": metric,
                            "uid": meta.get("uid"), "deviceCode": meta.get("device_code"),
                            "deviceName": meta.get("device_name"), "area": meta.get("area_name"),
                            "verdict": "non_production_skipped", "n": 0,
                            "counts": {}, "mask": mask_info,
                        })
                    continue
            base_rows = (baseline.get(sub, {}) or {}).get(col) or []
            if mask_active and base_rows:
                base_masked = _apply_production_mask(
                    base_rows, meta, metric, mask_rules=mask_rules,
                    windows=mask_windows, override=mask_override,
                )
                base_rows = base_masked.get("kept") or []
            base_vals = [r["value"] for r in base_rows] or None
            try:
                res = jac_ts_anomaly.detect_series(
                    [r["tsMs"] for r in rows], [r["value"] for r in rows],
                    metric=metric, baseline_values=base_vals,
                    system_kind=meta.get("system_kind"), device_uid=meta.get("uid"),
                    options={"methods": methods},
                )
            except Exception as exc:  # noqa: BLE001 - 单系列失败不拖垮整轮
                notes.append(f"{sub}|{col}: {type(exc).__name__}")
                continue
            param_meta = _param_meta(sub, col)
            base_payload = {
                "entity": sub,
                "uid": meta.get("uid"),
                "deviceCode": meta.get("device_code"),
                "deviceName": meta.get("device_name"),
                "area": meta.get("area_name"),
                "metric": metric,
                "param": col,
                "unit": res.get("unit") or param_meta["unit"],
                "baseline": res.get("baseline"),
                "window": {"startMs": start_ms, "stopMs": stop_ms,
                           "start": _fmt_ms(start_ms), "stop": _fmt_ms(stop_ms),
                           "minutes": window_min},
                "counts": (res.get("summary") or {}).get("counts"),
                "verdict": (res.get("summary") or {}).get("verdict"),
                "insufficient": (res.get("summary") or {}).get("insufficient"),
            }
            if mask_info:
                base_payload["mask"] = mask_info
            if p.get("include_series") or series_detail:
                row_out = {
                    "entity": sub,
                    "param": col,
                    "metric": metric,
                    "verdict": (res.get("summary") or {}).get("verdict"),
                    "n": len(rows),
                    "insufficient": (res.get("summary") or {}).get("insufficient"),
                }
                if series_detail:
                    row_out.update({
                        "uid": meta.get("uid"),
                        "deviceCode": meta.get("device_code"),
                        "deviceName": meta.get("device_name"),
                        "area": meta.get("area_name"),
                        "unit": res.get("unit") or param_meta["unit"],
                        "counts": (res.get("summary") or {}).get("counts"),
                        "summary": res.get("summary"),
                        "baseline": res.get("baseline"),
                        "detectors": res.get("detectors"),
                        "segments": (res.get("segments") or [])[:100],
                        "points": (res.get("points") or [])[:100],
                        "window": {"startMs": start_ms, "stopMs": stop_ms,
                                   "start": _fmt_ms(start_ms), "stop": _fmt_ms(stop_ms),
                                   "minutes": window_min},
                        "dataEnd": {"lastSample": _fmt_ms(last_sample) if last_sample else None,
                                    "lastRunSample": _fmt_ms(last_run) if last_run else None},
                        "granularity": "raw",
                        "notes": (res.get("notes") or [])[:8],
                    })
                series_out.append(row_out)
            if (p.get("mode") or "") in ("limit", "ts_limit"):
                # 越限：一个系列/方向一条活跃告警，恢复后由 _resolve_stale 自动闭环
                for seg in res.get("segments") or []:
                    if not str(seg.get("type", "")).startswith("limit"):
                        continue
                    rule = "TS-LIMIT-HIGH" if seg.get("type") == "limit_high" else "TS-LIMIT-LOW"
                    findings.append(_finding(
                        kind="ts_limit", entity=sub, param=col, metric=metric,
                        label=param_meta["label"], unit=param_meta["unit"],
                        level=seg.get("level") or "红灯", rule_code=rule,
                        value=seg.get("peak"), threshold=None,
                        bucket="state",
                        occurred_at=seg.get("end") or _fmt_ms(seg.get("endMs")),
                        detail=(f"{seg.get('detail')}；窗口 {_fmt_ms(start_ms)} ~ {_fmt_ms(stop_ms)}，"
                                f"峰值 {seg.get('peak')}{param_meta['unit']}"),
                        payload={**base_payload, "direction": "high" if rule.endswith("HIGH") else "low",
                                 "segment": seg},
                    ))
            else:
                # 事件型：抖动/异常抖动/漂移/卡滞/缺测/台阶，一段一条
                for seg in res.get("segments") or []:
                    stype = str(seg.get("type") or "")
                    rule = _TYPE_TO_RULE.get(stype)
                    if not rule:
                        continue
                    bucket = (_fmt_ms(seg.get("startMs")) or "")[:13] or "unknown"  # 小时桶：同一段事件跨轮次不重复开新告警
                    findings.append(_finding(
                        kind="ts_anomaly", entity=sub, param=col, metric=metric,
                        label=param_meta["label"], unit=param_meta["unit"],
                        level=seg.get("level") or "预警", rule_code=rule,
                        value=seg.get("peak"), threshold=None,
                        bucket=bucket,
                        occurred_at=seg.get("start") or _fmt_ms(seg.get("startMs")),
                        detail=(f"{seg.get('detail')}；{seg.get('minutes')} min，"
                                f"窗口 {_fmt_ms(start_ms)} ~ {_fmt_ms(stop_ms)}"),
                        payload={**base_payload, "direction": "high", "segment": seg},
                    ))
                # 野值点按系列合并为一条（避免单点刷屏）
                outs = [x for x in (res.get("points") or []) if x.get("type") == "outlier"]
                if outs:
                    latest_out = max(outs, key=lambda x: x.get("tsMs") or 0)
                    bucket = (_fmt_ms(latest_out.get("tsMs")) or "")[:10] or "outlier"
                    findings.append(_finding(
                        kind="ts_anomaly", entity=sub, param=col, metric=metric,
                        label=param_meta["label"], unit=param_meta["unit"],
                        level="预警", rule_code="TS-OUTLIER",
                        value=latest_out.get("value"), threshold=latest_out.get("robustZ"),
                        bucket=bucket, occurred_at=_fmt_ms(latest_out.get("tsMs")),
                        detail=(f"窗口内 {len(outs)} 个野值点；最近 {_fmt_ms(latest_out.get('tsMs'))} "
                                f"值 {latest_out.get('value')}{param_meta['unit']}（robustZ={latest_out.get('robustZ')}）"),
                        payload={**base_payload, "direction": "high", "outlierCount": len(outs),
                                 "point": latest_out},
                    ))

    # 同一 fingerprint（kind|subject|rule|bucket）只保留一条，避免一轮内重复 upsert
    findings = _dedupe_findings(findings)
    # 设备级联合判级
    jac_ts_anomaly.joint_grade(findings, rules)
    # max_findings 只截断输出，不中断扫描：否则全厂矩阵会因前几张子表的命中
    # 提前退出，后半厂设备永远显示“正常”。先按等级/时间排序，优先保留高风险。
    if len(findings) > max_findings:
        order = {"红灯": 3, "判异": 2, "预警": 1}
        findings = sorted(
            findings,
            key=lambda f: (order.get(str(f.get("level")), 0), str(f.get("occurred_at") or "")),
            reverse=True,
        )[:max_findings]
        notes.append(f"达到 max_findings={max_findings}，其余命中已截断")
    result = {
        "findings": findings,
        "scanned": scanned,
        "watermark": stop_ms,
        "note": "; ".join(notes[:8]),
        "window": {"startMs": start_ms, "stopMs": stop_ms,
                   "start": _fmt_ms(start_ms), "stop": _fmt_ms(stop_ms),
                   "minutes": window_min, "baselineHours": baseline_used_h},
        "dataEnd": {"lastSample": _fmt_ms(last_sample) if last_sample else None,
                    "lastRunSample": _fmt_ms(last_run) if last_run else None},
        "methodsApplied": sorted(set(methods)),
        "granularity": "raw",
        "algorithmVersion": "ts-v1",
        "rulesVersion": str((rules.get("_meta") or {}).get("version") or ""),
        "mask": mask_stats,
    }
    if mask_stats["skippedNonProduction"]:
        notes.append(f"非生产时段掩码跳过 {mask_stats['skippedNonProduction']} 个系列")
        result["note"] = "; ".join(notes[:8])
    if p.get("include_series") or series_detail:
        result["series"] = series_out
    return result


def summary_window(
    params: dict[str, Any] | None = None,
    *,
    anchor: str = "data_end",
) -> dict[str, Any]:
    """24h/任意小时的测点异常频次汇总（不落告警池、不去重成状态）。

    与 :func:`scan_window` 使用同一批数据/检测逻辑，但返回 ``detect_series``
    每个系列的原始 ``summary.counts``，而不是 findings。这样同一系列在 24h 内
    的多个持续越限段不会被 ``bucket=state`` 去重成一个状态。

    ``hourly[]`` 按小时统计越限点数/野值数/异常段数，供 PdM 总览的密度图直接使用。
    """
    p = dict(params or {})
    hours = max(1, min(int(p.get("hours") or 24), 168))
    run_state = int(p.get("run_state", 1))
    max_series = max(1, int(p.get("max_series") or 1000))
    top_n = max(1, min(int(p.get("top") or 10), 50))
    methods = [str(x).strip() for x in (p.get("methods") or ["limit"]) if str(x).strip()]
    if run_state is not None:
        methods = [m for m in methods if m != "missing"]
    rules = jac_ts_anomaly.load_rules()
    metric_cols = _metric_columns(rules)
    wanted_metrics = [str(m).strip() for m in (p.get("metrics") or list(metric_cols)) if str(m).strip()]
    wanted_cols = [metric_cols[m] for m in wanted_metrics if m in metric_cols] or list(metric_cols.values())

    last_run = td.latest_ts("equip", run_state=run_state)
    if last_run is None:
        last_run = td.latest_ts("equip")
    if last_run is None:
        return {"window": None, "dataEnd": {}, "summary": {}, "byMetric": [],
                "topSeries": [], "notes": ["TDengine 无数据"], "seriesScanned": 0}
    last_sample = td.latest_ts("equip")
    stop_ms = last_run if anchor == "data_end" else int(now().timestamp() * 1000)
    start_ms = stop_ms - hours * 3600000

    notes: list[str] = []
    event_mode = any(m != "limit" for m in methods)
    b_stop = start_ms - 1000
    baseline_hours = max(1, min(int(p.get("baseline_hours") or 24), 48))
    baseline_used_h = max(1, min(baseline_hours, 2)) if event_mode else baseline_hours
    b_start = b_stop - baseline_used_h * 3600000
    entities = p.get("entities")
    if entities:
        entities = [sub for code in entities for sub in resolve_entities(code)]

    mask_rules, mask_windows, mask_override, mask_active = _mask_context(
        p, start_ms, stop_ms,
    )
    current = td.batch_raw_window("equip", (start_ms, stop_ms), wanted_cols,
                                  run_state=run_state, entities=entities,
                                  max_rows=max(50000, max_series * 200),
                                  with_context=mask_active)
    if event_mode:
        baseline = td.batch_raw_window("equip", (b_start, b_stop), wanted_cols,
                                       run_state=run_state, entities=entities,
                                       max_rows=max(20000, max_series * 300),
                                       with_context=mask_active)
        notes.append(f"事件型基线使用最近 {baseline_used_h}h 原始点。")
    else:
        baseline = td.hourly_window("equip", (b_start, b_stop), wanted_cols,
                                    run_state=run_state, entities=entities,
                                    max_rows=max(20000, max_series * 100))

    series_rows: list[dict[str, Any]] = []
    mask_stats = {
        "maskVersion": pm.mask_version(mask_rules),
        "mode": mask_override or str(mask_rules.get("mode") or "enforce"),
        "skippedNonProduction": 0,
        "maskedSamples": 0,
        "wouldExcludeSamples": 0,
        "seriesMasked": 0,
        "manualOverrides": [],
    }
    by_metric: dict[str, dict[str, Any]] = {}
    anomaly_types: dict[str, int] = {}
    hourly = [
        {"hour": _fmt_ms(start_ms + i * 3600000),
         "limitPoints": 0, "outliers": 0, "anomalySegments": 0}
        for i in range(hours)
    ]
    scanned = 0
    for sub in sorted(current):
        if scanned >= max_series:
            notes.append(f"达到 max_series={max_series}，其余系列未扫描")
            break
        for col in wanted_cols:
            rows = (current.get(sub, {}) or {}).get(col) or []
            if not rows:
                continue
            scanned += 1
            metric = jac_ts_anomaly.metric_of_column(col) or ""
            meta = entity_meta(sub)
            if mask_active:
                masked = _apply_production_mask(
                    rows, meta, metric, mask_rules=mask_rules,
                    windows=mask_windows, override=mask_override,
                )
                info = masked.get("meta") or {}
                mask_stats["maskedSamples"] += int(info.get("excluded") or 0)
                mask_stats["wouldExcludeSamples"] += int(info.get("wouldExclude") or 0)
                mask_stats["seriesMasked"] += 1 if int(info.get("wouldExclude") or 0) else 0
                for ov in (info.get("manualOverrides") or []):
                    if isinstance(ov, dict) and ov.get("id") not in {
                        x.get("id") for x in mask_stats["manualOverrides"]
                    }:
                        mask_stats["manualOverrides"].append(ov)
                rows = masked.get("kept") or []
                if not rows:
                    mask_stats["skippedNonProduction"] += 1
                    continue
            base_rows = (baseline.get(sub, {}) or {}).get(col) or []
            if mask_active and base_rows:
                base_masked = _apply_production_mask(
                    base_rows, meta, metric, mask_rules=mask_rules,
                    windows=mask_windows, override=mask_override,
                )
                base_rows = base_masked.get("kept") or []
            base_vals = [r["value"] for r in base_rows] or None
            try:
                res = jac_ts_anomaly.detect_series(
                    [r["tsMs"] for r in rows], [r["value"] for r in rows],
                    metric=metric, baseline_values=base_vals,
                    system_kind=meta.get("system_kind"), device_uid=meta.get("uid"),
                    options={"methods": methods},
                )
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{sub}|{col}: {type(exc).__name__}")
                continue
            counts = (res.get("summary") or {}).get("counts") or {}
            segs = res.get("segments") or []
            limit_segs = [x for x in segs if str(x.get("type", "")).startswith("limit")]
            high = [x for x in limit_segs if x.get("type") == "limit_high"]
            low = [x for x in limit_segs if x.get("type") == "limit_low"]
            anomalies = [x for x in segs if not str(x.get("type", "")).startswith("limit")]
            outlier_points = [x for x in (res.get("points") or []) if x.get("type") == "outlier"]
            levels: dict[str, int] = {}
            for s in limit_segs:
                lv = str(s.get("level") or "预警")
                levels[lv] = levels.get(lv, 0) + 1
            if not limit_segs and not anomalies and not outlier_points:
                continue
            param_meta = _param_meta(sub, col)
            latest_ms = max(
                [int(x.get("endMs") or x.get("startMs") or 0) for x in limit_segs + anomalies]
                + [int(x.get("tsMs") or 0) for x in outlier_points] + [0]
            )
            peak = None
            for item in limit_segs + anomalies:
                if item.get("peak") is not None and (peak is None or item["peak"] > peak):
                    peak = item["peak"]
            for seg in anomalies:
                st = str(seg.get("type") or "")
                if st:
                    anomaly_types[st] = anomaly_types.get(st, 0) + 1
                seg_ms = int(seg.get("startMs") or 0)
                idx = (seg_ms - start_ms) // 3600000
                if 0 <= idx < hours:
                    hourly[int(idx)]["anomalySegments"] += 1
            for p in (res.get("points") or []):
                if not str(p.get("type") or "").startswith("limit"):
                    continue
                idx = (int(p.get("tsMs") or 0) - start_ms) // 3600000
                if 0 <= idx < hours:
                    hourly[int(idx)]["limitPoints"] += 1
            if outlier_points:
                anomaly_types["outlier"] = anomaly_types.get("outlier", 0) + len(outlier_points)
                mx = max(float(x.get("value") or 0) for x in outlier_points)
                peak = mx if peak is None else max(peak, mx)
                for p in outlier_points:
                    idx = (int(p.get("tsMs") or 0) - start_ms) // 3600000
                    if 0 <= idx < hours:
                        hourly[int(idx)]["outliers"] += 1
            lim_cfg = (res.get("detectors") or {}).get("limit") or {}
            threshold = None
            if lim_cfg.get("mode") == "absolute":
                threshold = lim_cfg.get("high") if high else (lim_cfg.get("low") if low else None)
            item = {
                "entity": sub,
                "uid": meta.get("uid"),
                "deviceCode": meta.get("device_code"),
                "deviceName": meta.get("device_name"),
                "area": meta.get("area_name"),
                "param": col,
                "metric": metric,
                "label": param_meta["label"],
                "unit": param_meta["unit"],
                "limitSegments": len(limit_segs),
                "limitPoints": int(counts.get("limitPoints") or 0),
                "highSegments": len(high),
                "lowSegments": len(low),
                "outlierPoints": len(outlier_points),
                "anomalySegments": len(anomalies),
                "anomalyEvents": len(anomalies) + len(outlier_points),
                "lastOccurredAt": _fmt_ms(latest_ms) if latest_ms else None,
                "peak": round(float(peak), 4) if peak is not None else None,
                "threshold": threshold,
                "levels": levels,
            }
            series_rows.append(item)
            m = by_metric.setdefault(metric or col, {
                "metric": metric or col, "series": 0, "limitSegments": 0,
                "limitPoints": 0, "outliers": 0, "anomalySegments": 0, "subjects": 0,
            })
            m["series"] += 1
            m["limitSegments"] += len(limit_segs)
            m["limitPoints"] += int(counts.get("limitPoints") or 0)
            m["outliers"] += len(outlier_points)
            m["anomalySegments"] += len(anomalies)
            m["subjects"] += 1

    total_limit_segments = sum(x["limitSegments"] for x in series_rows)
    total_limit_points = sum(x["limitPoints"] for x in series_rows)
    total_outliers = sum(x["outlierPoints"] for x in series_rows)
    total_anomaly_segments = sum(x["anomalySegments"] for x in series_rows)
    subjects = sum(1 for x in series_rows if x["limitPoints"] or x["limitSegments"])
    anomaly_subjects = sum(1 for x in series_rows if x["anomalyEvents"])
    level_totals: dict[str, int] = {}
    for x in series_rows:
        for lv, n in (x.get("levels") or {}).items():
            level_totals[lv] = level_totals.get(lv, 0) + n
    top = sorted(
        series_rows,
        key=lambda x: (-x["limitSegments"], -x["limitPoints"], -x["anomalyEvents"],
                       -float(x.get("peak") or 0), x["entity"], x["param"]),
    )[:top_n]
    if mask_stats["skippedNonProduction"]:
        notes.append(f"非生产时段掩码跳过 {mask_stats['skippedNonProduction']} 个系列")
    return {
        "window": {
            "startMs": start_ms, "stopMs": stop_ms,
            "start": _fmt_ms(start_ms), "stop": _fmt_ms(stop_ms),
            "hours": hours, "anchor": anchor, "baselineHours": baseline_used_h,
        },
        "dataEnd": {"lastSample": _fmt_ms(last_sample), "lastRunSample": _fmt_ms(last_run)},
        "seriesScanned": scanned,
        "summary": {
            "limit": {
                "segments": total_limit_segments, "points": total_limit_points,
                "subjects": subjects, "highSegments": sum(x["highSegments"] for x in series_rows),
                "lowSegments": sum(x["lowSegments"] for x in series_rows),
                "byLevel": level_totals,
            },
            "anomaly": {
                "segments": total_anomaly_segments, "outliers": total_outliers,
                "subjects": anomaly_subjects,
                "byType": anomaly_types,
            },
        },
        "byMetric": sorted(by_metric.values(), key=lambda x: (-x["limitSegments"], x["metric"])),
        "hourly": hourly,
        "topSeries": top,
        "mask": mask_stats,
        "notes": notes[:8],
    }
