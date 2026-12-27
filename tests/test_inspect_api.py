# -*- coding: utf-8 -*-
"""tests/test_inspect_api.py —— 巡检中心的**HTTP 契约 + 边界**回归（活体）。

它补的是另外两个文件测不到的一层：**路由层**。

钉住的性质
----------
1. **静态段先于动态段**：``/inspect/alarms``、``/inspect/stats``、
   ``/inspect/runs/latest``、``/inspect/scheduler`` 都不能被
   ``/{alarm_id}`` 这类动态路径吃掉（FastAPI 按声明顺序匹配，写反了就是
   "查列表返回 404" 这种最难查的坑）。
2. **包络统一**：成功 ``code=0``，失败也必须带 ``data:null`` + ``error`` 段
   （前端 ``http.js`` 靠这两个键拆包）。
3. **错误码语义**：计划不存在 → 404/40401；cron 写错 → 400/40001；
   参数类型越界 → 400/40001（不是 500）。
4. **写接口真的落库**：确认后立刻在 ``/inspect/alarms`` 里看到新状态；
   派单后工单出现在 ``/api/v1/rectify/list``（两个域对得上）。
5. **OpenAPI 登记**：13 个巡检端点全部在 ``/openapi.json`` 里，防止以后
   重构误删。

后端没起来 → 整文件 skip。**会写库**，但只碰 `_tmp_alarm` 造的临时告警，
用完连工单一起删。
"""
from __future__ import annotations

import hashlib
import uuid
from urllib.parse import quote

import pytest

from conftest import assert_envelope

pytestmark = pytest.mark.slow

API = "/api/v1/inspect"

#: 巡检中心对外承诺的 13 个端点（与 routes/api_v1/inspect_routes.py 一一对应）
ENDPOINTS = {
    ("GET", f"{API}/overview"),
    ("GET", f"{API}/stats"),
    ("GET", f"{API}/scheduler"),
    ("GET", f"{API}/plans"),
    ("PATCH", f"{API}/plans/{{task_id}}"),
    ("POST", f"{API}/plans/{{task_id}}/run"),
    ("POST", f"{API}/run-all"),
    ("GET", f"{API}/runs"),
    ("GET", f"{API}/runs/latest"),
    ("GET", f"{API}/alarms"),
    ("GET", f"{API}/alarms/{{alarm_id}}"),
    ("POST", f"{API}/alarms/{{alarm_id}}/ack"),
    ("POST", f"{API}/alarms/{{alarm_id}}/mute"),
    ("POST", f"{API}/alarms/{{alarm_id}}/close"),
    ("POST", f"{API}/alarms/{{alarm_id}}/dispatch"),
}


@pytest.fixture(scope="module")
def dao():
    try:
        from dao import base as dao_base  # noqa: PLC0415

        dao_base.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(exc).__name__}: {exc}")
    return dao_base


@pytest.fixture()
def tmp_alarm(dao):
    """临时告警实例（HTTP 写接口专用），结束后连工单/事件一起删。"""
    alarm_id = f"ALM-TEST-{uuid.uuid4().hex[:10].upper()}"
    fp = hashlib.sha1(alarm_id.encode()).hexdigest()
    dao.execute(
        "INSERT INTO jac_alarm_event "
        "(alarm_id, fingerprint, kind, level, source, subject, title, detail, metric, "
        " value, threshold, status, occur_count) "
        "VALUES (%s,%s,'equipment','判异','测试','EQ-TEST','临时告警（HTTP 回归）',"
        "'仅存在于测试期间','health_score',60,70,'待处理',1)",
        [alarm_id, fp],
    )
    yield alarm_id
    rw = dao.scalar("SELECT rw_no FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id], None)
    if rw:
        dao.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", [rw])
        dao.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", [rw])
    dao.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id])


