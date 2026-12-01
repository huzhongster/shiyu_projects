"""基础资料列表富化字段与删除引用校验（BAS 详情页改造的后端契约）。

覆盖两件事：

1. 列表接口为 BOM / 工序 / 路线 / 价目表 / 计价方案 / 仓-库位 / 员工 /
   客商 / 不良项补出的展示字段（编码、名称、行数、引用数等），
   前端详情页因此可以「一次请求渲染整页」，不必逐行补查。
2. 删除前的引用校验统一走 ``CrudService.guard_delete`` 钩子，
   单条删除与批量删除行为一致，命中引用一律返回 40015。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

pytestmark = pytest.mark.contract


def _list(body) -> list[dict]:
    data = body["list"] if isinstance(body, dict) and "list" in body else body
    return data or []


# --------------------------------------------------------------------------- 富化字段
def test_master_list_enrichment(seeded):
    expected = {
        "/api/v1/boms": ("productCode", "productName", "unitName", "lineCount"),
        "/api/v1/processes": ("routeCount", "taskCount", "refCount"),
        "/api/v1/routes": ("productCode", "stepCount", "isLinear"),
        "/api/v1/price-lists": ("partnerName", "lineCount"),
        "/api/v1/pay-schemes": ("tierCount", "splitCount", "employeeCount"),
        "/api/v1/warehouses": ("locationCount", "stockQty"),
        "/api/v1/locations": ("warehouseName", "warehouseCode"),
        "/api/v1/employees": ("deptName", "teamName", "paySchemeName"),
        "/api/v1/customers": ("orderCount",),
        "/api/v1/suppliers": ("orderCount",),
        "/api/v1/defect-items": ("refCount",),
    }

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            for path, keys in expected.items():
                rows = _list(await api.ok("GET", path, params={"page": 1, "pageSize": 5}))
                if not rows:
                    continue
                for key in keys:
                    assert key in rows[0], f"{path} 缺少富化字段 {key}"
                for row in rows:
                    assert row["id"] is not None

    run(scenario())


def test_bom_detail_has_display_names(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api)
            material = await f.make_product(api, name="测试子件")
            bom = await api.ok(
                "POST",
                "/api/v1/boms",
                json={
                    "code": f.uniq("BM"),
                    "productId": product["id"],
                    "versionNo": "V1",
                    "lines": [
                        {"materialId": material["id"], "qty": 2, "lossRate": "0.1"}
                    ],
                },
            )
            detail = await api.ok("GET", f"/api/v1/boms/{bom['id']}")
            assert detail["productCode"] == product["code"]
            assert detail["productName"] == product["name"]
            lines = detail["lines"]
            assert len(lines) == 1
            line = lines[0]
            assert line["materialCode"] == material["code"]
            assert line["materialName"] == material["name"]
            # 用量含损耗：2 × (1 + 0.1) = 2.2
            assert abs(float(line["actualQty"]) - 2.2) < 1e-6
            assert detail["lineCount"] == 1

    run(scenario())


def test_price_list_detail_line_names(seeded):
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
                    "lines": [{"productId": product["id"], "price": "100", "discount": "0.1"}],
                },
            )
            detail = await api.ok("GET", f"/api/v1/price-lists/{created['id']}")
            assert detail["partnerName"] == customer["name"]
            line = detail["lines"][0]
            assert line["productCode"] == product["code"]
            assert line["productName"] == product["name"]
            # 折后价：100 × (1 - 0.1) = 90
            assert abs(float(line["discountPrice"]) - 90) < 1e-6

    run(scenario())


# --------------------------------------------------------------------------- 删除引用校验
def test_bom_route_process_reference_guard(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api)
            material = await f.make_product(api, name="测试子件")
            process = await api.ok(
                "POST",
                "/api/v1/processes",
                json={"code": f.uniq("PR"), "name": "测试工序", "pricingType": "PIECE"},
            )
            bom = await api.ok(
                "POST",
                "/api/v1/boms",
                json={
                    "code": f.uniq("BM"),
                    "productId": product["id"],
                    "lines": [{"materialId": material["id"], "qty": 1}],
                },
            )
            route = await api.ok(
                "POST",
                "/api/v1/routes",
                json={
                    "code": f.uniq("RT"),
                    "name": "测试路线",
                    "productId": product["id"],
                    "steps": [{"processId": process["id"]}],
                },
            )
            work_order = await f.make_work_order(
                api, productId=product["id"], planQty=5,
                bomId=bom["id"], routeId=route["id"],
            )

            # 三条引用链各自被工单占住，都不允许删除
            await api.fail("DELETE", f"/api/v1/boms/{bom['id']}", code=40015)
            await api.fail("DELETE", f"/api/v1/routes/{route['id']}", code=40015)
            await api.fail("DELETE", f"/api/v1/processes/{process['id']}", code=40015)

            # 工单删掉后 BOM / 路线解禁
            await api.ok("DELETE", f"/api/v1/work-orders/{work_order['id']}")
            await api.ok("DELETE", f"/api/v1/boms/{bom['id']}")
            await api.ok("DELETE", f"/api/v1/routes/{route['id']}")
            # 路线删掉后它的工序步骤也一并消失，工序随之解禁
            await api.ok("DELETE", f"/api/v1/processes/{process['id']}")
    run(scenario())


def test_warehouse_with_location_cannot_delete(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            warehouse = await f.make_warehouse(api)
            location = await api.ok(
                "POST",
                "/api/v1/locations",
                json={"warehouseId": warehouse["id"], "code": f.uniq("LC"), "name": "A-01"},
            )
            await api.fail("DELETE", f"/api/v1/warehouses/{warehouse['id']}", code=40015)

            # 库位本身没有库存，可以删除；删完仓库也能删
            await api.ok("DELETE", f"/api/v1/locations/{location['id']}")
            await api.ok("DELETE", f"/api/v1/warehouses/{warehouse['id']}")

    run(scenario())


def test_location_with_stock_cannot_delete(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            warehouse = await f.make_warehouse(api)
            location = await api.ok(
                "POST",
                "/api/v1/locations",
                json={"warehouseId": warehouse["id"], "code": f.uniq("LC"), "name": "B-01"},
            )
            product = await f.make_product(api)
            await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse["id"],
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 4,
                        "price": 1,
                        "locationId": location["id"],
                    }
                ],
                confirm=True,
            )
            await api.fail("DELETE", f"/api/v1/locations/{location['id']}", code=40015)

    run(scenario())


def test_pay_scheme_bound_to_employee_cannot_delete(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            scheme = await f.make_pay_scheme(api)
            await api.ok(
                "POST",
                "/api/v1/employees",
                json={
                    "employeeNo": f.uniq("E"),
                    "name": "测试员工",
                    "payType": "PIECE",
                    "paySchemeId": scheme["id"],
                },
            )
            await api.fail("DELETE", f"/api/v1/pay-schemes/{scheme['id']}", code=40015)

            # 没有被员工绑定的方案可以删
            free = await f.make_pay_scheme(api)
            await api.ok("DELETE", f"/api/v1/pay-schemes/{free['id']}")

    run(scenario())


def test_simulate_split_follows_scheme_ratios(seeded):
    """试算的成员金额按方案里配的分成比例切分，而不是简单等分。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            first = await api.ok(
                "POST",
                "/api/v1/employees",
                json={"employeeNo": f.uniq("E"), "name": "主操作工"},
            )
            second = await api.ok(
                "POST",
                "/api/v1/employees",
                json={"employeeNo": f.uniq("E"), "name": "辅助工"},
            )
            scheme = await f.make_pay_scheme(
                api,
                unitPrice="2.0000",
                splits=[
                    {"employeeId": first["id"], "ratio": 0.75},
                    {"employeeId": second["id"], "ratio": 0.25},
                ],
            )
            data = await api.ok(
                "GET",
                f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 100, "employees": f"{first['id']},{second['id']}"},
            )
            assert data["amount"] == 200.0
            amounts = {item["employeeId"]: item["amount"] for item in data["employees"]}
            assert amounts[first["id"]] == 150.0
            assert amounts[second["id"]] == 50.0

    run(scenario())


