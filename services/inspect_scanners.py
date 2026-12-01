# -*- coding: utf-8 -*-
"""inspect_scanners —— 五类巡检扫描器（**只读**，无副作用）。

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

from typing import Any, Callable, Iterable, Sequence

from routes.api_v1.envelope import fmt_time, nn, now
from skills._shared import jac_db
from skills._shared.jac_stats import SPC_RULE_TEXT, describe, spc_rules

__all__ = [
    "LEVELS", "SCANNERS", "scan_spc", "scan_cpk", "scan_equipment",
    "scan_rectify", "scan_supplier", "scan_supplier_spc", "empty_result",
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


# ───────────────────────── 1) SPC 判异 ─────────────────────────

_SQL_SPC = (
    "SELECT ts, final_torque FROM mes_tightening_result "
    "WHERE point_id = %s AND final_torque IS NOT NULL "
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
        loader: ``(point_id, limit) -> [{ts, final_torque}]``（时间**升序**），单测注入用。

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

    for pid in pid_list:
        try:
            rows = fetch(pid, window)
        except Exception as exc:  # noqa: BLE001 - 单点失败不拖垮整轮巡检
            note_parts.append(f"{pid}: {type(exc).__name__}")
            continue
        seq = [(fmt_time(r.get("ts")), _num(r.get("final_torque"))) for r in (rows or [])]
        seq = [(t, v) for t, v in seq if t and v is not None]
        if len(seq) < min_points:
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
            continue

        res = spc_rules(values, cl=float(cl), sigma=float(sigma), min_points=min_points)
        if res.get("status") != "ok":
            continue

        point_meta = {}
        try:
            from services import points as points_service

            point_meta = points_service.get_point(pid) or {}
        except Exception:  # noqa: BLE001 - 主数据缺失不影响判异
            point_meta = {}
        label = point_meta.get("part") or pid
        station = point_meta.get("station") or ""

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
                    f"{station + ' ' if station else ''}{label} 点位 {pid} 在 {hit_ts} 触发 "
                    f"{rule}：{v.get('detail')}；实测 {sample:.2f} N·m，"
                    f"中心线 {float(cl):.2f}，控制限 [{res.get('lcl')}, {res.get('ucl')}]"
                ),
                metric="torque",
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
            violations.append({
                "point_id": pid,
                "param_name": "torque",
                "rule_code": rule,
                "rule_name": SPC_RULE_TEXT.get(rule, "")[:64],
                "occurred_at": hit_ts,
                "sample_value": round(sample, 4),
                "severity": "alarm" if level == "红灯" else "warn",
                "detail": (str(v.get("detail")) or "")[:500],
            })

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
    for pid, row in (data or {}).items():
        n = int(row.get("n") or 0)
        if n < min_n:
            continue
        # 判据用 ``index``（Cpk/Ppk 取保守值），不是只看 ``cpk``。
        # ``services.quality`` 的 ``cpk`` 是**组内**口径（MR_bar/d2），对逐日漂移不敏感：
        # 本数据集 56 个点位的 ``cpk`` 全部 ≥ 2.0（一个红灯都不会出），而 ``ppk`` 口径下
        # 有 7 点 < 1.33。巡检若拿 ``cpk`` 判，就等于把漂移放过去 —— 与首页红灯列表
        # 直接矛盾。旧 payload 没有 ``index`` 时退回 ``cpk``（兼容手写的 stats 字典）。
        raw_index = row.get("index")
        cpk = _num(raw_index) if raw_index is not None else _num(row.get("cpk"))
        if cpk is None:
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
            title=f"点位 {pid} 过程能力不足 Cpk={cpk:.3f}",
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
            return empty_result(f"设备健康度不可用: {type(exc).__name__}")

    judge_below = _num(_pick(p.get("judge_below"), 70)) or 70.0
    warn_below = _num(_pick(p.get("warn_below"), 80)) or 80.0
    exceeded_level = nn(p.get("exceeded_level")) or "红灯"
    if exceeded_level not in LEVELS:
        exceeded_level = "红灯"
    day = _day_bucket(data.get("snapshotDate") or fmt_time(now()))

    findings: list[dict[str, Any]] = []
    latest = data.get("latest") or []
    for row in latest:
        code = nn(row.get("equipment")) or ""
        if not code:
            continue
        score = _num(row.get("score"))
        current = _num(row.get("current"))
        limit = _num(row.get("threshold"))
        unit = nn(row.get("unit")) or ""
        metric_name = nn(row.get("metric")) or "监测值"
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
                ),
                metric="current_value",
                value=current,
                threshold=limit,
                bucket=day,
                payload={"equipment": code, "metric": metric_name, "score": score,
                         "line": row.get("line"), "cause": row.get("cause")},
            ))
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
            ),
            metric="health_score",
            value=score,
            threshold=threshold,
            bucket=day,
            payload={"equipment": code, "line": row.get("line"), "cause": row.get("cause")},
        ))
    if not latest:
        note = "快照为空"
    return {
        "findings": findings,
        "violations": [],
        "scanned": len(latest),
        "watermark": None,
        "note": note,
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


#: 巡检类型 → 扫描器（:mod:`services.inspect` 按 task.kind 派发）
SCANNERS: dict[str, Callable[..., dict[str, Any]]] = {
    "spc": scan_spc,
    "cpk": scan_cpk,
    "equipment": scan_equipment,
    "rectify": scan_rectify,
    "supplier": scan_supplier,
    "supplier_spc": scan_supplier_spc,
}
