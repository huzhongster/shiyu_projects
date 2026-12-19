# -*- coding: utf-8 -*-
"""services.ts_snapshot —— 例行化异常检测快照的写入与读取。

写入由巡检编排层触发（不放在 scanner 里，保持 scanner 只读）：

``scan_window(series_detail=1)`` → ``write_snapshot(run_id, result)``

页面默认从 ``jac_ts_anomaly_snapshot`` / ``jac_ts_anomaly_segment`` 读取；
``source=live`` 才回到 ``services.ts_anomaly`` 现算。快照只存摘要与异常段，
不存原始曲线点。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Iterable

from dao import base as dao_base
from services import ts_tdengine as td
from routes.api_v1.envelope import as_float, fmt_time, nn, now, parse_time

logger = logging.getLogger("jac_s800.ts_snapshot")

__all__ = [
    "write_snapshot", "write_summary", "read_point", "read_summary",
    "cleanup", "latest_snapshot_at",
]

ALGO_VERSION = "ts-v1"
SNAPSHOT_KIND = "ts_snapshot"
SNAPSHOT_TTL_SECONDS = 1800  # 15min 节奏，超过 2 轮视为 stale


def _json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return default


def _hash(*parts: Any) -> str:
    raw = "|".join(str(p if p is not None else "") for p in parts)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def _ms(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _method_key(methods: Iterable[Any] | str | None) -> str:
    if isinstance(methods, str):
        items = methods.split(",")
    else:
        items = list(methods or [])
    return ",".join(sorted({str(x).strip() for x in items if str(x).strip()}))


def _window(row: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    win = row.get("window") or result.get("window") or {}
    start_ms = _ms(win.get("startMs") or win.get("start_ms"))
    stop_ms = _ms(win.get("stopMs") or win.get("stop_ms"))
    return {
        "start_ms": start_ms, "stop_ms": stop_ms,
        "start": win.get("start") or (fmt_time(start_ms) if start_ms else None),
        "stop": win.get("stop") or (fmt_time(stop_ms) if stop_ms else None),
    }


def _segment_rows(snapshot_key: str, entity: str, uid: str, param: str, metric: str,
                  row: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for seg in row.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        start_ms = _ms(seg.get("startMs") or seg.get("start_ms"))
        end_ms = _ms(seg.get("endMs") or seg.get("end_ms")) or start_ms
        if start_ms is None or end_ms is None:
            continue
        stype = str(seg.get("type") or "unknown")
        rule = str(seg.get("ruleCode") or seg.get("rule_code") or "")
        # 段指纹不包含 snapshot_key：15 分钟快照的 60 分钟窗口会重叠，
        # 同一段被多轮检出时只保留一行，避免历史表膨胀。
        key = _hash(entity, param, rule, stype, start_ms, end_ms)
        out.append({
            "segment_key": key, "snapshot_key": snapshot_key,
            "entity": entity, "uid": uid, "param": param, "metric_code": metric,
            "rule_code": rule, "rule_name": str(seg.get("ruleName") or ""),
            "segment_type": stype, "level": str(seg.get("level") or "预警"),
            "start_at": fmt_time(start_ms), "end_at": fmt_time(end_ms),
            "start_ms": start_ms, "end_ms": end_ms,
            "duration_min": seg.get("minutes") or round((end_ms - start_ms) / 60000, 2),
            "n": int(seg.get("n") or 0), "peak": seg.get("peak"),
            "mean": seg.get("mean"), "sigma": seg.get("sigma"),
            "detail": seg.get("detail"), "payload": _json(seg),
        })
    for point in row.get("points") or []:
        if not isinstance(point, dict) or point.get("type") != "outlier":
            continue
        ts = _ms(point.get("tsMs") or point.get("ts_ms"))
        if ts is None:
            continue
        key = _hash(entity, param, "TS-OUTLIER", "outlier", ts, ts)
        out.append({
            "segment_key": key, "snapshot_key": snapshot_key,
            "entity": entity, "uid": uid, "param": param, "metric_code": metric,
            "rule_code": "TS-OUTLIER", "rule_name": "野值",
            "segment_type": "outlier", "level": "预警",
            "start_at": fmt_time(ts), "end_at": fmt_time(ts),
            "start_ms": ts, "end_ms": ts, "duration_min": 0,
            "n": 1, "peak": point.get("value"), "mean": point.get("value"),
            "sigma": point.get("robustZ"), "detail": "孤立野值点",
            "payload": _json(point),
        })
    return out


def write_snapshot(
    run_id: str,
    result: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    snapshot_at: str | None = None,
    source: str = "cron",
) -> dict[str, Any]:
    """把一轮 ``scan_window(series_detail=1)`` 结果幂等写入快照表。"""
    params = dict(params or {})
    series = result.get("series") or []
    if not series:
        logger.info(
            "异常快照跳过 | run_id=%s source=%s reason=无 series snapshot_at=%s",
            run_id, source, snapshot_at,
        )
        return {"written": 0, "segments": 0, "snapshotAt": snapshot_at}
    methods_key = _method_key(result.get("methodsApplied") or params.get("methods") or [])
    rules_version = str(result.get("rulesVersion") or "")
    algo = str(result.get("algorithmVersion") or ALGO_VERSION)
    at = snapshot_at or result.get("window", {}).get("stop") or fmt_time(now())
    data_end = result.get("dataEnd") or {}
    data_end_at = data_end.get("lastSample")
    data_end_run = data_end.get("lastRunSample")
    generated = fmt_time(now())
    try:
        import jac_ts_anomaly
        rules_hash = hashlib.sha1(
            json.dumps(jac_ts_anomaly.load_rules(), sort_keys=True, ensure_ascii=False).encode("utf-8"),
            usedforsecurity=False,
        ).hexdigest()
    except Exception:  # noqa: BLE001 - 版本哈希只是审计字段
        rules_hash = None

    written = 0
    seg_count = 0
    evidence_keys: list[tuple[str, str, str, str]] = []
    with dao_base.transaction() as cur:
        for row in series:
            if not isinstance(row, dict):
                continue
            entity = nn(row.get("entity")) or ""
            param = nn(row.get("param")) or ""
            if not entity or not param:
                continue
            win = _window(row, result)
            if win["start_ms"] is None or win["stop_ms"] is None:
                continue
            snapshot_key = _hash(
                algo, rules_version, entity, param, win["start_ms"], win["stop_ms"],
                row.get("granularity") or result.get("granularity") or "raw",
                params.get("run_state", 1), methods_key,
            )
            summary = row.get("summary") or {}
            counts = row.get("counts") or summary.get("counts")
            verdict = row.get("verdict") or summary.get("verdict") or "unknown"
            insufficient = 1 if (row.get("insufficient") or summary.get("insufficient")) else 0
            cur.execute(
                "INSERT INTO jac_ts_anomaly_snapshot "
                "(snapshot_key, run_id, snapshot_at, snapshot_kind, source, entity, uid, "
                " device_code, device_name, area_name, param, metric_code, unit, methods_key, "
                " run_state, granularity, window_start, window_stop, window_start_ms, window_stop_ms, "
                " data_end, data_end_run, verdict, insufficient, sample_n, counts, summary, baseline, "
                " detectors, notes, algorithm_version, rules_version, rules_hash, generated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE run_id=VALUES(run_id), snapshot_at=VALUES(snapshot_at), "
                " source=VALUES(source), verdict=VALUES(verdict), insufficient=VALUES(insufficient), "
                " sample_n=VALUES(sample_n), counts=VALUES(counts), summary=VALUES(summary), "
                " baseline=VALUES(baseline), detectors=VALUES(detectors), notes=VALUES(notes), "
                " data_end=VALUES(data_end), data_end_run=VALUES(data_end_run), "
                " generated_at=VALUES(generated_at)",
                [
                    snapshot_key, run_id, at, SNAPSHOT_KIND, source, entity,
                    nn(row.get("uid")) or "", nn(row.get("deviceCode")) or None,
                    nn(row.get("deviceName")) or None, nn(row.get("area")) or None,
                    param, nn(row.get("metric")) or "", nn(row.get("unit")) or None,
                    methods_key, params.get("run_state", 1),
                    row.get("granularity") or result.get("granularity") or "raw",
                    win["start"], win["stop"], win["start_ms"], win["stop_ms"],
                    data_end_at, data_end_run, verdict, insufficient, int(row.get("n") or 0),
                    _json(counts), _json(summary), _json(row.get("baseline")),
                    _json(row.get("detectors")), (row.get("notes") or [""])[0] if row.get("notes") else None,
                    algo, rules_version, rules_hash, generated,
                ],
            )
            rows = _segment_rows(snapshot_key, entity, nn(row.get("uid")) or "",
                                 param, nn(row.get("metric")) or "", row)
            for seg in rows:
                cur.execute(
                    "INSERT INTO jac_ts_anomaly_segment "
                    "(segment_key, snapshot_key, run_id, entity, uid, param, metric_code, "
                    " rule_code, rule_name, segment_type, level, start_at, end_at, start_ms, end_ms, "
                    " duration_min, n, peak, mean, sigma, detail, payload) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE level=VALUES(level), peak=VALUES(peak), "
                    " mean=VALUES(mean), sigma=VALUES(sigma), detail=VALUES(detail), payload=VALUES(payload)",
                    [seg["segment_key"], snapshot_key, run_id, entity, seg["uid"], param,
                     seg["metric_code"], seg["rule_code"], seg["rule_name"], seg["segment_type"],
                     seg["level"], seg["start_at"], seg["end_at"], seg["start_ms"], seg["end_ms"],
                     seg["duration_min"], seg["n"], seg["peak"], seg["mean"], seg["sigma"],
                     seg["detail"], seg["payload"]],
                )
                seg_count += 1
            written += 1
            if str(verdict).lower() not in ("normal", "unknown") and len(evidence_keys) < 200:
                evidence_keys.append((snapshot_key, entity, param, str(verdict)))
    try:
        from services.evidence import auto_submit
        for snap_key, entity, param, verdict in evidence_keys:
            auto_submit(
                "ts", snap_key,
                summary=f"时序异常 {entity} {param}（{verdict}）",
            )
    except Exception as exc:  # noqa: BLE001 - 存证失败不影响写快照
        logger.warning("时序异常快照自动上链失败（不影响业务）：%s", exc)
    logger.info(
        "异常快照写入完成 | run_id=%s source=%s snapshot_at=%s written=%d segments=%d "
        "algo=%s rules_version=%s",
        run_id, source, at, written, seg_count, algo, rules_version or "-",
    )
    return {"written": written, "segments": seg_count, "snapshotAt": at}


def write_summary(run_id: str, result: dict[str, Any], *, hours: int = 24,
                  methods: str = "limit", snapshot_at: str | None = None) -> dict[str, Any]:
    """写入一份 24h 汇总快照（payload 即 summary_window 的返回）。"""
    win = result.get("window") or {}
    start_ms, stop_ms = _ms(win.get("startMs")), _ms(win.get("stopMs"))
    if start_ms is None or stop_ms is None:
        logger.warning(
            "24h 汇总快照跳过 | run_id=%s reason=window 缺少 startMs/stopMs", run_id,
        )
        return {"written": 0}
    at = snapshot_at or win.get("stop") or fmt_time(now())
    methods_key = _method_key(methods)
    key = _hash("summary", hours, start_ms, stop_ms, methods_key, result.get("rulesVersion") or "")
    data_end = result.get("dataEnd") or {}
    payload = json.dumps(result, ensure_ascii=False, default=str)
    with dao_base.transaction() as cur:
        cur.execute(
            "INSERT INTO jac_ts_summary_snapshot "
            "(snapshot_key, run_id, snapshot_at, hours, window_start, window_stop, data_end, "
            " data_end_run, methods_key, algorithm_version, rules_version, payload, generated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON DUPLICATE KEY UPDATE run_id=VALUES(run_id), snapshot_at=VALUES(snapshot_at), "
            " payload=VALUES(payload), generated_at=VALUES(generated_at)",
            [key, run_id, at, hours, win.get("start"), win.get("stop"),
             data_end.get("lastSample"), data_end.get("lastRunSample"), methods_key,
             result.get("algorithmVersion") or ALGO_VERSION,
             result.get("rulesVersion") or "", payload, fmt_time(now())],
        )
    logger.info(
        "24h 汇总快照写入完成 | run_id=%s snapshot_at=%s hours=%s methods=%s payload_bytes=%d",
        run_id, at, hours, methods_key, len(payload),
    )
    return {"written": 1, "snapshotAt": at}


def latest_snapshot_at() -> str | None:
    row = dao_base.query_one(
        "SELECT MAX(snapshot_at) AS at FROM jac_ts_anomaly_snapshot "
        "WHERE snapshot_kind=%s", [SNAPSHOT_KIND]
    ) or {}
    at = row.get("at")
    return fmt_time(at) if at else None


def _parse_range(start: Any, end: Any, days: int) -> tuple[int, int]:
    e = parse_time(end, end_of_day=True)
    if e is None:
        row = dao_base.query_one(
            "SELECT MAX(window_stop_ms) AS ms FROM jac_ts_anomaly_snapshot "
            "WHERE snapshot_kind=%s", [SNAPSHOT_KIND]
        ) or {}
        stop = _ms(row.get("ms"))
        e = datetime.fromtimestamp(stop / 1000) if stop else now()
    s = parse_time(start)
    if s is None:
        s = e - timedelta(days=max(1, int(days or 1)))
    if s > e:
        s, e = e, s
    return int(s.timestamp() * 1000), int(e.timestamp() * 1000)


def read_point(entity: str, param: str, *, start: Any = None, end: Any = None,
               days: int = 7, methods: Iterable[str] | None = None,
               run_state: int | None = 1) -> dict[str, Any] | None:
    """从快照读取单系列检测结果；无覆盖时返回 None，由调用方决定是否 live。"""
    start_ms, stop_ms = _parse_range(start, end, days)
    rows = dao_base.query(
        "SELECT * FROM jac_ts_anomaly_snapshot "
        "WHERE snapshot_kind=%s AND entity=%s AND param=%s "
        "AND window_stop_ms>=%s AND window_start_ms<=%s "
        "ORDER BY window_stop_ms",
        [SNAPSHOT_KIND, entity, param, start_ms, stop_ms],
    )
    if not rows:
        return None
    requested = set(str(m).strip() for m in (methods or []) if str(m).strip())
    used = [r for r in rows if not requested or requested <= set(str(r.get("methods_key") or "").split(","))]
    if not used:
        return None
    latest = used[-1]
    # segment 表是“事件账本”，段指纹不含 snapshot_key；按设备/测点/时间读取，
    # 不能只查最新 snapshot_key，否则重叠窗口里的旧段会漏掉。
    segs = dao_base.query(
        "SELECT * FROM jac_ts_anomaly_segment WHERE entity=%s AND param=%s "
        "AND end_ms>=%s AND start_ms<=%s ORDER BY start_ms",
        [entity, param, start_ms, stop_ms],
    )
    # 同一段被多个重叠快照重复检出：按 segment_key 去重
    uniq: dict[str, dict[str, Any]] = {}
    for s in segs:
        uniq.setdefault(str(s["segment_key"]), s)
    segments = []
    points = []
    for s in uniq.values():
        payload = _loads(s.get("payload"), {}) or {}
        item = {
            **payload,
            "type": payload.get("type") or s.get("segment_type"),
            "level": s.get("level"),
            "ruleCode": s.get("rule_code"),
            "ruleName": s.get("rule_name"),
            "startMs": s.get("start_ms"), "endMs": s.get("end_ms"),
            "start": fmt_time(s.get("start_at")), "end": fmt_time(s.get("end_at")),
            "peak": s.get("peak"), "n": s.get("n"),
            "detail": s.get("detail"),
        }
        if s.get("segment_type") == "outlier":
            points.append({**payload, "tsMs": s.get("start_ms"), "time": fmt_time(s.get("start_at")),
                           "type": "outlier", "value": s.get("peak")})
        else:
            segments.append(item)
    latest_summary = _loads(latest.get("summary"), {}) or {}
    counts = _loads(latest.get("counts"), {}) or latest_summary.get("counts") or {}
    limit_segs = [s for s in segments if str(s.get("type") or "").startswith("limit")]
    anomaly_segs = [s for s in segments if not str(s.get("type") or "").startswith("limit")]
    level_rank = {"红灯": 3, "判异": 2, "预警": 1}
    worst = max([level_rank.get(str(s.get("level") or ""), 0) for s in segments] or [0])
    verdict = "abnormal" if worst >= 2 else ("warning" if segments else latest_summary.get("verdict") or "normal")
    first_ms = min(int(r["window_start_ms"]) for r in used)
    last_ms = max(int(r["window_stop_ms"]) for r in used)
    data_end = {"lastSample": latest.get("data_end"), "lastRunSample": latest.get("data_end_run")}
    return {
        "entity": entity, "param": param,
        "label": td.label_of(param) or param,
        "unit": latest.get("unit") or "", "metric": latest.get("metric_code") or "",
        "runState": latest.get("run_state"),
        "window": {"startMs": start_ms, "stopMs": stop_ms, "start": fmt_time(start_ms),
                   "stop": fmt_time(stop_ms)},
        "dataWindow": {"firstTsMs": first_ms, "lastTsMs": last_ms,
                       "firstAt": fmt_time(first_ms), "lastAt": fmt_time(last_ms)},
        "coarse": latest.get("granularity") == "hourly",
        "summary": {
            "verdict": verdict, "n": int(latest.get("sample_n") or 0),
            "insufficient": bool(latest.get("insufficient")), "counts": {
                **counts,
                "limitSegments": len(limit_segs),
                "limitPoints": sum(int(s.get("n") or 0) for s in limit_segs),
                "outliers": len(points),
                "segments": len(segments),
            },
            "notes": ["source=snapshot"],
        },
        "baseline": _loads(latest.get("baseline"), {}) or {},
        "detectors": _loads(latest.get("detectors"), {}) or {},
        "points": points, "segments": segments,
        "source": "snapshot", "snapshotAt": fmt_time(latest.get("snapshot_at")),
        "runId": latest.get("run_id"), "dataEnd": {
            "lastSample": fmt_time(data_end.get("lastSample")),
            "lastRunSample": fmt_time(data_end.get("lastRunSample")),
        },
        "stale": bool(latest.get("snapshot_at") and _age_seconds(latest.get("snapshot_at")) > SNAPSHOT_TTL_SECONDS),
    }


def _age_seconds(value: Any) -> float:
    try:
        text = fmt_time(value)
        dt = datetime.fromisoformat(text)
        return max(0.0, (datetime.now() - dt).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def read_summary(hours: int = 24, methods: str = "limit") -> dict[str, Any] | None:
    row = dao_base.query_one(
        "SELECT * FROM jac_ts_summary_snapshot WHERE hours=%s AND methods_key=%s "
        "ORDER BY snapshot_at DESC LIMIT 1", [hours, _method_key(methods)]
    )
    if not row:
        return None
    payload = _loads(row.get("payload"), {}) or {}
    return {**payload, "available": True, "source": "snapshot", "snapshotAt": fmt_time(row.get("snapshot_at")),
            "runId": row.get("run_id"), "stale": bool(row.get("snapshot_at") and _age_seconds(row.get("snapshot_at")) > SNAPSHOT_TTL_SECONDS)}


def cleanup(snapshot_days: int = 90, segment_days: int = 180) -> dict[str, int]:
    """按保留期批量删除旧快照/明细；返回删除行数。

    不用 ``DELETE ... LIMIT n``：M 兼容库其实认这条（探针 ms_01 ✅），但
    A/PG 兼容模式不认，而且同一张表里 ``DELETE ... IN (SELECT ... FROM 自己)``
    MySQL 也会拒。改成「先按 id 排序取一批主键，再按主键删」，语义等价、
    三种模式都成立；派生表包一层是为了让 MySQL 也接受。
    """
    snap_cut = (datetime.now() - timedelta(days=max(1, snapshot_days))).strftime("%Y-%m-%d %H:%M:%S")
    seg_cut = (datetime.now() - timedelta(days=max(1, segment_days))).strftime("%Y-%m-%d %H:%M:%S")

    def _batch_delete(cur, table: str, column: str, cutoff: str, size: int = 5000) -> int:
        cur.execute(
            f"DELETE FROM {table} WHERE id IN ("
            f"  SELECT id FROM (SELECT id FROM {table} WHERE {column} < %s "
            f"                  ORDER BY id LIMIT {int(size)}) AS _batch)",
            [cutoff],
        )
        return int(cur.rowcount or 0)

    with dao_base.transaction() as cur:
        seg = _batch_delete(cur, "jac_ts_anomaly_segment", "start_at", seg_cut)
        snap = _batch_delete(cur, "jac_ts_anomaly_snapshot", "window_stop", snap_cut)
        summary = _batch_delete(cur, "jac_ts_summary_snapshot", "window_stop", snap_cut)
    logger.info(
        "快照保留期清理 | snapshot_days=%d segment_days=%d deleted_segments=%d "
        "deleted_snapshots=%d deleted_summaries=%d",
        snapshot_days, segment_days, seg, snap, summary,
    )
    return {"segments": seg, "snapshots": snap, "summaries": summary}
