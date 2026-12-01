"""质量与设备域扩展契约测试（QC-01~05 / EQ-01~02）。

覆盖本次新增能力：
- 不良记录：详情/编辑/作废；
- 返工单：手工创建、完工数量守恒、返工数据回填报工（不重复计产）；
- 检验单：草稿→归档→作废，检验模板查询；
- 追溯：时间线节点解析与数据降级提示；
- 设备：台账状态归一化、保养登记、点检、设备日报幂等；
- E-SOP：生效版本定位与版本链派生。
"""

from __future__ import annotations

import datetime as dt

from tests.conftest import api_by_role, make_client, run
from tests.factories import make_running_task, seed_id, uniq

pytestmark = __import__("pytest").mark.contract


def _defect_item(code: str = "D01") -> int:
    return seed_id("defect_item", code)


# --------------------------------------------------------------------------
# 不良记录
def test_defect_update_and_void_lifecycle():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item(), "qty": 2,
            })
            detail = await api.ok("GET", f"/api/v1/quality/defects/{record['id']}")
            assert detail["id"] == record["id"]
            assert detail["statusLabel"] == "待处理"

            updated = await api.ok("PUT", f"/api/v1/quality/defects/{record['id']}", json={
                "remark": "复检确认",
            })
            assert updated["remark"] == "复检确认"

            await api.fail("POST", f"/api/v1/quality/defects/{record['id']}/void",
                           code=40001, json={})
            voided = await api.ok("POST", f"/api/v1/quality/defects/{record['id']}/void",
                                  json={"reason": "录入错误"})
            assert voided["status"] == "VOID"
            assert voided["voidReason"] == "录入错误"

            await api.fail("PUT", f"/api/v1/quality/defects/{record['id']}",
                           code=40013, json={"remark": "不能改"})

    run(scenario())


def test_void_defect_blocked_when_rework_running():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item(), "qty": 3,
            })
            await api.ok("POST", f"/api/v1/quality/defects/{record['id']}/handle", json={
                "handling": "REWORK", "qty": 3,
            })
            rework = (await api.ok("GET", "/api/v1/quality/reworks"))["list"][0]
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start")
            await api.fail("POST", f"/api/v1/quality/defects/{record['id']}/void",
                           code=40014, json={"reason": "返工进行中"})

    run(scenario())


# --------------------------------------------------------------------------
# 返工
def test_rework_create_finish_and_backfill():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product_id = seed_id("product", "P001")
            order, task = await make_running_task(api)
            created = await api.ok("POST", "/api/v1/quality/reworks", json={
                "productId": product_id,
                "qty": 5,
                "defectItemName": "尺寸超差",
                "processName": "下料",
                "reason": "手工创建返工",
                "woId": order["id"],
                "woNo": order["woNo"],
                "taskId": task["id"],
                "processId": task["processId"],
            })
            assert created["status"] == "PENDING"
            assert created["rwNo"]

            await api.ok("POST", f"/api/v1/quality/reworks/{created['id']}/start")
            await api.fail("POST", f"/api/v1/quality/reworks/{created['id']}/finish",
                           code=40018, json={"doneQty": 3, "scrapQty": 0})
            finished = await api.ok("POST", f"/api/v1/quality/reworks/{created['id']}/finish",
                                    json={"doneQty": 4, "scrapQty": 1, "hours": 2,
                                          "cost": 40})
            assert finished["status"] == "COMPLETED"

            backfill = await api.ok("POST",
                                    f"/api/v1/quality/reworks/{created['id']}/backfill",
                                    json={})
            assert backfill["reportId"]
            report = await api.ok("GET",
                                  f"/api/v1/work-reports/{backfill['reportId']}")
            assert report["source"] == "REWORK"
            assert int(report["isCounted"]) == 0
            detail = await api.ok("GET", f"/api/v1/quality/reworks/{created['id']}")
            assert int(detail["backfilled"]) == 1

    run(scenario())


