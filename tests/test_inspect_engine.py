# -*- coding: utf-8 -*-
"""例行化巡检中心 —— 执行引擎的单测。

扫描器（真打 MES）在这里全部换成假的：本文件只关心引擎的四条不变量。

1. **幂等**：同一 ``task_id + scheduled_at`` 只能写一条 ``inspect_run``。重复触发
   返回 ``skipped``，而且**连 run 行都不写** —— 否则调度器抖动一下，台账上就会多
   出一堆「skipped」噪音，把「几点几分真跑过」这件事淹掉。
2. **``dry_run`` 零写入**：不占槽、不建告警、不动 ``last_run_at``、不发通知。
   改阈值前先预览，看到的必须就是「什么都没发生」。
3. **upsert 不覆盖人工状态**：同一指纹再次命中只涨 ``occur_count``、刷新观测列、
   等级只升不降；``已确认 / 已派单 / 已闭环`` 这些人工结论一个字都不能被改写。
4. **``spc`` 永不自动闭环**：SPC 点是「统计意义上的异常」，没再命中不代表问题解决了，
   只有人能灭灯（``AUTO_RESOLVE_KINDS`` 刻意排除了它）。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Iterator

import pytest

from core import sqlite_store
from core.api_errors import ApiError, ErrorCode
from services import inspect_scanners
from services import inspect_service as inspect


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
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
        "title": "C1100A 累计停机 65.3 分钟",
        "detail": "4 次合计 3921 s",
        "metric": "shiftMinutes",
        "value": "65.3",
        "threshold": "60",
        "unit": "min",
        "source": "Pack_EquipmentStatus",
        "occurred_at": "2026-11-25 22:43:55",
        "payload": {"station": "C1100A"},
    }
    item.update(over)
    return item


def _fake_scanner(findings: list[dict[str, Any]], scanned: int = 12, note: str = "") -> Any:
    def scanner(params: dict[str, Any], *, run_id: str = "") -> dict[str, Any]:
        return {"findings": list(findings), "scanned": scanned, "note": note, "watermark": "2026-11-25 23:59:59"}

    return scanner


@pytest.fixture()
def downtime(store: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """把停机扫描器换成假的，返回「设置命中项」的开关。"""
    state: dict[str, Any] = {"findings": [], "scanned": 12}

    def scanner(params: dict[str, Any], *, run_id: str = "") -> dict[str, Any]:
        return {"findings": list(state["findings"]), "scanned": state["scanned"], "watermark": ""}

    monkeypatch.setitem(inspect_scanners.SCANNERS, "downtime", scanner)
    inspect.seed_plans()
    return state


@pytest.fixture()
def clock(store: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """可控时钟。

    槽位是按分钟真算的，单测里没法干等 10 分钟才能跑下一轮 —— 所以直接把
    「现在」往后推。``_now`` 同时被 ``_sql_time()`` 和 ``slot_of()`` 使用，
    推进后槽位、写入时间、``resolve_stale`` 的 ``last_seen_at < started_at``
    在同一条时间线上，不会出现「槽位前进但时间戳不前进」的假绿。
    """
    state: dict[str, Any] = {"offset": dt.timedelta(0)}
    real_now = inspect._now

    def now() -> dt.datetime:
        return real_now() + state["offset"]

    def advance(minutes: int) -> None:
        state["offset"] += dt.timedelta(minutes=minutes)

    monkeypatch.setattr(inspect, "_now", now)
    return {"advance": advance, "now": now}


def _runs() -> list[dict[str, Any]]:
    return inspect.list_runs()["items"]


# --------------------------------------------------------------------------- #
# 幂等                                                                        #
# --------------------------------------------------------------------------- #
def test_manual_run_writes_one_row_then_skips_same_minute(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]

    first = inspect.run_task("INS-DT-10M", trigger="manual", notify=False)
    assert first["status"] == "ok"
    assert first["hits"] == 1 and first["newHits"] == 1
    assert first["runId"].startswith("RUN-")
    assert len(_runs()) == 1

    # 同一分钟内再点一次 —— skipped，且**不写** run 行
    second = inspect.run_task("INS-DT-10M", trigger="manual", notify=False)
    assert second["status"] == "skipped"
    assert second["elapsedMs"] == 0
    assert "幂等" in second["message"]
    assert len(_runs()) == 1, "skipped 不该留 run 行"


def test_cron_slots_are_distinct_per_step(downtime: dict[str, Any]) -> None:
    """cron 触发按槽位去重：同一 10 分钟槽重复触发只算一次。"""
    first = inspect.run_task("INS-DT-10M", trigger="cron", notify=False)
    second = inspect.run_task("INS-DT-10M", trigger="cron", notify=False)
    assert first["status"] == "ok"
    assert second["status"] == "skipped"
    # 槽位落在 10 分钟刻度上，而不是「现在这一分」
    assert int(first["scheduledAt"].split()[1].split(":")[1]) % 10 == 0
    assert len(_runs()) == 1


# --------------------------------------------------------------------------- #
# 执行后回写计划列                                                              #
# --------------------------------------------------------------------------- #
def test_run_updates_task_columns(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding(), _finding(subject="C1100B", bucket="2026-11-25-夜班")]
    inspect.run_task("INS-DT-10M", notify=False)
    plan = inspect.get_plan("INS-DT-10M")
    assert plan["lastStatus"] == "ok"
    assert plan["lastHits"] == 2
    assert plan["lastRunAt"]
    assert not plan["lastError"]


# --------------------------------------------------------------------------- #
# dry-run 零写入                                                               #
# --------------------------------------------------------------------------- #
def test_dry_run_writes_nothing(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]
    before = inspect.get_plan("INS-DT-10M")

    preview = inspect.run_task("INS-DT-10M", dry_run=True)
    assert preview["status"] == "dry-run"
    assert preview["dryRun"] is True
    assert preview["hits"] == 1
    assert preview["findings"][0]["rule_code"] == "DT_SHIFT_WARN"
    assert preview["scanned"] == 12
    assert "runId" not in preview

    assert _runs() == [], "预览不写 run 行"
    assert inspect.alarm_stats()["total"] == 0, "预览不建告警"
    after = inspect.get_plan("INS-DT-10M")
    assert after["lastRunAt"] == before["lastRunAt"]
    assert after["revision"] == before["revision"]


def test_dry_run_does_not_consume_the_slot(downtime: dict[str, Any]) -> None:
    """先预览、再执行 —— 执行不能被「预览占过的槽」挡掉。"""
    downtime["findings"] = [_finding()]
    inspect.run_task("INS-DT-10M", dry_run=True)
    real = inspect.run_task("INS-DT-10M", notify=False)
    assert real["status"] == "ok"


# --------------------------------------------------------------------------- #
# upsert 语义                                                                  #
# --------------------------------------------------------------------------- #
def test_second_hit_bumps_count_without_touching_human_state(
    downtime: dict[str, Any], clock: dict[str, Any]
) -> None:
    downtime["findings"] = [_finding()]
    first = inspect.run_task("INS-DT-10M", notify=False)
    alarm_id = first["alarmIds"][0]
    inspect.ack_alarm(alarm_id, operator="张工", note="已到现场")
    inspect.dispatch_alarm(alarm_id, person="李工", measure="复校扭矩")
    dispatched = inspect.get_alarm(alarm_id)
    assert dispatched["occurCount"] == 1

    # 下一槽再命中同一问题（数值更大）
    clock["advance"](10)
    downtime["findings"] = [_finding(value="88.4", detail="6 次合计 5304 s")]
    again = inspect.run_task("INS-DT-10M", notify=False)
    assert again["newHits"] == 0, "同指纹不算新增"
    assert again["hits"] == 1

    row = inspect.get_alarm(alarm_id)
    assert row["occurCount"] == 2
    assert row["value"] == "88.4"
    # 人工结论原封不动
    assert row["status"] == "已派单"
    assert row["ackBy"] == "张工"
    assert row["dispatchPerson"] == "李工"
    assert row["rectifyNo"] == dispatched["rectifyNo"]


def test_level_only_escalates(downtime: dict[str, Any], clock: dict[str, Any]) -> None:
    downtime["findings"] = [_finding(level="预警")]
    inspect.run_task("INS-DT-10M", notify=False)
    alarm_id = inspect.list_alarms()["items"][0]["alarmId"]

    clock["advance"](10)
    downtime["findings"] = [_finding(level="红灯")]
    inspect.run_task("INS-DT-10M", notify=False)
    assert inspect.get_alarm(alarm_id)["level"] == "红灯"

    # 回落到预警：等级不降（已经亮红的问题不该因为下一轮「只」预警就自动降级）
    clock["advance"](10)
    downtime["findings"] = [_finding(level="预警")]
    inspect.run_task("INS-DT-10M", notify=False)
    assert inspect.get_alarm(alarm_id)["level"] == "红灯"


def test_unknown_level_falls_back_to_warn(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding(level="非常严重")]
    inspect.run_task("INS-DT-10M", notify=False)
    assert inspect.list_alarms()["items"][0]["level"] == "预警"


def test_closed_alarm_stays_closed_when_hit_again(downtime: dict[str, Any], clock: dict[str, Any]) -> None:
    """已闭环又被命中：只更新观测值，不自动重开 —— 重开必须是人说了算。"""
    downtime["findings"] = [_finding()]
    alarm_id = inspect.run_task("INS-DT-10M", notify=False)["alarmIds"][0]
    inspect.close_alarm(alarm_id, note="已复校")
    assert inspect.get_alarm(alarm_id)["status"] == "已闭环"

    clock["advance"](10)
    inspect.run_task("INS-DT-10M", notify=False)
    row = inspect.get_alarm(alarm_id)
    assert row["status"] == "已闭环"
    assert row["occurCount"] == 2


def test_new_bucket_opens_new_alarm(downtime: dict[str, Any], clock: dict[str, Any]) -> None:
    """跨桶（新的一天/新班次）= 新问题，必须开新单，不能接着改老单。"""
    downtime["findings"] = [_finding()]
    inspect.run_task("INS-DT-10M", notify=False)
    clock["advance"](10)
    downtime["findings"] = [_finding(bucket="2026-11-26-白班")]
    inspect.run_task("INS-DT-10M", notify=False)
    assert inspect.alarm_stats()["total"] == 2


# --------------------------------------------------------------------------- #
# 自动闭环                                                                     #
# --------------------------------------------------------------------------- #
def test_resolve_stale_closes_unseen_alarms(store: Path) -> None:
    task = {"taskId": "INS-DT-10M", "kind": "downtime", "cron": "*/10 * * * *"}
    inspect.apply_findings(task, [_finding()], run_id="RUN-1")
    alarm_id = inspect.list_alarms()["items"][0]["alarmId"]

    # started_at 晚于 last_seen_at → 本轮没命中（同秒不算，時間字面量只到秒）
    later = inspect._sql_time(inspect._now() + dt.timedelta(seconds=5))
    resolved = inspect.resolve_stale(task, later, run_id="RUN-2")
    assert resolved["resolved"] == 1
    assert resolved["skipped"] is False
    row = inspect.get_alarm(alarm_id)
    assert row["status"] == "已闭环"
    assert row["autoResolved"] is True
    assert row["closedBy"] == "system"


def test_resolve_stale_keeps_alarms_seen_this_round(store: Path) -> None:
    task = {"taskId": "INS-DT-10M", "kind": "downtime", "cron": "*/10 * * * *"}
    before = inspect._sql_time()
    inspect.apply_findings(task, [_finding()], run_id="RUN-1")
    # 本轮命中过：last_seen_at >= started_at
    resolved = inspect.resolve_stale(task, before, run_id="RUN-1")
    assert resolved["resolved"] == 0
    assert inspect.list_alarms()["items"][0]["status"] == "待处理"


def test_resolve_stale_never_touches_spc(store: Path) -> None:
    """SPC 判异必须人工灭灯 —— 规则写死在 ``AUTO_RESOLVE_KINDS`` 里，不能靠约定。"""
    assert "spc" not in inspect.AUTO_RESOLVE_KINDS
    task = {"taskId": "INS-SPC-30M", "kind": "spc", "cron": "*/30 * * * *"}
    inspect.apply_findings(task, [_finding(rule_code="RULE_1", bucket="2026-11-25-白班")], run_id="RUN-1")
    out = inspect.resolve_stale(task, inspect._sql_time(), run_id="RUN-2")
    assert out == {"resolved": 0, "alarmIds": [], "skipped": True}
    assert inspect.list_alarms()["items"][0]["status"] == "待处理"


def test_resolve_stale_skips_terminal_states(store: Path) -> None:
    task = {"taskId": "INS-DT-10M", "kind": "downtime", "cron": "*/10 * * * *"}
    inspect.apply_findings(task, [_finding()], run_id="RUN-1")
    alarm_id = inspect.list_alarms()["items"][0]["alarmId"]
    inspect.close_alarm(alarm_id, note="人工闭环")
    later = inspect._sql_time(inspect._now() + dt.timedelta(seconds=5))
    out = inspect.resolve_stale(task, later, run_id="RUN-2")
    assert out["resolved"] == 0
    assert inspect.get_alarm(alarm_id)["autoResolved"] is False


def test_run_task_reports_resolved_count(downtime: dict[str, Any], clock: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]
    inspect.run_task("INS-DT-10M", notify=False)
    clock["advance"](10)
    downtime["findings"] = []  # 下一槽没再命中
    out = inspect.run_task("INS-DT-10M", notify=False)
    assert out["resolved"] == 1
    assert out["meta"]["resolved"] == 1


# --------------------------------------------------------------------------- #
# 失败与通知                                                                   #
# --------------------------------------------------------------------------- #
def test_scanner_api_error_is_recorded_not_raised(downtime: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(params: dict[str, Any], *, run_id: str = "") -> dict[str, Any]:
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "数据库不可用", hint="检查 config/db_config.json")

    monkeypatch.setitem(inspect_scanners.SCANNERS, "downtime", boom)
    out = inspect.run_task("INS-DT-10M", notify=False)
    assert out["status"] == "failed"
    assert out["errorCode"] == ErrorCode.STORE_UNAVAILABLE
    assert "数据库不可用" in out["error"]
    assert out["runId"]

    run = inspect.get_run(out["runId"])
    assert run["status"] == "failed"
    assert "数据库不可用" in run["error"]
    plan = inspect.get_plan("INS-DT-10M")
    assert plan["lastStatus"] == "failed"
    assert "数据库不可用" in plan["lastError"]


def test_scanner_crash_is_swallowed(downtime: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(params: dict[str, Any], *, run_id: str = "") -> dict[str, Any]:
        raise RuntimeError("表不存在")

    monkeypatch.setitem(inspect_scanners.SCANNERS, "downtime", boom)
    out = inspect.run_task("INS-DT-10M", notify=False)
    assert out["status"] == "failed"
    assert "RuntimeError" in out["error"]


def test_notify_failure_does_not_break_the_run(downtime: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """通知挂了是「通知挂了」，不是「巡检失败」—— 告警该落库还要落库。"""
    downtime["findings"] = [_finding()]

    def boom(**_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("SMTP 连不上")

    from services import notify_service

    monkeypatch.setattr(notify_service, "dispatch", boom)
    out = inspect.run_task("INS-DT-10M")
    assert out["status"] == "ok"
    assert out["meta"]["notifyFailed"] == 1
    assert out["meta"]["notified"] == 0
    assert inspect.alarm_stats()["total"] == 1


def test_notify_skipped_without_findings(downtime: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[Any] = []

    def spy(**kwargs: Any) -> dict[str, Any]:
        called.append(kwargs)
        return {"sent": 0, "failed": 0, "suppressed": 0, "channels": []}

    from services import notify_service

    monkeypatch.setattr(notify_service, "dispatch", spy)
    inspect.run_task("INS-DT-10M")
    assert called == [], "没有命中就不该发通知"


def test_unknown_plan_is_not_found(store: Path) -> None:
    with pytest.raises(ApiError) as info:
        inspect.run_task("INS-NOPE")
    assert info.value.code == ErrorCode.NOT_FOUND


# --------------------------------------------------------------------------- #
# run_all                                                                      #
# --------------------------------------------------------------------------- #
def test_run_all_rejects_unknown_kind(store: Path) -> None:
    with pytest.raises(ApiError) as info:
        inspect.run_all(kinds="不存在的种类")
    assert info.value.code == ErrorCode.BAD_PARAM


def test_run_all_dry_touches_nothing(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]
    summary = inspect.run_all(kinds="downtime", dry_run=True)
    assert summary["total"] == 1
    assert summary["dry"] == 1
    assert summary["items"][0]["hits"] >= 1
    assert _runs() == []
    assert inspect.alarm_stats()["total"] == 0


def test_run_all_reports_per_plan_results(downtime: dict[str, Any]) -> None:
    summary = inspect.run_all(kinds="downtime")
    assert summary["total"] == 1
    assert summary["ok"] == 1
    assert summary["items"][0]["taskId"] == "INS-DT-10M"
    # 立刻再跑一轮：全被槽位挡掉
    again = inspect.run_all(kinds="downtime")
    assert again["skipped"] == 1
    assert len(_runs()) == 1


# --------------------------------------------------------------------------- #
# 台账读取                                                                     #
# --------------------------------------------------------------------------- #
def test_get_run_includes_alarms(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]
    run_id = inspect.run_task("INS-DT-10M", notify=False)["runId"]
    run = inspect.get_run(run_id)
    assert run["status"] == "ok"
    assert run["hits"] == 1
    assert [item["ruleCode"] for item in run["alarms"]] == ["DT_SHIFT_WARN"]
    assert run["meta"]["scanned"] == 12


def test_get_run_unknown_is_not_found(store: Path) -> None:
    with pytest.raises(ApiError) as info:
        inspect.get_run("RUN-NOPE")
    assert info.value.code == ErrorCode.NOT_FOUND


def test_latest_runs_one_row_per_plan(downtime: dict[str, Any]) -> None:
    inspect.run_task("INS-DT-10M", notify=False)
    inspect.run_all(kinds="downtime", trigger="cron")  # 同槽 → skipped，不写行
    latest = inspect.latest_runs()
    assert latest["total"] == 1
    assert latest["items"][0]["taskId"] == "INS-DT-10M"


def test_overview_is_assembled(downtime: dict[str, Any]) -> None:
    downtime["findings"] = [_finding()]
    inspect.run_task("INS-DT-10M", notify=False)
    board = inspect.overview()
    assert board["timezone"] == "Asia/Shanghai"
    assert board["serverTime"]
    assert board["tasks"]["total"] >= 6
    assert board["tasks"]["enabled"] >= 6
    assert board["alarms"]["total"] == 1
    assert board["lastRun"]["taskId"] == "INS-DT-10M"
    assert isinstance(board["trend"], list)
