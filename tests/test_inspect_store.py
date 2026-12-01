# -*- coding: utf-8 -*-
"""tests/test_inspect_store.py —— 巡检**落库/幂等/闭环**的真库回归。

与 ``test_inspect_engine.py`` 的分工
    engine 只测纯逻辑（时间槽、指纹、闸门）；本文件连**归档库 jac_agent**，
    钉住三件只能靠数据库保证的事：

    1. **幂等**：``uk_task_slot`` 让同一时间槽只登记一条批次；
       ``uk_fingerprint`` 让同一故障只累积 ``occur_count``，不再新增行。
    2. **人工状态不被机器覆盖**：``ON DUPLICATE KEY UPDATE`` 里**不能**写
       ``status`` —— 确认过的告警下一轮巡检不能自己变回"待处理"，
       否则"确认"按钮就是个装饰。
    3. **闭环写路径**：派单要真的生成整改工单，且已闭环的告警不许再派单。

自清洁
    本文件所有写操作要么是可还原的字段更新（用例末尾 restore），要么写进
    ``_tmp_alarm`` 夹具造的**临时告警**（结束后连同它的工单/事件一起删）。
    反复跑不会在演示库里留垃圾 —— 这是 ``tools/*_verify`` 脚本踩过的坑。

库不可达 → 整文件 skip（回归门禁的语义是"能测的都测了"）。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

import pytest

from core.api_errors import ApiError
from routes.api_v1.envelope import now as app_now
from services import inspect as I

pytestmark = pytest.mark.slow


# ============================================================
# 夹具
# ============================================================
@pytest.fixture(scope="module")
def dao():
    """归档库句柄；连不上就 skip（不 fail）。"""
    try:
        from dao import base as dao_base  # noqa: PLC0415

        dao_base.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(exc).__name__}: {exc}")
    return dao_base


def _scalar(dao, sql: str, params=None, default=0):
    return dao.scalar(sql, params, default)


@pytest.fixture()
def tmp_alarm(dao):
    """造一条临时告警实例，用完连同派生的工单/事件一起删。

    只在数据库里出现，正常运营数据零影响：``alarm_id`` 带 ``TEST`` 前缀，
    ``fingerprint`` 用随机串（不会与真实指纹碰撞）。
    """
    alarm_id = f"ALM-TEST-{uuid.uuid4().hex[:10].upper()}"
    fp = hashlib.sha1(alarm_id.encode()).hexdigest()
    dao.execute(
        "INSERT INTO jac_alarm_event "
        "(alarm_id, fingerprint, kind, level, source, subject, title, detail, metric, "
        " value, threshold, status, occur_count) "
        "VALUES (%s,%s,'equipment','判异','测试','TQ-TEST','临时告警（回归用）',"
        "'仅存在于测试期间','health_score',60,70,'待处理',1)",
        [alarm_id, fp],
    )
    yield alarm_id
    rw = _scalar(dao, "SELECT rw_no FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id], None)
    if rw:
        dao.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", [rw])
        dao.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", [rw])
    dao.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id])


# ============================================================
# 1) 计划种子：只补不改
# ============================================================
def test_seed_is_idempotent(dao) -> None:
    first = I.init_inspect_tables()
    second = I.init_inspect_tables()
    assert first["plans"] == second["plans"] >= 5
    assert second["inserted"] == 0, "第二次启动不该重复插入计划"
    rows = _scalar(dao, "SELECT COUNT(*) FROM jac_inspect_task", None, 0)
    assert rows == first["plans"], f"表里 {rows} 条，种子 {first['plans']} 条"


def test_seed_does_not_overwrite_user_edits(dao) -> None:
    """运维在前端改过 cron 后，重启不能被种子文件回滚。"""
    task_id = "INS-EQ-10M"
    orig = dao.query_one("SELECT cron FROM jac_inspect_task WHERE task_id=%s", [task_id])
    assert orig, "计划不存在，先跑 init_inspect_tables()"
    custom = "*/37 * * * *"
    try:
        dao.execute("UPDATE jac_inspect_task SET cron=%s WHERE task_id=%s", [custom, task_id])
        I.init_inspect_tables()
        now_cron = _scalar(dao, "SELECT cron FROM jac_inspect_task WHERE task_id=%s", [task_id])
        assert now_cron == custom, "种子回滚了用户配置"
    finally:
        dao.execute(
            "UPDATE jac_inspect_task SET cron=%s WHERE task_id=%s", [orig["cron"], task_id]
        )


def test_list_tasks_shape() -> None:
    tasks = I.list_tasks()
    assert len(tasks) >= 5
    need = {
        "taskId", "kind", "kindName", "name", "cron", "enabled", "params",
        "lastRunAt", "lastStatus", "lastMs", "lastHits", "nextRunAt",
    }
    for t in tasks:
        assert need <= set(t), f"{t.get('taskId')} 缺字段 {need - set(t)}"
        assert isinstance(t["enabled"], bool)
        assert isinstance(t["params"], dict)
        if t["enabled"] and t["cron"]:
            assert t["nextRunAt"] and len(t["nextRunAt"]) == 19, t


def test_list_tasks_enabled_only() -> None:
    assert all(t["enabled"] for t in I.list_tasks(enabled_only=True))


# ============================================================
# 2) 计划改配置：边界与还原
# ============================================================
def test_update_task_roundtrip_and_restore(dao) -> None:
    task_id = "INS-EQ-10M"
    orig = dao.query_one("SELECT cron, enabled, params FROM jac_inspect_task WHERE task_id=%s",
                         [task_id])
    assert orig
    # pymysql 把 JSON 列原样当字符串返回，这里必须自己解
    orig_params = json.loads(orig["params"]) if isinstance(orig["params"], str) else (orig["params"] or {})
    try:
        got = I.update_task(task_id, cron="*/15 * * * *", enabled=False,
                            params={"judge_below": 65})
        assert got["cron"] == "*/15 * * * *"
        assert got["enabled"] is False
        assert got["params"]["judge_below"] == 65
        # 浅合并：没指定的阈值必须保留
        assert "warn_below" in orig_params, "种子应带 warn_below"
        assert got["params"]["warn_below"] == orig_params["warn_below"]
    finally:
        I.update_task(task_id, cron=orig["cron"], enabled=bool(orig["enabled"]),
                      params=orig_params)


def test_update_task_rejects_bad_cron() -> None:
    with pytest.raises(ApiError) as ei:
        I.update_task("INS-EQ-10M", cron="*/5 * *")
    assert ei.value.code == 40001, ei.value.code


def test_update_task_rejects_unknown_task() -> None:
    with pytest.raises(ApiError) as ei:
        I.update_task("INS-NOT-EXIST", enabled=False)
    assert ei.value.code == 40401, ei.value.code


def test_update_task_noop_returns_row() -> None:
    """什么都不传也要返回当前配置（前端 PATCH 空体不该 500）。"""
    got = I.update_task("INS-EQ-10M")
    assert got and got["taskId"] == "INS-EQ-10M"


# ============================================================
# 3) 批次幂等：uk_task_slot
# ============================================================
def test_open_run_same_slot_is_rejected(dao) -> None:
    slot = datetime(2020, 1, 1, 0, 0)  # 远离真实数据的时间槽，避免撞历史批次
    first = I._open_run("INS-EQ-10M", "equipment", "manual", slot)
    assert first, "首轮应登记成功"
    try:
        second = I._open_run("INS-EQ-10M", "equipment", "manual", slot)
        assert second is None, "同一 (task_id, scheduled_at) 必须被 uk_task_slot 拦下"
    finally:
        I._close_run(first["runId"], status="skipped", scanned=0, hits=0, new_hits=0,
                     duration_ms=0, error_text="test cleanup")
        dao.execute("DELETE FROM jac_inspect_run WHERE run_id=%s", [first["runId"]])


def test_run_task_reports_skipped_on_duplicate_slot() -> None:
    slot = datetime(2020, 1, 2, 0, 0)
    r1 = I.run_task("INS-EQ-10M", trigger_mode="manual", slot=slot)
    try:
        assert r1["status"] == "ok", r1
        r2 = I.run_task("INS-EQ-10M", trigger_mode="manual", slot=slot)
        assert r2["status"] == "skipped", r2
        assert "uk_task_slot" in r2["reason"]
        assert r2["hits"] == 0 and r2["newHits"] == 0
    finally:
        from dao import base as dao_base

        if r1.get("runId"):
            dao_base.execute("DELETE FROM jac_inspect_run WHERE run_id=%s", [r1["runId"]])


# ============================================================
# 4) dry-run 不落库
# ============================================================
def test_dry_run_writes_nothing(dao) -> None:
    alarms_before = _scalar(dao, "SELECT COUNT(*) FROM jac_alarm_event", None, 0)
    runs_before = _scalar(dao, "SELECT COUNT(*) FROM jac_inspect_run", None, 0)
    results = I.dry_run()
    assert len(results) == len(I.list_tasks(enabled_only=True)), "dry-run 应覆盖全部启用计划"
    for r in results:
        assert r["status"] == "dry-run", r
        assert r["runId"] is None, "dry-run 不该登记批次"
        assert r["newHits"] == 0
    assert _scalar(dao, "SELECT COUNT(*) FROM jac_alarm_event", None, 0) == alarms_before
    assert _scalar(dao, "SELECT COUNT(*) FROM jac_inspect_run", None, 0) == runs_before


# ============================================================
# 5) 幂等识别：重复巡检只累加 occur_count
# ============================================================
def test_rescan_creates_no_duplicate_alarm(dao) -> None:
    before = _scalar(dao, "SELECT COUNT(*) FROM jac_alarm_event WHERE kind='cpk'", None, 0)
    I.run_task("INS-CPK-1H", trigger_mode="manual")
    mid = _scalar(dao, "SELECT COUNT(*) FROM jac_alarm_event WHERE kind='cpk'", None, 0)
    I.run_task("INS-CPK-1H", trigger_mode="manual")
    after = _scalar(dao, "SELECT COUNT(*) FROM jac_alarm_event WHERE kind='cpk'", None, 0)
    assert mid == after, f"第二轮新增了告警行：{mid} → {after}"
    assert after >= before
    top = dao.query(
        "SELECT alarm_id, occur_count FROM jac_alarm_event WHERE kind='cpk' "
        "ORDER BY occur_count DESC LIMIT 1"
    )
    if top:
        assert int(top[0]["occur_count"]) >= 3, "重复命中应累加 occur_count"


def test_human_ack_survives_rescan(dao) -> None:
    """确认过的告警，下一轮巡检**不许**被 upsert 改回"待处理"。"""
    row = dao.query_one(
        "SELECT alarm_id, status FROM jac_alarm_event WHERE kind='cpk' "
        "AND status='待处理' ORDER BY id LIMIT 1"
    )
    if not row:
        pytest.skip("没有待处理的 cpk 告警可供操作")
    alarm_id = row["alarm_id"]
    try:
        I.ack_alarm(alarm_id, operator="回归用例", note="确认后跑巡检")
        assert I.get_alarm(alarm_id)["status"] == I.STATUS_ACKED
        I.run_task("INS-CPK-1H", trigger_mode="manual")
        got = I.get_alarm(alarm_id)
        assert got["status"] == I.STATUS_ACKED, f"巡检把状态改成了 {got['status']}"
        assert got["ackBy"] == "回归用例"
        assert got["occurCount"] >= 2
    finally:
        dao.execute(
            "UPDATE jac_alarm_event SET status='待处理', ack_by=NULL, ack_note=NULL, "
            "ack_at=NULL, mute_until=NULL WHERE alarm_id=%s",
            [alarm_id],
        )


def test_spc_is_not_auto_resolved(dao) -> None:
    """SPC 是历史事实：这一轮没命中也不能自己闭环。"""
    row = dao.query_one(
        "SELECT alarm_id, status FROM jac_alarm_event WHERE kind='spc' "
        "AND status='待处理' ORDER BY id LIMIT 1"
    )
    if not row:
        pytest.skip("没有待处理的 spc 告警")
    alarm_id = row["alarm_id"]
    I.run_task("INS-SPC-5M", trigger_mode="manual")
    got = I.get_alarm(alarm_id)
    assert got["status"] == I.STATUS_NEW, f"spc 被自动闭环成 {got['status']}"


# ============================================================
# 6) 闭环写路径：边界 + 临时告警
# ============================================================
@pytest.mark.parametrize("action", ["ack", "mute", "close", "dispatch"])
def test_closed_loop_on_unknown_alarm_raises_404(action: str) -> None:
    with pytest.raises(ApiError) as ei:
        if action == "ack":
            I.ack_alarm("ALM-NOPE-000000", operator="x")
        elif action == "mute":
            I.mute_alarm("ALM-NOPE-000000", operator="x")
        elif action == "close":
            I.close_alarm("ALM-NOPE-000000", operator="x")
        else:
            I.dispatch_alarm("ALM-NOPE-000000", operator="x", dept="质量部")
    assert ei.value.code == 40401, f"{action} 应报 404，实际 {ei.value.code}"


def test_ack_sets_operator_and_time(tmp_alarm: str) -> None:
    got = I.ack_alarm(tmp_alarm, operator="张三", note="已确认是传感器抖动")
    assert got["status"] == I.STATUS_ACKED
    assert got["ackBy"] == "张三"
    assert got["ackNote"].startswith("已确认")
    assert got["ackAt"], "确认时间必须落库"
    assert got["muted"] is False


def test_mute_clamps_minutes(tmp_alarm: str) -> None:
    low = I.mute_alarm(tmp_alarm, operator="张三", minutes=0)
    assert low["status"] == I.STATUS_MUTED
    assert low["muted"] is True
    assert low["muteUntil"], "静默必须写 mute_until"
    # 0 是合法入参：夹到下限 1 分钟（不能掉进 `or 60` 的默认值陷阱）
    until = datetime.strptime(low["muteUntil"], "%Y-%m-%d %H:%M:%S")
    assert timedelta(0) < until - app_now() <= timedelta(minutes=2), (until, app_now())


def test_mute_upper_bound(tmp_alarm: str) -> None:
    """30 天上限：防止一次误操作把关键红灯静默到年底。"""
    got = I.mute_alarm(tmp_alarm, operator="张三", minutes=10**9)
    until = datetime.strptime(got["muteUntil"], "%Y-%m-%d %H:%M:%S")
    assert until - app_now() <= timedelta(days=30, minutes=2)


def test_close_clears_mute(tmp_alarm: str) -> None:
    I.mute_alarm(tmp_alarm, operator="张三", minutes=60)
    got = I.close_alarm(tmp_alarm, operator="张三", note="已更换温控模块")
    assert got["status"] == I.STATUS_CLOSED
    assert got["closedAt"]
    assert got["muted"] is False and got["muteUntil"] is None
    # 没派过单的告警 action 为 null（前端 v-if 兼容）；派过单则必须标记 closed
    assert got["action"] is None or got["action"]["closed"] is True


def test_dispatch_creates_ticket_and_links_back(tmp_alarm: str, dao) -> None:
    out = I.dispatch_alarm(
        tmp_alarm, operator="李四", dept="设备部", person="王五",
        measure="更换 TQ-026 温控模块", plan_finish="2026-11-20",
    )
    rw = out["rwNo"]
    assert rw.startswith("RW-INS-"), rw
    assert out["alarm"]["status"] == I.STATUS_DISPATCHED
    assert out["alarm"]["rw"] == rw
    assert out["alarm"]["action"]["closed"] is False

    ticket = dao.query_one(
        "SELECT rw_no, resp_dept, resp_person, status, link_type, link_ref, plan_finish "
        "FROM jac_rectify_ticket WHERE rw_no=%s", [rw]
    )
    assert ticket, "派单必须真的落 jac_rectify_ticket（整改中心才对得上）"
    assert ticket["resp_dept"] == "设备部"
    assert ticket["link_type"] == "alarm" and ticket["link_ref"] == tmp_alarm
    assert str(ticket["plan_finish"]).startswith("2026-11-20")
    events = dao.query("SELECT action FROM jac_rectify_event WHERE rw_no=%s", [rw])
    assert events and events[0]["action"] == "created", "工单要留创建事件"


def test_dispatch_is_idempotent_on_rw_no(tmp_alarm: str) -> None:
    """同一告警重复派单复用同一个工单号，不刷出第二张单。"""
    a = I.dispatch_alarm(tmp_alarm, operator="李四", dept="设备部")["rwNo"]
    b = I.dispatch_alarm(tmp_alarm, operator="李四", dept="质量部")["rwNo"]
    assert a == b, f"重复派单换了单号：{a} → {b}"


def test_dispatch_rejected_after_close(tmp_alarm: str) -> None:
    I.close_alarm(tmp_alarm, operator="张三", note="已处理")
    with pytest.raises(ApiError) as ei:
        I.dispatch_alarm(tmp_alarm, operator="李四", dept="设备部")
    assert ei.value.code == 40001, ei.value.code


# ============================================================
# 7) 查询接口：形状与分页边界
# ============================================================
def test_alarm_rows_carry_modal_contract() -> None:
    """前端弹窗要 rootCause/trace/action 三段齐备（trace 可为 null）。"""
    items, total = I.list_alarms(page_size=20)
    assert items and total >= len(items)
    for a in items:
        assert {"id", "level", "kind", "status", "title", "time"} <= set(a)
        assert a["level"] in I.LEVELS, a["level"]
        assert a["status"] in I.STATUSES, a["status"]
        assert isinstance(a["rootCause"], dict)
        assert {"dim", "certainty", "supplier", "cause", "evidence"} <= set(a["rootCause"])
        assert "trace" in a and "action" in a
    assert len({a["id"] for a in items}) == len(items), "列表出现重复 id"


def test_list_alarms_pagination_boundary() -> None:
    page1, total = I.list_alarms(page=1, page_size=2)
    assert total >= 1
    assert len(page1) <= 2
    # page_size 超上限要被夹到 500，而不是把库拖死
    big, _ = I.list_alarms(page=1, page_size=10**6)
    assert len(big) <= 500
    far, far_total = I.list_alarms(page=99999, page_size=20)
    assert far == [] and far_total == total, "越界页应返回空列表但 total 不变"


def test_list_alarms_filters_are_exclusive() -> None:
    items, _ = I.list_alarms(kind="rectify", page_size=50)
    assert all(a["kind"] == "rectify" for a in items)
    lv, _ = I.list_alarms(level="红灯", page_size=50)
    assert all(a["level"] == "红灯" for a in lv)
    st, _ = I.list_alarms(status=I.STATUS_NEW, page_size=50)
    assert all(a["status"] == I.STATUS_NEW for a in st)


def test_list_runs_shape_and_filters() -> None:
    rows, total = I.list_runs(page_size=5)
    assert total >= len(rows)
    for r in rows:
        assert {"runId", "taskId", "kind", "triggerMode", "scheduledAt", "status"} <= set(r)
        assert r["status"] in ("running", "ok", "failed", "skipped"), r["status"]
    ok_rows, _ = I.list_runs(status="ok", page_size=5)
    assert all(r["status"] == "ok" for r in ok_rows)


def test_overview_shape() -> None:
    o = I.overview()
    need = {"taskTotal", "taskEnabled", "lastRun", "nextRun", "runs24h", "failed24h",
            "hits24h", "newHits24h", "alarms", "pending", "trend", "serverTime", "timezone"}
    assert need <= set(o), f"overview 缺 {need - set(o)}"
    assert o["taskTotal"] >= 5 and 0 <= o["taskEnabled"] <= o["taskTotal"]
    assert o["timezone"] == "Asia/Shanghai"
    assert isinstance(o["trend"], list) and len(o["trend"]) == 7, "趋势固定 7 天"
    for bucket in o["trend"]:
        assert {"date", "runs", "hits", "newHits"} <= set(bucket), bucket
    dates = [b["date"] for b in o["trend"]]
    assert dates == sorted(dates), "趋势必须按日期升序（前端折线不排序）"
    assert o["pending"] == o["alarms"]["byStatus"]["待处理"]


def test_alarm_stats_totals_match_list() -> None:
    st = I.alarm_stats()
    _items, total = I.list_alarms(page=1, page_size=1)
    assert st["total"] == total, f"统计 {st['total']} ≠ 列表 {total}"
    assert sum(st["byStatus"].values()) == st["total"]
    assert sum(st["byLevel"].values()) == st["total"]
    assert sum(st["byKind"].values()) == st["total"]
