# -*- coding: utf-8 -*-
"""TS-01/03/04/05：身份快照、读取网关、异常规则、飞书 outbox、根因关联。"""
from __future__ import annotations

import copy
import json
import threading
import time
import uuid
from datetime import datetime, timedelta

import pytest

from core.api_errors import ApiError
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now
from services import feishu_client
from services import notify_outbox
from services import tightening_alerts as alerts
from services import tightening_correlation as corr
from services import tightening_gateway as gw
from services import tightening_ids as tids
from services import tightening_snapshot as snap


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    gw.reset_runtime()
    monkeypatch.setenv("JAC_FEISHU_MODE", "mock")
    yield
    gw.reset_runtime()


def _cleanup_serial(serial: str):
    # 先删关联/异常/工单，再删快照
    rows = dao_base.query(
        "SELECT anomaly_id, ticket_no, alarm_id FROM jac_tightening_anomaly WHERE serial=%s",
        [serial], limit=1000,
    )
    for r in rows:
        dao_base.execute("DELETE FROM jac_tightening_correlation WHERE anomaly_id=%s",
                         [r.get("anomaly_id")])
        try:
            dao_base.execute(
                "DELETE FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s",
                [r.get("anomaly_id")],
            )
        except Exception:  # noqa: BLE001 - 旧库尚未建表时清理不阻断
            pass
        dao_base.execute("DELETE FROM jac_notify_outbox WHERE dedupe_key LIKE %s",
                         [f"%{r.get('anomaly_id')}%"])
        if r.get("ticket_no"):
            t = dao_base.query_one(
                "SELECT id FROM jac_tightening_warning_ticket WHERE ticket_no=%s",
                [r.get("ticket_no")],
            )
            if t:
                dao_base.execute(
                    "DELETE FROM jac_tightening_warning_action WHERE ticket_id=%s", [t["id"]]
                )
                dao_base.execute(
                    "DELETE FROM jac_tightening_warning_ticket WHERE id=%s", [t["id"]]
                )
            old = dao_base.query_one(
                "SELECT id FROM jac_warning_ticket WHERE ticket_no=%s",
                [r.get("ticket_no")],
            )
            if old:
                dao_base.execute("DELETE FROM jac_warning_action WHERE ticket_id=%s", [old["id"]])
                dao_base.execute("DELETE FROM jac_warning_ticket WHERE id=%s", [old["id"]])
        if r.get("alarm_id"):
            dao_base.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [r.get("alarm_id")])
    dao_base.execute("DELETE FROM jac_tightening_anomaly WHERE serial=%s", [serial])
    dao_base.execute("DELETE FROM jac_tightening_result_snapshot WHERE serial=%s", [serial])
    dao_base.execute("DELETE FROM jac_tightening_identity_snapshot WHERE serial=%s", [serial])
    try:
        dao_base.execute("DELETE FROM jac_tightening_sync_state WHERE name=%s", ["result_sync"])
    except Exception:
        pass


