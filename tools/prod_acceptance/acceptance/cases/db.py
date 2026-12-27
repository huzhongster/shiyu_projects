# -*- coding: utf-8 -*-
"""DB-001：GaussDB 结构、只读权限与样本数据不变量。"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from typing import Any

from ..context import CaseContext
from ..gauss import DEFAULT_TABLES, DbUnavailable, _ident
from ..models import CaseSpec, Outcome
from .common import as_float, as_int

_REQUIRED_COLUMNS = {
    "jac_rectify_ticket": {"rw_no", "status", "problem_desc", "updated_at"},
    "jac_rectify_event": {"rw_no", "at", "action"},
    "jac_alarm_event": {"alarm_id", "fingerprint", "status", "first_seen_at", "last_seen_at"},
    "jac_supplier_scorecard": {
        "snapshot_date", "supplier_code", "total_score", "grade", "risk_level", "metrics",
        "veto_flag",
    },
    "jac_pfmea_record": {
        "fm_id", "failure_mode", "severity_s", "occurrence_o", "detection_d",
        "rpn", "version", "is_deleted",
    },
    "jac_user": {"username_norm", "role", "password_hash"},
    "jac_conversation": {"thread_id", "is_deleted", "created_at"},
    "jac_health_score_snapshot": {
        "equipment_id", "snapshot_date", "health_score", "score_margin",
        "score_trend", "score_window", "score_version",
    },
    "jac_audit_anchor": {"stream_id", "day", "seq", "hash", "key_id"},
    "jac_auth_config_state": {"id", "config_hash", "config_snapshot", "updated_at"},
    "jac_auth_session": {
        "session_hash", "user_id", "epoch", "idle_expires_at",
        "absolute_expires_at", "revoked_at", "revoke_reason",
    },
    "jac_auth_global_lock": {"id", "updated_at"},
    "jac_resource_quota": {
        "user_id", "min_concurrent_requests", "max_concurrent_requests",
        "min_requests_per_minute", "max_requests_per_minute",
        "min_upload_bytes_per_day", "max_upload_bytes_per_day",
        "max_sessions", "max_request_body_bytes",
    },
    "jac_resource_usage": {"user_id", "day", "request_bytes", "request_count"},
}


def _json_ok(value: Any) -> bool:
    if value is None or isinstance(value, (dict, list)):
        return True
    if isinstance(value, (bytes, bytearray)):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return False
    if isinstance(value, str):
        try:
            json.loads(value)
            return True
        except json.JSONDecodeError:
            return False
    return True


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(value[:26], fmt)
            except ValueError:
                continue
    return None


def run(ctx: CaseContext) -> Outcome:
    db = ctx.require_db()
    info = db.preflight()
    s = db.settings
    assert s is not None
    schema = s.archive_schema

    cases_cfg = ctx.config.section("cases")
    configured_tables = cases_cfg.get("tables")
    tables = tuple(str(x) for x in configured_tables) if isinstance(configured_tables, list) else DEFAULT_TABLES
    bad_names = [t for t in tables if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", t)]
    ctx.check(
        "配置表名合法",
        not bad_names,
        expected="表名仅含字母、数字、下划线",
        actual=f"非法表名 {len(bad_names)} 个",
        severity=2,
    )
    tables = tuple(t for t in tables if t not in bad_names)
    if not tables:
        from ..errors import Blocked

        raise Blocked("没有可核对的数据表")

    table_cols = db.table_columns(schema, tables)
    missing_tables = [t for t in tables if t not in table_cols]
    ctx.check(
        "GaussDB 核心表存在",
        not missing_tables,
        expected="核心归档表齐全",
        actual=f"缺失 {len(missing_tables)} 张：{missing_tables[:10]}",
        severity=2,
    )
    ctx.outcome.evidence["tablesExpected"] = len(tables)
    ctx.outcome.evidence["tablesFound"] = len(table_cols)

    required_override = cases_cfg.get("required_columns")
    required = dict(_REQUIRED_COLUMNS)
    if isinstance(required_override, dict):
        for table, cols in required_override.items():
            if isinstance(cols, list):
                required[str(table)] = {str(c) for c in cols}
    missing_cols: list[str] = []
    for table, cols in required.items():
        if table not in table_cols:
            continue
        absent = sorted(cols - table_cols[table])
        if absent:
            missing_cols.append(f"{table}.{'/'.join(absent)}")
    ctx.check(
        "关键列存在",
        not missing_cols,
        expected="关键业务列与版本列齐全",
        actual="缺失：" + "；".join(missing_cols[:10]) if missing_cols else "齐全",
        severity=2,
    )

    ctx.check(
        "GaussDB 标识与 schema",
        bool(info.get("isGaussDB"))
        and info.get("database") == s.database
        and {s.archive_schema, s.mes_schema}.issubset(set(info.get("schemasFound") or [])),
        expected=f"GaussDB / {s.database} / {s.archive_schema}、{s.mes_schema}",
        actual=f"isGaussDB={info.get('isGaussDB')}，database={info.get('database')}",
        severity=1,
    )

    # ---- 最近样本的一致性检查；限制在 100 行，避免生产全表扫描 ----
    sample: dict[str, dict[str, Any]] = {}
    if "jac_alarm_event" in table_cols and {"status", "first_seen_at", "last_seen_at", "occur_count", "payload"} <= table_cols["jac_alarm_event"]:
        try:
            rows = db.sample_latest(schema, "jac_alarm_event",
                                    "alarm_id,status,first_seen_at,last_seen_at,occur_count,payload", 100)
        except (DbUnavailable, ValueError) as exc:
            ctx.check("告警样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            allowed = {"待处理", "已确认", "已静默", "已派单", "已闭环"}
            bad_status = [r for r in rows if str(r.get("status")) not in allowed]
            bad_time = [
                r for r in rows
                if (_dt(r.get("first_seen_at")) and _dt(r.get("last_seen_at"))
                    and _dt(r.get("last_seen_at")) < _dt(r.get("first_seen_at")))
            ]
            bad_count = [r for r in rows if (as_int(r.get("occur_count")) or 0) < 0]
            bad_json = [r for r in rows if not _json_ok(r.get("payload"))]
            sample["alarm"] = {"n": len(rows), "badStatus": len(bad_status), "badTime": len(bad_time),
                               "badCount": len(bad_count), "badJson": len(bad_json)}
            ctx.check("告警状态取值", not bad_status,
                      expected="状态属于系统定义集合",
                      actual=f"异常 {len(bad_status)}/{len(rows)}", severity=2)
            ctx.check("告警时间顺序", not bad_time,
                      expected="last_seen_at ≥ first_seen_at",
                      actual=f"异常 {len(bad_time)}/{len(rows)}", severity=2)
            ctx.check("告警累计次数与 JSON", not bad_count and not bad_json,
                      expected="occur_count ≥ 0 且 payload 可解析",
                      actual=f"次数异常 {len(bad_count)}，JSON 异常 {len(bad_json)}", severity=3)

    if "jac_supplier_scorecard" in table_cols and {"total_score", "grade", "risk_level", "metrics", "veto_flag"} <= table_cols["jac_supplier_scorecard"]:
        try:
            rows = db.sample_latest(schema, "jac_supplier_scorecard",
                                    "supplier_code,total_score,grade,risk_level,metrics,veto_flag", 100)
        except (DbUnavailable, ValueError) as exc:
            ctx.check("供应商评分样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            risk_of = {"A": "低", "B": "低", "C": "中", "D": "高", "E": "高"}
            bad_score, bad_risk, bad_json = [], [], []
            for r in rows:
                score = as_float(r.get("total_score"))
                if score is None or not 0 <= score <= 100:
                    bad_score.append(r)
                grade = str(r.get("grade") or "")
                veto = as_int(r.get("veto_flag")) == 1
                if veto:
                    if str(r.get("risk_level") or "") != "高":
                        bad_risk.append(r)
                elif grade in risk_of and str(r.get("risk_level") or "") != risk_of[grade]:
                    bad_risk.append(r)
                if not _json_ok(r.get("metrics")):
                    bad_json.append(r)
            sample["supplier"] = {"n": len(rows), "badScore": len(bad_score),
                                  "badRisk": len(bad_risk), "badJson": len(bad_json)}
            ctx.check("供应商评分范围", not bad_score,
                      expected="0 ≤ total_score ≤ 100",
                      actual=f"异常 {len(bad_score)}/{len(rows)}", severity=2)
            ctx.check("供应商等级与风险映射", not bad_risk,
                      expected="A/B→低，C→中，D/E→高",
                      actual=f"异常 {len(bad_risk)}/{len(rows)}", severity=2)
            ctx.check("供应商指标 JSON", not bad_json,
                      expected="metrics 可解析", actual=f"异常 {len(bad_json)}", severity=3)

    if "jac_health_score_snapshot" in table_cols and {
        "health_score", "score_margin", "score_trend", "score_window"
    } <= table_cols["jac_health_score_snapshot"]:
        try:
            rows = db.sample_latest(
                schema, "jac_health_score_snapshot",
                "equipment_id,health_score,score_margin,score_trend,score_window,score_version", 100,
            )
        except (DbUnavailable, ValueError) as exc:
            ctx.check("设备健康度样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            bad_range, bad_formula = [], []
            for r in rows:
                score = as_float(r.get("health_score"))
                margin = as_float(r.get("score_margin"))
                trend = as_float(r.get("score_trend"))
                window = as_float(r.get("score_window"))
                if score is None or not 0 <= score <= 100:
                    bad_range.append(r)
                    continue
                if str(r.get("score_version") or "") != "health-v1":
                    continue
                if margin is None or trend is None or window is None:
                    continue
                expected = math.floor(
                    (margin * 0.60 + trend * 0.25 + window * 0.15) * 10 + 0.5 + 1e-9
                ) / 10
                if abs(score - expected) > 0.11:
                    bad_formula.append(r)
            sample["health"] = {"n": len(rows), "badRange": len(bad_range),
                                "badFormula": len(bad_formula)}
            ctx.check("设备健康度范围", not bad_range,
                      expected="0 ≤ health_score ≤ 100",
                      actual=f"异常 {len(bad_range)}/{len(rows)}", severity=2)
            ctx.check("设备健康度加权公式", not bad_formula,
                      expected="health = round1(0.60×margin + 0.25×trend + 0.15×window)",
                      actual=f"异常 {len(bad_formula)}/{len(rows)}", severity=2,
                      category="calculation")

    if "jac_rectify_ticket" in table_cols and "status" in table_cols["jac_rectify_ticket"]:
        try:
            rows = db.sample_latest(schema, "jac_rectify_ticket", "rw_no,status", 100)
        except (DbUnavailable, ValueError) as exc:
            ctx.check("整改工单样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            allowed = {"待分派", "待处理", "进行中", "待验证", "已闭环", "已挂起"}
            bad = [r for r in rows if not str(r.get("status") or "").strip() or str(r.get("status")) not in allowed]
            sample["rectify"] = {"n": len(rows), "badStatus": len(bad)}
            ctx.check("整改工单状态取值", not bad,
                      expected="状态非空且属于已知集合",
                      actual=f"异常 {len(bad)}/{len(rows)}", severity=2)

    if "jac_pfmea_record" in table_cols and {"severity_s", "occurrence_o", "detection_d", "rpn"} <= table_cols["jac_pfmea_record"]:
        try:
            rows = db.sample_latest(schema, "jac_pfmea_record",
                                    "fm_id,severity_s,occurrence_o,detection_d,rpn", 100)
        except (DbUnavailable, ValueError) as exc:
            ctx.check("FMEA 样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            bad_range, bad_rpn = [], []
            for r in rows:
                s_v, o_v, d_v = as_int(r.get("severity_s")), as_int(r.get("occurrence_o")), as_int(r.get("detection_d"))
                rpn = as_int(r.get("rpn"))
                if None in (s_v, o_v, d_v) or not all(0 <= x <= 10 for x in (s_v, o_v, d_v)):
                    bad_range.append(r)
                elif rpn != s_v * o_v * d_v:
                    bad_rpn.append(r)
            sample["fmea"] = {"n": len(rows), "badRange": len(bad_range), "badRpn": len(bad_rpn)}
            ctx.check("FMEA S/O/D 范围", not bad_range,
                      expected="S、O、D 为 0–10 整数",
                      actual=f"异常 {len(bad_range)}/{len(rows)}", severity=2)
            ctx.check("FMEA RPN 计算", not bad_rpn,
                      expected="rpn = S × O × D",
                      actual=f"异常 {len(bad_rpn)}/{len(rows)}", severity=2)

    if "jac_resource_quota" in table_cols:
        try:
            rows = db.query(
                "SELECT user_id, min_concurrent_requests, max_concurrent_requests, "
                "min_requests_per_minute, max_requests_per_minute, "
                "min_upload_bytes_per_day, max_upload_bytes_per_day, max_sessions, "
                "max_request_body_bytes FROM "
                f"{_ident(schema)}.jac_resource_quota LIMIT 100",
                max_rows=100,
            )
        except (DbUnavailable, ValueError) as exc:
            ctx.check("资源配额样本读取", False, expected="可读取最近 100 行",
                      actual=str(exc), severity=2)
        else:
            bad_pairs = []
            for r in rows:
                pairs = (
                    ("min_concurrent_requests", "max_concurrent_requests"),
                    ("min_requests_per_minute", "max_requests_per_minute"),
                    ("min_upload_bytes_per_day", "max_upload_bytes_per_day"),
                )
                if any((as_int(r.get(lo)) or 0) > (as_int(r.get(hi)) or 0) for lo, hi in pairs):
                    bad_pairs.append(r)
                sessions = as_int(r.get("max_sessions"))
                body = as_int(r.get("max_request_body_bytes"))
                if sessions is None or not 1 <= sessions <= 10 or body is None or body < 1024:
                    bad_pairs.append(r)
            sample["resourceQuota"] = {"n": len(rows), "bad": len(bad_pairs)}
            ctx.check("资源配额最小/最大边界", not bad_pairs,
                      expected="min ≤ max；max_sessions 1–10；请求体 ≥1024",
                      actual=f"异常 {len(bad_pairs)}/{len(rows)}", severity=2)

    if "jac_auth_session" in table_cols and {
        "revoked_at", "revoke_reason", "idle_expires_at", "absolute_expires_at"
    } <= table_cols["jac_auth_session"]:
        try:
            rows = db.sample_latest(
                schema, "jac_auth_session",
                "id,revoked_at,revoke_reason,idle_expires_at,absolute_expires_at", 100,
            )
        except (DbUnavailable, ValueError) as exc:
            ctx.check("会话样本读取", False, expected="可读取最近 100 行", actual=str(exc), severity=2)
        else:
            allowed_reasons = {
                None, "", "session_replaced", "idle_timeout", "absolute_timeout",
                "remember_reuse", "admin_revoked",
            }
            bad_session = [
                r for r in rows
                if str(r.get("revoke_reason") or "") not in allowed_reasons
                or (r.get("revoke_reason") is not None and r.get("revoked_at") is None)
                or r.get("idle_expires_at") is None
                or r.get("absolute_expires_at") is None
            ]
            sample["authSession"] = {"n": len(rows), "bad": len(bad_session)}
            ctx.check("会话吊销原因与时间字段", not bad_session,
                      expected="revoke_reason 合法且与 revoked_at 一致，过期时间非空",
                      actual=f"异常 {len(bad_session)}/{len(rows)}", severity=2)

    ctx.outcome.evidence["samples"] = sample
    ctx.outcome.metrics["dbSamples"] = sample
    return ctx.outcome


DB_CASE = CaseSpec(
    id="DB-001",
    name="GaussDB 结构、只读权限与数据不变量",
    module="数据存储",
    l1="数据完整性",
    l2="GaussDB 归档库",
    point="表结构、状态值、计算字段、时间顺序与 JSON 字段",
    test_content="只读核对 GaussDB schema、关键列，以及最近样本中可确定成立的数据不变量",
    section="6.1、6.4",
    profiles=("readonly", "preprod-write"),
    read_only=True,
    max_requests=0,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="数据存储结构、关键列与数据不变量完整",
    priority="高",
    run=run,
)