def test_rework_detail_requires_existing():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", "/api/v1/quality/reworks/99999", code=40401)

    run(scenario())


# --------------------------------------------------------------------------
# 检验
def test_inspection_draft_submit_void():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            created = await api.ok("POST", "/api/v1/quality/inspections", json={
                "type": "IPQC", "sampleQty": 10, "defectQty": 1, "status": "DRAFT",
                "disposal": "SORT", "batchNo": uniq("B"),
            })
            assert created["status"] == "DRAFT"
            submitted = await api.ok(
                "POST", f"/api/v1/quality/inspections/{created['id']}/submit")
            assert submitted["status"] == "ARCHIVED"
            await api.fail("POST", f"/api/v1/quality/inspections/{created['id']}/submit",
                           code=40013)
            voided = await api.ok(
                "POST", f"/api/v1/quality/inspections/{created['id']}/void",
                json={"reason": "重复录入"})
            assert voided["status"] == "VOID"
            await api.fail("PUT", f"/api/v1/quality/inspections/{created['id']}",
                           code=40013, json={"sampleQty": 12})

    run(scenario())


def test_inspection_templates_endpoint_returns_list():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            rows = await api.ok("GET", "/api/v1/quality/inspections/templates")
            assert isinstance(rows, list)

    run(scenario())


# --------------------------------------------------------------------------
# 追溯时间线
def test_trace_timeline_degrades_without_links():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"/api/v1/quality/trace?code={uniq('NOP')}")
            assert data["degraded"] is True
            assert data["nodes"] == []
            assert data["total"] == 0
            assert data["degradedReason"]

    run(scenario())


def test_trace_timeline_resolves_linked_nodes():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product_id = seed_id("product", "P001")
            batch = uniq("B")
            inspection = await api.ok("POST", "/api/v1/quality/inspections", json={
                "type": "IPQC", "sampleQty": 5, "defectQty": 2, "batchNo": batch,
            })
            rework = await api.ok("POST", "/api/v1/quality/reworks", json={
                "productId": product_id, "qty": 2, "defectItemName": "尺寸超差",
            })
            await api.ok("POST", "/api/v1/quality/trace/link", json={
                "productId": product_id, "batchNo": batch,
                "srcType": "INSPECTION", "srcId": inspection["id"],
                "dstType": "REWORK", "dstId": rework["id"], "qty": 2, "level": 2,
            })
            data = await api.ok("GET", f"/api/v1/quality/trace?code={batch}")
            assert data["degraded"] is False
            types = {node["type"] for node in data["nodes"]}
            assert {"INSPECTION", "REWORK"} <= types
            assert data["summary"]["hasInspection"] is True
            assert data["summary"]["hasRework"] is True
            assert data["groups"] and data["groups"][0]["date"]

            filtered = await api.ok(
                "GET", f"/api/v1/quality/trace?code={batch}&nodeTypes=REWORK")
            assert {node["type"] for node in filtered["nodes"]} == {"REWORK"}

    run(scenario())


# --------------------------------------------------------------------------
# 设备
def test_device_ledger_and_status_normalization():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            code = uniq("EQ")
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": code, "name": "测试设备", "status": "ACTIVE",
                "utilizationMode": "REPORT_DERIVED",
            })
            ledger = await api.ok("GET", f"/api/v1/devices/ledger?keyword={code}")
            row = next(item for item in ledger["items"] if item["id"] == device["id"])
            assert row["status"] == "RUNNING"
            assert row["statusLabel"] == "运行中"

            meta = await api.ok("GET", "/api/v1/devices/meta")
            assert {item["value"] for item in meta["status"]} == {
                "RUNNING", "IDLE", "REPAIR", "DISABLED"
            }

    run(scenario())


