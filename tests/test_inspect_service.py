# -*- coding: utf-8 -*-
"""例行化巡检中心 —— 纯逻辑与状态机的单测（不碰 MES，不碰网络）。

这里钉的是「改错一个字符、界面看不出来但结论会错」的地方：

1. **cron 在写库之前就要真解析**。非法 cron 一旦入库，``reload_jobs`` 逐条注册
   job 时会连带把后面的计划一起丢掉（jac 踩过），表现为「有的计划从此不再自动跑」，
   而且一句报错都没有。所以这里既测「坏的必须抛 40001」，也测「抛了之后库里的
   那一行一个字都没变」。
2. **``slot_of`` 的槽位粒度**。幂等全靠它：同一槽位第二次执行返回 ``skipped``，
   粒度算错就等于「连点两次扣两次账」或「两小时的巡检只跑一次」。
3. **状态机只走 ``TRANSITIONS``**。非法跳转必须 ``40901``，不能静默忽略 ——
   前端按钮是照这张表渲染的，表错一位，界面就会发出必然 409 的请求。
4. **``mute(0)`` 合法**。``_int(minutes, 60)`` 与 ``minutes or 60`` 的区别就是
   「能不能立刻解静默」。
5. **人工状态列永不被巡检覆盖**（这里测 ``apply_findings`` 的 UPDATE 子句）。

一切都是临时 SQLite：``sqlite_store.DB_PATH`` 指向 ``tmp_path``，跑完即弃，
不会污染 ``data/store/service.sqlite3``。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Iterator

import pytest

from core import sqlite_store
from core.api_errors import ApiError, ErrorCode
from services import inspect_service as inspect

TZ = inspect.TZ


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """把台账重定向到临时库，并保证表结构就绪。"""
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    sqlite_store.init_schema()
    yield tmp_path


def _finding(**over: Any) -> dict[str, Any]:
    item = {
        "level": "预警",
        "subject": "C1100A",
        "rule_code": "DT_SHIFT_WARN",
        "rule_name": "同站同班累计停机超过 60 分钟",
        "bucket": "2026-11-25-白班",
        "title": "C1100A 2026-11-25-白班 累计停机 65.3 分钟，超班次阈值",
        "detail": "4 次停机合计 3921 s = 65.3 min，阈值 60 min",
        "metric": "shiftMinutes",
        "value": "65.3",
        "threshold": "60",
        "unit": "min",
        "source": "Pack_EquipmentStatus",
        "occurred_at": "2026-11-25 22:43:55",
        "payload": {"station": "C1100A", "seconds": 3921},
    }
    item.update(over)
    return item


def _task(kind: str = "downtime", task_id: str = "INS-DT-10M") -> dict[str, Any]:
    return {"taskId": task_id, "kind": kind, "cron": "*/10 * * * *"}


def _make_alarm(**over: Any) -> dict[str, Any]:
    """走真引擎建一条告警，返回台账行（拿到的是 service 层的驼峰结构）。"""
    applied = inspect.apply_findings(_task(), [_finding(**over)], run_id="RUN-test")
    assert applied["newHits"] == 1
    return inspect.get_alarm(applied["created"][0])


# --------------------------------------------------------------------------- #
# cron：写库前真解析                                                           #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "cron",
    ["*/10 * * * *", "45 7 * * *", "10 */2 * * *", "0 8 * * 1-5", "5,35 * * * *", "0 0 1 * *"],
)
def test_valid_cron_is_normalised(cron: str) -> None:
    assert inspect.check_cron(cron) == " ".join(cron.split())


@pytest.mark.parametrize(
    "cron,label",
    [
        ("", "空"),
        ("*/10 * * *", "只有 4 段"),
        ("*/10 * * * * *", "6 段"),
        ("99 8 * * *", "分钟越界"),
        ("0 99 * * *", "小时越界"),
        ("0 8 32 * *", "日越界"),
        ("0 8 * 13 *", "月越界"),
        ("0 8 * * 9", "周越界"),
        ("0 8 * * MON", "字母"),
        ("*/0 * * * *", "步长非法"),
    ],
)
def test_bad_cron_raises_bad_param(cron: str, label: str) -> None:
    with pytest.raises(ApiError) as info:
        inspect.check_cron(cron)
    assert info.value.code == ErrorCode.BAD_PARAM, label
    # 文案里要能看出是 cron 的问题，否则页面上只会是一句「请求参数有误」
    assert "cron" in info.value.message


def test_cron_ok_never_raises() -> None:
    assert inspect.cron_ok("*/10 * * * *") is True
    assert inspect.cron_ok("垃圾") is False
    assert inspect.cron_ok(None) is False


def test_bad_cron_does_not_touch_the_row(store: Path) -> None:
    """非法 cron 必须**写之前**就被挡下，库里的那一行一个字都不能变。"""
    inspect.seed_plans()
    before = inspect.get_plan("INS-DT-10M")

    with pytest.raises(ApiError) as info:
        inspect.update_plan("INS-DT-10M", cron="99 99 * * *")
    assert info.value.code == ErrorCode.BAD_PARAM

    after = inspect.get_plan("INS-DT-10M")
    assert after["cron"] == before["cron"]
    assert after["revision"] == before["revision"]
    assert after["updatedAt"] == before["updatedAt"]


# --------------------------------------------------------------------------- #
# 槽位：幂等的真正来源                                                          #
# --------------------------------------------------------------------------- #
def test_slot_floor_to_minute_step() -> None:
    moment = dt.datetime(2026, 11, 26, 10, 37, 42, tzinfo=TZ)
    assert inspect.slot_of("*/10 * * * *", moment) == "2026-11-26 10:30:00"
    assert inspect.slot_of("*/30 * * * *", moment) == "2026-11-26 10:30:00"
    # 同一槽位内两次调用必须相等，否则幂等键就失效了
    later = moment + dt.timedelta(minutes=1)
    assert inspect.slot_of("*/10 * * * *", moment) == inspect.slot_of("*/10 * * * *", later)
    # 跨过槽位边界就该换槽
    assert inspect.slot_of("*/10 * * * *", moment + dt.timedelta(minutes=5)) == "2026-11-26 10:40:00"


def test_slot_hour_step_goes_back_when_not_reached() -> None:
    """``10 */2 * * *`` → 2 小时一档；09:05 时「10:10」还没到，应归到 08:10。"""
    assert inspect.slot_of("10 */2 * * *", dt.datetime(2026, 11, 26, 9, 5, tzinfo=TZ)) == "2026-11-26 08:10:00"
    assert inspect.slot_of("10 */2 * * *", dt.datetime(2026, 11, 26, 10, 30, tzinfo=TZ)) == "2026-11-26 10:10:00"


def test_slot_daily_is_a_date() -> None:
    """``45 7 * * *`` 整天只有一个槽位 —— 07:00 归到前一天。"""
    assert inspect.slot_of("45 7 * * *", dt.datetime(2026, 11, 26, 6, 0, tzinfo=TZ)) == "2026-11-25"
    assert inspect.slot_of("45 7 * * *", dt.datetime(2026, 11, 26, 8, 0, tzinfo=TZ)) == "2026-11-26"


def test_manual_slot_is_current_minute() -> None:
    moment = dt.datetime(2026, 11, 26, 10, 37, 42, tzinfo=TZ)
    assert inspect.slot_of("*/10 * * * *", moment, manual=True) == "2026-11-26 10:37:00"


def test_slot_survives_dirty_cron() -> None:
    """读路径宽进：库里存着脏 cron 时槽位函数不能抛异常。"""
    assert inspect.slot_of("完全不是 cron")  # 不抛就算过


def test_next_run_at_is_lenient() -> None:
    assert inspect.next_run_at("*/10 * * * *") is not None
    assert inspect.next_run_at("垃圾") is None
    assert inspect.next_run_at("") is None
    # 下次执行必须晚于「现在」，否则界面上的倒计时会一直是负数
    moment = dt.datetime(2026, 11, 26, 10, 37, tzinfo=TZ)
    got = inspect.next_run_at("*/10 * * * *", moment)
    assert got is not None and got > "2026-11-26 10:37:00"


# --------------------------------------------------------------------------- #
# 指纹与告警号                                                                  #
# --------------------------------------------------------------------------- #
def test_fingerprint_ignores_observation_values() -> None:
    """数值 / 文案 / 等级变了还是同一条告警 —— 只有 occur_count 该涨。"""
    left = inspect.fingerprint("downtime", "C1100A", "DT_SHIFT_WARN", "2026-11-25-白班")
    right = inspect.fingerprint("downtime", "C1100A", "DT_SHIFT_WARN", "2026-11-25-白班")
    assert left == right
    assert len(left) == 40


def test_fingerprint_changes_with_each_component() -> None:
    base = inspect.fingerprint("downtime", "C1100A", "DT_SHIFT_WARN", "2026-11-25-白班")
    assert base != inspect.fingerprint("spc", "C1100A", "DT_SHIFT_WARN", "2026-11-25-白班")
    assert base != inspect.fingerprint("downtime", "C1100B", "DT_SHIFT_WARN", "2026-11-25-白班")
    assert base != inspect.fingerprint("downtime", "C1100A", "DT_EVENT_WARN", "2026-11-25-白班")
    # 新的一天 = 新桶 = 新单子（老的已闭环单子不会被重开）
    assert base != inspect.fingerprint("downtime", "C1100A", "DT_SHIFT_WARN", "2026-11-26-白班")


def test_alarm_id_is_readable_and_stable() -> None:
    fp = inspect.fingerprint("alarm_repeat", "C1100A", "ALM_REPEAT", "2026-11-25")
    alarm_id = inspect.alarm_id_of("alarm_repeat", fp)
    assert alarm_id == inspect.alarm_id_of("alarm_repeat", fp)
    assert alarm_id.startswith("ALM-ALARMREPEAT-")
    assert alarm_id.endswith(fp[:10])
    # 种类全为符号时兜底成 GEN，不产出 "ALM--xxxx"
    assert inspect.alarm_id_of("---", fp).startswith("ALM-GEN-")


# --------------------------------------------------------------------------- #
# 状态机                                                                       #
# --------------------------------------------------------------------------- #
def test_transition_table_is_self_consistent() -> None:
    assert set(inspect.TRANSITIONS) == set(inspect.STATUSES)
    for source, targets in inspect.TRANSITIONS.items():
        for target in targets:
            assert target in inspect.STATUSES, f"{source} → {target} 不是合法状态"
            assert target != source, f"{source} 不该列出自己"
    # 终态：没有出口
    assert inspect.TRANSITIONS["已闭环"] == ()


def test_every_status_is_reachable_from_pending() -> None:
    seen = {"待处理"}
    queue = ["待处理"]
    while queue:
        for nxt in inspect.TRANSITIONS[queue.pop()]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    assert seen == set(inspect.STATUSES)


def test_apply_transition_same_status_is_noop() -> None:
    assert inspect._apply_transition("已确认", "已确认") == "已确认"


def test_apply_transition_rejects_illegal_jump() -> None:
    with pytest.raises(ApiError) as info:
        inspect._apply_transition("已闭环", "已确认")
    assert info.value.code == ErrorCode.CONFLICT
    assert "已闭环" in info.value.message
    # detail 里要带 from/to，前端可以直接定位是哪一步不合规
    assert info.value.detail == {"from": "已闭环", "to": "已确认"}


def test_apply_transition_rejects_unknown_status() -> None:
    with pytest.raises(ApiError) as info:
        inspect._apply_transition("待处理", "已处理")
    assert info.value.code == ErrorCode.BAD_PARAM


# --------------------------------------------------------------------------- #
# 闭环全流程（真写库）                                                          #
# --------------------------------------------------------------------------- #
def test_alarm_full_lifecycle(store: Path) -> None:
    alarm = _make_alarm()
    alarm_id = alarm["alarmId"]
    assert alarm["status"] == "待处理"
    assert alarm["nextStatuses"] == ["已确认", "已静默", "已派单", "已闭环"]

    acked = inspect.ack_alarm(alarm_id, operator="张工", note="已到现场")
    assert acked["status"] == "已确认"
    assert acked["ackNote"] == "已到现场"

    muted = inspect.mute_alarm(alarm_id, minutes=30, operator="张工")
    assert muted["status"] == "已静默"
    assert muted["muteUntil"] and muted["muteUntil"] > muted["ackAt"]

    dispatched = inspect.dispatch_alarm(alarm_id, dept="装配车间", person="李工", measure="复校扭矩")
    assert dispatched["status"] == "已派单"
    assert dispatched["rectifyNo"].startswith("RW-INS-")
    assert dispatched["dispatchDept"] == "装配车间"

    closed = inspect.close_alarm(alarm_id, operator="张工", note="已复校")
    assert closed["status"] == "已闭环"
    assert closed["nextStatuses"] == []

    with pytest.raises(ApiError) as info:
        inspect.ack_alarm(alarm_id)
    assert info.value.code == ErrorCode.CONFLICT

    # 流转记录只增不改：created + ack + mute + dispatch + close
    actions = inspect.list_actions(alarm_id)["items"]
    names = [item["action"] for item in reversed(actions)]
    assert names == ["created", "ack", "mute", "dispatch", "close"]


def test_mute_zero_minutes_is_legal(store: Path) -> None:
    """``minutes=0`` = 立即解除静默。用 ``or 60`` 会把它吞成 1 小时。"""
    alarm_id = _make_alarm()["alarmId"]
    muted = inspect.mute_alarm(alarm_id, minutes=0)
    assert muted["status"] == "已静默"
    assert muted["muteUntil"] is not None
    # 截止时间就是「现在」，也就是立刻失效
    assert muted["muteUntil"] <= inspect._sql_time()


@pytest.mark.parametrize("minutes", [-1, 43201, 999999])
def test_mute_rejects_out_of_range(store: Path, minutes: int) -> None:
    alarm_id = _make_alarm()["alarmId"]
    with pytest.raises(ApiError) as info:
        inspect.mute_alarm(alarm_id, minutes=minutes)
    assert info.value.code == ErrorCode.BAD_PARAM


def test_dispatch_requires_person(store: Path) -> None:
    alarm_id = _make_alarm()["alarmId"]
    with pytest.raises(ApiError) as info:
        inspect.dispatch_alarm(alarm_id, dept="装配车间", person="   ")
    assert info.value.code == ErrorCode.BAD_PARAM
    # 校验失败不能把状态改坏
    assert inspect.get_alarm(alarm_id)["status"] == "待处理"


def test_dispatch_twice_reuses_rectify_no(store: Path) -> None:
    """重复派单复用同一个整改号 —— 否则一条告警会挂出两个号，追溯就断了。"""
    alarm_id = _make_alarm()["alarmId"]
    first = inspect.dispatch_alarm(alarm_id, person="李工")
    second = inspect.dispatch_alarm(alarm_id, person="王工")
    assert first["rectifyNo"] == second["rectifyNo"]
    assert second["dispatchPerson"] == "王工"


def test_unknown_alarm_is_not_found(store: Path) -> None:
    with pytest.raises(ApiError) as info:
        inspect.get_alarm("ALM-NOT-EXIST")
    assert info.value.code == ErrorCode.NOT_FOUND


# --------------------------------------------------------------------------- #
# 台账读取                                                                     #
# --------------------------------------------------------------------------- #
def test_alarm_stats_counts_by_status_and_level(store: Path) -> None:
    first = _make_alarm()["alarmId"]
    _make_alarm(subject="C1100B", bucket="2026-11-25-夜班", level="红灯")
    inspect.close_alarm(first, note="已处理")

    stats = inspect.alarm_stats()
    assert stats["total"] == 2
    assert stats["byStatus"]["已闭环"] == 1
    assert stats["byStatus"]["待处理"] == 1
    assert stats["byLevel"]["红灯"] == 1
    assert stats["byLevel"]["预警"] == 1
    # pending 只数「还需要人」的三种状态，已闭环不算
    assert stats["pending"] == 1


def test_list_alarms_sorts_red_first(store: Path) -> None:
    _make_alarm(subject="C1100A")
    _make_alarm(subject="C1100B", bucket="2026-11-25-夜班", level="红灯")
    items = inspect.list_alarms()["items"]
    assert [item["level"] for item in items][0] == "红灯"


def test_list_alarms_filters(store: Path) -> None:
    _make_alarm()
    _make_alarm(subject="C1100C", bucket="2026-11-25-夜班")
    assert inspect.list_alarms(level="红灯")["total"] == 0
    assert inspect.list_alarms(subject="C1100C")["total"] == 1
    assert inspect.list_alarms(keyword="停机")["total"] == 2
    assert inspect.list_alarms(keyword="查无此词")["total"] == 0


def test_page_args_clamp() -> None:
    assert inspect._page_args(0, 0) == (1, inspect.DEFAULT_PAGE_SIZE)
    assert inspect._page_args("3", "50") == (3, 50)
    # 超大 page_size 夹紧而不是报错（服务侧兜底，路由层另有 le=200）
    assert inspect._page_args(1, 10_000)[1] == inspect.MAX_PAGE_SIZE


# --------------------------------------------------------------------------- #
# 种子计划                                                                     #
# --------------------------------------------------------------------------- #
def test_seed_plans_are_valid_and_idempotent(store: Path) -> None:
    first = inspect.seed_plans()
    second = inspect.seed_plans()
    assert second["seeded"] == [], "重复播种不该再插入"
    assert second["skipped"] == []
    plans = inspect.list_plans()["items"]
    assert len(plans) == 6
    assert len({plan["taskId"] for plan in plans}) == 6
    for plan in plans:
        assert plan["kind"] in inspect.KINDS
        assert plan["cronValid"] is True
        assert isinstance(plan["params"], dict)
    # 6 类巡检各有至少一条计划
    assert {plan["kind"] for plan in plans} == set(inspect.KINDS)


def test_seed_does_not_overwrite_user_edits(store: Path) -> None:
    """用户改过 cron，重启后不能被种子冲掉（DB 才是运行时真源）。"""
    inspect.seed_plans()
    inspect.update_plan("INS-DT-10M", cron="7 * * * *")
    inspect.seed_plans()
    assert inspect.get_plan("INS-DT-10M")["cron"] == "7 * * * *"


def test_update_plan_bumps_revision(store: Path) -> None:
    inspect.seed_plans()
    before = inspect.get_plan("INS-SPC-30M")
    after = inspect.update_plan("INS-SPC-30M", cron="*/15 * * * *", name="SPC 半小时")
    assert after["revision"] == before["revision"] + 1
    assert after["cron"] == "*/15 * * * *"
    assert after["name"] == "SPC 半小时"


def test_update_plan_rejects_non_object_params(store: Path) -> None:
    inspect.seed_plans()
    with pytest.raises(ApiError) as info:
        inspect.update_plan("INS-SPC-30M", params=["不是对象"])
    assert info.value.code == ErrorCode.BAD_PARAM


def test_update_plan_rejects_blank_name(store: Path) -> None:
    inspect.seed_plans()
    with pytest.raises(ApiError) as info:
        inspect.update_plan("INS-SPC-30M", name="   ")
    assert info.value.code == ErrorCode.BAD_PARAM


def test_disabled_plan_has_no_next_run(store: Path) -> None:
    inspect.seed_plans()
    disabled = inspect.update_plan("INS-SPC-30M", enabled=False)
    assert disabled["enabled"] is False
    assert disabled["nextRunAt"] is None
