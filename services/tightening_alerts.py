# -*- coding: utf-8 -*-
"""services.tightening_alerts —— 拧紧异常检测、规则治理、工单联动与通知。

检测复用 ``jac_tightening_spc`` 的 I-MR/Nelson 输出，不另写判异口径。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now, parse_time
from services import notify_outbox, tightening as tightening_service
from services import tightening_snapshot as snap
from services import tightening_ids as tids

logger = logging.getLogger("jac_s800.tightening_alerts")

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = ROOT / "conf" / "tightening_alert_rules.json"
OWNERS_FILE = ROOT / "conf" / "tightening_owners.json"

__all__ = ["scan", "run_periodic", "run_escalation", "list_alerts", "alert_summary"]

_state = {"last_scan": 0.0}


def _json_file(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def rules_cfg() -> dict[str, Any]:
    return _json_file(RULES_FILE)


def owners_cfg() -> dict[str, Any]:
    return _json_file(OWNERS_FILE)


def _text(v: Any) -> str:
    return str(v or "").strip()


def _hash(value: str, n: int = 16) -> str:
    return hashlib.sha1(value.encode("utf-8"), usedforsecurity=False).hexdigest()[:n].upper()


def _anomaly_id(dedupe_key: str) -> str:
    return tids.anomaly_id_for(dedupe_key)


def _aggregate_bucket(dt: datetime | None, minutes: int) -> str:
    return tids.bucket_start(dt).strftime("%Y-%m-%d %H:%M") if dt and tids.bucket_start(dt) else "unknown"


def _owner_for(serial: str, ident: dict[str, Any]) -> dict[str, Any]:
    cfg = owners_cfg()
    for item in cfg.get("owners") or []:
        if _text(item.get("serial")) == _text(serial):
            return item
    by_ip = cfg.get("byIp") or {}
    ip = _text(ident.get("ip"))
    if ip and isinstance(by_ip.get(ip), dict):
        return by_ip[ip]
    by_unit = cfg.get("byUnit") or {}
    unit = _text(ident.get("unitName"))
    if unit and isinstance(by_unit.get(unit), dict):
        return by_unit[unit]
    return cfg.get("default") or {}


def _suppressed(serial: str, ip: str, unit: str, start: datetime | None,
                end: datetime | None, cfg: dict[str, Any]) -> bool:
    windows = ((cfg.get("suppression") or {}).get("windows") or [])
    if not windows:
        return False
    s = start or now()
    e = end or s
    for w in windows:
        if not isinstance(w, dict):
            continue
        if _text(w.get("serial")) and _text(w.get("serial")) != serial:
            continue
        if _text(w.get("ip")) and _text(w.get("ip")) != ip:
            continue
        if _text(w.get("unit")) and _text(w.get("unit")) != unit:
            continue
        ws = parse_time(w.get("start"))
        we = parse_time(w.get("end"))
        if ws and we and s <= we and e >= ws:
            return True
    return False


def _alarm_id(dedupe_key: str) -> str:
    return f"ALM-TT-{_hash(dedupe_key, 10)}"


def _upsert_alarm(*, alarm_id: str, dedupe_key: str, serial: str, metric: str,
                  rule_code: str, rule_name: str, level: str, title: str,
                  detail: str, value: Any, threshold: Any,
                  start_ts: datetime | None, end_ts: datetime | None,
                  payload: dict[str, Any]) -> bool:
    """写入/更新通用检测信号；返回是否新建。"""
    existing = dao_base.query_one(
        "SELECT alarm_id, occur_count FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id]
    )
    if existing:
        dao_base.execute(
            "UPDATE jac_alarm_event SET level=%s, title=%s, detail=%s, rule_code=%s, "
            "rule_name=%s, value=%s, threshold=%s, last_seen_at=%s, "
            "occur_count=occur_count+1, payload=%s WHERE alarm_id=%s",
            [level, title[:255], detail[:1000], rule_code[:32], rule_name[:64],
             value, threshold, end_ts or now(), json.dumps(payload, ensure_ascii=False),
             alarm_id],
        )
        return False
    dao_base.execute(
        "INSERT INTO jac_alarm_event "
        "(alarm_id, fingerprint, kind, level, source, subject, title, detail, rule_code, "
        " rule_name, metric, value, threshold, first_seen_at, last_seen_at, occur_count, "
        " miss_count, status, run_id, payload) "
        "VALUES (%s,%s,'tightening_spc',%s,'拧紧质量',%s,%s,%s,%s,%s,%s,%s,%s,"
        " %s,%s,1,0,'待处理',%s,%s)",
        [alarm_id, hashlib.sha1(dedupe_key.encode()).hexdigest(), level,
         serial[:64], title[:255], detail[:1000], rule_code[:32], rule_name[:64],
         metric[:32], value, threshold, start_ts or now(), end_ts or now(),
         "tightening_alerts", json.dumps(payload, ensure_ascii=False)],
    )
    return True


def _message(*, ident: dict[str, Any], anomaly_id: str, serial: str, metric: str,
             rule_code: str, rule_name: str, level: str, start_ts, end_ts,
             peak: Any, threshold: Any, job_nos: list[str], ticket_no: str,
             cfg: dict[str, Any]) -> tuple[str, str, str]:
    title = f"【拧紧{level}】{ident.get('primaryLabel') or serial} · {rule_name or rule_code}"
    lines = [
        f"**设备**：{ident.get('ip') or 'IP 未绑定'} / {ident.get('unitName') or '—'} / SN {serial}",
        f"**Job 号**：{', '.join(job_nos[:6]) if job_nos else '—'}",
        f"**指标**：{metric}　**规则**：{rule_code} {rule_name or ''}".strip(),
        f"**异常时段**：{fmt_time(start_ts) or '—'} ~ {fmt_time(end_ts) or '—'}",
        f"**实测 / 阈值**：{peak if peak is not None else '—'} / {threshold if threshold is not None else '—'}",
        f"**异常 ID**：{anomaly_id}",
    ]
    if ticket_no:
        lines.append(f"**预警工单**：{ticket_no}")
    base = _text(cfg.get("publicBaseUrl"))
    path = "/#/tightening/cpk?" + urlencode({
        "serial": serial, "metric": metric,
        "start": fmt_time(start_ts) or "", "end": fmt_time(end_ts) or "",
        "anomaly": anomaly_id,
    })
    link = f"{base}{path}" if base else path
    return title, "\n".join(lines), link


def _notify_created(*, anomaly_id: str, dedupe_key: str, ident: dict[str, Any], serial: str,
                    cfg: dict[str, Any], title: str, body: str, link: str) -> dict[str, Any]:
    notify_cfg = cfg.get("notify") or {}
    if not notify_cfg.get("enabled", True):
        return {"sent": False, "skipped": True, "reason": "disabled"}
    owner = _owner_for(serial, ident)
    uid = _text(owner.get("uid"))
    open_id = _text(owner.get("openId"))
    group = _text(owner.get("group")) or "ops"
    did = notify_outbox.enqueue_user(
        dedupe_key=f"tightening:{anomaly_id}:created",
        uid=uid, open_id=open_id, group=group,
        title=title, body=body, link_url=link,
        payload={"anomalyId": anomaly_id, "serial": serial},
    )
    return {"queued": bool(did), "outboxId": did, "owner": owner.get("name") or uid or group}


def _link_anomaly(anomaly: dict[str, Any], ident: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """异常事件 → 预警工单（幂等）→ 首次通知。"""
    serial = anomaly["serial"]
    metric = anomaly["metric"]
    rule_code = anomaly["ruleCode"]
    rule_name = anomaly["ruleName"]
    anomaly_id = anomaly["anomalyId"]
    dedupe = anomaly["dedupeKey"]
    alarm_id = _alarm_id(dedupe)
    start_ts = parse_time(anomaly.get("startTs"))
    end_ts = parse_time(anomaly.get("endTs"))
    payload = {
        "deviceCode": serial,
        "deviceName": ident.get("toolName") or ident.get("unitName") or serial,
        "area": ident.get("unitName") or "",
        "entity": serial,
        "pointId": metric,
        "param": metric,
        "serial": serial,
        "metric": metric,
        "ip": ident.get("ip") or "",
        "unitName": ident.get("unitName") or "",
        "jobNos": anomaly.get("jobNos") or [],
        "anomalyId": anomaly_id,
        "windowStart": fmt_time(start_ts),
        "windowEnd": fmt_time(end_ts),
        "ruleCode": rule_code,
        "ruleName": rule_name,
    }
    title = f"拧紧枪 {serial} {rule_code} {rule_name}".strip()
    detail = (f"{ident.get('ip') or 'IP 未绑定'} / {ident.get('unitName') or '—'}；"
              f"指标 {metric}，{rule_code} {rule_name}，异常时段 {fmt_time(start_ts)} ~ {fmt_time(end_ts)}")
    is_new_alarm = _upsert_alarm(
        alarm_id=alarm_id, dedupe_key=dedupe, serial=serial, metric=metric,
        rule_code=rule_code, rule_name=rule_name, level=anomaly["level"],
        title=title, detail=detail, value=anomaly.get("peakValue"),
        threshold=anomaly.get("threshold"), start_ts=start_ts, end_ts=end_ts,
        payload=payload,
    )
    ticket_no = None
    try:
        from services import warning as warning_service

        ticket_no = warning_service.ensure_ticket_for_alarm(alarm_id, force=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("拧紧异常创建预警工单失败 | anomaly=%s err=%s", anomaly_id, exc)
    if ticket_no:
        dao_base.execute(
            "UPDATE jac_tightening_anomaly SET alarm_id=%s, ticket_no=%s WHERE anomaly_id=%s",
            [alarm_id, ticket_no, anomaly_id],
        )
    ntitle, body, link = _message(
        ident=ident, anomaly_id=anomaly_id, serial=serial, metric=metric,
        rule_code=rule_code, rule_name=rule_name, level=anomaly["level"],
        start_ts=start_ts, end_ts=end_ts, peak=anomaly.get("peakValue"),
        threshold=anomaly.get("threshold"), job_nos=anomaly.get("jobNos") or [],
        ticket_no=ticket_no or "", cfg=cfg,
    )
    notify = _notify_created(
        anomaly_id=anomaly_id, dedupe_key=dedupe, ident=ident, serial=serial,
        cfg=cfg, title=ntitle, body=body, link=link,
    )
    return {"alarmId": alarm_id, "newAlarm": is_new_alarm, "ticketNo": ticket_no,
            "notify": notify, "link": link}


def _upsert_anomaly(row: dict[str, Any]) -> None:
    existing = dao_base.query_one(
        "SELECT anomaly_id, detected_at FROM jac_tightening_anomaly WHERE anomaly_id=%s",
        [row["anomaly_id"]],
    )
    if existing:
        dao_base.execute(
            "UPDATE jac_tightening_anomaly SET level=%s, status='active', start_ts=%s, end_ts=%s, "
            "window_start=%s, window_end=%s, peak_value=%s, threshold=%s, point_count=%s, "
            "indices=%s, job_nos=%s, tool_snapshot=%s, suppressed=%s, recovered_at=NULL, "
            "updated_at=%s WHERE anomaly_id=%s",
            [row["level"], row["start_ts"], row["end_ts"], row["window_start"],
             row["window_end"], row["peak_value"], row["threshold"], row["point_count"],
             row["indices"], row["job_nos"], row["tool_snapshot"], row["suppressed"],
             now(), row["anomaly_id"]],
        )
    else:
        cols = list(row)
        marks = ", ".join(["%s"] * len(cols))
        dao_base.execute(
            f"INSERT INTO jac_tightening_anomaly ({', '.join(cols)}) VALUES ({marks})",
            [row[k] for k in cols],
        )


def scan(*, dry_run: bool = False, now_at: datetime | None = None) -> dict[str, Any]:
    """扫描白名单枪的判异并落异常事件/工单/通知。"""
    cfg = rules_cfg()
    if not cfg.get("enabled", True):
        return {"enabled": False, "anomalies": 0, "created": 0}
    at = now_at or now()
    hours = int(cfg.get("windowHours") or 720)
    min_points = int(cfg.get("minPoints") or 8)
    aggregate = int(cfg.get("aggregateMinutes") or 60)
    rule_overrides = cfg.get("rules") or {}
    serials = snap.scope_serials() or [t["serial"] for t in snap.snapshot_tools()]
    candidates: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    scanned = 0
    for serial in serials:
        ident = snap.identity_for(serial) or {}
        for metric in tightening_service.METRICS:
            try:
                data = tightening_service.spc_chart(
                    serial=serial, metric=metric, hours=hours, status="all"
                )
            except Exception as exc:  # noqa: BLE001
                logger.info("拧紧异常扫描跳过 | serial=%s metric=%s err=%s", serial, metric, exc)
                continue
            scanned += 1
            chart = (data.get("charts") or {}).get(metric) or {}
            violations = list(chart.get("violations") or [])
            # 规格越限与 Nelson 规则并行评估；避免只靠 R1–R8 在稀疏样本下无告警。
            spec = chart.get("spec") or {}
            lsl, usl = spec.get("lsl"), spec.get("usl")
            raw_points = ((data.get("metrics") or {}).get(metric) or {}).get("points") or []
            valid_points = [p for p in raw_points if p.get("value") is not None]
            for code, name, hit, pick in (
                ("SPEC-HIGH", "高于规格上限", lambda v: usl is not None and v > float(usl), max),
                ("SPEC-LOW", "低于规格下限", lambda v: lsl is not None and v < float(lsl), min),
            ):
                idxs = [i for i, p in enumerate(valid_points) if hit(p.get("value"))]
                if not idxs:
                    continue
                vals = [float(valid_points[i]["value"]) for i in idxs]
                jobs = list(dict.fromkeys(
                    str(valid_points[i].get("jobNo")) for i in idxs if valid_points[i].get("jobNo")
                ))
                violations.append({
                    "rule": code, "ruleCode": f"SUP-{code}", "ruleName": name,
                    "alarmLevel": "判异", "indices": idxs, "count": len(idxs),
                    "startTs": fmt_time(valid_points[idxs[0]].get("ts")),
                    "endTs": fmt_time(valid_points[idxs[-1]].get("ts")),
                    "peakValue": pick(vals),
                    "threshold": float(usl) if code == "SPEC-HIGH" else float(lsl),
                    "jobNos": jobs,
                })
            seen_keys: list[str] = []
            for v in violations:
                rule = str(v.get("rule") or v.get("ruleCode") or "")
                if rule.startswith("SUP-SPC-"):
                    key = rule[len("SUP-SPC-"):]
                elif rule.startswith("SUP-"):
                    key = rule[len("SUP-"):]
                else:
                    key = rule
                conf = rule_overrides.get(key)
                if conf is not None and not conf.get("enabled", True):
                    continue
                start_dt = parse_time(v.get("startTs") or data.get("range", {}).get("start"))
                end_dt = parse_time(v.get("endTs") or v.get("startTs") or data.get("range", {}).get("end"))
                bucket = _aggregate_bucket(start_dt, aggregate)
                dedupe = tids.dedupe_key_for(serial, metric, key, start_dt)
                anomaly_id = _anomaly_id(dedupe)
                seen_keys.append(dedupe)
                level = (conf or {}).get("level") or v.get("alarmLevel") or "预警"
                job_nos = list(v.get("jobNos") or [])
                if not job_nos:
                    # 从该异常时段/Job 信息回退：取快照中与异常起点邻近的 Job
                    try:
                        jobs = dao_base.query(
                            "SELECT DISTINCT job_no FROM jac_tightening_result_snapshot "
                            "WHERE serial=%s AND result_ts>=%s AND result_ts<=%s AND job_no<>'' "
                            "ORDER BY job_no LIMIT 20",
                            [serial, start_dt, end_dt],
                        )
                        job_nos = [str(x["job_no"]) for x in jobs]
                    except Exception:  # noqa: BLE001
                        job_nos = []
                suppressed = _suppressed(serial, ident.get("ip") or "", ident.get("unitName") or "",
                                         start_dt, end_dt, cfg)
                row = {
                    "anomaly_id": anomaly_id,
                    "serial": serial,
                    "metric": metric,
                    "rule_code": str(v.get("ruleCode") or rule)[:32],
                    "rule_name": str(v.get("ruleName") or "")[:128],
                    "level": str(level)[:8],
                    "status": "active",
                    "start_ts": start_dt,
                    "end_ts": end_dt,
                    "window_start": parse_time(data.get("range", {}).get("start")),
                    "window_end": parse_time(data.get("range", {}).get("end")),
                    "peak_value": v.get("peakValue"),
                    "threshold": v.get("threshold"),
                    "point_count": int(v.get("count") or len(v.get("indices") or [])),
                    "indices": json.dumps(v.get("indices") or [], ensure_ascii=False),
                    "job_nos": json.dumps(job_nos, ensure_ascii=False),
                    "tool_snapshot": json.dumps({k: ident.get(k) for k in (
                        "serial", "ip", "unitName", "toolIdentifier", "toolName", "primaryLabel"
                    )}, ensure_ascii=False),
                    "dedupe_key": dedupe,
                    "suppressed": 1 if suppressed else 0,
                    "detected_at": at,
                    "created_at": at,
                    "updated_at": at,
                }
                event = {
                    "anomalyId": anomaly_id, "serial": serial, "metric": metric,
                    "ruleCode": row["rule_code"], "ruleName": row["rule_name"],
                    "level": row["level"], "startTs": fmt_time(start_dt),
                    "endTs": fmt_time(end_dt), "peakValue": v.get("peakValue"),
                    "threshold": v.get("threshold"), "jobNos": job_nos,
                    "indices": v.get("indices") or [], "count": row["point_count"],
                    "dedupeKey": dedupe, "suppressed": suppressed,
                }
                candidates.append(event)
                if dry_run:
                    continue
                _upsert_anomaly(row)
                try:
                    from services import tightening_correlation as _corr
                    _corr.suggest_for_anomaly(anomaly_id, actor="system")
                except Exception:  # noqa: BLE001
                    pass
                if not suppressed:
                    try:
                        events.append(_link_anomaly(event, ident, cfg))
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("拧紧异常联动失败 | id=%s err=%s", anomaly_id, exc)
                try:
                    from services import tightening_rootcause_worker as _rca_worker
                    _rca_worker.enqueue_anomaly(anomaly_id)
                except Exception as exc:  # noqa: BLE001 - 根因入队失败不影响异常扫描
                    logger.debug("根因分析入队失败（不影响异常扫描）| id=%s err=%s", anomaly_id, exc)
            if not dry_run:
                # 本轮该枪/指标未再命中的活动异常 → 恢复
                try:
                    if seen_keys:
                        marks = ",".join(["%s"] * len(seen_keys))
                        dao_base.execute(
                            "UPDATE jac_tightening_anomaly SET status='recovered', recovered_at=%s, "
                            "end_ts=COALESCE(end_ts, %s), updated_at=%s WHERE serial=%s AND metric=%s "
                            f"AND status='active' AND dedupe_key NOT IN ({marks})",
                            [at, at, at, serial, metric, *seen_keys],
                        )
                    else:
                        dao_base.execute(
                            "UPDATE jac_tightening_anomaly SET status='recovered', recovered_at=%s, "
                            "end_ts=COALESCE(end_ts, %s), updated_at=%s WHERE serial=%s AND metric=%s "
                            "AND status='active'",
                            [at, at, at, serial, metric],
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("恢复旧拧紧异常失败 | %s", exc)
    if dry_run:
        return {"enabled": True, "dryRun": True, "scanned": scanned,
                "anomalies": len(candidates), "events": candidates}
    return {"enabled": True, "scanned": scanned, "anomalies": len(candidates),
            "created": len(events), "events": events}


def run_escalation(*, now_at: datetime | None = None, serial: str | None = None) -> dict[str, Any]:
    cfg = rules_cfg()
    esc = cfg.get("escalation") or {}
    if not esc.get("enabled", True):
        return {"enabled": False, "escalated": 0}
    at = now_at or now()
    where = "a.status='active' AND a.suppressed=0 AND a.ticket_no IS NOT NULL"
    args: list[Any] = []
    if _text(serial):
        where += " AND a.serial=%s"
        args.append(_text(serial))
    rows = dao_base.query(
        "SELECT a.anomaly_id, a.ticket_no, t.status, t.created_at "
        "FROM jac_tightening_anomaly a "
        "JOIN jac_tightening_warning_ticket t ON t.ticket_no=a.ticket_no "
        f"WHERE {where}",
        args, limit=500,
    )
    t1 = int(esc.get("t1Minutes") or 30)
    t2 = int(esc.get("t2Minutes") or 120)
    escalated = 0
    for row in rows:
        created = parse_time(row.get("created_at")) or at
        age = (at - created).total_seconds() / 60.0
        status = _text(row.get("status"))
        if status == "已闭环":
            continue
        anomaly_id = _text(row.get("anomaly_id"))
        ticket_no = _text(row.get("ticket_no"))
        if age >= t2 and status in ("待处理", "处理中"):
            did = notify_outbox.enqueue_group(
                dedupe_key=f"tightening:{anomaly_id}:esc2",
                group=_text(esc.get("t2Group")) or "quality",
                title=f"【拧紧异常升级 T2】{ticket_no} 超过 {t2} 分钟未闭环",
                body=f"异常 {anomaly_id} 的预警工单 {ticket_no} 当前状态：{status}，请质量负责人介入。",
            )
            escalated += 1 if did else 0
        elif age >= t1 and status == "待处理":
            did = notify_outbox.enqueue_group(
                dedupe_key=f"tightening:{anomaly_id}:esc1",
                group=_text(esc.get("t1Group")) or "ops",
                title=f"【拧紧异常升级 T1】{ticket_no} 超过 {t1} 分钟未认领",
                body=f"异常 {anomaly_id} 的预警工单 {ticket_no} 仍待处理，请班组/设备负责人跟进。",
            )
            escalated += 1 if did else 0
    return {"enabled": True, "escalated": escalated}


def run_periodic() -> dict[str, Any]:
    """调度器每轮调用：按间隔扫描异常、处理 outbox、检查升级。"""
    cfg = rules_cfg()
    interval = max(60, int(os.environ.get("JAC_TIGHTENING_SCAN_INTERVAL") or 300))
    mono = time.monotonic()
    out: dict[str, Any] = {}
    if cfg.get("enabled", True) and (not _state["last_scan"] or mono - _state["last_scan"] >= interval):
        try:
            out["scan"] = scan()
            _state["last_scan"] = mono
        except Exception as exc:  # noqa: BLE001
            logger.warning("拧紧异常周期扫描失败 | err=%s", exc)
    try:
        out["outbox"] = notify_outbox.process_outbox()
    except Exception as exc:  # noqa: BLE001
        logger.warning("通知 outbox 处理失败 | err=%s", exc)
    try:
        out["escalation"] = run_escalation()
    except Exception as exc:  # noqa: BLE001
        logger.warning("拧紧异常升级检查失败 | err=%s", exc)
    return out


def _anomaly_dto(row: dict[str, Any]) -> dict[str, Any]:
    def _j(val, default):
        if isinstance(val, (list, dict)):
            return val
        try:
            return json.loads(val) if val else default
        except (TypeError, ValueError):
            return default

    return {
        "anomalyId": _text(row.get("anomaly_id")),
        "serial": _text(row.get("serial")),
        "metric": _text(row.get("metric")),
        "ruleCode": _text(row.get("rule_code")),
        "ruleName": _text(row.get("rule_name")),
        "level": _text(row.get("level")),
        "status": _text(row.get("status")),
        "startTs": fmt_time(row.get("start_ts")),
        "endTs": fmt_time(row.get("end_ts")),
        "windowStart": fmt_time(row.get("window_start")),
        "windowEnd": fmt_time(row.get("window_end")),
        "peakValue": row.get("peak_value"),
        "threshold": row.get("threshold"),
        "pointCount": int(row.get("point_count") or 0),
        "indices": _j(row.get("indices"), []),
        "jobNos": _j(row.get("job_nos"), []),
        "tool": _j(row.get("tool_snapshot"), {}),
        "dedupeKey": _text(row.get("dedupe_key")),
        "alarmId": _text(row.get("alarm_id")) or None,
        "ticketNo": _text(row.get("ticket_no")) or None,
        "suppressed": bool(row.get("suppressed")),
        "detectedAt": fmt_time(row.get("detected_at")),
        "recoveredAt": fmt_time(row.get("recovered_at")),
    }


def list_alerts(*, status: str | None = None, serial: str | None = None,
                limit: int = 100) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if _text(status):
        where.append("status=%s")
        args.append(_text(status))
    if _text(serial):
        where.append("serial=%s")
        args.append(_text(serial))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    rows = dao_base.query(
        f"SELECT * FROM jac_tightening_anomaly{clause} ORDER BY detected_at DESC, anomaly_id DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 500))],
    )
    return [_anomaly_dto(r) for r in rows]


def alert_summary() -> dict[str, Any]:
    row = dao_base.query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active, "
        "SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS actionable, "
        "SUM(CASE WHEN suppressed=1 THEN 1 ELSE 0 END) AS suppressed "
        "FROM jac_tightening_anomaly"
    ) or {}
    return {k: int(row.get(k) or 0) for k in ("total", "active", "actionable", "suppressed")}
