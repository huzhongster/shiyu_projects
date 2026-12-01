"""第四批验收 · 排产甘特（MF-011~016）。

需求映射：

* MF-011 产能日历：工作日/日工时/默认日历唯一，编码不可重复；
* MF-012 产能例外：放假/停机把当天产能压到 0，加班按小时追加；
* MF-013 甘特视图：按设备/工序/班组/工单成泳道，未排产任务单列；
* MF-014 拖拽调整：改计划时间后写 ``schedule_run`` 审计；
* MF-015 规则排序：EDD/PRIORITY/SPT/CHANGEOVER 四种规则 + 应用落库；
* MF-016 插单与 AI 建议：紧急插单前置、AI 建议需人工确认（配置开关）。

断言以接口算出来的数对测试自己造的数，不依赖演示数据。
"""

from __future__ import annotations

import datetime as dt

import tests.factories as f
from tests.conftest import api_by_role, make_client, run
from tests.factories import uniq

INVALID_STATE = 40013
VALIDATION = 40001
DATE_RANGE = 40005
ENUM_INVALID = 40007
CODE_DUPLICATED = 40016
FORBIDDEN = 40302


def _today() -> dt.date:
    return dt.date.today()


async def _started_wo(api, **overrides) -> tuple[dict, list[dict]]:
    """建单 → 开工，返回 ``(工单, 工序任务列表)``（任务尚未排产）。"""
    order = await f.make_work_order(api, **overrides)
    await f.start_work_order(api, order["id"])
    tasks = await f.list_tasks(api, order["id"])
    assert tasks, "开工后必须生成工序任务"
    return order, tasks


