# -*- coding: utf-8 -*-
"""预警工单按业务域分表与涂装真实告警展示范围测试。"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from dao import base as dao_base
from services import warning as svc
from services import warning_common as wc
from services import warning_context as wctx

ACTOR = {
    "uid": "domain-tester", "name": "域测试员", "role": "quality",
    "permissions": ["warning:confirm", "warning:dispatch", "warning:close"],
}


def _add_alarm(*, kind: str, source: str = "测试", title: str = "域测试",
               run_id: str | None = None, level: str = "预警") -> str:
    alarm_id = f"ALM-DOM-{uuid.uuid4().hex[:10]}"
    now = wc.now_dt()
    payload = {"entity": f"d_dom_{alarm_id}", "deviceCode": f"EQ-{alarm_id[-6:]}",
               "area": "测试区域", "param": "temp"}
    cols = [
        "alarm_id", "fingerprint", "kind", "level", "source", "subject", "title",
        "detail", "metric", "value", "threshold", "first_seen_at", "last_seen_at",
        "status", "occur_count", "payload",
    ]
    vals = [
        alarm_id, hashlib.sha1(alarm_id.encode()).hexdigest(), kind, level, source,
        f"EQ-{alarm_id[-6:]}", title, "域测试", "temp", 1, 2, now, now, "待处理", 1,
        json.dumps(payload, ensure_ascii=False),
    ]
    if run_id:
        cols.append("run_id")
        vals.append(run_id)
    dao_base.execute(
        f"INSERT INTO jac_alarm_event ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})", vals,
    )
    return alarm_id


def _add_run(run_id: str, *, error_text: str | None = None) -> str:
    task_id = f"DOM-{uuid.uuid4().hex[:8]}"
    now = wc.now_dt()
    dao_base.execute(
        "INSERT INTO jac_inspect_run "
        "(run_id, task_id, kind, trigger_mode, scheduled_at, started_at, status, error_text) "
        "VALUES (%s,%s,'domain','manual',%s,%s,'ok',%s)",
        [run_id, task_id, now, now, error_text],
    )
    return task_id


def _cleanup(alarm_ids: list[str], run_ids: list[str]) -> None:
    tables = [
        ("jac_warning_ticket", "jac_warning_action"),
        ("jac_tightening_warning_ticket", "jac_tightening_warning_action"),
        ("jac_supplier_warning_ticket", "jac_supplier_warning_action"),
        ("jac_rectify_warning_ticket", "jac_rectify_warning_action"),
    ]
    for alarm_id in alarm_ids:
        for ticket_table, action_table in tables:
            row = dao_base.query_one(
                f"SELECT id, ticket_no FROM {ticket_table} WHERE alarm_id=%s", [alarm_id]
            )
            if row:
                if ticket_table == "jac_warning_ticket":
                    dao_base.execute(
                        "DELETE FROM jac_notify_outbox WHERE biz_type='warning_ticket' AND biz_id=%s",
                        [row["ticket_no"]],
                    )
                dao_base.execute(f"DELETE FROM {action_table} WHERE ticket_id=%s", [row["id"]])
                dao_base.execute(f"DELETE FROM {ticket_table} WHERE id=%s", [row["id"]])
        dao_base.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id])
    for run_id in run_ids:
        dao_base.execute("DELETE FROM jac_inspect_run WHERE run_id=%s", [run_id])


def test_ensure_ticket_routes_by_business_domain():
    cases = [
        ("tightening_spc", "jac_tightening_warning_ticket", "jac_tightening_warning_action"),
        ("supplier", "jac_supplier_warning_ticket", "jac_supplier_warning_action"),
        ("supplier_spc", "jac_supplier_warning_ticket", "jac_supplier_warning_action"),
        ("rectify", "jac_rectify_warning_ticket", "jac_rectify_warning_action"),
        ("ts_anomaly", "jac_warning_ticket", "jac_warning_action"),
    ]
    alarms: list[str] = []
    created: list[tuple[str, str]] = []
    try:
        for kind, ticket_table, action_table in cases:
            alarm_id = _add_alarm(kind=kind, source="域测试")
            alarms.append(alarm_id)
            no = svc.ensure_ticket_for_alarm(alarm_id, notify=False)
            assert no, kind
            created.append((ticket_table, no))
            row = dao_base.query_one(
                f"SELECT id, kind FROM {ticket_table} WHERE ticket_no=%s", [no]
            )
            assert row and row["kind"] == kind, (kind, ticket_table)
            action = dao_base.query_one(
                f"SELECT id FROM {action_table} WHERE ticket_id=%s AND action='created'",
                [row["id"]],
            )
            assert action, (kind, action_table)
            if ticket_table != "jac_warning_ticket":
                assert not dao_base.query_one(
                    "SELECT id FROM jac_warning_ticket WHERE alarm_id=%s", [alarm_id]
                )
        # 干燥运行：涂装主表不再混入其他域
        assert dao_base.scalar(
            "SELECT COUNT(*) FROM jac_warning_ticket WHERE alarm_id IN (%s,%s,%s,%s)"
            % tuple(["%s"] * 4), alarms[:4],
        ) == 0
    finally:
        _cleanup(alarms, [])


def test_tightening_domain_context_is_isolated_from_paint():
    with wctx.use_domain("tightening"):
        meta = svc.ticket_meta(ACTOR)
        assert meta["scope"] == "tightening"
        assert [x["value"] for x in meta["kinds"]] == ["tightening_spc"]
        rows, total = svc.list_tickets(ACTOR, status="", page_size=200)
        assert total == len(rows)
        assert all(r["kind"] == "tightening_spc" for r in rows)
    with wctx.use_domain("paint"):
        meta = svc.ticket_meta(ACTOR)
        assert meta["scope"] == "paint"
        assert "tightening_spc" not in [x["value"] for x in meta["kinds"]]
        rows, _ = svc.list_tickets(ACTOR, status="", page_size=200, scope="paint")
        assert all(r["kind"] != "tightening_spc" for r in rows)


def test_paint_scope_requires_real_alarm_run_and_excludes_legacy_test():
    alarm_ids: list[str] = []
    run_ids: list[str] = []
    try:
        # 真实批次 + 真实告警 → 可见
        good_run = f"RUN-DOM-{uuid.uuid4().hex[:10]}"
        _add_run(good_run)
        run_ids.append(good_run)
        good_alarm = _add_alarm(kind="ts_anomaly", source="设备时序", run_id=good_run)
        alarm_ids.append(good_alarm)
        good_no = svc.ensure_ticket_for_alarm(good_alarm, notify=False)
        assert good_no

        # 无 run_id / 测试清理批次 / 测试通知 → 均不进入展示范围
        bad_no_run = _add_alarm(kind="ts_anomaly", source="设备时序")
        alarm_ids.append(bad_no_run)
        no_run_ticket = svc.ensure_ticket_for_alarm(bad_no_run, notify=False)
        assert no_run_ticket

        clean_run = f"RUN-DOM-{uuid.uuid4().hex[:10]}"
        _add_run(clean_run, error_text="test cleanup")
        run_ids.append(clean_run)
        clean_alarm = _add_alarm(kind="equipment", source="预测维护", run_id=clean_run)
        alarm_ids.append(clean_alarm)
        clean_ticket = svc.ensure_ticket_for_alarm(clean_alarm, notify=False)
        assert clean_ticket

        test_alarm = _add_alarm(kind="ts_anomaly", source="测试通知", run_id=good_run)
        alarm_ids.append(test_alarm)
        test_ticket = svc.ensure_ticket_for_alarm(test_alarm, notify=False)
        assert test_ticket

        rows, total = svc.list_tickets(ACTOR, status="", page_size=200, scope="paint")
        nos = {r["ticketNo"] for r in rows}
        assert good_no in nos
        assert no_run_ticket not in nos
        assert clean_ticket not in nos
        assert test_ticket not in nos
        assert svc.is_ticket_visible(good_no) is True
        assert svc.is_ticket_visible(no_run_ticket) is False
        stats = svc.ticket_stats(scope="paint")
        assert stats["total"] >= total
    finally:
        _cleanup(alarm_ids, run_ids)


def test_all_domain_context_and_ticket_summaries_coverage():
    """门禁：供应商/整改域可正常切换上下文，且巡检列表工单摘要覆盖全部业务域。"""
    for dom in ("paint", "tightening", "supplier", "rectify"):
        with wctx.use_domain(dom):
            assert wctx.current_domain() == dom
            assert svc.ticket_meta(ACTOR)["scope"] == dom

    alarm_ids: list[str] = []
    pairs: list[tuple[str, str]] = []
    try:
        cases = [
            ("tightening_spc", "tightening"),
            ("supplier", "supplier"),
            ("rectify", "rectify"),
            ("ts_anomaly", "paint"),
        ]
        for kind, dom in cases:
            alarm_id = _add_alarm(kind=kind, source="域摘要测试")
            alarm_ids.append(alarm_id)
            no = svc.ensure_ticket_for_alarm(alarm_id, notify=False)
            assert no, kind
            pairs.append((alarm_id, dom))
        summaries = svc.ticket_summaries_for_alarms(
            [aid for aid, _dom in pairs], actor=ACTOR,
        )
        assert len(summaries) == len(pairs)
        for aid, dom in pairs:
            view = summaries[aid]
            assert view["domain"] == dom
            assert view["ticketNo"], (aid, dom)
            if dom == "paint":
                # 无真实巡检批次 → 涂装展示范围外，仍保留摘要但不可操作
                assert view["available"] is False and view["reason"]
            else:
                assert view["available"] is True
                assert view["actions"]["confirm"] is True
                assert isinstance(view["notificationSummary"], dict)
    finally:
        _cleanup(alarm_ids, [])


def test_supplier_and_rectify_domains_support_closed_loop_actions():
    """供应商 / 整改域在独立上下文里可走确认认领 → 闭环，不串到涂装表。"""
    alarm_ids: list[str] = []
    try:
        for kind, dom in (("supplier", "supplier"), ("rectify", "rectify")):
            alarm_id = _add_alarm(kind=kind, source="域动作测试")
            alarm_ids.append(alarm_id)
            no = svc.ensure_ticket_for_alarm(alarm_id, notify=False)
            assert no
            with wctx.use_domain(dom):
                dto = svc.get_ticket(no, ACTOR)
                assert dto and dto["actions"]["confirm"] is True
                confirmed = svc.confirm_ticket(
                    no, ACTOR, request_id=f"dom-confirm-{no}",
                    version=dto["version"], due_minutes=60, note="跨域测试认领",
                )
                assert confirmed["status"] == "处理中"
                assert confirmed["assigneeUid"] == ACTOR["uid"]
                closed = svc.close_ticket(
                    no, ACTOR, request_id=f"dom-close-{no}",
                    version=confirmed["version"], close_type="已处置",
                    note="跨域测试闭环",
                )
                assert closed["status"] == "已闭环"
                row = dao_base.query_one(
                    "SELECT status FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id]
                )
                assert row and row["status"] == "已闭环"
            # 另一业务域不能看到该工单
            other = "paint" if dom != "paint" else "supplier"
            with wctx.use_domain(other):
                assert svc.get_ticket(no, ACTOR) is None
    finally:
        _cleanup(alarm_ids, [])
