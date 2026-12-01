"""权限矩阵测试：6 个内置角色 × 关键接口 + 跨租户隔离 + 字段级权限。

数据来自 ``app/cli.py`` 的 ``ROLE_PERMISSIONS``：

* R1 厂长/管理员：``is_admin``，拥有全部权限
* R2 生产主管：work_order / task / work_report / wage:view / quality / report
* R3 车间工人：task:view,claim / work_report:view,create / wage:mine / master:view
* R4 仓库管理员：stock / purchase / sales:view,ship,return / master:view
* R5 质检员：quality 全量 / work_report:view,approve / stock:view
* R6 财务：wage 全量 / report:view,export / master:view
"""

from __future__ import annotations

import uuid

from app.models.master import Product
from tests.conftest import (
    Api,
    api_by_role,
    api_of,
    api_second_tenant,
    make_client,
    run,
    tdb,
)

UNIQUE = uuid.uuid4().hex[:6]
PASSWORD = "Tmp@123456"

#: 角色 → 必须允许的接口
ALLOW: dict[str, list[str]] = {
    "R1": ["GET /api/v1/users", "GET /api/v1/roles", "GET /api/v1/audit-logs"],
    "R2": [
        "GET /api/v1/work-orders",
        "GET /api/v1/wage/summary",
        "GET /api/v1/quality/defects",
        "GET /api/v1/reports/catalog",
    ],
    "R3": [
        "GET /api/v1/work-reports",
        "GET /api/v1/wage/mine",
        "GET /api/v1/products",
    ],
    "R4": [
        "GET /api/v1/stock/orders",
        "GET /api/v1/purchase/orders",
        "GET /api/v1/sales/orders",
    ],
    "R5": [
        "GET /api/v1/quality/defects",
        "GET /api/v1/work-reports",
        "GET /api/v1/stock/balances",
    ],
    "R6": [
        "GET /api/v1/wage/periods",
        "GET /api/v1/wage/summary",
        "GET /api/v1/reports/catalog",
    ],
}

#: 角色 → 必须拒绝（40302）的接口
DENY: dict[str, list[str]] = {
    "R2": [
        "GET /api/v1/users",
        "POST /api/v1/stock/orders",
        "POST /api/v1/purchase/orders",
        "POST /api/v1/roles",
    ],
    "R3": [
        "POST /api/v1/work-orders",
        "GET /api/v1/stock/orders",
        "GET /api/v1/wage/daily",
        "GET /api/v1/users",
    ],
    "R4": [
        "POST /api/v1/work-orders",
        "GET /api/v1/wage/summary",
        "POST /api/v1/products",
    ],
    "R5": [
        "POST /api/v1/work-orders",
        "POST /api/v1/stock/orders",
        "GET /api/v1/wage/daily",
    ],
    "R6": [
        "POST /api/v1/work-orders",
        "GET /api/v1/stock/orders",
        "POST /api/v1/quality/defects",
    ],
}


def test_allowed_endpoints_per_role() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            for role, paths in ALLOW.items():
                api = await api_by_role(client, role)
                for item in paths:
                    method, path = item.split(" ", 1)
                    body = await api.call(method, path)
                    assert body["code"] == 0, (
                        f"{role} 应可访问 {item}，实际 {body['code']} {body['message']}"
                    )

    run(_case())


def test_denied_endpoints_per_role() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            for role, paths in DENY.items():
                api = await api_by_role(client, role)
                for item in paths:
                    method, path = item.split(" ", 1)
                    body = await api.fail(method, path, 40302, json={})
                    assert body["data"]["detail"]["required"], "应给出所需权限码"

    run(_case())