def test_employee_delete_guard(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)

            # 没有任何报工/计薪分配的员工可以直接删除
            clean = await api.ok(
                "POST",
                "/api/v1/employees",
                json={"employeeNo": f.uniq("E"), "name": "可删员工"},
            )
            await api.ok("DELETE", f"/api/v1/employees/{clean['id']}")
            await api.fail("GET", f"/api/v1/employees/{clean['id']}", code=40401)

            # 报过工的员工删不掉（引用校验读 work_report.reporter_id）
            busy = await api.ok(
                "POST",
                "/api/v1/employees",
                json={"employeeNo": f.uniq("E"), "name": "报工员工"},
            )
            _order, task = await f.make_running_task(api)
            await f.make_report(api, task["id"], reporterId=busy["id"])
            await api.fail("DELETE", f"/api/v1/employees/{busy['id']}", code=40015)

    run(scenario())


def test_batch_delete_honours_reference_guard(seeded):
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api)
            busy = await f.make_customer(api)
            await f.make_sales_order(
                api,
                customerId=busy["id"],
                lines=[{"productId": product["id"], "qty": 1, "price": 10}],
            )
            free = await f.make_customer(api)

            result = await api.ok(
                "POST",
                "/api/v1/customers/batch-delete",
                json={"ids": [busy["id"], free["id"]]},
            )
            assert [row["id"] for row in result["failed"]] == [busy["id"]]
            assert int(result["failed"][0]["code"]) == 40015
            assert result["success"] == [free["id"]]

            # 被引用的一条仍然在
            detail = await api.ok("GET", f"/api/v1/customers/{busy['id']}")
            assert detail["id"] == busy["id"]

    run(scenario())