def test_device_maintain_refreshes_next_date():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            code = uniq("EQ")
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": code, "name": "保养设备", "maintenanceCycleDays": 30,
            })
            plan = await api.ok("POST", f"/api/v1/devices/{device['id']}/maintain",
                                json={"done": True, "cost": 120, "cycleDays": 30})
            assert plan["status"] == "DONE"
            overview = await api.ok("GET", f"/api/v1/devices/{device['id']}/overview")
            expected = (dt.date.today() + dt.timedelta(days=30)).isoformat()
            assert overview["nextMaintenanceDate"] == expected
            assert overview["maintenanceDue"] is False

    run(scenario())


def test_device_spot_check_ng_marks_repair():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": uniq("EQ"), "name": "点检设备", "status": "RUNNING",
            })
            check = await api.ok("POST",
                                 f"/api/v1/devices/{device['id']}/spot-check",
                                 json={"result": "NG", "abnormalDesc": "异响"})
            assert check["result"] == "NG"
            overview = await api.ok("GET", f"/api/v1/devices/{device['id']}/overview")
            assert overview["status"] == "REPAIR"
            await api.fail("POST", f"/api/v1/devices/{device['id']}/spot-check",
                           code=40007, json={"result": "MAYBE"})

    run(scenario())


def test_device_daily_report_upserts_and_feeds_utilization():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": uniq("EQ"), "name": "日报设备", "utilizationMode": "MANUAL",
            })
            payload = {"runMinutes": 240, "downMinutes": 60, "outputQty": 30}
            first = await api.ok("POST", f"/api/v1/devices/{device['id']}/daily-report",
                                 json=payload)
            second = await api.ok(
                "POST", f"/api/v1/devices/{device['id']}/daily-report",
                json={**payload, "runMinutes": 300})
            assert second["id"] == first["id"]
            assert float(second["runMinutes"]) == 300

            data = await api.ok("GET", f"/api/v1/devices/{device['id']}/utilization?days=1")
            assert data["mode"] == "MANUAL"
            assert data["days"][-1]["runMinutes"] == 300
            assert data["gauge"]["utilization"] > 0

    run(scenario())


def test_device_maintenance_due_lists_overdue():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": uniq("EQ"), "name": "到期设备",
                "nextMaintenanceDate": (dt.date.today() - dt.timedelta(days=3)).isoformat(),
            })
            due = await api.ok("GET", "/api/v1/devices/maintenance/due?days=7")
            assert any(item["id"] == device["id"] for item in due["devices"])
            row = next(item for item in due["devices"] if item["id"] == device["id"])
            assert row["maintenanceDue"] is True

    run(scenario())


# --------------------------------------------------------------------------
# E-SOP
def test_sop_versions_and_resolve_current():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            process_id = seed_id("process", "OP20")
            code = uniq("SOP")
            created = await api.ok("POST", "/api/v1/sop-docs", json={
                "code": code, "name": "焊接作业指导书", "processId": process_id,
                "versionNo": "V1", "versionGroup": code, "isCurrent": 1,
                "targetType": "PROCESS", "requiredBeforeReport": 1,
                "content": "1. 检查工装\n2. 按参数焊接",
            })
            resolved = await api.ok(
                "GET", f"/api/v1/sop-docs/resolve?processId={process_id}")
            assert resolved["found"] is True
            assert resolved["doc"]["id"] == created["id"]
            assert resolved["required"] is True

            newer = await api.ok("POST", f"/api/v1/sop-docs/{created['id']}/versions",
                                 json={"versionNo": "V2", "content": "新增点检项"})
            assert newer["versionNo"] == "V2"
            assert newer["isCurrent"] is True
            chain = await api.ok("GET", f"/api/v1/sop-docs/{created['id']}/versions")
            assert chain["currentId"] == newer["id"]
            assert len(chain["items"]) == 2
            resolved2 = await api.ok(
                "GET", f"/api/v1/sop-docs/resolve?processId={process_id}")
            assert resolved2["doc"]["id"] == newer["id"]

    run(scenario())
