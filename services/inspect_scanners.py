# -*- coding: utf-8 -*-
"""inspect_scanners —— 巡检扫描器（**只读**，无副作用）。

为什么要单独一层
    巡检的"判异"逻辑和"落地"逻辑必须分开：

    * 扫描器：拿参数 → 读数据 → 算指标 → 产出 ``Finding`` 列表。**不写库**，
      因此可以单测、可以在 ``--dry-run`` 里安全跑一遍、可以按需组合。
    * 编排层（:mod:`services.inspect`）：负责批次台账、告警实例的幂等 upsert、
      滞后恢复、缓存失效、推送。

Finding 约定（下游 :func:`services.inspect.apply_findings` 依赖它）
    ``kind / level / source / subject / title / detail / metric / value /
    threshold / rule_code / rule_name / bucket / occurred_at / payload``

    * ``bucket`` 是**去重时间桶**：同一 ``kind|subject|rule|bucket`` 只算一条告警，
      重复命中只累加 ``occur_count``。桶粒度按巡检类型区分：
      SPC 用小时（同一小时的同类判异合并）、其余用天。
    * ``level`` 取自既有三档 ``红灯 / 判异 / 预警``（:data:`services.spc.SPC_LEVELS`），
      前端 ``lvlTag()`` 直接可用。

每个 scanner 都接受可选的 ``data=`` 注入，单测时无需连库。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, Sequence

from routes.api_v1.envelope import fmt_time, nn, now
from skills._shared import jac_db
from skills._shared.jac_stats import SPC_RULE_TEXT, describe, spc_rules

# 扫描器日志统一挂在 ``jac_s800.inspect.scan`` 下：与编排层 ``jac_s800.inspect``
# 共用同一个根 logger → 落到 ``logs/api-YYYYMMDD.log``（由 core.logging_setup 统一
# 加 trace/时间/文件名，并做脱敏）。
# 逐设备明细走 INFO，逐系列/逐点位循环走 DEBUG —— 设备数量级（100+）下 INFO
# 只在“命中/跳过原因/失败”处输出，避免把日志刷成噪音。
logger = logging.getLogger("jac_s800.inspect.scan")

# 延迟导入避免 tools→services→inspect 的循环；扫描时才解析
def _ts_anomaly():
    from services import ts_anomaly as ts_anomaly_service
    return ts_anomaly_service

__all__ = [
    "LEVELS", "SCANNERS", "scan_spc", "scan_cpk", "scan_equipment",
    "scan_health_daily_etl", "scan_rectify", "scan_supplier", "scan_supplier_spc",
    "empty_result",
]

#: 三档等级，与 ``services.spc.SPC_LEVELS`` 保持一致（红灯最严重）
LEVELS: tuple[str, ...] = ("红灯", "判异", "预警")

#: 规则等级缺省映射（``conf/inspect_plans.json`` 可覆盖）
_DEFAULT_RULE_LEVEL = {
    "R1": "红灯", "R2": "红灯", "R3": "判异", "R4": "预警",
    "R5": "判异", "R6": "判异", "R7": "预警", "R8": "预警",
}


# ───────────────────────────── 工具 ─────────────────────────────

def empty_result(note: str = "") -> dict[str, Any]:
    """统一的扫描结果骨架。"""
    return {"findings": [], "violations": [], "scanned": 0, "watermark": None, "note": note}


def _f(
    *,
    kind: str,
    subject: str,
    title: str,
    detail: str,
    level: str = "预警",
    source: str = "",
    metric: str = "",
    value: Any = None,
    threshold: Any = None,
    rule_code: str = "",
    rule_name: str = "",
    bucket: str = "",
    occurred_at: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造一条 Finding（下游只认这些键）。"""
    lvl = level if level in LEVELS else "预警"
    return {
        "kind": kind,
        "level": lvl,
        "source": source or kind,
        "subject": nn(subject) or "",
        "title": (nn(title) or "")[:255],
        "detail": (nn(detail) or "")[:1000],
        "metric": metric or "",
        "value": _num(value),
        "threshold": _num(threshold),
        "rule_code": rule_code or "",
        "rule_name": (rule_name or SPC_RULE_TEXT.get(rule_code, ""))[:64],
        "bucket": bucket or "",
        "occurred_at": occurred_at or None,
        "payload": payload or {},
    }


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _hour_bucket(ts: str | None) -> str:
    """``2026-11-12 09:35:00`` → ``2026-11-12T09``（SPC 去重桶）。"""
    text = nn(ts) or ""
    return f"{text[:10]}T{text[11:13]}" if len(text) >= 13 else text[:10]


def _day_bucket(day: str | None) -> str:
    """``2026-11-12 09:35:00`` / ``2026-11-12`` → ``2026-11-12``。"""
    return (nn(day) or "")[:10]


def _params(params: dict[str, Any] | None, **defaults: Any) -> dict[str, Any]:
    """合并参数与默认值（``None`` 表示显式关闭，不回填默认）。"""
    merged = dict(defaults)
    for k, v in (params or {}).items():
        merged[k] = v
    return merged


def _pick(value: Any, default: Any) -> Any:
    return default if value is None else value


def _device_ctx(row: dict[str, Any] | None) -> str:
    """把一行设备/点位数据拍成可检索的定位串（设备号 + 工位号 + 产线）。

    日志里的故障追查最需要的是“哪台设备、哪个工位”，所以统一按
    ``device=… name=… line=… station=…`` 输出，便于 ``grep 'device=EQ-01'``
    或 ``grep 'station=打磨工位'`` 直接定位。缺失字段自动省略。
    """
    if not row:
        return "device=-"
    code = nn(row.get("equipment") or row.get("deviceCode") or row.get("entity")) or ""
    name = nn(row.get("name") or row.get("deviceName")) or ""
    line = nn(row.get("line") or row.get("lineName")) or ""
    station = nn(row.get("station") or row.get("area") or row.get("areaName")) or ""
    parts = [f"device={code or '-'}"]
    if name:
        parts.append(f"name={name}")
    if line:
        parts.append(f"line={line}")
    if station:
        parts.append(f"station={station}")
    return " ".join(parts)


def _level_counts(findings: Sequence[dict[str, Any]]) -> dict[str, int]:
    """按告警等级汇总条数（用于扫描完成日志）。"""
    out: dict[str, int] = {}
    for item in findings:
        lvl = str(item.get("level") or "-")
        out[lvl] = out.get(lvl, 0) + 1
    return out


