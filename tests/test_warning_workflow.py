# -*- coding: utf-8 -*-
"""预警工单闭环：状态机 / 权限 / 并发 / 回撤 / 批量 / 超时 / 区域静默。

测试直接走服务层 + 归档库（不依赖登录会话），覆盖 PF-03～PF-10 的核心规则。
所有临时告警/工单/用户均在 teardown 删除。
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

import pytest

from core.api_errors import ApiError
from dao import base as dao_base
from services import warning as svc
from services import warning_common as wc
from services import warning_silence as silence


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@pytest.fixture(autouse=True)
def _no_notify(monkeypatch):
    from services import warning_notify

    monkeypatch.setattr(
        warning_notify, "notify_ticket_event",
        lambda *a, **k: {"sent": True, "mock": True},
    )


@pytest.fixture()
def cleanup():
    alarms: list[str] = []
    tickets: list[str] = []
    rectifies: list[str] = []
    users: list[str] = []
    silences: list[int] = []

    def add_alarm(*, kind="ts_anomaly", level="预警", status="待处理",
                  payload=None, subject="EQ-TEST", title="测试预警"):
        alarm_id = _uid("ALM-WT")
        fp = hashlib.sha1(alarm_id.encode()).hexdigest()
        payload = payload or {
            "entity": "d_test_eq-test",
            "deviceCode": "EQ-TEST",
            "deviceName": "测试设备",
            "param": "temp_c",
            "segment": {"startMs": 1794448800000, "endMs": 1794449100000},
        }
        dao_base.execute(
            "INSERT INTO jac_alarm_event "
            "(alarm_id, fingerprint, kind, level, source, subject, title, detail, "
            " metric, value, threshold, first_seen_at, last_seen_at, status, "
            " occur_count, payload) "
            "VALUES (%s,%s,%s,%s,'测试',%s,%s,'测试详情','temp_c',12.5,10,"
            " '2026-11-12 10:00:00','2026-11-12 10:05:00',%s,1,%s)",
            [alarm_id, fp, kind, level, subject, title, status,
             __import__("json").dumps(payload, ensure_ascii=False)],
        )
        alarms.append(alarm_id)
        return alarm_id

    def add_user(name="测试负责人", role="quality"):
        uid = _uid("usr_wt")
        username = _uid("wtuser")
        dao_base.execute(
            "INSERT INTO jac_user "
            "(username, user_uid, username_norm, password_hash, display_name, role, "
            " status, account_expires_at, password_expires_at, email, phone, dept_name, "
            " created_at, updated_at) "
            "VALUES (%s,%s,%s,'x',%s,%s,1,'2030-01-01 00:00:00',"
            " '2030-01-01 00:00:00',%s,'13800000000','设备部',"
            " '2026-01-01 00:00:00','2026-01-01 00:00:00')",
            [username, uid, username.lower(), name, role, f"{username}@example.com"],
        )
        users.append(uid)
        return {"uid": uid, "name": name, "role": role}

    def add_ticket(*, payload=None, title="测试预警", area=""):
        alarm_id = add_alarm(payload=payload, title=title)
        no = svc.ensure_ticket_for_alarm(alarm_id)
        assert no
        tickets.append(no)
        if area:
            dao_base.execute(
                "UPDATE jac_warning_ticket SET area_name=%s WHERE ticket_no=%s",
                [area, no],
            )
        return no

    def register_rectify(no: str):
        row = dao_base.query_one(
            "SELECT rw_no FROM jac_warning_ticket WHERE ticket_no=%s", [no]
        )
        rw = (row or {}).get("rw_no")
        if rw:
            rectifies.append(rw)

    try:
        yield {
            "alarm": add_alarm, "ticket": add_ticket, "user": add_user,
            "register_rectify": register_rectify,
            "silence": lambda sid: silences.append(sid),
        }
    finally:
        for rw in rectifies:
            try:
                dao_base.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", [rw])
                dao_base.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", [rw])
            except Exception:
                pass
        for no in tickets:
            try:
                dao_base.execute(
                    "DELETE FROM jac_notify_outbox WHERE biz_type='warning_ticket' AND biz_id=%s",
                    [no],
                )
                row = dao_base.query_one(
                    "SELECT id FROM jac_warning_ticket WHERE ticket_no=%s", [no]
                )
                if row:
                    dao_base.execute(
                        "DELETE FROM jac_warning_action WHERE ticket_id=%s", [row["id"]]
                    )
                    dao_base.execute(
                        "DELETE FROM jac_warning_ticket WHERE id=%s", [row["id"]]
                    )
            except Exception:
                pass
        for sid in silences:
            try:
                dao_base.execute(
                    "DELETE FROM jac_warning_action WHERE request_id LIKE %s",
                    [f"%:{sid}:%"],
                )
                dao_base.execute("DELETE FROM jac_area_silence WHERE id=%s", [sid])
            except Exception:
                pass
        for aid in alarms:
            try:
                dao_base.execute(
                    "DELETE FROM jac_warning_ticket WHERE alarm_id=%s", [aid]
                )
                dao_base.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [aid])
            except Exception:
                pass
        for uid in users:
            try:
                dao_base.execute("DELETE FROM jac_user WHERE user_uid=%s", [uid])
            except Exception:
                pass


ACTOR = {
    "uid": "wt-tester", "name": "测试员", "role": "quality",
    "permissions": [
        "warning:confirm", "warning:dispatch", "warning:close",
        "warning:reopen", "warning:silence",
    ],
}
OTHER = {
    "uid": "wt-other", "name": "另一位", "role": "engineer",
    "permissions": ["warning:confirm", "warning:close"],
}
NO_PERM = {"uid": "wt-guest", "name": "无权限", "role": "supplier", "permissions": []}


def test_ticket_keeps_device_time_and_evidence(cleanup):
    payload = {
        "entity": "d_spmt02_eq-test",
        "deviceCode": "EQ-TEST",
        "deviceName": "测试设备",
        "param": "bearing_temp_c",
        "segment": {"startMs": 1794448800000, "endMs": 1794449100000},
    }
    no = cleanup["ticket"](payload=payload, title="温度越限")
    dto = svc.get_ticket(no, ACTOR)
    assert dto["deviceCode"] == "EQ-TEST"
    assert dto["deviceName"] == "测试设备"
    assert dto["occurredAt"] and dto["windowStart"] and dto["windowEnd"]
    assert dto["evidenceTarget"]["type"] == "ts"
    assert dto["evidenceTarget"]["entity"] == "d_spmt02_eq-test"
    assert dto["evidenceTarget"]["param"] == "bearing_temp_c"
    assert dto["actions"]["confirm"] is True


def test_confirm_claim_visibility_and_close_validation(cleanup):
    no = cleanup["ticket"]()
    t = svc.get_ticket(no, ACTOR)
    with pytest.raises(ApiError) as exc:
        svc.confirm_ticket(no, NO_PERM, request_id=_uid("req"), version=t["version"],
                           due_minutes=30)
    assert exc.value.code == 40302

    t = svc.confirm_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                           due_minutes=30, note="我来处理")
    assert t["status"] == "处理中" and t["assigneeUid"] == ACTOR["uid"]
    assert t["actions"]["close"] is True
    assert t["handleDueAt"]

    other_view = svc.get_ticket(no, OTHER)
    assert other_view["assigneeName"] == "测试员"
    assert other_view["actions"]["confirm"] is False
    assert "测试员" in other_view["disabledReasons"]["close"]
    with pytest.raises(ApiError) as exc:
        svc.confirm_ticket(no, OTHER, request_id=_uid("req"), version=t["version"],
                           due_minutes=30)
    assert exc.value.code == 40901
    with pytest.raises(ApiError) as exc:
        svc.close_ticket(no, OTHER, request_id=_uid("req"), version=t["version"],
                         close_type="已处置", note="越权闭环")
    assert exc.value.code == 40302

    # 说明必填；误报必须选原因码。
    with pytest.raises(ApiError) as exc:
        svc.close_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                         close_type="已处置", note="   ")
    assert exc.value.code == 42201
    with pytest.raises(ApiError) as exc:
        svc.close_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                         close_type="误报", note="看起来是误报")
    assert exc.value.code == 42201

    done = svc.close_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                            close_type="误报", reason_code="duplicate",
                            note="同一分钟重复上报")
    assert done["status"] == "已闭环"
    assert done["closeType"] == "误报" and done["closeReasonCode"] == "duplicate"
    row = dao_base.query_one(
        "SELECT status, ack_by, closed_at FROM jac_alarm_event WHERE alarm_id=%s",
        [done["alarmId"]],
    )
    assert row["status"] == "已闭环" and row["closed_at"]


def test_reopen_voids_closure_and_allows_reclose(cleanup):
    no = cleanup["ticket"]()
    t = svc.confirm_ticket(no, ACTOR, request_id=_uid("req"), version=1, due_minutes=60)
    t = svc.close_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                         close_type="已处置", note="已更换备件")
    t = svc.reopen_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                          reason="误点闭环")
    assert t["status"] == "处理中" and t["assigneeUid"] == ACTOR["uid"]
    closed = [a for a in t["timeline"] if a["action"] == "closed"]
    assert closed and closed[-1]["voidedByActionId"]
    assert any(a["action"] == "reopened" and a["relatedActionId"] == closed[-1]["id"]
               for a in t["timeline"])

    # 作废的闭环不进入 AI 回流口径。
    valid = svc.list_dispositions()
    assert all(x["ticketNo"] != no for x in valid)
    all_rows = svc.list_dispositions(include_voided=True)
    assert any(x["ticketNo"] == no and x["valid"] is False for x in all_rows)

    done = svc.close_ticket(no, ACTOR, request_id=_uid("req"), version=t["version"],
                            close_type="已处置", note="复核后重新闭环")
    assert done["status"] == "已闭环"


def test_dispatch_is_idempotent_and_requires_rectify_closed(cleanup):
    target = cleanup["user"]("李工")
    no = cleanup["ticket"]()
    t = svc.get_ticket(no, ACTOR)
    with pytest.raises(ApiError) as exc:
        svc.dispatch_ticket(no, OTHER, request_id=_uid("req"), version=t["version"],
                            dept="设备部", assignee_uid=target["uid"])
    assert exc.value.code == 40302

    req = _uid("req")
    t = svc.dispatch_ticket(
        no, ACTOR, request_id=req, version=t["version"], dept="设备部",
        assignee_uid=target["uid"], measure="现场检查", plan_finish="2026-11-20",
    )
    cleanup["register_rectify"](no)
    assert t["status"] == "已派单" and t["rwNo"].startswith("RW-WT-")
    again = svc.dispatch_ticket(
        no, ACTOR, request_id=req, version=t["version"], dept="设备部",
        assignee_uid=target["uid"], measure="现场检查", plan_finish="2026-11-20",
    )
    assert again["rwNo"] == t["rwNo"] and again["version"] == t["version"]

    # 派单后负责人是李工；只有他本人可闭环，且必须先闭环整改单。
    assignee_actor = {
        "uid": target["uid"], "name": "李工", "role": "quality",
        "permissions": ["warning:close", "warning:confirm"],
    }
    with pytest.raises(ApiError) as exc:
        svc.close_ticket(no, assignee_actor, request_id=_uid("req"), version=t["version"],
                         close_type="已处置", note="提前闭环")
    assert exc.value.code == 40901
    assert exc.value.detail.get("rwNo") == t["rwNo"]

    dao_base.execute(
        "UPDATE jac_rectify_ticket SET status='已闭环', actual_finish='2026-11-19 12:00:00' "
        "WHERE rw_no=%s", [t["rwNo"]]
    )
    done = svc.close_ticket(no, assignee_actor, request_id=_uid("req"), version=t["version"],
                            close_type="已处置", note="整改完成并验证")
    assert done["status"] == "已闭环"


def test_timeout_return_is_once_and_clears_owner(cleanup):
    no = cleanup["ticket"]()
    t = svc.confirm_ticket(no, ACTOR, request_id=_uid("req"), version=1, due_minutes=30)
    due = wc.parse_dt(t["handleDueAt"])
    res = svc.sweep_due_tickets(now_at=due + timedelta(seconds=1))
    assert res["returned"] >= 1
    t2 = svc.get_ticket(no, ACTOR)
    assert t2["status"] == "待处理"
    assert t2["assigneeUid"] is None and t2["handleDueAt"] is None
    assert t2["returnCount"] == 1
    assert any(a["action"] == "returned" for a in t2["timeline"])
    res2 = svc.sweep_due_tickets(now_at=due + timedelta(minutes=5))
    assert svc.get_ticket(no, ACTOR)["returnCount"] == 1
    assert res2["returned"] <= res["returned"]


def test_batch_partial_success_keeps_failed_item(cleanup):
    a = cleanup["ticket"]()
    b = cleanup["ticket"]()
    ta = svc.get_ticket(a, ACTOR)
    tb = svc.get_ticket(b, ACTOR)
    res = svc.batch_confirm(
        [{"id": a, "version": ta["version"]}, {"id": b, "version": tb["version"] + 9}],
        ACTOR, request_id=_uid("batch"),
    )
    assert res["succeeded"] == 1 and res["failed"] == 1
    assert svc.get_ticket(a, ACTOR)["status"] == "处理中"
    assert svc.get_ticket(b, ACTOR)["status"] == "待处理"


def test_area_silence_suppresses_and_restores(cleanup):
    area = _uid("测试静默区")
    no = cleanup["ticket"](area=area)
    t = svc.confirm_ticket(no, ACTOR, request_id=_uid("req"), version=1, due_minutes=30)
    occurred = wc.parse_dt(t["occurredAt"])
    start = (occurred - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    end = (occurred + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    s = silence.create_silence(
        area, ACTOR, request_id=_uid("sil"), start_at=start, end_at=end,
        reason_code="planned_stop", note="测试停产", suppress_open=True,
    )
    cleanup["silence"](s["id"])
    assert s["affected"] >= 1
    row = dao_base.query_one(
        "SELECT suppressed_silence_id FROM jac_warning_ticket WHERE ticket_no=%s", [no]
    )
    assert row["suppressed_silence_id"] == s["id"]
    listed, _ = svc.list_tickets(ACTOR, suppressed="exclude", page_size=200)
    assert all(x["ticketNo"] != no for x in listed)
    listed, _ = svc.list_tickets(ACTOR, suppressed="only", page_size=200)
    assert any(x["ticketNo"] == no for x in listed)
    # 抑制期间不会被超时退回。
    due = wc.parse_dt(t["handleDueAt"])
    svc.sweep_due_tickets(now_at=due + timedelta(minutes=1))
    assert svc.get_ticket(no, ACTOR)["status"] == "处理中"

    out = silence.revoke_silence(s["id"], ACTOR, note="误标", restore_tickets=True)
    assert out["restored"] >= 1
    restored = svc.get_ticket(no, ACTOR)
    assert restored["suppressed"] is False
    assert restored["status"] == "处理中"
    assert wc.parse_dt(restored["handleDueAt"]) > wc.now_dt()


def test_list_filter_by_kind_after_param_order_fix(cleanup):
    no = cleanup["ticket"]()
    rows, total = svc.list_tickets(
        ACTOR, status="active", kind="ts_anomaly", page_size=200
    )
    assert total >= 1
    assert no in [x["ticketNo"] for x in rows]
    other, _ = svc.list_tickets(ACTOR, status="active", kind="spc", page_size=200)
    assert no not in [x["ticketNo"] for x in other]


def test_warning_permission_matrix_separates_dispatch_and_close():
    from core.permissions import permissions_for

    quality = set(permissions_for("quality"))
    process = set(permissions_for("process"))
    engineer = set(permissions_for("engineer"))
    assert {"warning:confirm", "warning:dispatch", "warning:close"} <= process
    assert "warning:dispatch" not in engineer
    assert {"warning:confirm", "warning:close"} <= engineer
    assert "warning:silence" in quality and "warning:silence" not in process
    assert "warning:dispatch" not in set(permissions_for("supplier"))