def test_permission_checked_before_payload() -> None:
    """无权限时不应暴露参数校验细节（避免探测字段）。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            worker = await api_by_role(client, "R3")
            await worker.fail("POST", "/api/v1/stock/orders", 40302,
                              json={"__bad__": "x"})

    run(_case())


def test_admin_permissions_include_wildcard() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            me = await api.ok("GET", "/api/v1/auth/me")
            assert me["isAdmin"] is True
            assert "*" in me["permissions"]

    run(_case())


# ---------------------------------------------------------------------------
# 多租户隔离
def _tenant_a_product_id() -> int:
    return int(tdb.scalar("SELECT id FROM product WHERE code = 'P001' ORDER BY id LIMIT 1"))


def test_cross_tenant_read_is_404(second_tenant: dict) -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            other = await api_second_tenant(client)
            product_id = _tenant_a_product_id()
            # 不暴露存在性：统一 404
            await other.fail("GET", f"/api/v1/products/{product_id}", 40401)
            await other.fail("PUT", f"/api/v1/products/{product_id}", 40401,
                             json={"name": "篡改"})
            await other.fail("DELETE", f"/api/v1/products/{product_id}", 40401)
            await other.fail("GET", f"/api/v1/work-orders/{product_id}", 40401)

    run(_case())


def test_cross_tenant_lists_are_scoped(second_tenant: dict) -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            other = await api_second_tenant(client)
            page = await other.ok("GET", "/api/v1/products", params={
                "pageSize": 200,
            })
            ids = {int(row["id"]) for row in page["list"]}
            assert _tenant_a_product_id() not in ids
            # 同名编码在本租户内可见（唯一性只在本租户生效）
            codes = {row["code"] for row in page["list"]}
            assert "P001" in codes

    run(_case())


def test_cross_tenant_write_cannot_touch_foreign_rows(second_tenant: dict) -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            other = await api_second_tenant(client)
            admin = await api_of(client)
            product = await admin.ok("POST", "/api/v1/products", json={
                "code": f"X{UNIQUE}", "name": "越权目标", "unitId": 1,
                "category": "FINISHED",
            })
            await other.fail("PUT", f"/api/v1/products/{product['id']}", 40401,
                             json={"name": "改掉"})
            # 原记录未被改动
            fresh = await admin.ok("GET", f"/api/v1/products/{product['id']}")
            assert fresh["name"] == "越权目标"

    run(_case())


def test_cross_tenant_kitting_and_mrp_are_404(second_tenant: dict) -> None:
    """齐套分析 / MRP 试算曾用 ``session.get(WorkOrder)`` 直查，绕过租户过滤。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            other = await api_second_tenant(client)
            order = await admin.ok("POST", "/api/v1/work-orders", json={
                "productId": tdb.scalar(
                    "SELECT id FROM product WHERE code = 'P001' ORDER BY id LIMIT 1"
                ),
                "planQty": 5,
            })
            wo_id = int(order["id"])
            # 本租户可正常齐套
            mine = await admin.ok("GET", f"/api/v1/stock/kitting/{wo_id}")
            assert mine["woId"] == wo_id
            # 他租户：不暴露存在性
            await other.fail("GET", f"/api/v1/stock/kitting/{wo_id}", 40401)
            await other.fail("POST", "/api/v1/stock/kitting", 40401,
                             json={"workOrderIds": [wo_id]})
            # MRP 试算走 sourceIds，跨租户订单被租户过滤直接忽略（fail-closed）
            mrp = await other.ok("POST", "/api/v1/mrp/simulate",
                                 json={"sourceIds": [wo_id]})
            assert mrp["orderCount"] == 0

    run(_case())


# ---------------------------------------------------------------------------
# 字段级权限
def _role_id(code: str) -> int:
    return int(tdb.scalar("SELECT id FROM role WHERE code = ? ORDER BY id LIMIT 1",
                          (code,)))


def test_hidden_field_is_omitted() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            rid = _role_id("R3")
            await admin.ok("PUT", f"/api/v1/roles/{rid}/field-permissions", json={
                "fieldPermissions": [
                    {"entity": Product.__tablename__, "field": "spec",
                     "access": "hidden"},
                ],
            })
            worker = await api_by_role(client, "R3")
            detail = await worker.ok("GET", "/api/v1/products/options")
            assert isinstance(detail, list)
            page = await worker.ok("GET", "/api/v1/products", params={"pageSize": 5})
            assert page["list"], "至少应有一条产品"
            for row in page["list"]:
                assert "spec" not in row, "隐藏字段不应出现在响应中"

            # 还原，避免影响其它用例
            await admin.ok("PUT", f"/api/v1/roles/{rid}/field-permissions",
                           json={"fieldPermissions": []})
            restored = await worker.ok("GET", "/api/v1/products",
                                       params={"pageSize": 5})
            assert any("spec" in row for row in restored["list"])

    run(_case())


def test_readonly_field_rejects_write() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            role = await admin.ok("POST", "/api/v1/roles", json={
                "code": f"M{UNIQUE}", "name": "受限维护员",
                "permissions": ["master:view", "master:update"],
                "dataScope": {"type": "ALL"},
            })
            table = Product.__tablename__
            await admin.ok("PUT", f"/api/v1/roles/{role['id']}/field-permissions",
                           json={"fieldPermissions": [
                               {"entity": table, "field": "name",
                                "access": "readonly"},
                           ]})
            account = f"ro_{UNIQUE}"
            await admin.ok("POST", "/api/v1/users", json={
                "account": account, "name": "受限用户", "password": PASSWORD,
                "roleIds": [role["id"]],
            })
            api = await api_of(client, account, PASSWORD)

            product_id = _tenant_a_product_id()
            body = await api.fail("PUT", f"/api/v1/products/{product_id}", 40304,
                                  json={"name": "非法改名"})
            assert body["data"]["detail"]["field"] == "name"
            assert body["errors"][0]["field"] == "name"

            # 其它可写字段不受影响
            updated = await api.ok("PUT", f"/api/v1/products/{product_id}",
                                   json={"safetyStock": 7})
            assert updated["safetyStock"] == "7.0000"  # Decimal 按列精度序列化为字符串

    run(_case())


def test_no_permission_returns_40302_not_404() -> None:
    """无权限用户访问不存在的资源时，也应先给出 40302。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", "/api/v1/users/999999", 40302)

    run(_case())


def test_device_header_changes_context_only() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            for device in ("WEB", "PDA", "KIOSK"):
                scoped = Api(client, api.token, device=device)
                me = await scoped.ok("GET", "/api/v1/auth/me")
                assert me["account"]

    run(_case())
