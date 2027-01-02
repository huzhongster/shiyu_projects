# -*- coding: utf-8 -*-
"""tests/test_rectify_alarm_writes.py —— 写链路回归（整改工单 + 报警双池）。

覆盖本轮补齐的四块后端缺口：

1. ``POST/PATCH /rectify`` 系列不再返回 501，能真正建单 → 分派 → 反馈 → 验证 → 闭环
2. 只读的 ``mes_rectify_order`` 一旦被写，会被**同号覆盖**进 ``jac_rectify_ticket``
3. 历史报警（``ALM-S*`` / ``ALM-B*``）是推导出来的只读行，确认/派单前会先
   ``adopt_alarm`` 收养成实例，否则等于往空气里写
4. ``/alarm/list|stats`` 的 ``pool`` 过滤：``mes`` / ``inspect`` / ``all`` 三个口径

**自清洁**：所有用例都只造带 ``TEST`` 前缀或随机后缀的数据，结束删干净
（``--keep`` 那种开关这里不需要：删的都是自己造的行）。库不可达 → 整文件 skip。
"""
from __future__ import annotations

import uuid
from urllib.parse import quote

import pytest

from core.api_errors import ApiError, ErrorCode
from services import alarm as A
from services import inspect as I
from services import rectify as R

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


@pytest.fixture()
def built(dao):
    """登记测试期间造出来的行，结束时统一删除（含事件/工单/报警实例）。

    用法::

        rw = built("rw", R.create(problem_desc="…")["rw"])
        built("alarm", "ALM-S1")
    """
    made: dict[str, list[str]] = {"rw": [], "alarm": []}

    def register(kind: str, key: str) -> str:
        made[kind].append(key)
        return key

    yield register

    for rw_no in made["rw"]:
        kb_doc = dao.scalar(
            "SELECT kb_doc_id FROM jac_rectify_ticket WHERE rw_no = %s", [rw_no], None,
        )
        dao.execute("DELETE FROM jac_rectify_event WHERE rw_no = %s", [rw_no])
        dao.execute("DELETE FROM jac_rectify_ticket WHERE rw_no = %s", [rw_no])
        if kb_doc:
            try:
                from services import kb_service  # noqa: PLC0415
                kb_service.delete_document(str(kb_doc))
            except Exception:  # noqa: BLE001
                pass
    for alarm_id in made["alarm"]:
        rw_no = dao.scalar(
            "SELECT rw_no FROM jac_alarm_event WHERE alarm_id = %s", [alarm_id], None,
        )
        if rw_no:
            dao.execute("DELETE FROM jac_rectify_event WHERE rw_no = %s", [rw_no])
            dao.execute("DELETE FROM jac_rectify_ticket WHERE rw_no = %s", [rw_no])
        dao.execute("DELETE FROM jac_alarm_event WHERE alarm_id = %s", [alarm_id])
    from core.cache import clear_all  # noqa: PLC0415

    clear_all()


@pytest.fixture()
def legacy_alarm(dao, built):
    """一条**只存在于报警中心推导数据里**的历史报警。

    优先挑当前实例表里还没有的单号；都被收养过时跳过 —— 否则"确认前会收养"
    这条断言就永远恒真，测不出东西。
    """
    taken = {
        str(r.get("alarm_id"))
        for r in dao.query("SELECT alarm_id FROM jac_alarm_event", limit=1000)
    }
    items, _ = A.listing(pool="mes", days=0, page=1, page_size=200)
    for item in items:
        alarm_id = str(item.get("id") or "")
        if alarm_id and alarm_id not in taken:
            return built("alarm", alarm_id)
    pytest.skip("历史报警都已收养进实例表，构造不出'未收养'场景")


