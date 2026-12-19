# -*- coding: utf-8 -*-
"""tests/test_inspect_engine.py —— 例行化巡检的**调度内核**（零依赖、零 DB）。

这组用例回答一个问题：**"它真的是例行化的吗？"**

钉住的性质
----------
1. 时间槽对齐（``slot_of``）：同一分钟两次触发必须落到同一个 ``scheduled_at``，
   否则 ``uk_task_slot`` 幂等会失效，每 5 分钟攒一条重复批次。
2. 下次触发时间（``next_run_at``）：写成 5 段 cron 能算出未来时间，写错返回
   ``None`` 而不是抛异常（计划列表页不能被一行脏 cron 拖垮）。
3. 去重指纹（``_fingerprint`` / ``_alarm_id``）：同 ``kind|subject|rule|bucket``
   稳定同值，换时间桶必须换指纹（否则周一的告警会把周五的红灯"续命"）。
4. 调度器闸门（``core.scheduler.is_enabled``）：``JAC_INSPECT_ENABLED=0``、
   ``JAC_ENV=test``、pytest 环境三者任一命中就**不许启动后台线程** ——
   回归测试期间后台写库是本项目踩过的坑。
5. 计划种子文件（``conf/inspect_plans.json``）自洽：类型都注册过、cron 都是
   5 段、``task_id`` 不重复。
6. 状态机常量一致：``AUTO_RESOLVE_KINDS`` 不含 ``spc``（历史判异不会"自愈"）。

真库/真实 HTTP 由 ``tests/test_inspect_store.py`` 与 ``tests/test_inspect_api.py`` 覆盖。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

import pytest

from core import scheduler as sched
from services import inspect as I
from services import inspect_scanners as S

# ============================================================
# 1) 时间槽对齐 —— 幂等的根
# ============================================================
@pytest.mark.parametrize(
    "minute, expect",
    [(0, 0), (1, 0), (4, 0), (5, 5), (9, 5), (10, 10), (58, 55), (59, 55)],
)
def test_slot_of_floors_step_minutes(minute: int, expect: int) -> None:
    """``*/5`` 计划必须把分钟向下取整到 5 的倍数。"""
    at = datetime(2026, 11, 15, 16, minute, 37, 912345)
    got = I.slot_of("*/5 * * * *", at)
    assert got == datetime(2026, 11, 15, 16, expect), got
    assert got.second == 0 and got.microsecond == 0, "秒/微秒必须归零，否则每秒都是新槽"


def test_slot_of_same_minute_is_stable() -> None:
    """同一分钟内的任意两个时刻 → 同一个槽（这就是幂等的全部依据）。"""
    a = I.slot_of("*/5 * * * *", datetime(2026, 11, 15, 16, 7, 0, 1))
    b = I.slot_of("*/5 * * * *", datetime(2026, 11, 15, 16, 9, 59, 999999))
    assert a == b == datetime(2026, 11, 15, 16, 5)


def test_slot_of_next_window_differs() -> None:
    """跨过 5 分钟边界必须是另一个槽 —— 否则相邻两轮会被误判为重复而跳过。"""
    a = I.slot_of("*/5 * * * *", datetime(2026, 11, 15, 16, 4, 59))
    b = I.slot_of("*/5 * * * *", datetime(2026, 11, 15, 16, 5, 0))
    assert a != b


def test_slot_of_fixed_minute_keeps_minute() -> None:
    """``7 * * * *``（每小时第 7 分）不做取整，只抹掉秒。"""
    got = I.slot_of("7 * * * *", datetime(2026, 11, 15, 16, 7, 42, 5))
    assert got == datetime(2026, 11, 15, 16, 7)


@pytest.mark.parametrize("cron", ["", None, "*/5 * *", "not a cron at all", "*/x * * * *"])
def test_slot_of_degrades_gracefully(cron: object) -> None:
    """脏 cron 不能抛异常（否则一次手工改坏配置就整条链路 500）。"""
    at = datetime(2026, 11, 15, 16, 7, 42, 5)
    got = I.slot_of(cron, at)  # type: ignore[arg-type]
    assert got == datetime(2026, 11, 15, 16, 7), got


def test_slot_of_zero_step_is_safe() -> None:
    """``*/0`` 是非法的，但 max(1, 0) 兜底后不能 ZeroDivisionError。

    兜底语义 = 步长 1 = 每分钟一个槽，因此分钟保持原位（只抹秒）。
    """
    at = datetime(2026, 11, 15, 16, 7, 33)
    assert I.slot_of("*/0 * * * *", at) == datetime(2026, 11, 15, 16, 7)


# ============================================================
# 2) 下次触发时间
# ============================================================
def test_next_run_at_returns_future_stamp() -> None:
    after = datetime(2026, 11, 15, 16, 2, 0)
    got = I.next_run_at("*/5 * * * *", after)
    assert got is not None, "装了 apscheduler 时必须算得出下一次"
    assert got == "2026-11-15 16:05:00", got


def test_next_run_at_daily_plan() -> None:
    got = I.next_run_at("30 7 * * *", datetime(2026, 11, 15, 16, 2, 0))
    assert got == "2026-11-16 07:30:00", got


@pytest.mark.parametrize("cron", ["", None, "61 * * * *", "0 0 0 0 0", "garbage"])
def test_next_run_at_bad_cron_returns_none(cron: object) -> None:
    """写错的 cron → ``None``（前端显示"—"），绝不抛。"""
    assert I.next_run_at(cron) is None  # type: ignore[arg-type]


# ============================================================
# 2.1) 写入口的 cron 校验（PATCH 计划）
# ============================================================
@pytest.mark.parametrize(
    "cron",
    ["*/5 * * * *", "7 * * * *", "30 7 * * *", "0 0 1 * *", "*/10 8-18 * * 1-5"],
)
def test_check_cron_accepts_valid(cron: str) -> None:
    assert I.check_cron(cron) == cron.strip()


@pytest.mark.parametrize(
    "cron",
    [
        "/5 * * * *",       # 少写 *，段数对但解析不了
        "x y z w v",        # 段数对，全是垃圾
        "60 * * * *",       # 分钟越界
        "1-70 * * * *",     # 区间越界
        "0 0 * *",          # 只有 4 段
        "0 0 * * * *",      # 6 段（带秒）
        "   ",              # 空白
    ],
)
def test_check_cron_rejects_invalid(cron: str) -> None:
    """**只数段数是不够的**——这是本轮回归发现的真实缺陷。

    这些字符串都是"5 段但 apscheduler 解析不了"。以前能存进库，代价是
    ``scheduler.reload_jobs()`` 整轮抛 ``ValueError``：**所有**计划的排期
    对账一起停摆，而接口仍返回 200 ok。所以写入口必须真解析一次。
    """
    from core.api_errors import ApiError  # noqa: PLC0415

    with pytest.raises(ApiError) as ei:
        I.check_cron(cron)
    assert (ei.value.http_status or 400) == 400, ei.value
    assert ei.value.code == 40001


def test_check_cron_is_what_update_task_uses() -> None:
    """``update_task`` 必须走 ``check_cron``（防止以后又被绕过）。"""
    import inspect as _pyinspect  # noqa: PLC0415

    src = _pyinspect.getsource(I.update_task)
    assert "check_cron" in src, "update_task 必须用 check_cron 校验 cron"


# ============================================================
# 3) 去重指纹
# ============================================================
def _finding(**kw: object) -> dict:
    base = {
        "kind": "spc", "subject": "MQ-03", "rule_code": "R1", "bucket": "2026-11-12T10",
        "level": "红灯", "source": "SPC判异", "title": "t", "detail": "d",
        "metric": "torque", "value": 33.0, "threshold": 30.0, "rule_name": "R1",
        "occurred_at": "2026-11-12 10:55:00", "payload": {},
    }
    base.update(kw)
    return base


def test_fingerprint_is_stable_and_40_hex() -> None:
    f = _finding()
    a, b = I._fingerprint(f), I._fingerprint(dict(f))
    assert a == b, "同一条发现两次指纹必须一致（否则每次巡检都新增一条告警）"
    assert len(a) == 40 and all(c in "0CHANGE_ME789abcdef" for c in a)


@pytest.mark.parametrize(
    "field, value",
    [
        ("kind", "cpk"),
        ("subject", "MQ-04"),
        ("rule_code", "R2"),
        ("bucket", "2026-11-12T11"),
    ],
)
def test_fingerprint_changes_with_identity(field: str, value: str) -> None:
    """指纹四要素任一变化都必须换指纹 —— 换桶=新一轮告警，换点位=另一条故障。"""
    assert I._fingerprint(_finding()) != I._fingerprint(_finding(**{field: value}))


def test_fingerprint_ignores_value_and_detail() -> None:
    """数值/描述变化**不该**换指纹：那是同一个故障的最新观测（走 occur_count）。"""
    a = I._fingerprint(_finding())
    b = I._fingerprint(_finding(value=99.9, detail="值变了", level="判异"))
    assert a == b


def test_alarm_id_embeds_kind() -> None:
    f = _finding()
    fp = I._fingerprint(f)
    aid = I._alarm_id(f, fp)
    assert aid == f"ALM-SPC-{fp[:10]}", aid
    assert len(aid) <= 64, "jac_alarm_event.alarm_id 是 VARCHAR(64)"


# ============================================================
# 4) 调度器闸门
# ============================================================
def test_scheduler_disabled_under_pytest() -> None:
    """**当前进程就是 pytest** —— 后台调度器必须自我关闭。"""
    assert "pytest" in sys.modules
    assert sched.is_enabled() is False


def test_scheduler_env_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_INSPECT_ENABLED", "0")
    assert sched.is_enabled() is False


@pytest.mark.parametrize("value", ["false", "no", "off", "FALSE", " 0 "])
def test_scheduler_env_kill_switch_variants(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_INSPECT_ENABLED", value)
    assert sched.is_enabled() is False


def test_scheduler_test_env_forces_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_INSPECT_ENABLED", "1")
    monkeypatch.setenv("JAC_ENV", "test")
    assert sched.is_enabled() is False


def test_scheduler_enabled_when_no_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """去掉三道闸门后应放行（证明 ``False`` 不是因为别的原因）。"""
    monkeypatch.setenv("JAC_INSPECT_ENABLED", "1")
    monkeypatch.delenv("JAC_ENV", raising=False)
    saved = sys.modules.pop("pytest", None)
    try:
        assert sched.is_enabled() is True
    finally:
        if saved is not None:
            sys.modules["pytest"] = saved


def test_scheduler_start_is_noop_when_disabled() -> None:
    info = sched.start()
    assert info["started"] is False
    assert info["reason"] == "disabled"
    assert sched._scheduler is None, "被闸门拦下时不许留下半启动的调度器实例"


def test_scheduler_status_shape_when_idle() -> None:
    st = sched.status()
    assert set(st) == {"enabled", "running", "timezone", "jobs"}, st
    assert st["running"] is False
    assert st["jobs"] == []
    assert st["timezone"] == "Asia/Shanghai"


def test_scheduler_reload_jobs_without_instance_is_empty() -> None:
    assert sched.reload_jobs() == []
    assert sched.list_tasks_jobs() == []


def test_scheduler_shutdown_is_idempotent() -> None:
    sched.shutdown()
    sched.shutdown()  # 第二次不能抛


# ============================================================
# 5) 计划种子自洽
# ============================================================
def test_plan_file_exists() -> None:
    assert I.PLAN_FILE.is_file(), f"缺少计划种子 {I.PLAN_FILE}"


def test_plan_seed_is_valid() -> None:
    plans = I.load_plan_seed()
    assert len(plans) == 11, [p["task_id"] for p in plans]
    ids = [p["task_id"] for p in plans]
    assert len(set(ids)) == len(ids), f"task_id 重复：{ids}"
    for p in plans:
        assert p["kind"] in S.SCANNERS, f"{p['task_id']} 的 kind 未注册：{p['kind']}"
        assert len(p["cron"].split()) == 5, f"{p['task_id']} cron 不是 5 段：{p['cron']}"
        assert p["name"].strip(), f"{p['task_id']} 缺名字"
        assert isinstance(p["params"], dict)
        assert p["enabled"] in (0, 1)


def test_plan_seed_kinds_cover_all_scanners() -> None:
    kinds = {p["kind"] for p in I.load_plan_seed()}
    assert kinds == set(S.SCANNERS), f"种子未覆盖：{set(S.SCANNERS) - kinds}"


def test_plan_seed_kind_fits_db_column() -> None:
    """``jac_inspect_task.kind`` / ``jac_inspect_run.kind`` 都是 VARCHAR(16)。"""
    for p in I.load_plan_seed():
        assert len(p["kind"]) <= 16, (p["task_id"], p["kind"])


def test_plan_seed_crons_are_parseable() -> None:
    for p in I.load_plan_seed():
        assert I.next_run_at(p["cron"], datetime(2026, 11, 15, 0, 0, 0)) is not None, (
            f"{p['task_id']} 的 cron 无法解析：{p['cron']}"
        )


def test_plan_seed_raw_json_shape() -> None:
    raw = json.loads(I.PLAN_FILE.read_text(encoding="utf-8"))
    assert isinstance(raw, dict) and "plans" in raw, "种子文件应为 {_doc, plans:[...]}"
    assert raw.get("_doc"), "保留 _doc 说明（运维要知道改了配置以 DB 为准）"


def test_plan_seed_skips_invalid_entries(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """坏行只跳过、不抛（否则一个手误让启动钩子整体失败）。"""
    import json as _json

    bad = tmp_path / "plans.json"
    bad.write_text(
        _json.dumps({"plans": [
            {"task_id": "OK-1", "kind": "spc", "cron": "*/5 * * * *"},
            {"task_id": "", "kind": "spc", "cron": "*/5 * * * *"},
            {"task_id": "BAD-1", "kind": "不存在的类型", "cron": "*/5 * * * *"},
            {"kind": "cpk", "cron": "7 * * * *"},
        ]}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(I, "PLAN_FILE", bad)
    plans = I.load_plan_seed()
    assert [p["task_id"] for p in plans] == ["OK-1"], plans
    assert plans[0]["enabled"] == 1, "enabled 缺省应为 1（不给就别静默关掉）"


def test_plan_seed_missing_file_returns_empty(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """种子文件丢了 → 返回空表（服务仍能启动，靠 DB 里已有的计划）。"""
    monkeypatch.setattr(I, "PLAN_FILE", tmp_path / "nope.json")
    assert I.load_plan_seed() == []


def test_plan_seed_broken_json_returns_empty(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    monkeypatch.setattr(I, "PLAN_FILE", broken)
    assert I.load_plan_seed() == []


# ============================================================
# 6) 状态机常量
# ============================================================
def test_status_constants_are_consistent() -> None:
    assert I.LEVELS == ("红灯", "判异", "预警")
    assert I.STATUSES == ("待处理", "已确认", "已静默", "已派单", "已闭环")
    assert len(set(I.STATUSES)) == len(I.STATUSES)
    assert I.STATUS_NEW in I.STATUSES
    # 派单/闭环必须是不同状态，否则前端「已派单」筛选会混入已结束的告警
    assert I.STATUS_DISPATCHED != I.STATUS_CLOSED


def test_kinds_cover_scanners() -> None:
    assert set(I.KINDS) == set(S.SCANNERS), (set(I.KINDS) ^ set(S.SCANNERS))
    assert {"ts_limit", "ts_anomaly"} <= set(I.KINDS)


def test_auto_resolve_excludes_spc() -> None:
    """SPC 判异是"历史上已经发生"的事实，不会因为下一轮没命中而消失。"""
    assert "spc" not in I.AUTO_RESOLVE_KINDS
    assert set(I.AUTO_RESOLVE_KINDS) <= set(S.SCANNERS)


def test_auto_resolve_includes_stateful_kinds() -> None:
    """Cpk/设备/工单/供应商都是"当前状态"，消失了就该自动闭环。"""
    for kind in ("cpk", "equipment", "rectify", "supplier"):
        assert kind in I.AUTO_RESOLVE_KINDS, kind


# ============================================================
# 7) 台账折叠高频计划（SQL 形状，不连库）
# ============================================================
def _capture_paginate(monkeypatch) -> dict:
    seen: dict = {}

    def fake_paginate(sql, params=None, *, page=1, page_size=50, count_sql=None):
        seen["sql"] = " ".join(str(sql).split())
        seen["params"] = list(params or [])
        return [], 0

    monkeypatch.setattr(I.dao_base, "paginate", fake_paginate)
    return seen


def test_list_runs_excludes_high_frequency_tasks(monkeypatch) -> None:
    """``exclude_task_ids`` 生成 IN 占位符，且不去碰 ``failed`` 批次。"""
    seen = _capture_paginate(monkeypatch)
    I.list_runs(exclude_task_ids=["INS-A", "INS-B"])
    assert "task_id NOT IN (%s, %s)" in seen["sql"]
    assert "failed" not in seen["sql"]
    assert seen["params"] == ["INS-A", "INS-B"]


def test_list_runs_exclude_keeps_failed_runs(monkeypatch) -> None:
    """折叠的是噪声，不是事故：``keep_failed`` 时失败批次必须留在列表里。"""
    seen = _capture_paginate(monkeypatch)
    I.list_runs(exclude_task_ids=["INS-A"], keep_failed=True)
    assert "(task_id NOT IN (%s) OR status = 'failed')" in seen["sql"]


def test_list_runs_exclude_is_bypassed_and_bounded(monkeypatch) -> None:
    seen = _capture_paginate(monkeypatch)
    # 点名看某个计划时不再折叠
    I.list_runs(task_id="INS-A", exclude_task_ids=["INS-A"])
    assert "NOT IN" not in seen["sql"]
    # 去重保序 + 最多 50 个占位符
    I.list_runs(exclude_task_ids=["INS-A", "INS-A"] + [f"T{i}" for i in range(80)])
    assert seen["params"].count("INS-A") == 1
    assert len(seen["params"]) == 50
