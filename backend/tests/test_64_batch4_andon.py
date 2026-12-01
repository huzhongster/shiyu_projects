"""第四批验收 · 安灯异常（MF-055~059）。

需求映射：

* MF-055 一键上报：编号自动、类型/级别字典齐、响应/解决时限自动计算；
* MF-056 响应与处置：ACK → HANDLING → RESOLVED → CLOSED 全链路留痕；
* MF-057 停线管理：停线安灯解决时自动回写恢复时间并累计停机分钟；
* MF-058 SLA 升级：超时升级一次，级别 L1→L2→L3，可批量扫描；
* MF-059 看板与统计：未闭环聚焦、按类型/级别/部门汇总、响应/解决均耗时。
"""

from __future__ import annotations

import datetime as dt

import tests.factories as f
from tests.conftest import api_by_role, make_client, run
from tests.factories import uniq

INVALID_STATE = 40013
MISSING_PARAM = 40002
ENUM_INVALID = 40007
RULE_VIOLATION = 40014
CODE_DUPLICATED = 40016
FORBIDDEN = 40302


async def _report(api, **overrides) -> dict:
    payload = {"type": "MATERIAL", "level": "L1", "title": "缺料停线"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/andon", json=payload)


# ======================================================================== MF-055
def test_andon_meta_report_and_list():
    """MF-055：字典齐全；上报生成编号与时限；列表可按状态过滤。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/andon/meta")
            assert {"MATERIAL", "EQUIPMENT", "QUALITY", "DRAWING", "PROCESS",
                    "OTHER"} <= set(meta["type"])
            assert {"L1", "L2", "L3"} <= set(meta["level"])
            assert {"OPEN", "ACK", "HANDLING", "RESOLVED", "CLOSED",
                    "CANCELLED"} <= set(meta["status"])
            assert meta["defaultSlaMinutes"] > 0
            assert isinstance(meta["autoEscalate"], bool)

            order, tasks = await f.make_running_task(api)
            call = await _report(
                api, type="EQUIPMENT", level="L2", title="主轴异响",
                description="换刀后持续异响",
                woId=order["id"], taskId=tasks["id"], isLineStop=True,
                affectQty=3,
            )
            assert call["andonNo"].startswith("AD")
            assert call["status"] == "OPEN"
            assert call["statusLabel"] == "待响应"
            assert call["typeLabel"] == "设备故障"
            assert call["levelLabel"] == "二级（车间）"
            assert call["isLineStop"] is True
            assert call["affectQty"] == 3.0
            assert call["responseDueAt"] and call["resolveDueAt"]
            assert call["woNo"] == order["woNo"]
            assert call["processName"] == (
                tasks.get("processNameSnapshot") or tasks.get("processName")
            )
            assert call["lineStopAt"]
            assert set(call["allowedEvents"]) == {"ACK", "HANDLE", "RESOLVE", "CANCEL"}

            page = await api.ok("GET", "/api/v1/andon",
                                params={"status": "OPEN", "pageSize": 50})
            assert {"list", "total", "page", "pageSize"} <= set(page)
            assert page["total"] >= 1
            assert all(item["status"] == "OPEN" for item in page["list"])
            hit = next(item for item in page["list"] if item["id"] == call["id"])
            assert hit["pendingMinutes"] >= 0
            assert hit["overdue"] is False

            detail = await api.ok("GET", f"/api/v1/andon/{call['id']}")
            assert detail["actions"][0]["action"] == "REPORT"

            await api.fail("POST", "/api/v1/andon", ENUM_INVALID,
                           json={"type": "ALIEN"})

    run(_case())


# ======================================================================== MF-056/057
def test_andon_full_flow_and_actions():
    """MF-056/057：ACK→HANDLE→RESOLVE→CLOSE 留痕；停线自动回写恢复时间。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            call = await _report(api, type="EQUIPMENT", isLineStop=True,
                                 title="液压站漏油", level="L1")
            cid = call["id"]

            acked = await api.ok("POST", f"/api/v1/andon/{cid}/ack", json={})
            assert acked["status"] == "ACK"
            assert acked["ackedAt"]
            assert acked["handlerName"]
            assert set(acked["allowedEvents"]) == {"HANDLE", "TRANSFER", "RESOLVE",
                                                   "CANCEL"}

            handling = await api.ok(
                "POST", f"/api/v1/andon/{cid}/handle",
                json={"rootCause": "密封圈老化"},
            )
            assert handling["status"] == "HANDLING"
            assert handling["handledAt"]
            assert handling["rootCause"] == "密封圈老化"

            resolved = await api.ok(
                "POST", f"/api/v1/andon/{cid}/resolve",
                json={"solution": "更换密封圈", "downtimeMinutes": 45},
            )
            assert resolved["status"] == "RESOLVED"
            assert resolved["solution"] == "更换密封圈"
            assert resolved["downtimeMinutes"] == 45
            assert resolved["lineResumeAt"], "停线安灯解决时必须回写恢复时间"
            assert resolved["allowedEvents"] == ["CLOSE", "REOPEN"]

            closed = await api.ok("POST", f"/api/v1/andon/{cid}/close", json={})
            assert closed["status"] == "CLOSED"
            assert closed["closedAt"]
            assert closed["allowedEvents"] == ["REOPEN"]

            detail = await api.ok("GET", f"/api/v1/andon/{cid}")
            trail = [item["action"] for item in detail["actions"]]
            assert trail == ["REPORT", "ACK", "HANDLE", "RESOLVE", "CLOSE"]
            assert all(item["userName"] for item in detail["actions"])

            # 关闭后再动 = 40013，且带出唯一可用动作
            blocked = await api.fail("POST", f"/api/v1/andon/{cid}/resolve", INVALID_STATE,
                                     json={})
            assert blocked["data"]["detail"]["allowedEvents"] == ["REOPEN"]

            reopened = await api.ok("POST", f"/api/v1/andon/{cid}/reopen", json={})
            assert reopened["status"] == "HANDLING"
            assert reopened["resolvedAt"] is None
            assert reopened["closedAt"] is None

            actions = await api.ok("GET", "/api/v1/andon/actions",
                                   params={"andonId": cid})
            assert actions["total"] == 6, "重新打开也应留痕"

    run(_case())


# ======================================================================== MF-056 守卫
def test_andon_guards_and_cancel():
    """MF-056：转派必须指定接收人；取消必须写原因；已取消为终态。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            call = await _report(api, title="待转派")
            cid = call["id"]

            await api.ok("POST", f"/api/v1/andon/{cid}/ack", json={})
            await api.fail("POST", f"/api/v1/andon/{cid}/transfer", MISSING_PARAM,
                           json={})
            transferred = await api.ok(
                "POST", f"/api/v1/andon/{cid}/transfer",
                json={"handlerName": "王维修", "level": "L2"},
            )
            assert transferred["status"] == "ACK"
            assert transferred["handlerName"] == "王维修"
            assert transferred["level"] == "L2"

            await api.fail("POST", f"/api/v1/andon/{cid}/cancel", MISSING_PARAM,
                           json={})
            cancelled = await api.ok(
                "POST", f"/api/v1/andon/{cid}/cancel",
                json={"note": "误报，产线自行恢复"},
            )
            assert cancelled["status"] == "CANCELLED"
            assert cancelled["allowedEvents"] == []
            await api.fail("POST", f"/api/v1/andon/{cid}/ack", INVALID_STATE, json={})

            await api.fail("GET", "/api/v1/andon/999999", 40401)

    run(_case())


# ======================================================================== MF-058
def test_sla_rule_drives_due_time():
    """MF-058：SLA 规则覆盖默认时限；重复规则拦 40016。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            rule = await api.ok(
                "POST", "/api/v1/andon/sla-rules",
                json={"type": "QUALITY", "level": "L2", "responseMinutes": 5,
                      "resolveMinutes": 10, "escalateRole": "R5"},
            )
            assert rule["typeLabel"] == "质量异常"
            assert rule["enabled"] is True
            await api.fail("POST", "/api/v1/andon/sla-rules", CODE_DUPLICATED,
                           json={"type": "QUALITY", "level": "L2"})

            call = await _report(api, type="QUALITY", level="L2", title="批量划伤")
            reported = dt.datetime.fromisoformat(call["reportedAt"])
            response_due = dt.datetime.fromisoformat(call["responseDueAt"])
            resolve_due = dt.datetime.fromisoformat(call["resolveDueAt"])
            assert (response_due - reported) == dt.timedelta(minutes=5)
            assert (resolve_due - reported) == dt.timedelta(minutes=10)

            # L1 级没有专门规则，走默认时限
            other = await _report(api, type="QUALITY", level="L1", title="单件划伤")
            default_due = dt.datetime.fromisoformat(other["responseDueAt"])
            default_reported = dt.datetime.fromisoformat(other["reportedAt"])
            assert (default_due - default_reported) > dt.timedelta(minutes=5)

            updated = await api.ok(
                "PUT", f"/api/v1/andon/sla-rules/{rule['id']}",
                json={"responseMinutes": 15, "enabled": False},
            )
            assert updated["responseMinutes"] == 15
            assert updated["enabled"] is False

            page = await api.ok("GET", "/api/v1/andon/sla-rules")
            assert page["total"] >= 1
            await api.ok("DELETE", f"/api/v1/andon/sla-rules/{rule['id']}")

    run(_case())


# ======================================================================== MF-058 升级
def test_escalate_and_scan():
    """MF-058：超时升级一次并抬级；批量扫描只处理超时未升级的单据。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            overdue = await _report(api, type="PROCESS", level="L1", title="参数异常",
                                    responseMinutes=-5)
            assert overdue["overdue"] is True

            scanned = await api.ok("POST", "/api/v1/andon/escalate-scan", json={})
            assert scanned["enabled"] is True
            assert scanned["escalated"] >= 1
            assert any(item["id"] == overdue["id"] for item in scanned["items"])

            detail = await api.ok("GET", f"/api/v1/andon/{overdue['id']}")
            assert detail["escalated"] is True
            assert detail["escalateTo"]
            assert detail["level"] == "L2"
            assert detail["actions"][-1]["action"] == "ESCALATE"

            await api.fail("POST", f"/api/v1/andon/{overdue['id']}/escalate",
                           RULE_VIOLATION, json={})

            manual = await _report(api, type="OTHER", title="待手工升级")
            escalated = await api.ok(
                "POST", f"/api/v1/andon/{manual['id']}/escalate",
                json={"escalateTo": "厂长", "note": "客户现场投诉"},
            )
            assert escalated["escalated"] is True
            assert escalated["escalateTo"] == "厂长"
            assert escalated["level"] == "L2"

            closed = await api.ok(
                "POST", f"/api/v1/andon/{manual['id']}/resolve",
                json={"solution": "已换线"},
            )
            await api.ok("POST", f"/api/v1/andon/{manual['id']}/close", json={})
            await api.fail("POST", f"/api/v1/andon/{closed['id']}/escalate",
                           INVALID_STATE, json={})

    run(_case())


# ======================================================================== MF-059
def test_andon_board_and_stats():
    """MF-059：看板只放未闭环单据；统计口径与造数一致。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            open_call = await _report(api, type="MATERIAL", title="看板缺料",
                                      deptName="装配车间")
            done_call = await _report(api, type="QUALITY", title="看板质量")
            await api.ok("POST", f"/api/v1/andon/{done_call['id']}/ack", json={})
            await api.ok("POST", f"/api/v1/andon/{done_call['id']}/resolve",
                         json={"solution": "返修"})
            await api.ok("POST", f"/api/v1/andon/{done_call['id']}/close", json={})

            board = await api.ok("GET", "/api/v1/andon/board")
            assert {"cards", "calls", "byType", "byLevel", "byDept",
                    "avgResponseMinutes"} <= set(board)
            ids = {item["id"] for item in board["calls"]}
            assert open_call["id"] in ids
            assert done_call["id"] not in ids, "已关闭安灯不应出现在看板主列表"
            cards = {item["key"]: item["value"] for item in board["cards"]}
            assert cards["total"] == len(board["calls"])
            assert cards["open"] == sum(1 for item in board["calls"]
                                        if item["status"] == "OPEN")
            dept = next(item for item in board["byDept"] if item["deptName"] == "装配车间")
            assert dept["total"] >= 1
            assert board["avgResponseMinutes"] >= 0

            stats = await api.ok("GET", "/api/v1/andon/stats",
                                 params={"from": dt.date.today().isoformat(),
                                         "to": dt.date.today().isoformat()})
            assert stats["total"] >= 2
            assert stats["open"] >= 1
            assert len(stats["byDay"]) == 1
            assert stats["byDay"][0]["total"] == stats["total"]
            assert stats["avgResolveMinutes"] >= 0
            bucket = {item["key"]: item["value"] for item in stats["byType"]}
            assert bucket["MATERIAL"] >= 1 and bucket["QUALITY"] >= 1

            await api.fail("GET", "/api/v1/andon/stats", 40005,
                           params={"from": "2026-05-10", "to": "2026-05-01"})

    run(_case())


# ======================================================================== 权限
def test_andon_permissions():
    """权限：工人可上报看板，不能关闭；主数据岗只读。"""

    async def _case():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            call = await _report(admin, title="权限测试")

            worker = await api_by_role(client, "R3")
            board = await worker.ok("GET", "/api/v1/andon/board")
            assert "calls" in board
            mine = await worker.ok("POST", "/api/v1/andon",
                                   json={"type": "MATERIAL", "title": "工人上报"})
            assert mine["status"] == "OPEN"
            # 工人只能上报，响应/处置/关闭都属于 handle 权限
            await worker.fail("POST", f"/api/v1/andon/{mine['id']}/ack", FORBIDDEN,
                              json={})
            await admin.ok("POST", f"/api/v1/andon/{mine['id']}/ack", json={})
            await admin.ok("POST", f"/api/v1/andon/{mine['id']}/resolve",
                           json={"solution": "车间处理"})
            await worker.fail("POST", f"/api/v1/andon/{mine['id']}/close", FORBIDDEN,
                              json={})
            await worker.fail("POST", "/api/v1/andon/sla-rules", FORBIDDEN,
                              json={"type": "MATERIAL", "level": "L3"})

            purchaser = await api_by_role(client, "R4")
            await purchaser.ok("GET", f"/api/v1/andon/{call['id']}")
            await purchaser.fail("POST", "/api/v1/andon", FORBIDDEN,
                                 json={"type": "MATERIAL", "title": "无权上报"})

    run(_case())
