"""主数据 / 通知 / IP 规则 / 移动端 的 CRUD 与引用保护。

补的是追溯矩阵里「接口在、用例缺」的那批资源根（`processes` `defect-items`
`warehouses` `locations` `customers` `suppliers` `price-lists` `notifications`
`ip-rules` `mobile`），这些此前只有播种数据，没有走 HTTP 的增删改查断言。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

pytestmark = pytest.mark.contract

PROCESS_FIELDS = ("code", "name", "pricingType", "standardMinutes", "status")


def test_process_crud_and_options(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)

            code = f.uniq("PR")
            created = await api.ok(
                "POST",
                "/api/v1/processes",
                json={"code": code, "name": "测试工序", "pricingType": "PIECE", "status": "ACTIVE"},
            )
            assert created["code"] == code
            for key in PROCESS_FIELDS:
                assert key in created, f"工序返回缺字段 {key}"
            pid = created["id"]

            # 编码唯一
            await api.fail(
                "POST",
                "/api/v1/processes",
                code=40016,
                json={"code": code, "name": "重复编码"},
            )

            listed = await api.ok("GET", "/api/v1/processes", params={"keyword": code})
            items = listed["list"] if isinstance(listed, dict) else listed
            assert any(row["id"] == pid for row in items)

            detail = await api.ok("GET", f"/api/v1/processes/{pid}")
            assert detail["id"] == pid

            updated = await api.ok(
                "PUT", f"/api/v1/processes/{pid}", json={"name": "测试工序-改", "status": "INACTIVE"}
            )
            assert updated["name"] == "测试工序-改"
            assert updated["status"] == "INACTIVE"

            options = await api.ok("GET", "/api/v1/processes/options")
            rows = options["list"] if isinstance(options, dict) else options
            assert isinstance(rows, list)

            await api.ok("DELETE", f"/api/v1/processes/{pid}")
            await api.fail("GET", f"/api/v1/processes/{pid}", code=40401)

    run(scenario())


def test_route_crud_with_steps(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            process = await api.ok(
                "POST", "/api/v1/processes", json={"code": f.uniq("PR"), "name": "路线工序"}
            )
            product = await f.make_product(api)

            code = f.uniq("RT")
            created = await api.ok(
                "POST",
                "/api/v1/routes",
                json={
                    "code": code,
                    "name": "测试路线",
                    "productId": product["id"],
                    "steps": [
                        {"seq": 1, "processId": process["id"], "planFactor": "1"},
                        {"seq": 2, "processId": process["id"], "planFactor": "1"},
                    ],
                },
            )
            assert created["code"] == code
            assert created["productId"] == product["id"]

            detail = await api.ok("GET", f"/api/v1/routes/{created['id']}")
            steps = detail.get("steps") or []
            assert len(steps) == 2, f"路线工序应持久化 2 条，实际 {steps}"
            assert [s["seq"] for s in steps] == [1, 2]

            updated = await api.ok(
                "PUT", f"/api/v1/routes/{created['id']}", json={"name": "测试路线-改"}
            )
            assert updated["name"] == "测试路线-改"

            listed = await api.ok("GET", "/api/v1/routes", params={"keyword": code})
            rows = listed["list"] if isinstance(listed, dict) else listed
            assert any(row["id"] == created["id"] for row in rows)

            await api.ok("DELETE", f"/api/v1/routes/{created['id']}")
            await api.fail("GET", f"/api/v1/routes/{created['id']}", code=40401)

    run(scenario())


def test_defect_item_crud_and_batch_delete(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            ids = []
            for _ in range(2):
                row = await api.ok(
                    "POST",
                    "/api/v1/defect-items",
                    json={"code": f.uniq("DF"), "name": "划伤", "category": "APPEARANCE"},
                )
                ids.append(row["id"])

            options = await api.ok("GET", "/api/v1/defect-items/options")
            rows = options["list"] if isinstance(options, dict) else options
            assert isinstance(rows, list)

            result = await api.ok(
                "POST", "/api/v1/defect-items/batch-delete", json={"ids": ids}
            )
            assert sorted(result["success"]) == sorted(ids)
            assert result.get("failed") == []
            for defect_id in ids:
                await api.fail("GET", f"/api/v1/defect-items/{defect_id}", code=40401)

    run(scenario())


def test_warehouse_location_and_stock_reference(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            warehouse = await f.make_warehouse(api)
            wid = warehouse["id"]

            location = await api.ok(
                "POST",
                "/api/v1/locations",
                json={"warehouseId": wid, "code": f.uniq("LC"), "name": "A-01"},
            )
            assert location["warehouseId"] == wid

            options = await api.ok("GET", "/api/v1/locations/options", params={"warehouseId": wid})
            rows = options["list"] if isinstance(options, dict) else options
            assert isinstance(rows, list)

            # 有库存的仓库不允许删除（引用保护）
            product = await f.make_product(api)
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=wid, lines=[{"productId": product["id"], "qty": 3}],
                confirm=True,
            )
            await api.fail("DELETE", f"/api/v1/warehouses/{wid}", code=40015)

            # 空仓库可以删除，删后库位级联失效
            empty = await f.make_warehouse(api)
            await api.ok("DELETE", f"/api/v1/warehouses/{empty['id']}")
            await api.fail("GET", f"/api/v1/warehouses/{empty['id']}", code=40401)

    run(scenario())


def test_customer_supplier_reference_guard(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            customer = await f.make_customer(api)
            supplier = await f.make_supplier(api)
            product = await f.make_product(api)

            # 已下单的客户/供应商不可删除
            await f.make_sales_order(
                api,
                customerId=customer["id"],
                lines=[{"productId": product["id"], "qty": 2, "price": 10}],
            )
            await api.fail("DELETE", f"/api/v1/customers/{customer['id']}", code=40015)

            await f.make_purchase_order(
                api,
                supplierId=supplier["id"],
                lines=[{"productId": product["id"], "qty": 2, "price": 10}],
            )
            await api.fail("DELETE", f"/api/v1/suppliers/{supplier['id']}", code=40015)

            # 未被引用的可以正常停用/删除
            fresh = await f.make_customer(api)
            await api.ok(
                "PUT", f"/api/v1/customers/{fresh['id']}", json={"status": "INACTIVE"}
            )
            await api.ok("DELETE", f"/api/v1/customers/{fresh['id']}")
            await api.fail("GET", f"/api/v1/customers/{fresh['id']}", code=40401)

    run(scenario())


def test_price_list_crud(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api)
            customer = await f.make_customer(api)

            created = await api.ok(
                "POST",
                "/api/v1/price-lists",
                json={
                    "code": f.uniq("PL"),
                    "name": "客户价目",
                    "type": "SALES",
                    "partnerId": customer["id"],
                    "lines": [{"productId": product["id"], "price": "12.5000", "minQty": 1}],
                },
            )
            assert created["type"] == "SALES"
            assert created["partnerId"] == customer["id"]

            detail = await api.ok("GET", f"/api/v1/price-lists/{created['id']}")
            lines = detail.get("lines") or []
            assert len(lines) == 1
            assert lines[0]["price"] in ("12.5000", "12.50")

            updated = await api.ok(
                "PUT", f"/api/v1/price-lists/{created['id']}", json={"name": "客户价目-改"}
            )
            assert updated["name"] == "客户价目-改"

            await api.ok("DELETE", f"/api/v1/price-lists/{created['id']}")
            await api.fail("GET", f"/api/v1/price-lists/{created['id']}", code=40401)

    run(scenario())


def test_ip_rules_crud(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            created = await api.ok(
                "POST",
                "/api/v1/ip-rules",
                json={
                    "name": "办公网",
                    "ruleType": "ALLOW",
                    "cidrs": ["10.0.0.0/8"],
                    "scope": "ALL",
                    "enabled": True,
                },
            )
            assert created["cidrs"] == ["10.0.0.0/8"]
            assert created["ruleType"] == "ALLOW"

            listed = await api.ok("GET", "/api/v1/ip-rules")
            rows = listed["list"] if isinstance(listed, dict) else listed
            assert any(row["id"] == created["id"] for row in rows)

            updated = await api.ok(
                "PUT", f"/api/v1/ip-rules/{created['id']}", json={"enabled": False}
            )
            assert updated["enabled"] in (False, 0)

            await api.ok("DELETE", f"/api/v1/ip-rules/{created['id']}")
            await api.fail("GET", f"/api/v1/ip-rules/{created['id']}", code=40401)

    run(scenario())


def test_notifications_and_mobile_endpoints(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            # 造一条待办：工单开工 → 任务派工通知
            order = await f.make_work_order(api)
            await f.start_work_order(api, order["id"])
            tasks = await f.list_tasks(api, order["id"])
            await api.ok(
                "POST", f"/api/v1/tasks/{tasks[0]['id']}/dispatch", json={"assigneeId": f.seed_id("employee", "E001")}
            )

            listed = await api.ok("GET", "/api/v1/notifications", params={"page": 1, "pageSize": 20})
            rows = listed["list"] if isinstance(listed, dict) else listed
            assert isinstance(rows, list)

            unread = await api.ok("GET", "/api/v1/notifications/unread-count")
            assert isinstance(unread, dict)
            assert "count" in unread or "unread" in unread

            read = await api.ok("PUT", "/api/v1/notifications/read", json={"all": True})
            assert read is not None
            after = await api.ok("GET", "/api/v1/notifications/unread-count")
            count_key = "count" if "count" in after else "unread"
            assert after[count_key] == 0

            home = await api.ok("GET", "/api/v1/mobile/home")
            assert isinstance(home, dict)
            mine = await api.ok("GET", "/api/v1/mobile/tasks")
            assert isinstance(mine["list"] if isinstance(mine, dict) and "list" in mine else mine, list)
            available = await api.ok("GET", "/api/v1/mobile/available-tasks")
            assert isinstance(
                available["list"] if isinstance(available, dict) and "list" in available else available,
                list,
            )
            profile = await api.ok("GET", "/api/v1/mobile/profile")
            assert isinstance(profile, dict)
            device = await api.ok("GET", "/api/v1/mobile/device")
            assert isinstance(device, dict)

    run(scenario())