# ============================================================
# 1) 读接口：包络 + 形状
# ============================================================
def test_overview(live) -> None:
    status, payload = live.get(f"{API}/overview")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    d = payload["data"]
    assert d["taskTotal"] >= 5
    assert d["timezone"] == "Asia/Shanghai"
    assert d["serverTime"]
    assert isinstance(d["trend"], list) and len(d["trend"]) == 7
    # 下次执行必须能被前端直接渲染成「5 分钟后」
    if d["nextRun"]:
        assert d["nextRun"]["at"] and d["nextRun"]["taskId"]


def test_scheduler_status_is_reported(live) -> None:
    """「为什么没自动跑」的排查入口：必须能看出 enabled/running/nextFire。"""
    status, payload = live.get(f"{API}/scheduler")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    d = payload["data"]
    assert {"enabled", "running", "timezone", "jobs"} == set(d), d
    if d["running"]:
        assert d["jobs"], "在跑却没有 Job 列表，说明计划没有装载"
        for job in d["jobs"]:
            assert job["taskId"] and job["nextRunAt"]


def test_plans_returns_envelope_page(live) -> None:
    status, payload = live.get(f"{API}/plans")
    assert status == 200, payload
    meta = assert_envelope(payload, ok=True)
    rows = payload["data"]
    assert len(rows) >= 5
    assert meta["total"] == len(rows)
    for row in rows:
        for key in ("taskId", "kind", "kindName", "cron", "enabled", "params", "nextRunAt"):
            assert key in row, f"{row.get('taskId')} 缺 {key}"


def test_plans_enabled_only_filter(live) -> None:
    status, payload = live.get(f"{API}/plans?enabled_only=1")
    assert status == 200, payload
    assert all(r["enabled"] for r in payload["data"])


def test_runs_pagination_and_filters(live) -> None:
    status, payload = live.get(f"{API}/runs?page=1&page_size=3")
    assert status == 200, payload
    meta = assert_envelope(payload, ok=True)
    assert len(payload["data"]) <= 3
    assert meta["page"] == 1 and meta["page_size"] == 3
    assert "total" in meta

    status, payload = live.get(f"{API}/runs?page=1&page_size=3&status=ok")
    assert status == 200, payload
    assert all(r["status"] == "ok" for r in payload["data"])


def test_runs_latest_not_shadowed(live) -> None:
    """``/runs/latest`` 若声明在 ``/runs/{id}`` 之后会被吃掉（本文件最重要的一条）。"""
    status, payload = live.get(f"{API}/runs/latest")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    assert isinstance(payload["data"], dict)
    assert payload["data"], "应至少有一个计划的最近批次"


def test_alarms_list_not_shadowed(live) -> None:
    """``/alarms`` 必须返回数组（分页），而不是被 ``/alarms/{id}`` 当成 id。"""
    status, payload = live.get(f"{API}/alarms?page_size=2")
    assert status == 200, payload
    meta = assert_envelope(payload, ok=True)
    assert isinstance(payload["data"], list)
    assert meta["total"] >= len(payload["data"])


def test_alarms_filters(live) -> None:
    status, payload = live.get(f"{API}/alarms?kind=rectify&page_size=10")
    assert status == 200, payload
    assert all(a["kind"] == "rectify" for a in payload["data"])

    status, payload = live.get(f"{API}/alarms?level=%E7%BA%A2%E7%81%AF&page_size=10")
    assert status == 200, payload
    assert all(a["level"] == "红灯" for a in payload["data"])

    status, payload = live.get(f"{API}/alarms?keyword=%E4%B8%8D%E5%AD%98%E5%9C%A8%E7%9A%84%E5%85%B3%E9%94%AE%E8%AF%8D")
    assert status == 200, payload
    assert payload["data"] == []


