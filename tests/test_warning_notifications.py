# -*- coding: utf-8 -*-
"""预警工单责任人推荐、事务通知、取消与扫描。"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

import pytest

from core.api_errors import ApiError
from dao import base as dao_base
from services import notify_outbox
from services import warning as svc
from services import warning_notify as wn
from services import warning_owners as owners


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


ACTOR = {
    "uid": "notify-tester", "name": "通知测试员", "role": "quality",
    "permissions": ["warning:confirm", "warning:dispatch", "warning:close",
                    "warning:reopen", "warning:config"],
}


@pytest.fixture()
def data(monkeypatch):
    monkeypatch.setenv("JAC_FEISHU_MODE", "mock")
    users: list[str] = []
    rules: list[int] = []
    tickets: list[str] = []
    alarms: list[str] = []

    def add_user(name="责任人", *, role="quality", dept="设备部",
                 email=None, phone="13800000000", open_id=None):
        uid = _uid("usr_wn")
        username = _uid("wnuser")
        email = email if email is not None else f"{username}@example.com"
        open_id = open_id if open_id is not None else f"ou_{uuid.uuid4().hex[:12]}"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        dao_base.execute(
            "INSERT INTO jac_user (username, user_uid, username_norm, password_hash, "
            "display_name, role, status, account_expires_at, password_expires_at, "
            "email, phone, feishu_open_id, dept_name, created_at, updated_at) "
            "VALUES (%s,%s,%s,'x',%s,%s,1,'2030-01-01 00:00:00','2030-01-01 00:00:00',"
            "%s,%s,%s,%s,%s,%s)",
            [username, uid, username.lower(), name, role, email, phone, open_id,
             dept, now, now],
        )
        users.append(uid)
        return {"uid": uid, "name": name, "role": role, "dept": dept,
                "email": email, "phone": phone, "openId": open_id}

    def add_ticket(*, level="预警", occurred_at=None, area="涂装车间", kind="ts_anomaly"):
        alarm_id = _uid("ALM-WN")
        occurred_at = occurred_at or datetime.now()
        text = occurred_at.strftime("%Y-%m-%d %H:%M:%S")
        payload = {
            "entity": "d_notify_test", "deviceCode": "EQ-WN", "deviceName": "通知设备",
            "param": "temp", "area": area,
            "segment": {
                "startMs": int(occurred_at.timestamp() * 1000) - 60000,
                "endMs": int(occurred_at.timestamp() * 1000),
            },
        }
        dao_base.execute(
            "INSERT INTO jac_alarm_event (alarm_id, fingerprint, kind, level, source, "
            "subject, title, detail, metric, value, threshold, first_seen_at, last_seen_at, "
            "status, occur_count, payload) VALUES (%s,%s,%s,%s,'测试','EQ-WN','通知测试',"
            "'测试','temp',1,2,%s,%s,'待处理',1,%s)",
            [alarm_id, hashlib.sha1(alarm_id.encode()).hexdigest(), kind, level,
             text, text, json.dumps(payload, ensure_ascii=False)],
        )
        alarms.append(alarm_id)
        no = svc.ensure_ticket_for_alarm(alarm_id)
        assert no
        tickets.append(no)
        return no, alarm_id

    def add_rule(payload: dict) -> int:
        rule = owners.create_rule(payload, ACTOR)
        rules.append(int(rule["id"]))
        return int(rule["id"])

    def register_rectify(no: str):
        return (dao_base.query_one(
            "SELECT rw_no FROM jac_warning_ticket WHERE ticket_no=%s", [no]
        ) or {}).get("rw_no")

    try:
        yield {"user": add_user, "ticket": add_ticket, "rule": add_rule,
               "rectify": register_rectify}
    finally:
        for no in tickets:
            dao_base.execute(
                "DELETE FROM jac_notify_outbox WHERE biz_type='warning_ticket' AND biz_id=%s",
                [no],
            )
            row = dao_base.query_one(
                "SELECT id, rw_no FROM jac_warning_ticket WHERE ticket_no=%s", [no]
            )
            if row and row.get("rw_no"):
                dao_base.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", [row["rw_no"]])
                dao_base.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", [row["rw_no"]])
            if row:
                dao_base.execute("DELETE FROM jac_warning_action WHERE ticket_id=%s", [row["id"]])
                dao_base.execute("DELETE FROM jac_warning_ticket WHERE id=%s", [row["id"]])
        for rid in rules:
            dao_base.execute("DELETE FROM jac_warning_owner_rule WHERE id=%s", [rid])
        for aid in alarms:
            dao_base.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [aid])
        for uid in users:
            dao_base.execute("DELETE FROM jac_user WHERE user_uid=%s", [uid])


def test_owner_rule_recommendation_conflict_and_update(data):
    a = data["user"]("甲方", dept="设备部")
    b = data["user"]("乙方", dept="质量部")
    no, _ = data["ticket"](area="涂装车间", kind="ts_anomaly", level="预警")
    row = dao_base.query_one("SELECT * FROM jac_warning_ticket WHERE ticket_no=%s", [no])
    assert owners.owner_candidates(row)["recommended"] is None

    r1 = data["rule"]({
        "ruleName": "区域+类型", "areaName": "涂装车间", "kind": "ts_anomaly",
        "primaryUid": a["uid"], "escalationGroup": "area_ops", "priority": 10,
    })
    cand = owners.owner_candidates(row)
    assert cand["recommended"]["uid"] == a["uid"]
    assert cand["recommended"]["ruleId"] == r1
    assert not cand["conflicts"]

    # 同级同优先级不同主责人 → 冲突，不猜人。
    r2 = data["rule"]({
        "ruleName": "冲突规则", "areaName": "涂装车间", "kind": "ts_anomaly",
        "primaryUid": b["uid"], "escalationGroup": "area_ops", "priority": 10,
    })
    cand = owners.owner_candidates(row)
    assert cand["recommended"] is None
    assert len(cand["conflicts"]) == 2

    updated = owners.update_rule(
        r2, {"version": 1, "priority": 1}, ACTOR
    )
    assert updated["priority"] == 1
    assert owners.owner_candidates(row)["recommended"]["uid"] == a["uid"]


def test_owner_eligibility_rejects_missing_permission_dept_or_contact(data):
    ok = data["user"]("合格", dept="设备部")
    no_dept = data["user"]("无部门", dept="")
    no_contact = data["user"]("无联系方式", email="", phone="", open_id="")
    ops = data["user"]("运维", role="ops")
    for u in (ok, no_dept, no_contact, ops):
        user = owners.get_user(u["uid"])
        result = owners.eligibility(user, "预警")
        if u is ok:
            assert result["eligible"] is True, result
        else:
            assert result["eligible"] is False
    assert "warning:close" in owners.get_user(ok["uid"])["permissions"]
    listed = owners.list_assignees()
    assert ok["uid"] in [x["uid"] for x in listed]
    assert ops["uid"] not in [x["uid"] for x in listed]


def test_dispatch_reassign_close_cancel_and_rectify_sync(data, monkeypatch):
    a = data["user"]("责任人甲")
    b = data["user"]("责任人乙")
    bad = data["user"]("不可指派", dept="")
    real_actor = data["user"]("真实派单员")
    actor = {"uid": real_actor["uid"], "name": real_actor["name"], "role": "quality",
             "permissions": ["warning:confirm", "warning:dispatch", "warning:close"]}
    no, _ = data["ticket"]()
    t = svc.get_ticket(no, actor)
    with pytest.raises(ApiError) as exc:
        svc.dispatch_ticket(no, actor, request_id=_uid("req"), version=t["version"],
                            assignee_uid=bad["uid"],
                            plan_finish=datetime.now().strftime("%Y-%m-%d"))
    assert exc.value.code == 40001

    t = svc.dispatch_ticket(
        no, ACTOR, request_id=_uid("req"), version=t["version"],
        assignee_uid=a["uid"], backup_assignee_uid=b["uid"],
        plan_finish=(datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d"),
    )
    rw = data["rectify"](no)
    assert rw and t["assigneeUid"] == a["uid"] and t["backupAssigneeUid"] == b["uid"]
    tasks = dao_base.query(
        "SELECT event, channel, status, recipient_role FROM jac_notify_outbox "
        "WHERE biz_type='warning_ticket' AND biz_id=%s ORDER BY id", [no]
    )
    assert any(x["event"] == "ticket.dispatched" and x["recipient_role"] == "primary"
               and x["channel"] == "feishu" and x["status"] == "pending" for x in tasks)

    # 未发送的派单通知在转派时取消，新主责人收到新任务。
    t = svc.reassign_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                            assignee_uid=b["uid"], reason="调班")
    assert t["assigneeUid"] == b["uid"]
    assert dao_base.query_one(
        "SELECT resp_person FROM jac_rectify_ticket WHERE rw_no=%s", [rw]
    )["resp_person"] == "责任人乙"
    old_primary = dao_base.query(
        "SELECT status, cancel_reason FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.dispatched' AND recipient_role='primary'", [no]
    )
    assert old_primary and old_primary[0]["status"] == "cancelled"
    new_tasks = dao_base.query(
        "SELECT event, recipient_role, status FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.reassigned'", [no]
    )
    assert {x["recipient_role"] for x in new_tasks} == {"primary", "old_owner"}
    assert all(x["status"] == "pending" for x in new_tasks)

    # 飞书 mock 发送：新主责人任务成功。
    monkeypatch.setenv("JAC_FEISHU_MODE", "mock")
    notify_outbox.process_outbox(limit=500, biz_type="warning_ticket")
    sent = dao_base.query_one(
        "SELECT status, provider_msg_id FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.reassigned' AND recipient_role='primary'", [no]
    )
    assert sent and sent["status"] == "sent"

    # 整改单闭环后预警工单才能闭环；闭环取消剩余未发送任务。
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET status='已闭环', actual_finish=%s WHERE rw_no=%s",
        [datetime.now().strftime("%Y-%m-%d %H:%M:%S"), rw],
    )
    current = svc.get_ticket(no, ACTOR)
    actor_b = {"uid": b["uid"], "name": b["name"], "role": "quality",
               "permissions": ["warning:close", "warning:confirm"]}
    done = svc.close_ticket(
        no, actor_b, request_id=_uid("req"), version=current["version"],
        close_type="已处置", note="已处理完成",
    )
    assert done["status"] == "已闭环"
    pending = dao_base.query(
        "SELECT status FROM jac_notify_outbox WHERE biz_type='warning_ticket' AND biz_id=%s "
        "AND status IN ('pending','failed')", [no]
    )
    assert pending == []


def test_scan_due_soon_and_unclaimed_escalation(data):
    a = data["user"]("值班责任人")
    no, _ = data["ticket"]()
    svc.confirm_ticket(no, ACTOR, request_id=_uid("req"), version=1, due_minutes=120)
    now_at = datetime.now()
    due = now_at + timedelta(minutes=10)
    claimed = now_at - timedelta(hours=2)
    dao_base.execute(
        "UPDATE jac_warning_ticket SET assignee_uid=%s, assignee_name=%s, "
        "assignee_dept=%s, handle_due_at=%s, claimed_at=%s WHERE ticket_no=%s",
        [a["uid"], a["name"], a["dept"], due.strftime("%Y-%m-%d %H:%M:%S"),
         claimed.strftime("%Y-%m-%d %H:%M:%S"), no],
    )
    wn.scan_ticket_notifications(now_at=now_at)
    due_task = dao_base.query_one(
        "SELECT event, status, recipient_role FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.due_soon'", [no]
    )
    assert due_task and due_task["recipient_role"] == "primary"

    # 新工单无主超过预警 L1 阈值（60 分钟）→ 升级通知。
    no2, _ = data["ticket"](occurred_at=now_at - timedelta(minutes=70))
    old = (now_at - timedelta(minutes=70)).strftime("%Y-%m-%d %H:%M:%S")
    dao_base.execute(
        "UPDATE jac_warning_ticket SET created_at=%s, updated_at=%s WHERE ticket_no=%s",
        [old, old, no2],
    )
    wn.scan_ticket_notifications(now_at=now_at)
    esc = dao_base.query_one(
        "SELECT event, status FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.unclaimed_escalation'", [no2]
    )
    assert esc is not None


def test_worker_email_and_sms_adapters(monkeypatch):
    from services import mailer, notify_settings, sms

    sent = {}
    monkeypatch.setattr(notify_settings, "get_notify_settings", lambda: {})
    monkeypatch.setattr(notify_settings, "resolve_email_settings", lambda notify=None: {
        "enabled": True, "mock": False, "smtp_host": "smtp.test", "sender": "a@test",
    })
    monkeypatch.setattr(mailer, "send_email", lambda to, subject, body, settings=None: (
        sent.update({"email": {"to": to, "subject": subject, "body": body}})
        or {"success": True, "recipients": len(to)}
    ))
    row = {
        "id": 1, "channel": "email", "target": "owner@example.com",
        "title": "测试主题", "body": "测试正文", "link_url": "https://example.com/wt",
        "payload": "{}",
    }
    assert notify_outbox._send_email(row)["success"] is True
    assert sent["email"]["to"] == ["owner@example.com"]
    assert "https://example.com/wt" in sent["email"]["body"]

    monkeypatch.setattr(notify_settings, "resolve_sms_channel_settings", lambda notify=None: {
        "enabled": True, "mock": True, "template_code": "SMS_1", "sign_name": "测试",
    })
    monkeypatch.setattr(notify_settings, "get_sms_settings", lambda: {
        "enabled": True, "mock": True, "template_code": "SMS_1", "sign_name": "测试",
    })
    monkeypatch.setattr(sms, "send_sms_batch", lambda phones, params, **kw: (
        sent.update({"sms": {"phones": phones, "params": params, "kw": kw}})
        or {"success": True, "sent": 1, "failed": [], "results": []}
    ))
    row = {
        "id": 2, "channel": "sms", "target": "13800000000",
        "title": "测试", "body": "测试", "payload": json.dumps({
            "smsParams": {"ticketNo": "WT-1", "level": "红灯"},
        }),
    }
    assert notify_outbox._send_sms(row)["success"] is True
    assert sent["sms"]["phones"] == ["13800000000"]
    assert sent["sms"]["params"]["ticketNo"] == "WT-1"


def test_l2_escalation_not_cancelled_by_repeat_scan(data):
    now_at = datetime.now()
    no, _ = data["ticket"](occurred_at=now_at - timedelta(minutes=300))
    old = (now_at - timedelta(minutes=300)).strftime("%Y-%m-%d %H:%M:%S")
    dao_base.execute(
        "UPDATE jac_warning_ticket SET created_at=%s, updated_at=%s WHERE ticket_no=%s",
        [old, old, no],
    )
    wn.scan_ticket_notifications(now_at=now_at)
    first = dao_base.query_one(
        "SELECT id, status, dedupe_key FROM jac_notify_outbox WHERE biz_type='warning_ticket' "
        "AND biz_id=%s AND event='ticket.unclaimed_escalation' AND dedupe_key LIKE %s "
        "ORDER BY id DESC", [no, "%:L2:%"]
    )
    assert first and ":L2:" in first["dedupe_key"]
    wn.scan_ticket_notifications(now_at=now_at + timedelta(minutes=1))
    again = dao_base.query_one(
        "SELECT id, status FROM jac_notify_outbox WHERE id=%s", [first["id"]]
    )
    assert again and again["status"] == first["status"]