def _log_findings_brief(kind: str, findings: Sequence[dict[str, Any]], limit: int = 50) -> None:
    """逐条打印命中明细（设备/工位/指标/阈值），超过 ``limit`` 条截断。"""
    for item in list(findings)[:limit]:
        logger.info(
            "巡检命中 | kind=%s level=%s subject=%s rule=%s metric=%s value=%s "
            "threshold=%s occurred=%s title=%s",
            kind, item.get("level"), item.get("subject"), item.get("rule_code") or "-",
            item.get("metric") or "-", item.get("value"), item.get("threshold"),
            item.get("occurred_at") or "-", item.get("title"),
        )
    if len(findings) > limit:
        logger.info("巡检命中明细已截断 | kind=%s shown=%d total=%d", kind, limit, len(findings))


# ───────────────────────── 1) SPC 判异 ─────────────────────────

_SQL_SPC = (
    "SELECT ts, measure_value FROM mes_paint_param_result "
    "WHERE point_id = %s AND measure_value IS NOT NULL "
    "ORDER BY ts DESC LIMIT %s"
)


def scan_spc(
    params: dict[str, Any] | None = None,
    *,
    watermark: Any = None,
    points: Sequence[str] | None = None,
    loader: Callable[[str, int], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """逐点位跑 Nelson R1–R8，产出判异 Finding。

    Args:
        params: ``{points, window_points, baseline_points, min_points, levels}``。
        watermark: 增量水位线（``"YYYY-MM-DD HH:MM:SS"`` 或 datetime）。
            只报**命中点时间晚于水位线**的违规，避免每轮重复告警。
        points: 覆盖 ``params["points"]``；``None`` = 全部 56 点。
        loader: ``(point_id, limit) -> [{ts, measure_value}]``（时间**升序**），单测注入用。

    Returns:
        ``{findings, violations, scanned, watermark, note}``

        * ``violations`` 是可直接写 ``jac_spc_violation`` 的明细行（point + 时间 + 规则幂等）。
        * ``watermark`` 返回本轮见到的最大样本时间（供 ``jac_inspect_task.last_watermark``）。
    """
    p = _params(
        params,
        window_points=100,
        baseline_points=50,
        min_points=8,
        levels=None,
    )
    window = max(int(_pick(p.get("window_points"), 100)), int(_pick(p.get("min_points"), 8)))
    baseline = int(_pick(p.get("baseline_points"), 50))
    min_points = int(_pick(p.get("min_points"), 8))
    levels = {**_DEFAULT_RULE_LEVEL, **(p.get("levels") or {})}

    pid_list = list(points if points is not None else (p.get("points") or []))
    if not pid_list:
        from services import points as points_service

        pid_list = list(points_service.POINT_IDS)

    fetch = loader
    if fetch is None:
        def fetch(pid: str, limit: int) -> list[dict[str, Any]]:  # type: ignore[misc]
            rows = jac_db.query(_SQL_SPC, [pid, limit], limit=limit) or []
            return list(reversed(rows))

    wm = fmt_time(watermark) or ""
    findings: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    scanned = 0
    max_ts = ""
    note_parts: list[str] = []
    skipped_parts: list[str] = []

    logger.info(
        "SPC 判异扫描开始 | task_kind=spc points=%d window=%d baseline=%d min_points=%d "
        "watermark=%s loader=%s",
        len(pid_list), window, baseline, min_points, wm or "-",
        "inject" if loader is not None else "db",
    )

    for pid in pid_list:
        try:
            rows = fetch(pid, window)
        except Exception as exc:  # noqa: BLE001 - 单点失败不拖垮整轮巡检
            note_parts.append(f"{pid}: {type(exc).__name__}")
            logger.warning(
                "SPC 点位读取失败，本轮跳过 | point=%s err=%s: %s",
                pid, type(exc).__name__, exc,
            )
            continue
        seq = [(fmt_time(r.get("ts")), _num(r.get("measure_value"))) for r in (rows or [])]
        seq = [(t, v) for t, v in seq if t and v is not None]
        if len(seq) < min_points:
            skipped_parts.append(f"{pid}:rows{len(seq)}")
            logger.debug(
                "SPC 点位样本不足，跳过 | point=%s rows=%d min_points=%d",
                pid, len(seq), min_points,
            )
            continue
        times = [t for t, _ in seq]
        values = [v for _, v in seq]
        scanned += len(values)
        max_ts = max(max_ts, times[-1])

        base = values[: max(baseline, min_points)]
        base_stats = describe(base)
        cl = base_stats.get("mean")
        sigma = base_stats.get("sigma") or base_stats.get("sigma_overall")
        if cl is None or not sigma or sigma <= 0:
            full = describe(values)
            cl = full.get("mean")
            sigma = full.get("sigma") or full.get("sigma_overall")
        if cl is None or not sigma or sigma <= 0:
            skipped_parts.append(f"{pid}:no_sigma")
            logger.debug(
                "SPC 点位无法建立控制限，跳过 | point=%s cl=%s sigma=%s rows=%d",
                pid, cl, sigma, len(values),
            )
            continue

        res = spc_rules(values, cl=float(cl), sigma=float(sigma), min_points=min_points)
        if res.get("status") != "ok":
            skipped_parts.append(f"{pid}:{res.get('status')}")
            logger.debug(
                "SPC 规则判定未返回 ok，跳过 | point=%s status=%s rows=%d",
                pid, res.get("status"), len(values),
            )
            continue

        point_meta = {}
        try:
            from services import points as points_service

            point_meta = points_service.get_point(pid) or {}
        except Exception:  # noqa: BLE001 - 主数据缺失不影响判异
            point_meta = {}
        label = point_meta.get("part") or pid
        station = point_meta.get("station") or ""
        unit = point_meta.get("unit") or ""
        metric_name = point_meta.get("param") or "measure_value"

        # 同一轮里同一规则可能连续命中多次（一段漂移几十点都满足 R3）：只报**最近一次**，
        # 否则首次回填就会刷出上百条同质告警，把真正需要处置的淹没了。
        latest: dict[str, dict[str, Any]] = {}
        for v in res.get("violations") or []:
            idxs = [i for i in (v.get("indices") or []) if 0 <= i < len(values)]
            if not idxs:
                continue
            rule = nn(v.get("rule")) or ""
            if not rule:
                continue
            cur = latest.get(rule)
            if cur is None or max(idxs) > cur["_idx"]:
                latest[rule] = {**v, "_idxs": idxs, "_idx": max(idxs)}

        for v in latest.values():
            idxs = v["_idxs"]
            hit_ts = times[v["_idx"]]
            if wm and hit_ts <= wm:  # 老违规，已报过
                continue
            rule = nn(v.get("rule")) or ""
            level = levels.get(rule, "预警")
            sample = values[v["_idx"]]
            above = sample >= float(cl)
            limit = res.get("ucl") if above else res.get("lcl")
            side = "超上限" if above else "超下限"
            findings.append(_f(
                kind="spc",
                level=level,
                source="SPC判异",
                subject=pid,
                title=f"{label}（{pid}）触发 {rule}：{SPC_RULE_TEXT.get(rule, '')}",
                detail=(
                    f"{station + ' ' if station else ''}{label} 参数点 {pid} 在 {hit_ts} 触发 "
                    f"{rule}：{v.get('detail')}；实测 {sample:.2f} {unit}，"
                    f"中心线 {float(cl):.2f}，控制限 [{res.get('lcl')}, {res.get('ucl')}]"
                ),
                metric=metric_name,
                value=sample,
                threshold=limit,
                rule_code=rule,
                rule_name=SPC_RULE_TEXT.get(rule, ""),
                bucket=_hour_bucket(hit_ts),
                occurred_at=hit_ts,
                payload={
                    "pointId": pid,
                    "part": label,
                    "station": station,
                    "indices": idxs,
                    "cl": res.get("cl"),
                    "sigma": res.get("sigma"),
                    "ucl": res.get("ucl"),
                    "lcl": res.get("lcl"),
                    "ruleText": SPC_RULE_TEXT.get(rule, ""),
                    "side": side,
                },
            ))
            logger.info(
                "SPC 判异命中 | point=%s station=%s part=%s param=%s rule=%s level=%s "
                "value=%s unit=%s cl=%.3f lcl=%s ucl=%s side=%s at=%s",
                pid, station or "-", label or "-", metric_name or "-", rule, level,
                round(float(sample), 4), unit or "-", float(cl),
                res.get("lcl"), res.get("ucl"), side, hit_ts,
            )
            violations.append({
                "point_id": pid,
                "param_name": metric_name,
                "rule_code": rule,
                "rule_name": SPC_RULE_TEXT.get(rule, "")[:64],
                "occurred_at": hit_ts,
                "sample_value": round(sample, 4),
                "severity": "alarm" if level == "红灯" else "warn",
                "detail": (str(v.get("detail")) or "")[:500],
            })

    if not wm:
        logger.info(
            "SPC 判异扫描完成（全量） | points=%d samples=%d hits=%d skipped=%d "
            "watermark=%s failures=%s",
            len(pid_list), scanned, len(findings), len(skipped_parts),
            max_ts or "-", note_parts or "[]",
        )
    else:
        logger.info(
            "SPC 判异扫描完成 | points=%d samples=%d hits=%d skipped=%d watermark=%s "
            "failures=%s",
            len(pid_list), scanned, len(findings), len(skipped_parts),
            max_ts or "-", note_parts or "[]",
        )
    if skipped_parts:
        logger.debug("SPC 跳过点位汇总 | %s", "; ".join(skipped_parts[:50]))

    return {
        "findings": findings,
        "violations": violations,
        "scanned": scanned,
        "watermark": max_ts or None,
        "note": "; ".join(note_parts[:5]),
    }


# ───────────────────────── 2) 过程能力 Cpk ─────────────────────────

def scan_cpk(
    params: dict[str, Any] | None = None,
    *,
    stats: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按 Cpk 三档阈值产出能力告警。

    ``alarm_below`` (默认 1.00) → 红灯，``judge_below`` (1.33) → 判异，
    ``warn_below`` 显式给数才产出预警（默认关闭，否则 A 类点会刷屏）。
    """
    p = _params(
        params,
        days=14,
        alarm_below=1.0,
        judge_below=1.33,
        warn_below=None,
        min_n=30,
    )
    data = stats
    if data is None:
        from services import quality

        data = quality.point_stats(days=int(_pick(p.get("days"), 14)), refresh=True)

    alarm_below = _num(_pick(p.get("alarm_below"), 1.0)) or 1.0
    judge_below = _num(_pick(p.get("judge_below"), 1.33)) or 1.33
    warn_below = _num(p.get("warn_below"))
    min_n = int(_pick(p.get("min_n"), 30))

    findings: list[dict[str, Any]] = []
    scanned = 0
    low_n = 0
    for pid, row in (data or {}).items():
        n = int(row.get("n") or 0)
        if n < min_n:
            low_n += 1
            logger.debug(
                "Cpk 样本不足，跳过 | point=%s n=%d min_n=%d", pid, n, min_n,
            )
            continue
        # 判据用 ``index``（Cpk/Ppk 取保守值），不是只看 ``cpk``。
        # ``services.quality`` 的 ``cpk`` 是**组内**口径（MR_bar/d2），对逐日漂移不敏感：
        # 本数据集 56 个点位的 ``cpk`` 全部 ≥ 2.0（一个红灯都不会出），而 ``ppk`` 口径下
        # 有 7 点 < 1.33。巡检若拿 ``cpk`` 判，就等于把漂移放过去 —— 与首页红灯列表
        # 直接矛盾。旧 payload 没有 ``index`` 时退回 ``cpk``（兼容手写的 stats 字典）。
        raw_index = row.get("index")
        cpk = _num(raw_index) if raw_index is not None else _num(row.get("cpk"))
        if cpk is None:
            logger.debug("Cpk 无法计算，跳过 | point=%s n=%d", pid, n)
            continue
        scanned += 1
        if cpk < alarm_below:
            level, threshold = "红灯", alarm_below
        elif cpk < judge_below:
            level, threshold = "判异", judge_below
        elif warn_below is not None and cpk < warn_below:
            level, threshold = "预警", warn_below
        else:
            continue
        findings.append(_f(
            kind="cpk",
            level=level,
            source="能力不足",
            subject=pid,
            title=f"参数点 {pid} 过程能力不足 Cpk={cpk:.3f}",
            detail=(
                f"近 {int(_pick(p.get('days'), 14))} 天 {n} 件样本，Cpk={cpk:.3f} "
                f"低于阈值 {threshold:.2f}（Cp={row.get('cp')}, 规格 "
                f"[{row.get('lsl')}, {row.get('usl')}], 均值 {row.get('mean')}, σ={row.get('sd')}）"
            ),
            metric="cpk",
            value=cpk,
            threshold=threshold,
            bucket=_day_bucket(fmt_time(now())),
            payload={
                "pointId": pid,
                "n": n,
                "cp": row.get("cp"),
                "grade": row.get("grade"),
                "lsl": row.get("lsl"),
                "usl": row.get("usl"),
            },
        ))
        try:
            from services import points as _points_service

            _meta = _points_service.get_point(pid) or {}
        except Exception:  # noqa: BLE001 - 主数据缺失不影响日志
            _meta = {}
        logger.info(
            "Cpk 能力不足命中 | %s part=%s param=%s cpk=%s level=%s threshold=%s n=%d "
            "cp=%s lsl=%s usl=%s mean=%s sigma=%s days=%d",
            _device_ctx({"equipment": pid, "name": _meta.get("part"),
                         "station": _meta.get("station")}),
            _meta.get("part") or "-", _meta.get("param") or "-", round(cpk, 3), level,
            threshold, n, row.get("cp"), row.get("lsl"), row.get("usl"),
            row.get("mean"), row.get("sd"), int(_pick(p.get("days"), 14)),
        )
    logger.info(
        "Cpk 能力扫描完成 | points=%d evaluated=%d hits=%d low_n=%d "
        "alarm_below=%.2f judge_below=%.2f warn_below=%s min_n=%d days=%d",
        len(data or {}), scanned, len(findings), low_n,
        alarm_below, judge_below, warn_below, min_n, int(_pick(p.get("days"), 14)),
    )
    return {
        "findings": findings,
        "violations": [],
        "scanned": scanned,
        "watermark": None,
        "note": "",
    }


# ───────────────────────── 3) 设备健康度 ─────────────────────────

def scan_equipment(
    params: dict[str, Any] | None = None,
    *,
    health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """设备健康度 / 温度超阈值 → 预测维护类告警。"""
    p = _params(params, judge_below=70, warn_below=80, exceeded_level="红灯")
    data = health
    note = ""
    if data is None:
        from services import equipment

        try:
            data = equipment.health()
        except Exception as exc:  # noqa: BLE001 - 快照缺失不该让巡检失败
            logger.warning(
                "设备健康度快照读取失败，本轮巡检按空结果收口 | err=%s: %s",
                type(exc).__name__, exc,
            )
            return empty_result(f"设备健康度不可用: {type(exc).__name__}")

    judge_below = _num(_pick(p.get("judge_below"), 70)) or 70.0
    warn_below = _num(_pick(p.get("warn_below"), 80)) or 80.0
    exceeded_level = nn(p.get("exceeded_level")) or "红灯"
    if exceeded_level not in LEVELS:
        exceeded_level = "红灯"
    day = _day_bucket(data.get("snapshotDate") or fmt_time(now()))

    findings: list[dict[str, Any]] = []
    latest = data.get("latest") or []
    skipped_nonprod = 0
    suspected_rows = 0
    logger.info(
        "设备健康度扫描开始 | snapshot=%s devices=%d judge_below=%s warn_below=%s "
        "exceeded_level=%s summary=%s",
        data.get("snapshotDate") or day, len(latest), judge_below, warn_below,
        exceeded_level, data.get("summary") or {},
    )
    for row in latest:
        code = nn(row.get("equipment")) or ""
        if not code:
            continue
        # PF-01：非生产时段行不进入评分告警（只读快照若带掩码标记则跳过）
        if nn(row.get("productionStatus")) == "non_production":
            skipped_nonprod += 1
            logger.info(
                "设备健康度跳过非生产行 | %s status=%s mask=%s/%s",
                _device_ctx(row), row.get("productionStatus"),
                row.get("maskSource") or "-", row.get("maskReason") or "-",
            )
            continue
        if row.get("suspectedNonProduction"):
            suspected_rows += 1
        score = _num(row.get("score"))
        current = _num(row.get("current"))
        limit = _num(row.get("threshold"))
        unit = nn(row.get("unit")) or ""
        metric_name = nn(row.get("metric")) or "监测值"
        mask_payload = {
            "productionStatus": nn(row.get("productionStatus")) or "production",
            "maskReason": row.get("maskReason"),
            "maskSource": row.get("maskSource"),
            "maskConfidence": row.get("maskConfidence"),
            "transitionBuffer": bool(row.get("transitionBuffer")),
            "usedFallbackMetric": bool(row.get("usedFallbackMetric")),
            "activeSamples": row.get("activeSamples"),
            "excludedSamples": row.get("excludedSamples"),
            "maskVersion": row.get("maskVersion"),
            "evaluationVersion": row.get("evaluationVersion"),
            "calendarSource": row.get("calendarSource"),
            "manualOverride": row.get("manualOverride"),
            "suspectedNonProduction": bool(row.get("suspectedNonProduction")),
            "sustainedExceeded": row.get("sustainedExceeded"),
        }
        # 逐设备明细走 DEBUG：100+ 设备 × 高频调度，INFO 只留命中
        logger.debug(
            "设备健康度明细 | %s metric=%s value=%s%s threshold=%s%s score=%s "
            "exceeded=%s window=%s cause=%s mask=%s",
            _device_ctx(row), metric_name, current, unit, limit, unit, score,
            row.get("exceeded"), row.get("windowState") or "-",
            row.get("cause") or "-", row.get("maskReason") or "-",
        )
        if row.get("exceeded") and current is not None and limit is not None:
            findings.append(_f(
                kind="equipment",
                level=exceeded_level,
                source="预测维护",
                subject=code,
                title=f"设备 {code} {metric_name}超阈值 {current}{unit} > {limit}{unit}",
                detail=(
                    f"{nn(row.get('line')) or ''} {nn(row.get('station')) or ''} 设备 {code} "
                    f"（{nn(row.get('name')) or ''}）{metric_name} 实测 {current}{unit}，"
                    f"阈值 {limit}{unit}；健康度 {score if score is not None else 'N/A'}，"
                    f"疑似原因：{nn(row.get('cause')) or '待诊断'}"
                    + (f"；非生产掩码：{row.get('maskReason')}" if row.get("maskReason") else "")
                ),
                metric="current_value",
                value=current,
                threshold=limit,
                bucket=day,
                payload={"equipment": code, "metric": metric_name, "score": score,
                         "line": row.get("line"), "cause": row.get("cause"),
                         **mask_payload},
            ))
            logger.info(
                "设备越限命中 | %s metric=%s value=%s%s threshold=%s%s score=%s "
                "level=%s cause=%s mask=%s",
                _device_ctx(row), metric_name, current, unit, limit, unit, score,
                exceeded_level, row.get("cause") or "-", row.get("maskReason") or "-",
            )
            continue
        if score is None:
            continue
        if score < judge_below:
            level, threshold = "判异", judge_below
        elif score < warn_below:
            level, threshold = "预警", warn_below
        else:
            continue
        findings.append(_f(
            kind="equipment",
            level=level,
            source="预测维护",
            subject=code,
            title=f"设备 {code} 健康度 {score} 低于 {threshold:g}",
            detail=(
                f"{nn(row.get('line')) or ''} 设备 {code}（{nn(row.get('name')) or ''}）"
                f"健康度 {score} 低于阈值 {threshold:g}；主要征兆：{nn(row.get('cause')) or '待诊断'}"
                + (f"；非生产掩码：{row.get('maskReason')}" if row.get("maskReason") else "")
            ),
            metric="health_score",
            value=score,
            threshold=threshold,
            bucket=day,
            payload={"equipment": code, "line": row.get("line"),
                     "cause": row.get("cause"), **mask_payload},
        ))
        logger.info(
            "设备健康度命中 | %s score=%s threshold=%s level=%s metric=%s value=%s "
            "window=%s cause=%s mask=%s",
            _device_ctx(row), score, threshold, level, metric_name, current,
            row.get("windowState") or "-", row.get("cause") or "-",
            row.get("maskReason") or "-",
        )
    if not latest:
        note = "快照为空"
        logger.warning(
            "设备健康度快照为空，本轮无设备可判 | snapshot=%s note=%s",
            data.get("snapshotDate") or day, data.get("note") or "-",
        )
    if skipped_nonprod:
        note = (note + "；" if note else "") + f"非生产时段已排除 {skipped_nonprod} 台"
    logger.info(
        "设备健康度扫描完成 | snapshot=%s scanned=%d findings=%d levels=%s "
        "exceeded=%d below_judge=%d skipped_nonprod=%d suspected=%d",
        data.get("snapshotDate") or day, len(latest), len(findings),
        _level_counts(findings), sum(1 for x in findings if x.get("metric") == "current_value"),
        sum(1 for x in findings if x.get("metric") == "health_score"),
        skipped_nonprod, suspected_rows,
    )
    return {
        "findings": findings,
        "violations": [],
        "scanned": len(latest),
        "watermark": None,
        "note": note,
        "nonProductionSkipped": skipped_nonprod,
        "suspectedNonProduction": suspected_rows,
    }


# ───────────────────────── 3.1) 健康日快照 ETL ─────────────────────────

def scan_health_daily_etl(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """计算目标日的健康快照行（**只读**；真正落 MES 在 run_task 的写入分支）。

    与其它 scanner 不同，本扫描器**不把异常吞成 note**：健康日快照是写任务，
    TDengine/规则不可用时必须让 ``run_task`` 把批次标 failed，而不是带着
    空结果“成功”收口，下一次还不知道要重试什么。
    """
    from services import health_daily_etl

    p = dict(params or {})
    logger.info(
        "健康日快照扫描开始 | target_date=%s params_keys=%s",
        p.get("target_date") or "默认(昨天/收班日)", sorted(p.keys()),
    )
    try:
        res = health_daily_etl.plan(params)
    except Exception as exc:  # noqa: BLE001 - 写任务必须让 run_task 标 failed，但先留痕
        logger.error(
            "健康日快照计算失败 | target_date=%s err=%s: %s",
            p.get("target_date") or "默认", type(exc).__name__, exc, exc_info=True,
        )
        raise
    rows = res.get("rows") or []
    skipped = res.get("skipped") or []
    coverage = res.get("coverage") or {}
    reasons = res.get("skipReasonCounts") or {}
    idle = res.get("idleDevices") or []
    metrics = res.get("metricCounts") or {}
    nonprod = res.get("nonProductionDevices") or []
    would_exclude = res.get("wouldExcludeDevices") or []

    # 逐设备明细走 DEBUG（100+ 台），INFO 只留汇总 + 跳过原因 + 覆盖率异常
    for row in rows[:200]:
        logger.debug(
            "健康日快照设备明细 | device=%s metric=%s value=%s threshold=%s "
            "score=%s confidence=%s failure_window=%s",
            row.get("equipment_id"), row.get("degrade_metric"), row.get("current_value"),
            row.get("threshold_value"), row.get("health_score"), row.get("confidence"),
            row.get("failure_window"),
        )
    for item in skipped[:50]:
        logger.info(
            "健康日快照设备跳过 | device=%s code=%s name=%s area=%s metric=%s reason=%s",
            item.get("equipment"), item.get("device_code") or "-",
            item.get("device_name") or "-", item.get("area_name") or "-",
            item.get("metric") or "-", item.get("reason") or "-",
        )
    if len(skipped) > 50:
        logger.info("健康日快照跳过设备明细已截断 | shown=%d total=%d", 50, len(skipped))
    if idle:
        logger.info(
            "健康日快照停机设备（用停机样本回退评分） | count=%d devices=%s",
            len(idle), idle[:50],
        )
    if nonprod:
        logger.info(
            "健康日快照非生产时段排除 | target=%s count=%d devices=%s",
            res.get("targetDate"), len(nonprod), nonprod[:50],
        )
    logger.info(
        "健康日快照扫描完成 | target=%s devices=%d rows=%d skipped=%d coverage=%s "
        "idle=%d nonprod=%d reasons=%s metrics=%s",
        res.get("targetDate"), int(res.get("scanned") or 0), len(rows), len(skipped),
        coverage, len(idle), len(nonprod), reasons, metrics,
    )
    ratio = _num(coverage.get("ratio"))
    if ratio is not None and ratio < 0.5:
        logger.warning(
            "健康日快照覆盖偏低 | target=%s scored=%s expected=%s ratio=%s reasons=%s",
            res.get("targetDate"), coverage.get("scored"), coverage.get("expected"),
            ratio, reasons,
        )
    return {
        "findings": [],
        "violations": [],
        "scanned": int(res.get("scanned") or 0),
        "watermark": res.get("targetDate"),
        "note": res.get("note") or "",
        "healthRows": rows,
        "targetDate": res.get("targetDate"),
        "skippedDevices": skipped,
        "skipReasonCounts": reasons,
        "coverage": coverage,
        "idleDevices": idle,
        "nonProductionDevices": nonprod,
        "nonProductionCount": len(nonprod),
        "wouldExcludeDevices": would_exclude,
        "wouldExcludeCount": len(would_exclude),
        "maskEnabled": bool(res.get("maskEnabled")),
        "maskVersion": res.get("maskVersion"),
        "metricCounts": metrics,
        "etlNotes": res.get("notes") or [],
    }


# ───────────────────────── 4) 整改工单超期 ─────────────────────────

def scan_rectify(
    params: dict[str, Any] | None = None,
    *,
    rows: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """未闭环工单：已超期 → 红灯，临期 → 预警。"""
    p = _params(params, warn_days_ahead=2)
    items = list(rows) if rows is not None else None
    if items is None:
        from services import rectify

        items, _total = rectify.listing(page=1, page_size=500)

    ahead = int(_pick(p.get("warn_days_ahead"), 2))
    today = fmt_time(now())[:10]

    def day_gap(plan: str) -> int | None:
        if len(plan) < 10:
            return None
        return _days_between(today, plan[:10])

    findings: list[dict[str, Any]] = []
    scanned = 0
    for row in items or []:
        if row.get("closed"):
            continue
        scanned += 1
        rw = nn(row.get("rw")) or ""
        if not rw:
            continue
        plan = nn(row.get("plan")) or ""
        gap = day_gap(plan)
        if row.get("overdue"):
            level, threshold, detail_prefix = "红灯", 0.0, "已超期"
        elif gap is not None and 0 <= gap <= ahead:
            level, threshold, detail_prefix = "预警", float(ahead), f"距计划完成还剩 {gap} 天"
        else:
            continue
        overdue_days = -gap if (gap is not None and gap < 0) else 0
        findings.append(_f(
            kind="rectify",
            level=level,
            source="整改超期",
            subject=rw,
            title=f"整改单 {rw} {detail_prefix}（责任 {nn(row.get('dept')) or '未分派'}）",
            detail=(
                f"{detail_prefix}：工单 {rw}「{nn(row.get('problem')) or ''}」，"
                f"状态 {nn(row.get('status')) or ''}，责任人 {nn(row.get('person')) or '-'}，"
                f"计划完成 {plan or '-'}"
            ),
            metric="overdue_days",
            value=overdue_days,
            threshold=threshold,
            bucket=_day_bucket(today),
            occurred_at=f"{plan} 00:00:00" if plan else None,
            payload={"rw": rw, "dept": row.get("dept"), "person": row.get("person"),
                     "plan": plan, "status": row.get("status"), "gapDays": gap},
        ))
        logger.info(
            "整改超期命中 | rw=%s level=%s dept=%s person=%s status=%s plan=%s "
            "gap_days=%s overdue_days=%d problem=%s",
            rw, level, row.get("dept") or "-", row.get("person") or "-",
            row.get("status") or "-", plan or "-", gap, overdue_days,
            (nn(row.get("problem")) or "")[:80],
        )
    logger.info(
        "整改超期扫描完成 | scanned=%d findings=%d levels=%s warn_days_ahead=%d date=%s",
        scanned, len(findings), _level_counts(findings), ahead, today,
    )
    return {
        "findings": findings,
        "violations": [],
        "scanned": scanned,
        "watermark": None,
        "note": "",
    }


# ───────────────────────── 5) 供应商风险 ─────────────────────────

def scan_supplier(
    params: dict[str, Any] | None = None,
    *,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """供应商周快照风险等级 → 高 = 红灯（建议推送）、中 = 预警。"""
    p = _params(params, high_level="红灯", mid_level="预警")
    payload_data = data
    if payload_data is None:
        from services import supplier

        payload_data = supplier.alerts()

    high_level = nn(p.get("high_level")) or "红灯"
    mid_level = nn(p.get("mid_level")) or "预警"
    if high_level not in LEVELS:
        high_level = "红灯"
    if mid_level not in LEVELS:
        mid_level = "预警"

    findings: list[dict[str, Any]] = []
    items = payload_data.get("items") or []
    for row in items:
        risk = nn(row.get("risk")) or "低"
        if risk == "高":
            level = high_level
        elif risk == "中":
            level = mid_level
        else:
            continue
        code = nn(row.get("code")) or ""
        if not code:
            continue
        score = _num(row.get("score"))
        findings.append(_f(
            kind="supplier",
            level=level,
            source="供应商",
            subject=code,
            title=f"供应商 {code} 风险等级 {risk}（质量分 {score if score is not None else 'N/A'}）",
            detail=(
                f"{nn(row.get('name')) or code} 风险等级 {risk}，质量评分 "
                f"{score if score is not None else 'N/A'}；异常 {row.get('abnormal')} 次、"
                f"SPC 关联 {row.get('spc')} 次、停线 {row.get('stop')} 分钟、"
                f"平均 RPN {row.get('rpn')}"
            ),
            metric="risk_level",
            value=score,
            threshold=None,
            bucket=_day_bucket(row.get("date") or payload_data.get("date")),
            payload={
                "code": code,
                "name": row.get("name"),
                "risk": risk,
                "score": score,
                "abnormal": row.get("abnormal"),
                "spc": row.get("spc"),
                "stop": row.get("stop"),
                "rpn": row.get("rpn"),
                "date": row.get("date"),
                "push": level == high_level,
            },
        ))
        logger.info(
            "供应商风险命中 | code=%s name=%s risk=%s score=%s level=%s push=%s "
            "abnormal=%s spc=%s stop=%s rpn=%s date=%s",
            code, row.get("name") or "-", risk, score, level, level == high_level,
            row.get("abnormal"), row.get("spc"), row.get("stop"), row.get("rpn"),
            row.get("date") or payload_data.get("date") or "-",
        )
    logger.info(
        "供应商风险扫描完成 | date=%s scanned=%d findings=%d levels=%s",
        payload_data.get("date") or "-", len(items), len(findings),
        _level_counts(findings),
    )
    return {
        "findings": findings,
        "violations": [],
        "scanned": len(items),
        "watermark": None,
        "note": "",
    }


def scan_supplier_spc(
    params: dict[str, Any] | None = None,
    *,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """读取已落库的供应商 SPC 判异，转成巡检 Finding。

    判异本身由 ``services.supplier_spc.recompute`` 算并写
    ``jac_supplier_spc_violation``；本扫描器只负责**分发**：把还在 open 状态的
    判异变成 ``jac_inspect_finding`` / （后续）``jac_supplier_alert``。

    这样分工的理由：控制限要按基线期冻结、重算很贵，不能跟着巡检频率跑；
    而巡检要的是"有没有新异常"，读一次表就够了。

    Args:
        params: ``{levels, window_hours, only_open, max_items}``。
        data: 注入用（``supplier_spc.violations()`` 的返回或裸 list）。
    """
    p = _params(params, levels=None, window_hours=24, only_open=1, max_items=200)
    levels = {**_DEFAULT_RULE_LEVEL, "R1": "红灯", **(p.get("levels") or {})}
    only_open = bool(_pick(p.get("only_open"), 1))
    # 0 = 不限时间窗（只靠 open 状态过滤）；判异本身已由 recompute 限定在
    # 最近 7 天的判异期内，所以默认 24h 只是给真实生产环境兜底。
    window_hours = _num(p.get("window_hours"))
    max_items = int(_pick(p.get("max_items"), 200))

    payload_data = data
    if payload_data is None:
        from services import supplier_spc as spc_service

        payload_data = spc_service.violations(
            status="open" if only_open else None, limit=max_items
        )
    items = payload_data if isinstance(payload_data, list) else (payload_data or {}).get("items") or []
    if only_open:
        items = [x for x in items if (x.get("status") or "open") == "open"]

    cutoff = ""
    if window_hours and window_hours > 0:
        from datetime import timedelta

        cutoff = fmt_time(now() - timedelta(hours=window_hours)) or ""

    findings: list[dict[str, Any]] = []
    for row in items:
        code = nn(row.get("code")) or nn(row.get("supplierCode")) or ""
        if not code:
            continue
        occurred = fmt_time(row.get("occurredAt")) or ""
        # 窗口外的旧判异不再重复推：巡检是"新异常"，历史清单在 SPC 页看
        if cutoff and occurred and occurred < cutoff:
            continue
        rule = (nn(row.get("ruleCode")) or "").replace("SUP-SPC-", "") or "R1"
        level = levels.get(rule) or ("红灯" if rule == "R1" else "判异")
        material = nn(row.get("materialNo")) or ""
        metric = nn(row.get("metricCode")) or ""
        batch = nn(row.get("batchNo")) or ""
        rule_name = nn(row.get("ruleName")) or SPC_RULE_TEXT.get(rule, rule)
        actual, ucl, lcl = _num(row.get("actualValue")), _num(row.get("ucl")), _num(row.get("lcl"))
        findings.append(_f(
            kind="supplier_spc",
            level=level,
            source="供应商",
            subject=code,
            title=f"供应商 {code} {metric} 判异 {rule}"[:255],
            detail=(
                f"{material} / {metric} 触发 {rule}（{rule_name}）；"
                f"实际值 {actual if actual is not None else 'N/A'}，"
                f"控制限 [{lcl if lcl is not None else '-'}, "
                f"{ucl if ucl is not None else '-'}]"
                + (f"，批次 {batch}" if batch else "")
            ),
            metric=metric or rule,
            value=actual,
            threshold=ucl,
            rule_code=f"SUP-SPC-{rule}",
            rule_name=rule_name,
            # 小时桶：同一供应商同一指标的连续越限在同一小时内只留一条
            bucket=_hour_bucket(occurred),
            occurred_at=occurred or None,
            payload={
                "code": code,
                "materialNo": material,
                "metricCode": metric,
                "batchNo": batch,
                "chartType": nn(row.get("chartType")) or "",
                "ruleCode": f"SUP-SPC-{rule}",
                "violationId": nn(row.get("violationId")) or "",
                "actualValue": actual,
                "cl": _num(row.get("cl")),
                "ucl": ucl,
                "lcl": lcl,
                "alarmLevel": nn(row.get("alarmLevel")) or level,
                # 红灯 = 过程失控，自动推送整改任务；判异/预警只留告警
                "push": level == "红灯",
                "date": occurred[:10],
            },
        ))
        logger.info(
            "供应商 SPC 判异命中 | code=%s material=%s metric=%s batch=%s rule=%s "
            "level=%s actual=%s ucl=%s lcl=%s chart=%s occurred=%s",
            code, material or "-", metric or "-", batch or "-", rule, level,
            actual, ucl, lcl, nn(row.get("chartType")) or "-", occurred or "-",
        )
    logger.info(
        "供应商 SPC 扫描完成 | items=%d findings=%d levels=%s window_hours=%s "
        "only_open=%s cutoff=%s",
        len(items), len(findings), _level_counts(findings), window_hours,
        only_open, cutoff or "-",
    )
    return {
        "findings": findings,
        "violations": [],
        "scanned": len(items),
        "watermark": None,
        "note": "",
    }


def _days_between(a: str, b: str) -> int | None:
    """``b - a`` 的自然日差（``a``/``b`` 为 ``YYYY-MM-DD``）。"""
    from datetime import date

    try:
        ya, ma, da = (int(x) for x in a[:10].split("-"))
        yb, mb, db = (int(x) for x in b[:10].split("-"))
        return (date(yb, mb, db) - date(ya, ma, da)).days
    except (TypeError, ValueError):
        return None


# ───────────────────────── 7) 设备时序：越限 / 抖动 / 野值 ─────────────────────────
def _log_ts_scan(kind: str, res: dict[str, Any], params: dict[str, Any]) -> None:
    """时序扫描日志：窗口 / 系列数 / 逐条命中（带设备号 + 工位 + 通道）。"""
    window = res.get("window") or {}
    findings = res.get("findings") or []
    logger.info(
        "时序巡检扫描完成 | kind=%s scanned=%d findings=%d levels=%s window=%s~%s "
        "methods=%s watermark=%s note=%s",
        kind, int(res.get("scanned") or 0), len(findings), _level_counts(findings),
        window.get("start") or "-", window.get("stop") or "-",
        params.get("methods") or "-", fmt_time(res.get("watermark")) or "-",
        res.get("note") or "-",
    )
    for item in findings[:50]:
        row = item.get("payload") or {}
        logger.info(
            "时序命中 | kind=%s level=%s %s param=%s metric=%s rule=%s value=%s "
            "threshold=%s occurred=%s unit=%s channel=%s entity=%s title=%s",
            kind, item.get("level"), _device_ctx(row), row.get("param") or "-",
            item.get("metric") or "-", item.get("rule_code") or "-",
            item.get("value"), item.get("threshold"), item.get("occurred_at") or "-",
            row.get("unit") or "-", row.get("system_kind") or "-",
            row.get("entity") or "-", item.get("title"),
        )
    if len(findings) > 50:
        logger.info("时序命中明细已截断 | kind=%s shown=50 total=%d", kind, len(findings))


def scan_ts_limit(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """越限巡检（状态型）：恢复后由 ``_resolve_stale`` 自动闭环。"""
    try:
        p = dict(params or {})
        p["mode"] = "limit"
        p["methods"] = ["limit"]
        logger.info(
            "时序越限扫描开始 | run_state=%s entities=%s metrics=%s window_minutes=%s",
            p.get("run_state", 1), p.get("entities") or "全部",
            p.get("metrics") or "全部", p.get("window_minutes") or 60,
        )
        res = _ts_anomaly().scan_window(p)
        _log_ts_scan("ts_limit", res, p)
        return {
            "findings": res.get("findings") or [],
            "violations": [],
            "scanned": int(res.get("scanned") or 0),
            # jac_inspect_task.last_watermark 是 DATETIME；扫描器返回的 stop_ms 必须先格式化
            "watermark": fmt_time(res.get("watermark")),
            "note": res.get("note") or "",
        }
    except Exception as exc:  # noqa: BLE001 - 时序库不可用不拖垮整轮巡检
        logger.warning("时序越限扫描失败 | err=%s: %s", type(exc).__name__, exc, exc_info=True)
        return empty_result(f"时序越限扫描不可用: {type(exc).__name__}: {exc}")


def scan_ts_anomaly(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """抖动/异常抖动/野值/漂移/卡滞巡检（事件型，人工闭环）。"""
    try:
        p = dict(params or {})
        p["mode"] = "event"
        p.setdefault("methods", ["jitter", "ajit", "outlier", "drift", "stuck"])
        logger.info(
            "时序异常扫描开始 | run_state=%s entities=%s metrics=%s methods=%s "
            "window_minutes=%s baseline_hours=%s",
            p.get("run_state", 1), p.get("entities") or "全部", p.get("metrics") or "全部",
            p.get("methods"), p.get("window_minutes") or 60, p.get("baseline_hours") or 24,
        )
        res = _ts_anomaly().scan_window(p)
        _log_ts_scan("ts_anomaly", res, p)
        return {
            "findings": res.get("findings") or [],
            "violations": [],
            "scanned": int(res.get("scanned") or 0),
            "watermark": fmt_time(res.get("watermark")),
            "note": res.get("note") or "",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("时序异常扫描失败 | err=%s: %s", type(exc).__name__, exc, exc_info=True)
        return empty_result(f"时序异常扫描不可用: {type(exc).__name__}: {exc}")




def scan_ts_snapshot(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """时序检测快照：全量系列判定，只返回快照明细，不写告警。"""
    try:
        p = dict(params or {})
        p["mode"] = "snapshot"
        p["include_series"] = 1
        p["series_detail"] = 1
        p.setdefault("methods", ["limit", "jitter", "ajit", "outlier", "drift", "stuck"])
        logger.info(
            "时序快照扫描开始 | run_state=%s entities=%s metrics=%s methods=%s",
            p.get("run_state", 1), p.get("entities") or "全部", p.get("metrics") or "全部",
            p.get("methods"),
        )
        res = _ts_anomaly().scan_window(p)
        series = res.get("series") or []
        logger.info(
            "时序快照扫描完成 | scanned=%d series=%d window=%s~%s data_end=%s note=%s",
            int(res.get("scanned") or 0), len(series),
            (res.get("window") or {}).get("start") or "-",
            (res.get("window") or {}).get("stop") or "-",
            res.get("dataEnd") or {}, res.get("note") or "-",
        )
        _log_ts_scan("ts_snapshot", res, p)
        return {
            "findings": [],
            "violations": [],
            "scanned": int(res.get("scanned") or 0),
            "watermark": fmt_time(res.get("watermark")),
            "note": res.get("note") or "",
            "series": res.get("series") or [],
            "window": res.get("window") or {},
            "dataEnd": res.get("dataEnd") or {},
            "methodsApplied": res.get("methodsApplied") or p.get("methods"),
            "algorithmVersion": res.get("algorithmVersion") or "ts-v1",
            "rulesVersion": res.get("rulesVersion") or "",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("时序快照扫描失败 | err=%s: %s", type(exc).__name__, exc, exc_info=True)
        return empty_result(f"时序快照扫描不可用: {type(exc).__name__}: {exc}")


def scan_ts_summary(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """24h 测点异常密度汇总（供 PdM 卡片读取快照）。"""
    try:
        p = dict(params or {})
        hours = max(1, min(int(p.get("hours") or 24), 168))
        methods = p.get("methods") or ["limit"]
        res = _ts_anomaly().summary_window({
            "hours": hours,
            "anchor": p.get("anchor") or "data_end",
            "methods": methods,
            "run_state": int(p.get("run_state", 1)),
            "top": int(p.get("top") or 20),
            "max_series": int(p.get("max_series") or 1000),
        }, anchor=p.get("anchor") or "data_end")
        logger.info(
            "时序 24h 汇总扫描完成 | hours=%d methods=%s series_scanned=%s top=%s "
            "data_end=%s notes=%s",
            hours, methods, res.get("seriesScanned"),
            len(res.get("top") or res.get("items") or []),
            res.get("dataEnd") or {}, res.get("notes") or [],
        )
        return {
            "findings": [],
            "violations": [],
            "scanned": int(res.get("seriesScanned") or 0),
            "watermark": res.get("dataEnd", {}).get("lastRunSample"),
            "note": "; ".join(res.get("notes") or []),
            "summary": res,
            "hours": hours,
            "methods": methods,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("时序 24h 汇总扫描失败 | err=%s: %s", type(exc).__name__, exc, exc_info=True)
        return empty_result(f"24h 汇总扫描不可用: {type(exc).__name__}: {exc}")

#: 巡检类型 → 扫描器（:mod:`services.inspect` 按 task.kind 派发）
SCANNERS: dict[str, Callable[..., dict[str, Any]]] = {
    "spc": scan_spc,
    "cpk": scan_cpk,
    "equipment": scan_equipment,
    "rectify": scan_rectify,
    "supplier": scan_supplier,
    "supplier_spc": scan_supplier_spc,
    "health_daily_etl": scan_health_daily_etl,
    "ts_limit": scan_ts_limit,
    "ts_anomaly": scan_ts_anomaly,
    "ts_snapshot": scan_ts_snapshot,
    "ts_summary": scan_ts_summary,
}