def test_alarms_with_warning_covers_all_domains(live) -> None:
    """巡检告警列表带 with_warning=1 时返回全业务域工单摘要，可按 domain 调 warning API。"""
    status, payload = live.get(f"{API}/alarms?with_warning=1&page_size=200")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    rows = payload["data"]
    assert rows
    assert all(isinstance(a.get("warningTicket"), dict) for a in rows)
    available = [a for a in rows if a["warningTicket"].get("available")]
    assert available, "巡检告警应关联到可操作预警工单"
    domains = {a["warningTicket"].get("domain") for a in available}
    assert domains <= {"paint", "tightening", "supplier", "rectify"}
    assert {"tightening", "supplier", "rectify"} <= domains, domains
    for row in rows:
        wt = row["warningTicket"]
        if wt.get("available"):
            assert wt.get("ticketNo")
            assert wt.get("domain") in {"paint", "tightening", "supplier", "rectify"}
            assert isinstance(wt.get("actions"), dict)
            assert isinstance(wt.get("disabledReasons"), dict)
            assert isinstance(wt.get("notificationSummary"), dict)
        else:
            assert wt.get("reason")
    tight = [a for a in rows if a.get("kind") == "tightening_spc"]
    if tight:
        assert all(a["warningTicket"].get("available") is True for a in tight)
        assert all(a["warningTicket"].get("domain") == "tightening" for a in tight)


def test_stats_matches_list_total(live) -> None:
    status, payload = live.get(f"{API}/stats")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    stats = payload["data"]

    status, page = live.get(f"{API}/alarms?page_size=1")
    assert status == 200, page
    assert stats["total"] == page["meta"]["total"], "统计与列表总数必须一致"
    assert stats["pending"] == stats["byStatus"]["待处理"]


def test_alarm_detail_roundtrip(live) -> None:
    status, page = live.get(f"{API}/alarms?page_size=1")
    assert status == 200 and page["data"], page
    alarm_id = page["data"][0]["id"]
    status, payload = live.get(f"{API}/alarms/{alarm_id}")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    assert payload["data"]["id"] == alarm_id
    # 弹窗三连（trace 允许 null，但键必须在）
    assert isinstance(payload["data"]["rootCause"], dict)
    assert "trace" in payload["data"] and "action" in payload["data"]


# ============================================================
# 2) 错误分支：404 / 400
# ============================================================
def test_alarm_detail_unknown_is_404(live) -> None:
    status, payload = live.get(f"{API}/alarms/ALM-NOPE-000000")
    assert status == 404, payload
    assert_envelope(payload, ok=False)
    assert payload["code"] == 40401
    assert payload["error"]["symbol"] == "NOT_FOUND"


def test_patch_unknown_plan_is_404(live) -> None:
    status, payload = live.patch(f"{API}/plans/INS-NOT-EXIST?enabled=0")
    assert status == 404, payload
    assert payload["code"] == 40401


def test_patch_bad_cron_is_400(live) -> None:
    status, payload = live.patch(f"{API}/plans/INS-SPC-5M?cron=%2A%2F5+%2A+%2A")
    assert status == 400, payload
    assert_envelope(payload, ok=False)
    assert payload["code"] == 40001, payload


@pytest.mark.parametrize(
    "cron",
    [
        "/5 * * * *",     # 少写 *，段数对但解析不了
        "x y z w v",      # 段数对，全是垃圾
        "60 * * * *",     # 分钟越界
        "1-70 * * * *",   # 区间越界
        "0 0 * *",        # 4 段
        "0 0 * * * *",    # 6 段
    ],
)
def test_patch_unparsable_cron_is_rejected_and_not_persisted(live, cron: str) -> None:
    """**本轮回归发现的真缺陷**：以前只看"是不是 5 段"，``x y z w v`` 能存进库。

    存进去的代价不是"这条不跑"——``scheduler.reload_jobs()`` 会整轮抛
    ``ValueError``，所有计划的排期对账一起停摆，而接口照样 200 ok。
    所以这里同时钉两件事：① 返回 400；② **库里没被写脏**。
    """
    status, before = live.get(f"{API}/plans")
    assert status == 200
    old = next(p for p in before["data"] if p["taskId"] == "INS-SUP-DAY")["cron"]

    status, payload = live.patch(f"{API}/plans/INS-SUP-DAY?cron={quote(cron, safe='')}")
    assert status == 400, f"cron={cron!r} 竟然被接受了：{payload}"
    assert payload["code"] == 40001

    status, after = live.get(f"{API}/plans")
    assert status == 200
    now_cron = next(p for p in after["data"] if p["taskId"] == "INS-SUP-DAY")["cron"]
    assert now_cron == old, f"坏 cron 落库了：{old!r} → {now_cron!r}"