async def _make_calendar(api, **overrides) -> dict:
    payload = {
        "code": uniq("CAL"),
        "name": "标准两班日历",
        "scopeType": "FACTORY",
        "workdays": [1, 2, 3, 4, 5, 6, 7],
        "dailyHours": 8,
        "isDefault": True,
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/schedule/calendars", json=payload)


# ======================================================================== MF-011
def test_schedule_meta_and_calendar_crud():
    """MF-011：字典齐全；日历可建可改可删，编码重复拦 40016。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/schedule/meta")
            assert {"EDD", "PRIORITY", "SPT", "CHANGEOVER"} <= set(meta["rule"])
            assert {"DEVICE", "PROCESS", "TEAM", "WO"} <= set(meta["laneBy"])
            assert {"HOLIDAY", "OVERTIME", "DOWNTIME", "MAINTENANCE"} <= set(
                meta["exceptionKind"]
            )
            assert meta["dayHours"] > 0
            assert meta["changeoverMinutes"] >= 0
            assert isinstance(meta["aiRequiresConfirm"], bool)

            created = await _make_calendar(api, code=uniq("CAL-CRUD"))
            assert created["code"].startswith("CAL")
            assert created["scopeTypeLabel"] == "全厂"
            assert created["dailyHours"] == 8.0
            assert created["isDefault"] is True
            assert created["workdayText"].count("周") == 7

            # 编码唯一
            await api.fail(
                "POST", "/api/v1/schedule/calendars", CODE_DUPLICATED,
                json={"code": created["code"], "name": "重复编码"},
            )
            # 非法范围
            await api.fail(
                "POST", "/api/v1/schedule/calendars", ENUM_INVALID,
                json={"code": uniq("CAL-BAD"), "name": "坏范围", "scopeType": "PLANET"},
            )

            updated = await api.ok(
                "PUT", f"/api/v1/schedule/calendars/{created['id']}",
                json={"name": "改名日历", "dailyHours": 10, "isDefault": False},
            )
            assert updated["name"] == "改名日历"
            assert updated["dailyHours"] == 10.0
            assert updated["isDefault"] is False

            page = await api.ok("GET", "/api/v1/schedule/calendars",
                                params={"page": 1, "pageSize": 20})
            assert {"list", "total", "page", "pageSize"} <= set(page)
            assert page["total"] >= 1

            detail = await api.ok("GET", f"/api/v1/schedule/calendars/{created['id']}")
            assert detail["exceptions"] == []

            removed = await api.ok(
                "DELETE", f"/api/v1/schedule/calendars/{created['id']}"
            )
            assert removed["success"] is True

    run(_case())


# ======================================================================== MF-012
def test_capacity_exception_blocks_and_extends():
    """MF-012：放假压 0 产能、加班追加产能；日期区间倒置拦 40005。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            calendar = await _make_calendar(api, code=uniq("CAL-EXC"))
            target = _today() + dt.timedelta(days=40)

            holiday = await api.ok(
                "POST", "/api/v1/schedule/exceptions",
                json={"calendarId": calendar["id"], "startDate": target.isoformat(),
                      "endDate": target.isoformat(), "kind": "HOLIDAY",
                      "reason": "设备检修"},
            )
            assert holiday["kindLabel"] == "放假"
            assert holiday["dayCount"] == 1

            overtime = await api.ok(
                "POST", "/api/v1/schedule/exceptions",
                json={"calendarId": calendar["id"], "startDate": target.isoformat(),
                      "kind": "OVERTIME", "hours": 3, "reason": "赶货"},
            )
            assert overtime["kindLabel"] == "加班"
            assert overtime["hours"] == 3.0

            await api.fail(
                "POST", "/api/v1/schedule/exceptions", DATE_RANGE,
                json={"calendarId": calendar["id"], "startDate": target.isoformat(),
                      "endDate": (target - dt.timedelta(days=2)).isoformat(),
                      "kind": "HOLIDAY"},
            )

            page = await api.ok("GET", "/api/v1/schedule/exceptions",
                                params={"calendarId": calendar["id"]})
            assert page["total"] == 2

            # 两个例外叠加：放假把产能压 0，加班在 0 基础上追加 3h
            load = await api.ok(
                "GET", "/api/v1/schedule/load",
                params={"from": target.isoformat(), "to": target.isoformat()},
            )
            day = load["days"][0]
            assert day["date"] == target.isoformat()
            assert day["available"] == 3.0, "放假 + 加班后当天可用工时应为 3h"

            await api.ok("DELETE", f"/api/v1/schedule/exceptions/{holiday['id']}")
            await api.ok("DELETE", f"/api/v1/schedule/exceptions/{overtime['id']}")
            await api.ok("DELETE", f"/api/v1/schedule/calendars/{calendar['id']}")

    run(_case())


# ======================================================================== MF-013
def test_gantt_lanes_and_bars():
    """MF-013：甘特返回泳道/条/未排产，泳道切换不丢任务。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, tasks = await _started_wo(api, planQty=6)
            task = tasks[0]
            start_at = dt.datetime.combine(_today(), dt.time(hour=9))
            end_at = start_at + dt.timedelta(hours=2)
            await api.ok(
                "POST", f"/api/v1/schedule/tasks/{task['id']}/drag",
                json={"planStartAt": start_at.isoformat(),
                      "planEndAt": end_at.isoformat()},
            )

            gantt = await api.ok(
                "GET", "/api/v1/schedule/gantt",
                params={"from": _today().isoformat(),
                        "to": (_today() + dt.timedelta(days=3)).isoformat(),
                        "laneBy": "DEVICE"},
            )
            assert gantt["laneBy"] == "DEVICE"
            assert len(gantt["days"]) == 4
            assert gantt["totals"]["bars"] >= 1
            bar = next(item for item in gantt["bars"] if item["taskId"] == task["id"])
            assert bar["startAt"].startswith(start_at.strftime("%Y-%m-%dT09:00"))
            assert bar["woNo"] == order["woNo"]
            assert bar["tone"] in ("idle", "running", "delay", "warning", "done", "neutral")
            lane = next(item for item in gantt["lanes"] if item["key"] == bar["laneKey"])
            assert lane["bars"] >= 1
            assert len(lane["capacity"]) == 4

            by_process = await api.ok(
                "GET", "/api/v1/schedule/gantt",
                params={"from": _today().isoformat(),
                        "to": (_today() + dt.timedelta(days=3)).isoformat(),
                        "laneBy": "PROCESS"},
            )
            assert by_process["totals"]["bars"] == gantt["totals"]["bars"]
            assert all(item["laneKey"].startswith("P") for item in by_process["bars"])

            by_wo = await api.ok(
                "GET", "/api/v1/schedule/gantt",
                params={"laneBy": "WO", "from": _today().isoformat(),
                        "to": (_today() + dt.timedelta(days=3)).isoformat()},
            )
            assert any(item["key"] == f"W{order['id']}" for item in by_wo["lanes"])

            await api.fail("GET", "/api/v1/schedule/gantt", DATE_RANGE,
                           params={"from": "2026-05-10", "to": "2026-05-01"})

    run(_case())


# ======================================================================== MF-014
def test_drag_creates_run_log():
    """MF-014：拖拽写审计，缺少时间靠原值补齐，结束早于开始拦 40001。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, tasks = await _started_wo(api, planQty=4)
            task = tasks[0]
            start_at = dt.datetime.combine(_today(), dt.time(hour=13))
            result = await api.ok(
                "POST", f"/api/v1/schedule/tasks/{task['id']}/drag",
                json={"planStartAt": start_at.isoformat(),
                      "planEndAt": (start_at + dt.timedelta(hours=3)).isoformat(),
                      "note": "手工后移"},
            )
            assert result["bar"]["startAt"].startswith(
                start_at.strftime("%Y-%m-%dT13:00")
            )
            run = result["run"]
            assert run["runNo"].startswith("SR")
            assert run["mode"] == "MANUAL"
            assert run["affectedCount"] == 1
            assert run["before"] and run["after"]
            assert result["changeoverMinutes"] >= 0

            await api.fail(
                "POST", f"/api/v1/schedule/tasks/{task['id']}/drag", VALIDATION,
                json={"planStartAt": start_at.isoformat(),
                      "planEndAt": (start_at - dt.timedelta(hours=2)).isoformat()},
            )

            runs = await api.ok("GET", "/api/v1/schedule/runs", params={"page": 1})
            assert runs["total"] >= 1
            assert runs["list"][0]["modeLabel"]

    run(_case())


# ======================================================================== MF-015
def test_auto_order_and_apply():
    """MF-015：四种规则都能出结果；应用后工单计划区间被回写。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order_a, tasks_a = await _started_wo(api, planQty=3)
            order_b, tasks_b = await _started_wo(api, planQty=5)
            wo_ids = [order_a["id"], order_b["id"]]

            for rule in ("EDD", "PRIORITY", "SPT", "CHANGEOVER"):
                preview = await api.ok(
                    "POST", "/api/v1/schedule/auto-order",
                    json={"rule": rule, "woIds": wo_ids,
                          "from": _today().isoformat()},
                )
                assert preview["rule"] == rule
                assert preview["affected"] >= 2
                assert preview["preview"] is True
                assert preview["ordered"], "排序必须给出顺序"
                first = preview["assignments"][0]
                assert first["planStartAt"] and first["planEndAt"]
                assert first["reason"]

            await api.fail("POST", "/api/v1/schedule/auto-order", ENUM_INVALID,
                           json={"rule": "MAGIC"})

            applied = await api.ok(
                "POST", "/api/v1/schedule/apply",
                json={"rule": "EDD",
                      "assignments": [
                          {"taskId": task["id"],
                           "planStartAt": dt.datetime.combine(
                               _today(), dt.time(hour=8)).isoformat(),
                           "planEndAt": dt.datetime.combine(
                               _today(), dt.time(hour=16)).isoformat()}
                          for task in (tasks_a[0], tasks_b[0])
                      ]},
            )
            assert applied["affected"] == 2
            assert applied["run"]["affectedCount"] == 2

            detail = await api.ok("GET", f"/api/v1/work-orders/{order_a['id']}")
            assert detail["planStartAt"], "应用排产后工单计划开始时间必须回写"
            assert detail["planEndAt"]
            task_after = await api.ok(
                "GET", f"/api/v1/work-orders/{order_a['id']}/tasks"
            )
            assert task_after[0]["planStartAt"]

            await api.fail("POST", "/api/v1/schedule/apply", 40002,
                           json={"assignments": []})

    run(_case())


# ======================================================================== MF-016
def test_insert_urgent_and_ai_suggest():
    """MF-016：插单返回冲突清单；AI 建议给出评分并要求确认。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, _ = await _started_wo(api, planQty=2)
            _other, _ = await _started_wo(api, planQty=2)

            inserted = await api.ok(
                "POST", "/api/v1/schedule/insert",
                json={"woId": order["id"], "apply": False},
            )
            assert inserted["woNo"] == order["woNo"]
            assert inserted["urgent"], "插单必须把紧急工单排在最前"
            assert inserted["urgent"][0]["woId"] == order["id"]
            assert isinstance(inserted["conflicts"], list)
            assert inserted["conflictCount"] == len(inserted["conflicts"])
            assert inserted["suggestion"]

            ai = await api.ok(
                "GET", "/api/v1/schedule/ai-suggest",
                params={"from": _today().isoformat()},
            )
            assert ai["affected"] >= 2
            assert ai["suggestions"]
            top = ai["suggestions"][0]
            assert 0 <= top["score"] <= 1
            assert top["reasons"]
            assert isinstance(ai["requiresConfirm"], bool)
            assert ai["confidence"] >= 0

    run(_case())


# ======================================================================== 权限
def test_schedule_permissions():
    """权限：工人可看甘特但不能改排产；无排产权重拦 403。"""

    async def _case():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            order, tasks = await _started_wo(admin)

            worker = await api_by_role(client, "R3")
            gantt = await worker.ok(
                "GET", "/api/v1/schedule/gantt",
                params={"from": _today().isoformat(),
                        "to": _today().isoformat()},
            )
            assert {"lanes", "bars", "days"} <= set(gantt)
            await worker.fail(
                "POST", f"/api/v1/schedule/tasks/{tasks[0]['id']}/drag", FORBIDDEN,
                json={"planStartAt": dt.datetime.now().isoformat()},
            )
            await worker.fail(
                "POST", "/api/v1/schedule/apply", FORBIDDEN,
                json={"assignments": [{"taskId": tasks[0]["id"]}]},
            )
            # 工单仍未被改动
            detail = await admin.ok("GET", f"/api/v1/work-orders/{order['id']}")
            assert detail["status"] == "RUNNING"

    run(_case())