# ============================================================
# 1. 整改工单：建单 → 状态流转 → 验证 → 闭环
# ============================================================
def test_create_returns_writable_ticket(dao, built):
    """建单落到 ``jac_rectify_ticket``，编号是 RW<n>，初始状态由责任人决定。"""
    data = R.create(
        source="缺陷",
        problem_desc=f"回归用例建单 {uuid.uuid4().hex[:6]}",
        resp_dept="质量部",
        operator="回归",
    )
    rw_no = built("rw", data["rw"])
    assert rw_no and rw_no.startswith("RW")
    assert data["status"] == "待处理", "没责任人就该停在待处理"
    assert data["events"], "建单必须留一条时间线"
    assert data["events"][0]["action"] == "created"

    # 有责任人的建单直接进"进行中"
    other = built("rw", R.create(
        problem_desc=f"回归用例建单（带责任人）{uuid.uuid4().hex[:6]}",
        resp_person="李工", operator="回归",
    )["rw"])
    assert R.detail(other)["status"] == "进行中"


def test_full_lifecycle(dao, built):
    """分派 → 反馈 → 验证 → 闭环，状态与字段逐步推进。"""
    rw_no = built("rw", R.create(
        problem_desc=f"生命周期用例 {uuid.uuid4().hex[:6]}", operator="回归",
    )["rw"])

    R.update(rw_no, resp_dept="焊装车间", resp_person="张工", operator="回归")
    hit = R.detail(rw_no)
    assert hit["dept"] == "焊装车间" and hit["person"] == "张工"
    assert hit["status"] == "进行中", "分派后应有责任人 → 进行中"

    R.feedback(rw_no, measure="调整夹具定位销", actual_finish="2026-11-15",
               operator="张工")
    hit = R.detail(rw_no)
    assert hit["measure"] == "调整夹具定位销"
    assert hit["actual"], "反馈必须写 actual_finish（前端对空值显示字面量 N 斜线）"

    verdict = R.verify(rw_no, result="通过", metric="膜厚", before=41.0, after=46.0,
                       operator="质量部")
    assert verdict["passed"] is True
    assert verdict["verify"], "验证结论要落到 verify_result"

    closed = R.close(rw_no, actual_finish="2026-11-15", feedback_kb="是",
                     operator="质量部")
    assert closed["status"] == "已闭环"
    assert closed["kb"] == "是"
    actions = [e["action"] for e in closed["events"]]
    assert actions[0] == "closed", "时间线最新一条在最前"
    assert {"created", "assigned", "feedback", "verified", "closed"} <= set(actions)


def test_verify_passed_is_calculated(dao, built):
    """``passed`` 只能由数据算出来：指标退步 / 结论不通过 都不算通过。"""
    rw_no = built("rw", R.create(problem_desc="验证口径用例", operator="回归")["rw"])

    assert R.verify(rw_no, result="不通过", operator="回归")["passed"] is False
    # 结论写"通过"但数字退步 → 以数字为准
    assert R.verify(
        rw_no, result="通过", metric="膜厚", before=50.0, after=41.0, operator="回归",
    )["passed"] is False
    # 没给数字时以结论为准
    assert R.verify(rw_no, result="通过", operator="回归")["passed"] is True


def test_create_and_update_validation(dao, built):
    """空描述 / 未知来源 / 未知状态 → 400；已闭环回退 → 409。"""
    with pytest.raises(ApiError) as exc:
        R.create(problem_desc="   ")
    assert exc.value.code == ErrorCode.BAD_PARAM

    with pytest.raises(ApiError) as exc:
        R.create(source="不存在的来源", problem_desc="x")
    assert exc.value.code == ErrorCode.BAD_PARAM

    rw_no = built("rw", R.create(problem_desc="状态校验用例", operator="回归")["rw"])
    with pytest.raises(ApiError) as exc:
        R.update(rw_no, status="已挂起")
    assert exc.value.code == ErrorCode.BAD_PARAM, "状态词表只有 待处理/进行中/已闭环"

    R.close(rw_no, operator="回归")
    with pytest.raises(ApiError) as exc:
        R.update(rw_no, status="进行中")
    assert exc.value.code == ErrorCode.CONFLICT, "终态不允许回退"

    with pytest.raises(ApiError) as exc:
        R.feedback(rw_no, measure="再改一次")
    assert exc.value.code == ErrorCode.CONFLICT, "已闭环的工单不能再反馈"


def test_unknown_ticket_is_404(dao):
    with pytest.raises(ApiError) as exc:
        R.detail("RW-DOES-NOT-EXIST")
    assert exc.value.code == ErrorCode.NOT_FOUND