def test_patch_enable_toggles_scheduler_job(live) -> None:
    """停用计划必须**立刻**从调度器摘掉，重新启用必须装回来。

    这是"例行化"与"一次性"的分界线：如果 PATCH 只改数据库不动调度器，
    用户以为关掉了、其实还在跑（或者反过来），比不做还糟。
    """
    try:
        status, payload = live.patch(f"{API}/plans/INS-SUP-DAY?enabled=0")
        assert status == 200, payload
        assert payload["data"]["enabled"] is False

        status, sched = live.get(f"{API}/scheduler")
        assert status == 200
        ids = {j["taskId"] for j in sched["data"]["jobs"]}
        assert "INS-SUP-DAY" not in ids, f"停用后调度器里还有它：{sorted(ids)}"

        status, payload = live.patch(f"{API}/plans/INS-SUP-DAY?enabled=1")
        assert status == 200, payload
        assert payload["data"]["enabled"] is True

        status, sched = live.get(f"{API}/scheduler")
        ids = {j["taskId"] for j in sched["data"]["jobs"]}
        if sched["data"]["running"]:
            assert "INS-SUP-DAY" in ids, f"重新启用后调度器没装回来：{sorted(ids)}"
    finally:
        # 无论如何都要恢复成启用状态（曾经因为这里没兜住，把计划留在了关闭态）
        live.patch(f"{API}/plans/INS-SUP-DAY?enabled=1")


def test_patch_cron_updates_jobs_next_fire(live) -> None:
    """改 cron 后调度器的下次触发时间必须跟着变（不是 60 秒后才生效）。"""
    status, before = live.get(f"{API}/scheduler")
    if not before["data"]["running"]:
        pytest.skip("调度器未启用（JAC_INSPECT_ENABLED=0 等）")
    old = {j["taskId"]: j["nextRunAt"] for j in before["data"]["jobs"]}.get("INS-SUP-DAY")

    try:
        status, _ = live.patch(f"{API}/plans/INS-SUP-DAY?cron=0+3+*+*+*")
        assert status == 200
        status, after = live.get(f"{API}/scheduler")
        got = {j["taskId"]: j["nextRunAt"] for j in after["data"]["jobs"]}.get("INS-SUP-DAY")
        assert got and got != old, f"cron 改了，下次触发时间没变：{old} → {got}"
        assert got[11:16] == "03:00", got
    finally:
        live.patch(f"{API}/plans/INS-SUP-DAY?cron=45+7+*+*+*")


def test_patch_bad_params_json_is_400(live) -> None:
    status, payload = live.patch(f"{API}/plans/INS-SPC-5M?params=%7Bnot-json")
    assert status == 400, payload
    assert payload["code"] == 40001


def test_patch_params_must_be_object(live) -> None:
    status, payload = live.patch(f"{API}/plans/INS-SPC-5M?params=%5B1%2C2%5D")
    assert status == 400, payload
    assert payload["code"] == 40001


@pytest.mark.parametrize(
    "path,query",
    [
        (f"{API}/alarms", "page=0"),        # ge=1
        (f"{API}/alarms", "page_size=0"),   # ge=1
        (f"{API}/runs", "page=0"),
        (f"{API}/runs", "page_size=0"),
        (f"{API}/alarms", "page_size=abc"),  # 非整数
        (f"{API}/alarms", "kind=" + "x" * 40),  # 超长枚举（不崩即可）
    ],
)
def test_bad_query_keeps_envelope(live, path: str, query: str) -> None:
    """参数校验失败必须是 400 + 完整失败包络，不能是裸 422/500。

    （本项目 ``http.js`` 只认 ``code/data/error`` 三件套，裸 422 会让前端
    直接白屏，所以这条要在路由层钉住。）
    """
    status, payload = live.get(f"{path}?{query}")
    if status == 200:
        # 超长枚举这类只是"查不到"，不算错误分支
        assert isinstance(payload, dict) and payload.get("code") == 0
        return
    assert status in (400, 422), payload
    assert_envelope(payload, ok=False)


