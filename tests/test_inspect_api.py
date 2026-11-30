# -*- coding: utf-8 -*-
"""例行化巡检中心 —— 接口契约测试（``/api/v1/inspect/*``，20 个端点）。

只钉**契约**，不重测业务：

* 每个端点都必须走统一信封（``code``/``message``/``data``），否则前端
  ``unwrapData`` 会直接把 ``undefined`` 渲染成空白页；
* 分页端点 ``data`` 必须是**裸数组** + meta 里带 ``total/page/size/pages``
  （``ok_page`` 的形状），而 ``/plans`` 与 ``/runs/latest`` 是**对象** ——
  这两类形状混了，前端 ``unwrapList`` 会静默吐 ``[]``，页面看起来「没数据」
  却不报错；
* 错误码映射：``40001→400``、``40401→404``、``40901→409``。前端靠 HTTP 状态
  决定是否弹 toast，靠 ``code`` 决定文案，两者必须同时对；
* ``/alarms/stats`` 排在 ``/alarms/{alarm_id}`` 之前（否则 ``stats`` 被当编号）；
* 写接口返回**改完之后的完整对象**，页面直接合并到行上，不再补一次 GET。

MES 一次都不碰：扫描器在这里用假的，数据库用临时 SQLite。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from core import sqlite_store
from services import inspect_scanners
from services import inspect_service as inspect
from tests.conftest import assert_envelope

PREFIX = "/api/v1/inspect"

#: 本模块必须存在的 20 个操作（方法 + 路径）。少一个就说明路由被谁顺手删了。
OPERATIONS = [
    ("GET", "/overview"),
    ("GET", "/scheduler"),
    ("GET", "/plans"),
    ("GET", "/plans/{task_id}"),
    ("PATCH", "/plans/{task_id}"),
    ("POST", "/plans/{task_id}/run"),
    ("POST", "/run-all"),
    ("GET", "/runs"),
    ("GET", "/runs/latest"),
    ("GET", "/runs/{run_id}"),
    ("GET", "/alarms"),
    ("GET", "/alarms/stats"),
    ("GET", "/alarms/{alarm_id}"),
    ("GET", "/alarms/{alarm_id}/actions"),
    ("POST", "/alarms/{alarm_id}/ack"),
    ("POST", "/alarms/{alarm_id}/mute"),
    ("POST", "/alarms/{alarm_id}/dispatch"),
    ("POST", "/alarms/{alarm_id}/close"),
    ("GET", "/notify/channels"),
    ("POST", "/notify/test"),
]


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    sqlite_store.init_schema()
    yield tmp_path


@pytest.fixture()
def fake_scan(store: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """假扫描器 + 播种。``hits`` 里放什么，接口就扫出什么。"""
    state: dict[str, Any] = {"hits": [], "scanned": 7}

    def scanner(params: dict[str, Any], *, run_id: str = "") -> dict[str, Any]:
        return {"findings": list(state["hits"]), "scanned": state["scanned"], "watermark": ""}

    monkeypatch.setitem(inspect_scanners.SCANNERS, "downtime", scanner)
    inspect.seed_plans()
    return state


def _finding(**over: Any) -> dict[str, Any]:
    item = {
        "level": "红灯",
        "subject": "C1100A",
        "rule_code": "DT_EVENT_WARN",
        "rule_name": "单次停机超过 30 分钟",
        "bucket": "2026-11-25-白班",
        "title": "C1100A 单次停机 41.2 分钟",
        "detail": "EventId 88213 停机 2472 s",
        "metric": "minutes",
        "value": "41.2",
        "threshold": "30",
        "unit": "min",
        "source": "Pack_EquipmentStatus",
        "occurred_at": "2026-11-25 22:43:55",
        "payload": {"station": "C1100A"},
    }
    item.update(over)
    return item


def _new_alarm(client: Any, fake_scan: dict[str, Any], **over: Any) -> str:
    """跑一轮巡检 → 拿一条待处理告警号。"""
    fake_scan["hits"] = [_finding(**over)]
    body = client.post(f"{PREFIX}/plans/INS-DT-10M/run", params={"notify": "false"})
    data = assert_envelope(body.json())
    assert data["status"] == "ok"
    return data["alarmIds"][0]


def _error(response: Any, code: int) -> dict[str, Any]:
    return assert_envelope(response.json(), code=code)


# --------------------------------------------------------------------------- #
# 端点清单                                                                     #
# --------------------------------------------------------------------------- #
def test_required_endpoints_are_registered() -> None:
    from routes.api_v1 import envelope

    registered = set(envelope.REQUIRED_ENDPOINTS)
    missing = [(method, PREFIX + path) for method, path in OPERATIONS if (method, PREFIX + path) not in registered]
    assert missing == []


def test_all_operations_are_in_openapi(openapi: dict[str, Any]) -> None:
    missing = [
        f"{method} {path}"
        for method, path in OPERATIONS
        if method.lower() not in openapi["paths"].get(PREFIX + path, {})
    ]
    assert missing == []


# --------------------------------------------------------------------------- #
# 总览 / 调度                                                                  #
# --------------------------------------------------------------------------- #
def test_overview_envelope(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.get(f"{PREFIX}/overview")
    assert response.status_code == 200
    data = assert_envelope(response.json())
    for key in ("serverTime", "timezone", "tasks", "lastRun", "nextRun", "runs24h", "alarms", "trend"):
        assert key in data, key
    assert data["timezone"] == "Asia/Shanghai"
    assert data["tasks"]["total"] >= 6
    assert isinstance(data["trend"], list)


def test_scheduler_endpoint_shape(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.get(f"{PREFIX}/scheduler")
    assert response.status_code == 200
    payload = response.json()
    data = assert_envelope(payload)
    assert "running" in data
    assert "jobs" in data
    # meta 也要带上，页面顶部标签直接读 meta
    assert payload["meta"]["running"] == data["running"]


# --------------------------------------------------------------------------- #
# 计划                                                                         #
# --------------------------------------------------------------------------- #
def test_plans_returns_object_not_bare_array(client: Any, fake_scan: dict[str, Any]) -> None:
    """``/plans`` 是对象（带 kinds / enabled 汇总），不是 ``ok_page`` 的裸数组。"""
    data = assert_envelope(client.get(f"{PREFIX}/plans").json())
    assert isinstance(data, dict)
    assert data["total"] == 6
    assert data["enabled"] == 6
    assert len(data["items"]) == 6
    assert {item["kind"] for item in data["kinds"]} == set(inspect.KINDS)


def test_plans_filter_by_kind(client: Any, fake_scan: dict[str, Any]) -> None:
    data = assert_envelope(client.get(f"{PREFIX}/plans", params={"kind": "spc"}).json())
    assert data["total"] == 1
    assert data["items"][0]["taskId"] == "INS-SPC-30M"


def test_plan_detail_and_404(client: Any, fake_scan: dict[str, Any]) -> None:
    data = assert_envelope(client.get(f"{PREFIX}/plans/INS-DT-10M").json())
    assert data["taskId"] == "INS-DT-10M"
    assert data["kindName"] == inspect.KINDS["downtime"]
    assert data["cronValid"] is True

    response = client.get(f"{PREFIX}/plans/INS-NOPE")
    assert response.status_code == 404
    error = _error(response, 40401)
    assert "INS-NOPE" in error["message"]


def test_plan_patch_writes_and_reloads_scheduler(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.patch(f"{PREFIX}/plans/INS-DT-10M", json={"cron": "*/5 * * * *", "operator": "张工"})
    assert response.status_code == 200
    payload = response.json()
    data = assert_envelope(payload)
    assert data["cron"] == "*/5 * * * *"
    assert data["revision"] >= 2
    # meta 里带调度器重挂结果，页面不用再查一次
    assert "scheduler" in payload["meta"]
    # 再查一次确认真的落库了（不是只改内存里的返回值）
    again = assert_envelope(client.get(f"{PREFIX}/plans/INS-DT-10M").json())
    assert again["cron"] == "*/5 * * * *"
    assert again["revision"] == data["revision"]


def test_plan_patch_bad_cron_is_40001(client: Any, fake_scan: dict[str, Any]) -> None:
    before = assert_envelope(client.get(f"{PREFIX}/plans/INS-DT-10M").json())
    response = client.patch(f"{PREFIX}/plans/INS-DT-10M", json={"cron": "99 99 * * *"})
    assert response.status_code == 400
    error = _error(response, 40001)
    assert "cron" in error["message"]
    after = assert_envelope(client.get(f"{PREFIX}/plans/INS-DT-10M").json())
    assert after["cron"] == before["cron"], "非法 cron 不能落库"
    assert after["revision"] == before["revision"]


def test_plan_patch_404(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.patch(f"{PREFIX}/plans/INS-NOPE", json={"enabled": True})
    assert response.status_code == 404
    _error(response, 40401)


def test_plan_patch_disable_clears_next_run(client: Any, fake_scan: dict[str, Any]) -> None:
    data = assert_envelope(client.patch(f"{PREFIX}/plans/INS-SPC-30M", json={"enabled": False}).json())
    assert data["enabled"] is False
    assert data["nextRunAt"] is None
    # 收尾：别忘了开回来，避免影响后面的用例
    assert_envelope(client.patch(f"{PREFIX}/plans/INS-SPC-30M", json={"enabled": True}).json())


# --------------------------------------------------------------------------- #
# 试跑 / 一键巡检                                                               #
# --------------------------------------------------------------------------- #
def test_run_dry_run_returns_findings_without_writing(client: Any, fake_scan: dict[str, Any]) -> None:
    fake_scan["hits"] = [_finding()]
    payload = client.post(f"{PREFIX}/plans/INS-DT-10M/run", params={"dry_run": "true"}).json()
    data = assert_envelope(payload)
    assert data["status"] == "dry-run"
    assert payload["meta"]["status"] == "dry-run"
    assert data["hits"] == 1
    assert data["findings"][0]["rule_code"] == "DT_EVENT_WARN"
    runs = client.get(f"{PREFIX}/runs").json()
    assert runs["meta"]["total"] == 0
    assert assert_envelope(client.get(f"{PREFIX}/alarms/stats").json())["total"] == 0


def test_run_twice_same_slot_is_skipped(client: Any, fake_scan: dict[str, Any]) -> None:
    fake_scan["hits"] = [_finding()]
    first = assert_envelope(client.post(f"{PREFIX}/plans/INS-DT-10M/run", params={"notify": "false"}).json())
    assert first["status"] == "ok"
    second = client.post(f"{PREFIX}/plans/INS-DT-10M/run", params={"notify": "false"})
    # skipped 不是错误：HTTP 200 + code 0，前端只把文案挂到 toast 上
    assert second.status_code == 200
    assert assert_envelope(second.json())["status"] == "skipped"
    assert client.get(f"{PREFIX}/runs").json()["meta"]["total"] == 1


def test_run_all_summary(client: Any, fake_scan: dict[str, Any]) -> None:
    payload = client.post(f"{PREFIX}/run-all", params={"kinds": "downtime", "dry_run": "true"}).json()
    data = assert_envelope(payload)
    assert data["total"] == 1
    assert payload["meta"]["dry"] == 1


def test_run_all_unknown_kind_is_40001(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.post(f"{PREFIX}/run-all", params={"kinds": "瞎写"})
    assert response.status_code == 400
    _error(response, 40001)


# --------------------------------------------------------------------------- #
# 执行台账                                                                     #
# --------------------------------------------------------------------------- #
def test_runs_page_is_bare_array_with_meta(client: Any, fake_scan: dict[str, Any]) -> None:
    _new_alarm(client, fake_scan)
    payload = client.get(f"{PREFIX}/runs", params={"page": 1, "page_size": 10}).json()
    data = assert_envelope(payload)
    assert isinstance(data, list), "ok_page 的 data 必须是裸数组"
    assert payload["meta"]["total"] == 1
    assert payload["meta"]["size"] == 10
    assert payload["meta"]["pages"] == 1
    assert payload["meta"]["statuses"] == ["ok", "skipped", "failed", "running"]
    assert data[0]["status"] == "ok"


def test_runs_page_size_is_capped(client: Any, fake_scan: dict[str, Any]) -> None:
    """``page_size > 200`` 由 FastAPI 挡掉（422），不该静默返回全表。"""
    response = client.get(f"{PREFIX}/runs", params={"page_size": 1000})
    assert response.status_code in (400, 422)


def test_latest_runs_is_object(client: Any, fake_scan: dict[str, Any]) -> None:
    _new_alarm(client, fake_scan)
    payload = client.get(f"{PREFIX}/runs/latest").json()
    data = assert_envelope(payload)
    assert isinstance(data, dict), "/runs/latest 是对象（items + total）"
    assert data["total"] == 1
    assert data["items"][0]["taskId"] == "INS-DT-10M"
    assert payload["meta"]["total"] == 1


def test_run_detail_includes_alarms(client: Any, fake_scan: dict[str, Any]) -> None:
    alarm_id = _new_alarm(client, fake_scan)
    run_id = assert_envelope(client.get(f"{PREFIX}/runs").json())[0]["runId"]
    data = assert_envelope(client.get(f"{PREFIX}/runs/{run_id}").json())
    assert data["runId"] == run_id
    assert [item["alarmId"] for item in data["alarms"]] == [alarm_id]

def test_run_detail_404(client: Any, fake_scan: dict[str, Any]) -> None:
    response = client.get(f"{PREFIX}/runs/RUN-NOPE")
    assert response.status_code == 404
    _error(response, 40401)


# --------------------------------------------------------------------------- #
# 告警台账                                                                     #
# --------------------------------------------------------------------------- #
def test_alarms_page_shape(client: Any, fake_scan: dict[str, Any]) -> None:
    _new_alarm(client, fake_scan)
    payload = client.get(f"{PREFIX}/alarms").json()
    data = assert_envelope(payload)
    assert isinstance(data, list)
    assert data[0]["status"] == "待处理"
    assert data[0]["nextStatuses"] == ["已确认", "已静默", "已派单", "已闭环"]
    meta = payload["meta"]
    assert meta["total"] == 1
    assert meta["page"] == 1 and meta["size"] == 20 and meta["pages"] == 1
    # 文档把 meta.stats 写进了契约，列表就必须真给（不能是空对象）
    assert meta["stats"]["total"] == 1
    assert meta["stats"]["pending"] == 1
    assert set(meta["stats"]["byLevel"]) == set(inspect.LEVELS)
    assert set(meta["stats"]["byStatus"]) == set(inspect.STATUSES)


def test_alarms_stats_route_is_not_shadowed(client: Any, fake_scan: dict[str, Any]) -> None:
    """``/alarms/stats`` 必须命中统计端点，而不是被 ``/alarms/{alarm_id}`` 吃掉。"""
    _new_alarm(client, fake_scan)
    payload = client.get(f"{PREFIX}/alarms/stats").json()
    data = assert_envelope(payload)
    assert data["total"] == 1
    assert data["pending"] == 1
    assert payload["meta"]["pending"] == 1
    assert data["byStatus"]["待处理"] == 1


def test_alarm_detail_and_404(client: Any, fake_scan: dict[str, Any]) -> None:
    alarm_id = _new_alarm(client, fake_scan)
    data = assert_envelope(client.get(f"{PREFIX}/alarms/{alarm_id}").json())
    assert data["alarmId"] == alarm_id
    assert data["actions"][0]["action"] == "created"

    response = client.get(f"{PREFIX}/alarms/ALM-NOPE")
    assert response.status_code == 404
    _error(response, 40401)


def test_alarm_full_closed_loop_over_http(client: Any, fake_scan: dict[str, Any]) -> None:
    """确认 → 静默(0) → 派单 → 闭环，一路只靠 HTTP，每步都回完整对象。"""
    alarm_id = _new_alarm(client, fake_scan)
    url = f"{PREFIX}/alarms/{alarm_id}"

    acked = assert_envelope(client.post(f"{url}/ack", json={"operator": "张工", "note": "已到现场"}).json())
    assert acked["status"] == "已确认"
    assert acked["ackBy"] == "张工"

    muted = assert_envelope(client.post(f"{url}/mute", json={"minutes": 0, "operator": "张工"}).json())
    assert muted["status"] == "已静默"
    assert muted["muteUntil"]

    dispatched = assert_envelope(
        client.post(f"{url}/dispatch", json={"dept": "装配车间", "person": "李工", "measure": "复校扭矩"}).json()
    )
    assert dispatched["status"] == "已派单"
    assert dispatched["rectifyNo"].startswith("RW-INS-")

    closed = assert_envelope(client.post(f"{url}/close", json={"operator": "张工", "note": "已复校"}).json())
    assert closed["status"] == "已闭环"
    assert closed["nextStatuses"] == []

    actions = assert_envelope(client.get(f"{url}/actions").json())
    assert [item["action"] for item in reversed(actions["items"])] == [
        "created",
        "ack",
        "mute",
        "dispatch",
        "close",
    ]


def test_ack_on_closed_alarm_is_409(client: Any, fake_scan: dict[str, Any]) -> None:
    alarm_id = _new_alarm(client, fake_scan)
    url = f"{PREFIX}/alarms/{alarm_id}"
    assert_envelope(client.post(f"{url}/close", json={"note": "已处理"}).json())

    response = client.post(f"{url}/ack", json={"operator": "张工"})
    assert response.status_code == 409
    error = _error(response, 40901)
    assert error["detail"] == {"from": "已闭环", "to": "已确认"}


def test_mute_out_of_range_is_40001(client: Any, fake_scan: dict[str, Any]) -> None:
    alarm_id = _new_alarm(client, fake_scan)
    response = client.post(f"{PREFIX}/alarms/{alarm_id}/mute", json={"minutes": 99999})
    assert response.status_code == 400
    _error(response, 40001)


def test_dispatch_without_person_is_40001(client: Any, fake_scan: dict[str, Any]) -> None:
    alarm_id = _new_alarm(client, fake_scan)
    response = client.post(f"{PREFIX}/alarms/{alarm_id}/dispatch", json={"dept": "装配车间"})
    assert response.status_code == 400
    error = _error(response, 40001)
    assert "责任人" in error["message"]


def test_alarm_actions_of_unknown_alarm_is_empty(client: Any, fake_scan: dict[str, Any]) -> None:
    """留痕查询对未知编号返回空列表（不 404）—— 页面时间线用它兜底。"""
    data = assert_envelope(client.get(f"{PREFIX}/alarms/ALM-NOPE/actions").json())
    assert data == {"items": [], "total": 0}


# --------------------------------------------------------------------------- #
# 通知通道                                                                     #
# --------------------------------------------------------------------------- #
def test_notify_channels_never_leaks_credentials(client: Any, store: Path) -> None:
    payload = client.get(f"{PREFIX}/notify/channels").json()
    data = assert_envelope(payload)
    for key in ("enabled", "dedupeMinutes", "maxPerRun", "channels", "routes", "ready"):
        assert key in data, key
    assert len(data["channels"]) == 3
    for channel in data["channels"]:
        assert {"channel", "name", "enabled", "ready", "reason"} <= set(channel)
        # 凭据绝不能出现在响应里（哪怕没配置）
        assert "password" not in channel
        assert "secret" not in channel
    assert isinstance(data["ready"], bool)


def test_notify_test_channel_reports_reason_when_unconfigured(client: Any, store: Path) -> None:
    """没配 SMTP 时不能 500，要明说「为什么没发出去」。"""
    response = client.post(f"{PREFIX}/notify/test", json={"channel": "email", "to": "qa@example.com"})
    assert response.status_code == 200
    payload = response.json()
    data = assert_envelope(payload)
    assert data["channel"] == "email"
    assert "sent" in data
    if not data["sent"]:
        assert data.get("reason"), "未发出必须给出原因"
    assert payload["meta"]["sent"] == data["sent"]


def test_notify_test_unknown_channel_is_40001(client: Any, store: Path) -> None:
    response = client.post(f"{PREFIX}/notify/test", json={"channel": "飞鸽传书"})
    assert response.status_code in (400, 422)
    if response.status_code == 400:
        _error(response, 40001)