# ============================================================
# 2. 只读 MES 工单的"同号覆盖"
# ============================================================
def test_mes_ticket_is_overlaid_not_mutated(dao, built):
    """写 MES 工单 = 复制一份到归档库；``mes_rectify_order`` 本身一个字节不动。"""
    try:
        import jac_db  # noqa: PLC0415

        mes_rows = jac_db.query(
            "SELECT rw_no, problem_desc, status FROM mes_rectify_order "
            "ORDER BY rw_no LIMIT 50",
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MES 库不可达：{type(exc).__name__}: {exc}")
    archived = {
        str(r.get("rw_no"))
        for r in dao.query("SELECT rw_no FROM jac_rectify_ticket", limit=500)
    }
    target = next((r for r in mes_rows if str(r.get("rw_no")) not in archived), None)
    if target is None:
        pytest.skip("MES 工单都已被归档覆盖，构造不出覆盖场景")
    rw_no = str(target["rw_no"])
    before_desc = str(target["problem_desc"])
    built("rw", rw_no)

    R.update(rw_no, measure="覆盖测试措施", operator="回归")
    row = jac_db.query_one(
        "SELECT problem_desc, measure FROM mes_rectify_order WHERE rw_no = %s", [rw_no],
    )
    assert row["problem_desc"] == before_desc, "MES 库只读，不能被写"
    assert R.detail(rw_no)["measure"] == "覆盖测试措施", "读路径应优先归档行"


def test_close_mes_ticket_reads_date_columns(dao, built):
    """闭环一张**只有 MES 侧**的工单不能 500。

    回归缺陷：归档行是从 MySQL 直读的，``plan_finish`` / ``actual_finish`` 是
    ``datetime.date`` 对象；``close()`` 里 ``_text(row["actual_finish"])`` 会抛
    ``AttributeError: 'datetime.datetime' object has no attribute 'strip'`` →
    冒烟用例 ``POST /rectify/{rw_no}/close`` 直接 500。
    """
    try:
        import jac_db  # noqa: PLC0415

        mes_rows = jac_db.query(
            "SELECT rw_no, status, plan_finish, actual_finish FROM mes_rectify_order "
            "ORDER BY rw_no LIMIT 50",
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MES 库不可达：{type(exc).__name__}: {exc}")
    archived = {
        str(r.get("rw_no"))
        for r in dao.query("SELECT rw_no FROM jac_rectify_ticket", limit=500)
    }
    target = next(
        (
            r
            for r in mes_rows
            if str(r.get("rw_no")) not in archived
            and str(r.get("status")) in ("待处理", "进行中")
        ),
        None,
    )
    if target is None:
        pytest.skip("没有可闭环的未归档 MES 工单，构造不出场景")
    rw_no = str(target["rw_no"])
    plan = target.get("plan_finish")
    built("rw", rw_no)

    res = R.close(rw_no, feedback_kb="否", operator="回归")
    assert res["status"] == "已闭环"
    assert res["closed"] is True
    assert res["kb"] == "否"
    # 未显式传 actual_finish 时要沿用 MES 那一行的原始日期，而不是被清零/改成今天
    if target.get("actual_finish"):
        assert res["actual"] == str(target["actual_finish"])[:10], "应沿用 MES 的完成日期"
    else:
        assert len(res["actual"]) == 10, "没有原值时才回落到今天（YYYY-MM-DD）"
    if plan:
        assert res["plan"] == str(plan)[:10], "计划完成日期也要正常透出（不能因类型报错丢失）"
    # MES 库依然只读
    still = jac_db.query_one(
        "SELECT status FROM mes_rectify_order WHERE rw_no = %s", [rw_no],
    )
    assert str(still["status"]) == str(target["status"]), "MES 行不能被改动"


# ============================================================
# 3. 历史报警收养
# ============================================================
def test_adopt_legacy_alarm_is_idempotent(dao, legacy_alarm):
    """收养一次落一行；再收养同一个单号返回同一行，不重复插。"""
    source = A.detail(legacy_alarm)
    first = I.adopt_alarm(source, operator="回归")
    assert first["id"] == legacy_alarm
    assert first["status"] == I.STATUS_NEW, "收养只是建实例，不改处置状态"

    second = I.adopt_alarm(source, operator="回归")
    assert second["id"] == legacy_alarm
    n = dao.scalar(
        "SELECT COUNT(*) FROM jac_alarm_event WHERE alarm_id = %s", [legacy_alarm], 0,
    )
    assert int(n) == 1, "幂等：不能插出第二行"


def test_adopt_requires_id(dao):
    with pytest.raises(ApiError) as exc:
        I.adopt_alarm({"title": "没有单号的报警"}, operator="回归")
    assert exc.value.code == ErrorCode.BAD_PARAM


def test_legacy_alarm_ack_writes_instance(dao, legacy_alarm):
    """确认历史报警前必须先收养，否则无处可写。"""
    I.adopt_alarm(A.detail(legacy_alarm), operator="回归")
    I.ack_alarm(legacy_alarm, operator="回归", note="已知问题，持续观察")
    row = dao.query_one(
        "SELECT status, ack_by, ack_note FROM jac_alarm_event WHERE alarm_id = %s",
        [legacy_alarm],
    )
    assert row["status"] == I.STATUS_ACKED
    assert row["ack_by"] == "回归"
    assert row["ack_note"] == "已知问题，持续观察"


def test_legacy_alarm_dispatch_creates_ticket(dao, legacy_alarm, built):
    """派单会生成 ``RW-INS-*`` 工单并把报警推到"已派单"。"""
    I.adopt_alarm(A.detail(legacy_alarm), operator="回归")
    data = I.dispatch_alarm(
        legacy_alarm, operator="回归", dept="焊装车间", person="张工",
        measure="先复检 50 件",
    )
    rw_no = str(data.get("rwNo") or data.get("rw") or "")
    assert rw_no.startswith("RW-INS-"), rw_no
    built("rw", rw_no)
    hit = R.detail(rw_no)
    assert hit["dept"] == "焊装车间" and hit["measure"] == "先复检 50 件"
    assert I.get_alarm(legacy_alarm)["status"] == I.STATUS_DISPATCHED


# ============================================================
# 4. 双池合并与 pool 过滤
# ============================================================
def test_pool_partitions_add_up():
    """``all`` 是 ``mes`` 与 ``inspect`` 的合并：既不丢也不重复计数以外地虚增。"""
    def total(pool: str) -> int:
        return A.listing(pool=pool, days=0, page=1, page_size=1)[1]

    mes, insp, all_ = total("mes"), total("inspect"), total("all")
    assert all_ >= mes and all_ >= insp
    assert all_ <= mes + insp, "同一单号合并后只出一条，不可能超过两池之和"


def test_pool_rows_are_tagged():
    """每行的 ``pool`` 标签必须和它出现的池一致（前端按此分栏）。"""
    for pool in ("mes", "inspect"):
        items, _ = A.listing(pool=pool, days=0, page=1, page_size=50)
        assert items, f"{pool} 池不该是空的（演示数据一定有）"
        for item in items:
            tags = str(item.get("pool") or "").split("+")
            assert pool in tags, f"{item.get('id')} 出现在 {pool} 池却标成 {tags}"


def test_stats_matches_listing():
    """统计口径与列表口径必须一致（同窗口、同 pool）。"""
    for pool in ("mes", "inspect", "all"):
        _, total = A.listing(pool=pool, days=0, page=1, page_size=1)
        stats = A.stats(pool=pool, days=0)
        counted = sum((stats.get("levels") or {}).values())
        assert counted == total, f"{pool}: stats 合计 {counted} ≠ 列表 {total}"
        assert stats["window"]["pool"] == pool


def test_kind_filter_keeps_runtime_inspect_rows_only():
    """报警中心页面用 pool=inspect&kind=inspect 只取巡检实例，排除历史剧本/事件。"""
    import re

    items, total = A.listing(pool="inspect", kind="inspect", days=0, page=1, page_size=200)
    assert total == len(items)
    assert all(item.get("kind") == "inspect" for item in items)
    assert not any(item.get("id") in A.STORY_IDS for item in items)
    assert all(not re.match(r"^ALM-(?:S\d|B\d)", str(item.get("id") or "")) for item in items)

    stats = A.stats(pool="inspect", kind="inspect", days=0)
    assert stats["total"] == total
    assert sum((stats.get("levels") or {}).values()) == total
    assert stats["window"]["kind"] == "inspect"
    assert stats["story"] == 0 and stats["event"] == 0

    story_items, _ = A.listing(pool="mes", kind="story", days=0, page=1, page_size=100)
    assert story_items and all(x.get("kind") == "story" for x in story_items)


def test_inspect_kind_filter_keeps_only_paint_alarms():
    """报警中心页面按涂装 5 类过滤，排除车门拧紧/供应商/整改等业务告警。"""
    paint = "spc,cpk,equipment,ts_limit,ts_anomaly"
    items, total = A.listing(
        pool="inspect", kind="inspect", inspect_kind=paint,
        days=0, page=1, page_size=200,
    )
    assert total == len(items)
    kinds = {str(x.get("inspectKind") or "") for x in items}
    assert kinds == {"cpk", "equipment", "ts_anomaly", "ts_limit"} or kinds <= {
        "spc", "cpk", "equipment", "ts_limit", "ts_anomaly",
    }
    assert "tightening_spc" not in kinds
    assert "supplier" not in kinds and "supplier_spc" not in kinds and "rectify" not in kinds

    stats = A.stats(pool="inspect", kind="inspect", inspect_kind=paint, days=0)
    assert stats["total"] == total
    assert stats["window"]["inspectKind"] == paint

    all_inspect, _ = A.listing(pool="inspect", kind="inspect", days=0, page=1, page_size=200)
    assert total < len(all_inspect)


def test_alarm_warning_ticket_summaries():
    """报警中心列表可批量拿到每个涂装告警对应的工单摘要、能力标志与通知摘要。"""
    from services import warning as W

    paint = "spc,cpk,equipment,ts_limit,ts_anomaly"
    items, _ = A.listing(pool="inspect", kind="inspect", inspect_kind=paint, days=0, page=1, page_size=200)
    actor = {
        "uid": "u-regression", "name": "回归测试",
        "role": "quality",
        "permissions": ["warning:confirm", "warning:dispatch", "warning:close",
                        "warning:reopen", "warning:silence"],
    }
    summaries = W.ticket_summaries_for_alarms([str(x.get("id") or "") for x in items], actor=actor)
    assert len(summaries) == len(items)
    available = [v for v in summaries.values() if v.get("available")]
    unavailable = [v for v in summaries.values() if not v.get("available")]
    assert available, "涂装告警应关联到可见预警工单"
    for view in available:
        assert view["ticketNo"]
        assert view["status"] in ("待处理", "处理中", "已派单", "已闭环")
        assert isinstance(view["actions"], dict)
        assert isinstance(view["disabledReasons"], dict)
        assert isinstance(view["notificationSummary"], dict)
    for view in unavailable:
        assert view.get("reason")
    assert any(view["actions"].get("confirm") for view in available)


def test_inspect_alarm_rows_feed_the_centre():
    """巡检实例池的每一行都能被报警中心读到（``all_alarm_rows`` 是关键桥）。"""
    rows = I.all_alarm_rows(limit=200)
    if not rows:
        pytest.skip("实例池是空的（巡检还没跑过）")
    ids = {str(r.get("id")) for r in rows}
    merged = {str(x.get("id")) for x in A.all_alarms()}
    missing = ids - merged
    assert not missing, f"这些实例没进报警中心：{sorted(missing)[:5]}"


# ============================================================
# 5. HTTP 层：路由真的接上了（不是只在服务层能跑）
# ============================================================
def _q(**params: str) -> str:
    """把查询串拼成百分号编码形式 —— 中文直接进 URL 会被 http.client 拒。"""
    return "&".join(f"{k}={quote(str(v))}" for k, v in params.items())


def test_pool_filters_over_http(live):
    def total(pool: str) -> int:
        status, payload = live.get(f"/api/v1/alarm/list?pool={pool}&page_size=1")
        assert status == 200 and payload["code"] == 0, payload
        return int(payload["meta"]["total"])

    mes, insp, all_ = total("mes"), total("inspect"), total("all")
    assert all_ >= mes and all_ >= insp
    assert all_ <= mes + insp

    status, payload = live.get("/api/v1/alarm/stats?pool=inspect")
    assert status == 200 and payload["code"] == 0, payload
    assert payload["data"]["window"]["pool"] == "inspect"

    status, payload = live.get("/api/v1/alarm/list?pool=inspect&kind=inspect&page_size=200")
    assert status == 200 and payload["code"] == 0, payload
    rows = payload["data"]
    assert all(x.get("kind") == "inspect" for x in rows)
    assert not any(x.get("id") in A.STORY_IDS for x in rows)
    assert all(not __import__("re").match(r"^ALM-(?:S\d|B\d)", str(x.get("id") or "")) for x in rows)
    status, payload = live.get("/api/v1/alarm/stats?pool=inspect&kind=inspect")
    assert status == 200 and payload["code"] == 0, payload
    assert payload["data"]["window"]["kind"] == "inspect"

    status, payload = live.get(
        "/api/v1/alarm/list?pool=inspect&kind=inspect"
        "&inspect_kind=spc,cpk,equipment,ts_limit,ts_anomaly&days=0&page_size=200"
    )
    assert status == 200 and payload["code"] == 0, payload
    paint_rows = payload["data"]
    assert all(x.get("inspectKind") in {"spc", "cpk", "equipment", "ts_limit", "ts_anomaly"} for x in paint_rows)
    assert not any(x.get("inspectKind") == "tightening_spc" for x in paint_rows)


def test_ack_endpoint_adopts_legacy(live, dao, legacy_alarm):
    """``POST /alarm/{id}/ack`` 对历史报警先收养再写（不再 501）。"""
    status, payload = live.post(
        f"/api/v1/alarm/{legacy_alarm}/ack?" + _q(operator="回归", note="HTTP用例"),
    )
    assert status == 200 and payload["code"] == 0, payload
    assert payload["data"]["status"] == I.STATUS_ACKED
    row = dao.query_one(
        "SELECT status, ack_by FROM jac_alarm_event WHERE alarm_id = %s", [legacy_alarm],
    )
    assert row["status"] == I.STATUS_ACKED and row["ack_by"] == "回归"


def test_dispatch_endpoint_creates_ticket(live, dao, legacy_alarm, built):
    """``POST /alarm/{id}/dispatch`` 生成整改工单，且能在整改中心查到。"""
    status, payload = live.post(
        f"/api/v1/alarm/{legacy_alarm}/dispatch?"
        + _q(resp_dept="焊装车间", resp_person="张工", measure="HTTP 用例派单"),
    )
    assert status == 200 and payload["code"] == 0, payload
    rw_no = str(payload["data"]["rwNo"])
    built("rw", rw_no)
    status, detail = live.get(f"/api/v1/rectify/{rw_no}")
    assert status == 200 and detail["code"] == 0, detail
    assert detail["data"]["dept"] == "焊装车间"
    assert detail["data"]["source"], "派单工单必须有来源，否则列表过滤会漏"


def test_rectify_write_endpoints(live, dao, built):
    """HTTP 建单 → PATCH 分派 → close 闭环（原来这两个接口都返回 501）。"""
    status, payload = live.post(
        "/api/v1/rectify",
        {"problem_desc": f"HTTP 建单 {uuid.uuid4().hex[:6]}", "operator": "回归"},
    )
    assert status == 200 and payload["code"] == 0, payload
    rw_no = built("rw", payload["data"]["rw"])

    status, payload = live.patch(
        f"/api/v1/rectify/{rw_no}",
        {"resp_dept": "质量部", "resp_person": "李工", "operator": "回归"},
    )
    assert status == 200 and payload["code"] == 0, payload
    assert payload["data"]["status"] == "进行中"

    status, payload = live.post(
        f"/api/v1/rectify/{rw_no}/close", {"operator": "回归"},
    )
    assert status == 200 and payload["code"] == 0, payload
    assert payload["data"]["status"] == "已闭环"

    # 未知单号必须是 404 而不是 500（路由存在但资源不存在）
    status, payload = live.get("/api/v1/rectify/RW-DOES-NOT-EXIST")
    assert status == 404 and payload["code"] == ErrorCode.NOT_FOUND, payload