def test_page_size_upper_bound_is_200(live) -> None:
    """HTTP 层 page_size 上限是 200（``le=200``），超了就是参数错误。

    注意分工：**HTTP 层直接拒绝**（≥201 → 400/40001），**服务层负责钳位**
    （``services.inspect.list_alarms(page_size=10**6)`` → 500）。两层各自守住
    自己的边界，前端正常翻页永远不会触到。

    之所以不让 HTTP 层也静默钳位：静默钳位会让调用方（脚本/导出）误以为
    拿到了全量数据。
    """
    status, payload = live.get(f"{API}/alarms?page_size=200")
    assert status == 200, payload
    assert payload["meta"]["page_size"] == 200

    for bad in ("201", "500", "1000000"):
        status, payload = live.get(f"{API}/alarms?page_size={bad}")
        assert status == 400, f"page_size={bad} → {status} {payload}"
        assert payload["code"] == 40001
        assert_envelope(payload, ok=False)


def test_run_all_unknown_kind_returns_empty(live) -> None:
    """指定一个不存在的类型 → 空执行（不是 500，也不能误跑全部）。"""
    status, payload = live.post(f"{API}/run-all?kinds=NoSuchKind")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    assert payload["data"]["total"] == 0


def test_run_unknown_plan_is_404(live) -> None:
    status, payload = live.post(f"{API}/plans/INS-NOT-EXIST/run")
    assert status == 404, payload
    assert payload["code"] == 40401


# ============================================================
# 3) 写接口：闭环（临时告警）
# ============================================================
def test_ack_via_http_visible_in_list(live, tmp_alarm: str) -> None:
    status, payload = live.post(
        f"{API}/alarms/{tmp_alarm}/ack?operator=%E5%BC%A0%E4%B8%89&note=%E5%B7%B2%E7%A1%AE%E8%AE%A4"
    )
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    assert payload["data"]["status"] == "已确认"
    assert payload["data"]["ackBy"] == "张三"

    # 列表里同一条必须已经变成"已确认"（读路径没有缓存挡着）
    status, page = live.get(f"{API}/alarms?keyword={tmp_alarm}&page_size=5")
    assert status == 200, page
    hit = [a for a in page["data"] if a["id"] == tmp_alarm]
    assert hit, f"按告警号 {tmp_alarm} 搜不到自己（keyword 应覆盖 alarm_id / rw_no）"
    assert hit[0]["status"] == "已确认"


def test_mute_via_http(live, tmp_alarm: str) -> None:
    status, payload = live.post(f"{API}/alarms/{tmp_alarm}/mute?operator=%E5%BC%A0%E4%B8%89&minutes=30")
    assert status == 200, payload
    assert payload["data"]["status"] == "已静默"
    assert payload["data"]["muted"] is True
    assert payload["data"]["muteUntil"]


def test_mute_minutes_out_of_range_is_400(live, tmp_alarm: str) -> None:
    for bad in ("0", "43201", "abc"):
        status, payload = live.post(f"{API}/alarms/{tmp_alarm}/mute?minutes={bad}")
        assert status in (400, 422), f"minutes={bad} → {status} {payload}"
        assert_envelope(payload, ok=False)


def test_close_via_http(live, tmp_alarm: str) -> None:
    status, payload = live.post(f"{API}/alarms/{tmp_alarm}/close?operator=%E6%9D%8E%E5%9B%9B&note=%E5%B7%B2%E5%A4%84%E7%90%86")
    assert status == 200, payload
    assert payload["data"]["status"] == "已闭环"
    assert payload["data"]["closedAt"]