def test_gateway_singleflight_and_circuit(monkeypatch):
    calls = {"n": 0}

    def slow(sql, params=None):
        calls["n"] += 1
        time.sleep(0.15)
        return [{"x": 1}]

    monkeypatch.setattr(gw.tn, "query_all", slow)
    monkeypatch.setattr(gw, "policy", lambda: {
        "maxConcurrent": 2, "maxQps": 100, "queryTimeoutSeconds": 2,
        "singleFlightTtlSeconds": 2, "circuitFailureThreshold": 2,
        "circuitOpenSeconds": 60, "audit": False, "globalBudgetTable": False,
    })
    out = []
    ts = [threading.Thread(target=lambda: out.append(gw.query_all("SELECT 1", ("k",))))
          for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert calls["n"] == 1
    assert len(out) == 3

    gw.reset_runtime()
    def boom(sql, params=None):
        raise RuntimeError("down")
    monkeypatch.setattr(gw.tn, "query_all", boom)
    for key in ("k2a", "k2b"):
        with pytest.raises(RuntimeError):
            gw.query_all("SELECT 1", (key,))
    with pytest.raises(gw.ToolsNetCircuitOpen):
        gw.query_all("SELECT 1", ("k3",))


def test_snapshot_identity_and_result_rows(monkeypatch):
    serial = f"UT-SN-{uuid.uuid4().hex[:8]}"
    ts = datetime(2026, 12, 10, 9, 0, 0)
    dao_base.execute(
        "INSERT INTO jac_tightening_identity_snapshot "
        "(serial, tool_id, tool_identifier, tool_name, max_torque, unit_id, unit_name, ip, last_result_ts, updated_at) "
        "VALUES (%s,1,%s,%s,50,9,'DR_21R','172.22.119.66',%s,%s)",
        [serial, f"8433-{serial}", "测试枪", ts, now()],
    )
    dao_base.execute(
        "INSERT INTO jac_tightening_result_snapshot "
        "(result_id, serial, result_ts, torque, angle, rundown, status_const, unit_id, unit_name, ip, "
        " job_result_id, job_no, job_sequence, program_id, program_identifier, program_name, program_number, "
        " bolt_number, bolt_name, position_name, synced_at) "
        "VALUES (990001,%s,%s,25.5,45,1200,'OK',9,'DR_21R','172.22.119.66',"
        " 12,'JOB-12',12,77,'P-77','Program 7','7',1,'B1','P1',%s)",
        [serial, ts, now()],
    )
    try:
        ident = snap.identity_for(serial)
        assert ident["primaryLabel"] == "172.22.119.66 · DR_21R"
        assert ident["secondaryLabel"] == f"SN {serial}"
        rows = snap.result_rows(serial, ts - timedelta(minutes=1), ts + timedelta(minutes=1), 10)
        assert rows and rows[0]["jobNo"] == "JOB-12" and rows[0]["ip"] == "172.22.119.66"
        rows2, total = snap.detail_page(serial, ts - timedelta(minutes=1), ts + timedelta(minutes=1),
                                        "all", ["OK"], ["NOK"], 1, 20)
        assert total == 1 and rows2[0]["jobNo"] == "JOB-12"
        monkeypatch.setenv("JAC_TOOLSNET_SNAPSHOT_MODE", "auto")
        out = __import__("services.tightening", fromlist=["detail"]).detail(serial=serial)
        assert out["items"][0]["ip"] == "172.22.119.66"
        assert out["items"][0]["jobNo"] == "JOB-12"
        assert out["dataSource"] == "snapshot"
    finally:
        _cleanup_serial(serial)


def _fake_chart(serial, metric, start="2026-12-10 09:00:00", end="2026-12-10 10:00:00"):
    if metric != "torque":
        return {"range": {"start": start, "end": end}, "charts": {metric: {"violations": []}},
                "metrics": {metric: {"points": []}}, "toolIdentity": {}}
    v = {
        "rule": "R1", "ruleCode": "SUP-SPC-R1", "ruleName": "单点超出 3σ",
        "alarmLevel": "红灯", "indices": [0, 1], "count": 2,
        "startTs": start, "endTs": end, "peakValue": 9.5, "threshold": 20.0,
        "jobNos": ["JOB-12"],
    }
    return {
        "range": {"start": start, "end": end},
        "charts": {"torque": {"violations": [v], "spec": {"lsl": 20, "usl": 26}}},
        "metrics": {"torque": {"points": [
            {"ts": start, "value": 9.5, "jobNo": "JOB-12"},
            {"ts": end, "value": 9.8, "jobNo": "JOB-12"},
        ]}},
        "toolIdentity": {"serial": serial, "primaryLabel": "172.22.119.66 · DR_21R"},
    }


def test_alert_scan_creates_ticket_outbox_and_correlation(monkeypatch):
    serial = f"UT-AL-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(snap, "scope_serials", lambda: [serial])
    monkeypatch.setattr(snap, "identity_for", lambda s: {
        "serial": s, "ip": "172.22.119.66", "unitName": "DR_21R", "toolName": "测试枪",
        "primaryLabel": "172.22.119.66 · DR_21R", "secondaryLabel": f"SN {s}",
    })
    monkeypatch.setattr(__import__("services.tightening", fromlist=["spc_chart"]),
                        "spc_chart", lambda **kw: _fake_chart(serial, kw.get("metric")))
    result = alerts.scan()
    assert result["created"] >= 1
    rows = dao_base.query("SELECT * FROM jac_tightening_anomaly WHERE serial=%s", [serial])
    count_before = len(rows)
    assert rows
    a = rows[0]
    assert a["anomaly_id"] == tids.anomaly_id_for(a["dedupe_key"])
    assert a["ticket_no"] and a["ticket_no"].startswith("WT-")
    assert json.loads(a["job_nos"] or "[]") == ["JOB-12"]
    t = dao_base.query_one(
        "SELECT * FROM jac_tightening_warning_ticket WHERE ticket_no=%s", [a["ticket_no"]]
    )
    assert t and t["kind"] == "tightening_spc" and t["device_code"] == serial
    assert not dao_base.query_one(
        "SELECT id FROM jac_warning_ticket WHERE ticket_no=%s", [a["ticket_no"]]
    )
    box = dao_base.query_one("SELECT * FROM jac_notify_outbox WHERE dedupe_key=%s",
                             [f"tightening:{a['anomaly_id']}:created"])
    assert box and box["status"] == "pending"
    links = corr.links_for_anomaly(a["anomaly_id"])
    assert links and any(x["caseId"] == "RC-TS-PARAM" for x in links)
    # 重复扫描不建第二张单/第二条 outbox
    alerts.scan()
    assert dao_base.scalar("SELECT COUNT(*) FROM jac_notify_outbox WHERE dedupe_key=%s",
                           [f"tightening:{a['anomaly_id']}:created"]) == 1
    assert dao_base.scalar("SELECT COUNT(*) FROM jac_tightening_anomaly WHERE serial=%s", [serial]) == count_before
    # 升级：先 T1（未认领），再 T2（仍未闭环）
    t0 = datetime(2026, 12, 10, 10, 0, 0)
    for r in rows:
        if r.get("ticket_no"):
            dao_base.execute(
                "UPDATE jac_tightening_warning_ticket SET created_at=%s, status='待处理', "
                "closed_at=NULL WHERE ticket_no=%s", [t0, r["ticket_no"]],
            )
    e1 = alerts.run_escalation(now_at=t0 + timedelta(minutes=45), serial=serial)
    e2 = alerts.run_escalation(now_at=t0 + timedelta(minutes=200), serial=serial)
    assert e1["escalated"] >= 1 and e2["escalated"] >= 1
    aid = rows[0]["anomaly_id"]
    assert dao_base.scalar(
        "SELECT COUNT(*) FROM jac_notify_outbox WHERE dedupe_key LIKE %s",
        [f"%{aid}%esc1%"],
    ) >= 1
    assert dao_base.scalar(
        "SELECT COUNT(*) FROM jac_notify_outbox WHERE dedupe_key LIKE %s",
        [f"%{aid}%esc2%"],
    ) >= 1
    _cleanup_serial(serial)


def test_alert_suppression_only_persists_event(monkeypatch):
    serial = f"UT-SP-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(snap, "scope_serials", lambda: [serial])
    monkeypatch.setattr(snap, "identity_for", lambda s: {
        "serial": s, "ip": "172.22.119.66", "unitName": "DR_21R",
        "primaryLabel": "x", "secondaryLabel": f"SN {s}",
    })
    monkeypatch.setattr(__import__("services.tightening", fromlist=["spc_chart"]),
                        "spc_chart", lambda **kw: _fake_chart(serial, kw.get("metric")))
    orig = alerts.rules_cfg()
    cfg = copy.deepcopy(orig)
    cfg["suppression"] = {"windows": [{
        "serial": serial, "start": "2026-12-10 00:00:00", "end": "2026-12-10 23:59:59",
    }]}
    monkeypatch.setattr(alerts, "rules_cfg", lambda: cfg)
    out = alerts.scan(dry_run=True)
    assert out["events"] and all(e["suppressed"] for e in out["events"])
    monkeypatch.setattr(alerts, "rules_cfg", lambda: orig)
    _cleanup_serial(serial)


def test_outbox_and_correlation_manual_confirm(monkeypatch):
    mid = f"UT-OB-{uuid.uuid4().hex[:10]}"
    did = notify_outbox.enqueue(
        dedupe_key=mid, channel="feishu_app", target="ou_mock_user",
        title="测试", body="正文", link_url="https://example.com/x",
    )
    assert did
    res = notify_outbox.process_outbox(limit=500)
    assert res["sent"] >= 1
    row = dao_base.query_one("SELECT * FROM jac_notify_outbox WHERE id=%s", [did])
    assert row and row["status"] == "sent"
    dao_base.execute("DELETE FROM jac_notify_outbox WHERE id=%s", [did])

    serial = f"UT-CR-{uuid.uuid4().hex[:8]}"
    aid = tids.anomaly_id_for(f"corr-test-{serial}")
    dao_base.execute(
        "INSERT INTO jac_tightening_anomaly (anomaly_id, serial, metric, rule_code, rule_name, level, status, start_ts, end_ts, dedupe_key, detected_at, created_at, updated_at) "
        "VALUES (%s,%s,'torque','SUP-SPEC-LOW','低','判异','active',%s,%s,%s,%s,%s,%s)",
        [aid, serial, now(), now(), f"corr-{serial}", now(), now(), now()],
    )
    try:
        link = corr.set_link(anomaly_id=aid, case_id="RC-TS-PARAM", relation="confirmed",
                             reason="人工确认", actor="tester")
        assert link["relation"] == "confirmed" and link["corrId"].startswith("CORR-TS-")
        out = corr.case_detail("RC-TS-PARAM")
        assert any(x["anomalyId"] == aid for x in out["anomalies"])
        # 幂等
        again = corr.set_link(anomaly_id=aid, case_id="RC-TS-PARAM", relation="confirmed",
                              reason="人工确认", actor="tester")
        assert again["corrId"] == link["corrId"]
    finally:
        dao_base.execute("DELETE FROM jac_tightening_correlation WHERE anomaly_id=%s", [aid])
        dao_base.execute("DELETE FROM jac_tightening_anomaly WHERE anomaly_id=%s", [aid])


def test_snapshot_sync_is_incremental(monkeypatch):
    serial = f"UT-SY-{uuid.uuid4().hex[:8]}"
    rid = 880000 + int(uuid.uuid4().hex[:4], 16) % 90000
    monkeypatch.setattr(snap, "_sync_identity", lambda s: {"serial": s})
    monkeypatch.setattr(snap, "_sync_program_limits", lambda: 0)
    monkeypatch.setattr(snap, "prune", lambda *a, **k: 0)
    monkeypatch.setattr(snap, "_acquire_sync_lease", lambda *a, **k: True)
    monkeypatch.setattr(snap, "_finish_sync_lease", lambda *a, **k: None)
    monkeypatch.setattr(snap.gw, "policy", lambda: {
        "syncEnabled": True, "snapshotDays": 30, "syncBatchRows": 100,
        "syncIntervalSeconds": 300,
    })
    monkeypatch.setattr(snap.gw, "query_one", lambda sql, params=None, **kw: {
        "mx": datetime(2026, 12, 10, 9, 0, 0),
    })
    calls = {"n": 0}

    def fake_query(sql, params=None, **kw):
        calls["n"] += 1
        last_id = int(params[2])
        if last_id > 0:
            return []
        return [{
            "rid": rid, "ts": datetime(2026, 12, 10, 8, 0, 0),
            "torque": 25.0, "angle": 45.0, "rundown": 1200.0,
            "statusConst": "OK", "job_id": 1, "job_no": "J1", "job_seq": 1,
            "job_start": datetime(2026, 12, 10, 7, 59, 0), "program_id": 2,
            "program_identifier": "P2", "program_name": "P2", "program_number": "2",
            "unit_id": 3, "unit_name": "DR_21R", "ip": "172.22.119.66",
            "bolt_number": 1, "bolt_name": "B", "position_name": "P",
        }]

    monkeypatch.setattr(snap.gw, "query", fake_query)
    try:
        first = snap.sync_all(serials=[serial])
        assert first["rows"] == 1
        row = dao_base.query_one(
            "SELECT * FROM jac_tightening_result_snapshot WHERE result_id=%s", [rid]
        )
        assert row and row["job_no"] == "J1" and row["ip"] == "172.22.119.66"
        second = snap.sync_all(serials=[serial])
        assert second["rows"] == 0
        assert calls["n"] >= 2
        assert dao_base.scalar(
            "SELECT COUNT(*) FROM jac_tightening_result_snapshot WHERE serial=%s", [serial]
        ) == 1
    finally:
        dao_base.execute("DELETE FROM jac_tightening_result_snapshot WHERE serial=%s", [serial])
        dao_base.execute("DELETE FROM jac_tightening_identity_snapshot WHERE serial=%s", [serial])