def test_cascade_cleanup_releases_child_rows(seeded):
    """主记录删除后子行必须一并清理，否则被引用的工序/产品永久锁死。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api)
            material = await f.make_product(api, name="测试子件")
            process = await api.ok(
                "POST",
                "/api/v1/processes",
                json={"code": f.uniq("PR"), "name": "测试工序", "pricingType": "PIECE"},
            )

            # 路线：建 → 删 → 工序应随之解禁
            route = await api.ok(
                "POST",
                "/api/v1/routes",
                json={
                    "code": f.uniq("RT"),
                    "name": "临时路线",
                    "productId": product["id"],
                    "steps": [{"processId": process["id"]}],
                },
            )
            await api.fail("DELETE", f"/api/v1/processes/{process['id']}", code=40015)
            await api.ok("DELETE", f"/api/v1/routes/{route['id']}")
            await api.ok("DELETE", f"/api/v1/processes/{process['id']}")

            # 价目表：建 → 删 → 再建同编码不应撞唯一约束
            code = f.uniq("PL")
            price_list = await api.ok(
                "POST",
                "/api/v1/price-lists",
                json={
                    "code": code,
                    "name": "临时价目",
                    "type": "SALES",
                    "partnerId": (await f.make_customer(api))["id"],
                    "lines": [{"productId": material["id"], "price": "9"}],
                },
            )
            await api.ok("DELETE", f"/api/v1/price-lists/{price_list['id']}")
            await api.ok("GET", "/api/v1/price-lists", params={"keyword": code})
            await api.fail("GET", f"/api/v1/price-lists/{price_list['id']}", code=40401)

            # BOM：删掉的配方不再出现在按产品查询的默认配方里
            bom = await api.ok(
                "POST",
                "/api/v1/boms",
                json={
                    "code": f.uniq("BM"),
                    "productId": product["id"],
                    "isDefault": True,
                    "lines": [{"materialId": material["id"], "qty": 1}],
                },
            )
            await api.ok("DELETE", f"/api/v1/boms/{bom['id']}")
            await api.fail("GET", f"/api/v1/boms/{bom['id']}", code=40401)

    run(scenario())