def test_dispatch_via_http_reaches_rectify(live, tmp_alarm: str) -> None:
    """派单必须同时满足：告警置"已派单" + 整改中心能看到这张工单。"""
    status, payload = live.post(
        f"{API}/alarms/{tmp_alarm}/dispatch"
        "?operator=%E6%9D%8E%E5%9B%9B&dept=%E8%B4%A8%E9%87%8F%E9%83%A8"
        "&person=%E7%8E%8B%E4%BA%94&measure=%E6%9B%B4%E6%8D%A2%E6%B8%A9%E6%8E%A7%E6%A8%A1%E5%9D%97"
    )
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    d = payload["data"]
    rw = d["rwNo"]
    assert rw.startswith("RW-INS-"), rw
    assert d["alarm"]["status"] == "已派单"
    assert d["alarm"]["rw"] == rw

    status, listing = live.get("/api/v1/rectify/list?page_size=200")
    assert status == 200, listing
    rows = listing["data"]
    assert any(r.get("rw") == rw for r in rows), (
        f"派出的工单 {rw} 没出现在 /rectify/list（整改中心看不到巡检派的单）"
    )


def test_dispatch_then_close_keeps_rw(live, tmp_alarm: str) -> None:
    status, payload = live.post(f"{API}/alarms/{tmp_alarm}/dispatch?dept=%E8%AE%BE%E5%A4%87%E9%83%A8")
    assert status == 200, payload
    rw = payload["data"]["rwNo"]
    status, closed = live.post(f"{API}/alarms/{tmp_alarm}/close?note=%E9%AA%8C%E8%AF%81%E5%AE%8C%E6%88%90")
    assert status == 200, closed
    assert closed["data"]["status"] == "已闭环"
    assert closed["data"]["rw"] == rw, "闭环后不能丢掉关联工单号"
    assert closed["data"]["action"]["closed"] is True

    # 用户报障场景：拿着工单号回巡检页搜，必须能找回这条告警
    status, page = live.get(f"{API}/alarms?keyword={rw}&page_size=5")
    assert status == 200, page
    assert any(a["id"] == tmp_alarm for a in page["data"]), (
        f"按派单号 {rw} 搜不到告警——「按工单查巡检」走不通"
    )


def test_closed_loop_on_unknown_alarm_is_404(live) -> None:
    for path in ("ack", "mute", "close", "dispatch"):
        status, payload = live.post(f"{API}/alarms/ALM-NOPE-000000/{path}")
        assert status == 404, f"{path} → {status} {payload}"
        assert payload["code"] == 40401


# ============================================================
# 4) 执行：真的会写批次
# ============================================================
def test_run_plan_writes_a_run_row(live) -> None:
    status, before = live.get(f"{API}/runs?page_size=1")
    assert status == 200
    total_before = before["meta"]["total"]

    status, payload = live.post(f"{API}/plans/INS-SPC-5M/run")
    assert status == 200, payload
    assert_envelope(payload, ok=True)
    assert payload["data"]["status"] in ("ok", "skipped"), payload["data"]

    status, after = live.get(f"{API}/runs?page_size=1")
    assert after["meta"]["total"] >= total_before
    if payload["data"]["status"] == "ok":
        assert after["meta"]["total"] == total_before + 1, "跑了一次却没有新增批次"


def test_run_all_reports_counts(live) -> None:
    status, payload = live.post(f"{API}/run-all?kinds=equipment")
    assert status == 200, payload
    d = payload["data"]
    assert {"tasks", "total", "ok", "failed", "newHits"} <= set(d)
    assert d["total"] == len(d["tasks"]) >= 1
    assert d["ok"] + d["failed"] <= d["total"]


# ============================================================
# 5) OpenAPI 登记
# ============================================================
def test_openapi_registers_all_inspect_endpoints(openapi) -> None:
    paths = openapi.get("paths") or {}
    missing = [
        (method, path) for method, path in ENDPOINTS
        if method.lower() not in {m.lower() for m in (paths.get(path) or {})}
    ]
    assert not missing, f"OpenAPI 未登记：{missing}"


def test_health_reports_no_missing_required(live) -> None:
    """/health 的必备端点自查不能被本轮改动破坏。"""
    status, payload = live.get("/health")
    assert status == 200
    api = (payload.get("checks") or {}).get("api_v1") or {}
    assert api.get("missing") == [], api
