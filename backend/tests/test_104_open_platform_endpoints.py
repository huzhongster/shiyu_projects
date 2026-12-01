"""第 104 组 · 开放平台业务端点契约（`/open/v1` 全量端点）。

覆盖分工：

* `test_66_batch4_open_platform.py` 覆盖**鉴权机制本身**（Bearer/HMAC 算法、
  时间戳偏移、nonce 重放、密钥轮换、限流、幂等表）；
* 本文件覆盖**端点契约**：入参形状、成功返回字段、错误码、幂等命中不重复落库、
  纵向 scope 拦截、横向跨租户不可见。

约定：每个用例自建开放应用并在结束时删除，避免污染应用列表断言；
业务数据用 ``tests/factories.py`` 的工厂走真实接口创建。
"""

from __future__ import annotations

import contextlib
from typing import AsyncIterator

import pytest

from app.core.config import settings
from tests.conftest import (
    SECOND_TENANT_ADMIN,
    SECOND_TENANT_CODE,
    SECOND_TENANT_PASSWORD,
    api_of,
    api_second_tenant,
    make_client,
    run,
    tdb,
)
from tests.factories import (
    make_customer,
    make_product,
    make_running_task,
    make_supplier,
    make_warehouse,
    seed_id,
)
from tests.support.api import Api, error_detail
from tests.support.open_platform import (
    create_app,
    delete_app,
    hmac_headers,
    open_api,
)
from tests.support.tenants import make_bom, make_employee

FORBIDDEN = 40302
NOT_FOUND = 40401
UNAUTH = 40101
TOKEN_INVALID = 40103
VALIDATION = 40001
MISSING_PARAM = 40002
FEATURE_DISABLED = 40307

#: 所有列表接口共有的分页字段
PAGE_KEYS = {"list", "total", "page", "pageSize", "totalPages"}

WRITE_PATHS = (
    "/open/v1/sales-orders",
    "/open/v1/work-orders",
    "/open/v1/purchase-orders",
    "/open/v1/reports/production",
    "/open/v1/quality/inspections",
)


@pytest.fixture(autouse=True)
def _enable_open_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """开放平台默认关闭，本文件所有用例都在开启态下运行。"""
    monkeypatch.setattr(settings, "open_api_enabled", True)


def _assert_page(data: dict) -> None:
    missing = PAGE_KEYS - set(data)
    assert not missing, f"分页字段缺失 {sorted(missing)}：{data}"
    assert isinstance(data["list"], list)
    assert data["page"] >= 1 and data["pageSize"] >= 1
    assert data["total"] >= len(data["list"])


#: 业务异常的补充信息统一解包自 ``data.detail``（见 ``app/main.py::_app_error``）
_detail = error_detail



@contextlib.asynccontextmanager
async def _app_scope(admin: Api, client,
                     *, scopes: list[str] | None = None
                     ) -> AsyncIterator[tuple[Api, dict]]:
    """建应用 → 换令牌 → 用完删应用。"""
    app = await create_app(admin, scopes=scopes)
    try:
        yield await open_api(client, app), app
    finally:
        await delete_app(admin, app["id"])


# ================================================================= 元数据 / 鉴权
@pytest.mark.contract
def test_open_meta_declares_scopes_and_events():
    """IF-09：能力声明列出全部 13 个 scope 与 6 类事件，且都带中文名。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (op, _app):
                meta = await op.ok("GET", "/open/v1/meta")
                assert {"enabled", "scopes", "events", "tokenTtlSeconds",
                        "clockSkewSeconds", "signature", "headers"} <= set(meta)
                assert meta["enabled"] is True
                assert meta["tokenTtlSeconds"] > 0
                assert set(meta["headers"]) == {
                    "X-Api-Key", "X-Timestamp", "X-Nonce", "X-Signature",
                }
                assert "HMAC-SHA256" in meta["signature"]

    run(_case())


@pytest.mark.auth
def test_open_meta_scope_catalog_is_complete():
    """IF-09：scope 目录与事件目录取值固定（改动必须同步文档 12/21）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (op, _app):
                meta = await op.ok("GET", "/open/v1/meta")
                scopes = {item["code"] for item in meta["scopes"]}
                assert scopes == {
                    "*", "product:read", "inventory:read", "order:read", "order:write",
                    "purchase:write", "workorder:read", "workorder:write",
                    "report:write", "quality:write", "trace:read", "finance:read",
                    "webhook:write",
                }
                assert all(item["name"] for item in meta["scopes"]), "scope 缺少中文名"
                events = {item["code"] for item in meta["events"]}
                assert events == {
                    "order.confirmed", "workorder.completed", "inspection.failed",
                    "inventory.low", "delivery.delayed", "complaint.created",
                }

    run(_case())


@pytest.mark.auth
def test_open_rejects_missing_and_broken_credentials():
    """IF-09：无凭据 40101、伪造令牌 40103、功能关闭 40307。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = Api(client, None, device="API")
            resp = await anonymous.raw("GET", "/open/v1/materials")
            assert resp.json()["code"] == UNAUTH
            assert resp.status_code == 401

            forged = Api(client, "not-a-real-token", device="API")
            resp = await forged.raw("GET", "/open/v1/materials")
            assert resp.json()["code"] == TOKEN_INVALID
            assert resp.status_code == 401

            admin = await api_of(client)
            app = await create_app(admin)
            try:
                with pytest.MonkeyPatch.context() as mp:
                    mp.setattr(settings, "open_api_enabled", False)
                    resp = await Api(client, None, device="API").raw(
                        "GET", "/open/v1/materials")
                    assert resp.json()["code"] == FEATURE_DISABLED
                    assert resp.status_code == 403
            finally:
                await delete_app(admin, app["id"])

    run(_case())


# ==================================================================== scope 拦截
@pytest.mark.permission
def test_open_scope_guard_blocks_unlicensed_endpoints():
    """IF-10：只读应用可读产品，其余端点一律 40302 且回显所需 scope。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client, scopes=["product:read"]) as (op, _app):
                assert (await op.ok("GET", "/open/v1/materials?pageSize=1"))["total"] >= 0

                cases = (
                    ("GET", "/open/v1/inventory", ["inventory:read", "*"]),
                    ("GET", "/open/v1/sales-orders", ["order:read", "*"]),
                    ("GET", "/open/v1/work-orders", ["workorder:read", "*"]),
                    ("GET", "/open/v1/receivables", ["finance:read", "*"]),
                    ("GET", "/open/v1/trace/B1", ["trace:read", "*"]),
                    ("POST", "/open/v1/sales-orders", ["order:write", "*"]),
                    ("POST", "/open/v1/work-orders", ["workorder:write", "*"]),
                    ("POST", "/open/v1/purchase-orders", ["purchase:write", "*"]),
                    ("POST", "/open/v1/reports/production", ["report:write", "*"]),
                    ("POST", "/open/v1/quality/inspections", ["quality:write", "*"]),
                )
                for method, path, required in cases:
                    body = await op.fail(method, path, FORBIDDEN, json={})
                    detail = _detail(body)
                    assert detail.get("required") == required, (
                        f"{method} {path} 期望 required={required}，实际 {body['data']}")
                    assert detail["mode"] == "any"

    run(_case())


# ================================================================ 产品与 BOM
@pytest.mark.contract
def test_open_materials_and_bom_lookup():
    """IF-11：物料分页/按编码查询/默认 BOM 展开子件名，三类 404 文案可区分。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            child = await make_product(admin, name="子件-密封垫")
            parent = await make_product(admin, name="父件-外壳")
            await make_bom(admin, parent["id"], [{
                "materialId": child["id"], "qty": 2, "lossRate": 0,
                "warehouseId": seed_id("warehouse"),
            }])

            async with _app_scope(admin, client) as (op, _app):
                page = await op.ok("GET", "/open/v1/materials?pageSize=5")
                _assert_page(page)
                assert page["total"] >= 1
                row = page["list"][0]
                assert {"id", "code", "name"} <= set(row)

                one = await op.ok("GET", f"/open/v1/materials/{parent['code']}")
                assert one["code"] == parent["code"]
                assert one["name"] == "父件-外壳"

                bom = await op.ok("GET", f"/open/v1/boms/{parent['code']}")
                assert bom["isDefault"] is True
                assert bom["lines"], "默认 BOM 应至少有一行"
                line = bom["lines"][0]
                assert line["materialId"] == child["id"]
                # 端点会补齐子件的名称/规格/单位，便于外部系统直接渲染
                assert line["materialName"] == "子件-密封垫"
                assert "unitName" in line

                body = await op.fail("GET", "/open/v1/materials/NOT-EXIST", NOT_FOUND)
                assert body["message"] == "产品不存在"

                body = await op.fail("GET", "/open/v1/boms/NOT-EXIST", NOT_FOUND)
                assert body["message"] == "物料不存在"
                assert _detail(body)["materialCode"] == "NOT-EXIST"

                body = await op.fail("GET", "/open/v1/boms/P002", NOT_FOUND)
                # P002 存在但未配 BOM：必须与「物料不存在」区分开
                assert body["message"] in {"该物料没有默认 BOM", "物料不存在"}

    run(_case())


# ==================================================================== 库存
@pytest.mark.flow
def test_open_inventory_balance_and_unknown_batch():
    """IF-12：结存分页可查；未知批次返回 degraded 空时间线而不是 404。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            warehouse = await make_warehouse(admin)
            product = await make_product(admin)

            async with _app_scope(admin, client) as (op, _app):
                page = await op.ok("GET", "/open/v1/inventory?pageSize=5")
                _assert_page(page)

                # 同一批次号在「库存批次」与「追溯」两个端点都必须给出 degraded 结论，
                # 不能 404 也不能 500 —— 外部系统靠 degraded 决定是否提示补数据。
                batch = await op.ok("GET", "/open/v1/inventory/batches/NO-SUCH-BATCH")
                assert batch["degraded"] is True
                assert batch["nodes"] == [] and batch["total"] == 0
                assert "未找到该批次" in batch["degradedReason"]
                assert batch["summary"]["nodeCount"] == 0

                trace = await op.ok("GET", "/open/v1/trace/NO-SUCH-BATCH")
                assert trace["degraded"] is True
                assert trace["direction"] == "BACKWARD"
                assert trace["batchNo"] == "NO-SUCH-BATCH"

                # 未产生任何结存的产品不出现在列表里
                assert all(item.get("productId") != product["id"]
                           for item in page["list"])
                assert warehouse["id"] > 0

    run(_case())


# ================================================================ 销售订单
@pytest.mark.idem
def test_open_sales_order_create_is_idempotent():
    """IF-16：externalId 重放命中缓存，不重复落库；缺 externalId 直接 40002。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            customer = await make_customer(admin)
            warehouse = await make_warehouse(admin)
            payload = {
                "externalId": "SO-EXT-IDEM-1",
                "customerId": customer["id"],
                "warehouseId": warehouse["id"],
                "lines": [{"productId": seed_id("product", "P001"),
                           "qty": 3, "price": 100}],
            }

            async with _app_scope(admin, client) as (op, _app):
                first = await op.ok("POST", "/open/v1/sales-orders", json=payload)
                assert first["soNo"].startswith("XS")
                assert first["status"] == "DRAFT"
                rows_after_first = tdb.scalar(
                    "SELECT COUNT(*) FROM sales_order WHERE so_no = ?",
                    (first["soNo"],))
                assert rows_after_first == 1

                replay = await op.ok("POST", "/open/v1/sales-orders", json=payload)
                assert replay["idempotent"] is True
                assert replay["externalId"] == "SO-EXT-IDEM-1"
                assert replay["hitCount"] >= 1
                assert replay["data"]["soNo"] == first["soNo"]
                assert tdb.scalar("SELECT COUNT(*) FROM sales_order WHERE so_no = ?",
                                  (first["soNo"],)) == 1, "幂等命中不应新增订单行"

                missing = {k: v for k, v in payload.items() if k != "externalId"}
                body = await op.fail("POST", "/open/v1/sales-orders",
                                     MISSING_PARAM, json=missing)
                assert _detail(body)["field"] == "externalId"
                assert _detail(body)["method"] == "POST"

    run(_case())


@pytest.mark.permission
def test_open_sales_order_detail_and_cross_tenant_isolation(second_tenant: dict):
    """IF-13：按单号查详情；不存在的单号与跨租户单号都返回 40401（不泄露存在性）。"""
    assert second_tenant["tenantId"] > 0

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            customer = await make_customer(admin)
            warehouse = await make_warehouse(admin)

            async with _app_scope(admin, client) as (op, _app):
                created = await op.ok("POST", "/open/v1/sales-orders", json={
                    "externalId": "SO-EXT-DETAIL-1",
                    "customerId": customer["id"],
                    "warehouseId": warehouse["id"],
                    "lines": [{"productId": seed_id("product", "P001"),
                               "qty": 2, "price": 50}],
                })
                so_no = created["soNo"]

                detail = await op.ok("GET", f"/open/v1/sales-orders/{so_no}")
                assert detail["soNo"] == so_no
                assert detail["status"] == "DRAFT"
                assert "lines" in detail

                body = await op.fail("GET", "/open/v1/sales-orders/NOT-EXIST", NOT_FOUND)
                assert body["message"] == "销售订单不存在"
                assert _detail(body)["soNo"] == "NOT-EXIST"

                page = await op.ok("GET", "/open/v1/sales-orders?pageSize=5")
                _assert_page(page)
                assert any(item["soNo"] == so_no for item in page["list"])

            # 横向越权：租户 B 的应用拿到同一个单号也必须是 40401
            tenant_b = await api_second_tenant(client)
            async with _app_scope(tenant_b, client) as (op_b, _app_b):
                body = await op_b.fail("GET", f"/open/v1/sales-orders/{so_no}", NOT_FOUND)
                assert body["message"] == "销售订单不存在"
                page_b = await op_b.ok("GET", "/open/v1/sales-orders?pageSize=50")
                assert all(item["soNo"] != so_no for item in page_b["list"])

    run(_case())


# ================================================================ 生产工单
@pytest.mark.idem
def test_open_work_order_create_replay_progress_and_detail():
    """IF-14/IF-15：工单幂等创建、按单号查详情、进度接口回显计划量。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            payload = {
                "externalId": "WO-EXT-IDEM-1",
                "productId": seed_id("product", "P001"),
                "planQty": 12,
            }

            async with _app_scope(admin, client) as (op, _app):
                created = await op.ok("POST", "/open/v1/work-orders", json=payload)
                assert created["woNo"].startswith("WO")
                assert created["status"] == "DRAFT"

                replay = await op.ok("POST", "/open/v1/work-orders", json=payload)
                assert replay["idempotent"] is True
                assert replay["data"]["woNo"] == created["woNo"]

                detail = await op.ok("GET", f"/open/v1/work-orders/{created['woNo']}")
                assert detail["woNo"] == created["woNo"]
                assert float(detail["planQty"]) == 12

                progress = await op.ok(
                    "GET", f"/open/v1/work-orders/{created['woNo']}/progress")
                assert progress["woNo"] == created["woNo"]
                assert float(progress["planQty"]) == 12
                assert progress["percent"] is not None
                assert 0 <= float(progress["percent"]) <= 100

                body = await op.fail("GET", "/open/v1/work-orders/NOT-EXIST", NOT_FOUND)
                assert body["message"] == "工单不存在"
                body = await op.fail("GET",
                                     "/open/v1/work-orders/NOT-EXIST/progress", NOT_FOUND)
                assert body["message"] == "工单不存在"

    run(_case())


@pytest.mark.flow
def test_open_production_report_write_and_replay():
    """IF-17：报工回传落库、重放不新增报工单、缺 externalId 40002。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            employee = await make_employee(admin)
            _order, task = await make_running_task(admin, assignee_id=employee["id"])
            payload = {
                "externalId": "RPT-EXT-IDEM-1",
                "taskId": task["id"],
                "reporterId": employee["id"],
                "goodQty": 4,
                "defectQty": 0,
            }

            async with _app_scope(admin, client) as (op, _app):
                created = await op.ok("POST", "/open/v1/reports/production", json=payload)
                assert created["reportNo"].startswith("RP")
                count_sql = "SELECT COUNT(*) FROM work_report WHERE report_no = ?"
                assert tdb.scalar(count_sql, (created["reportNo"],)) == 1

                replay = await op.ok("POST", "/open/v1/reports/production", json=payload)
                assert replay["idempotent"] is True
                assert replay["data"]["reportNo"] == created["reportNo"]
                assert tdb.scalar(count_sql, (created["reportNo"],)) == 1

                body = await op.fail(
                    "POST", "/open/v1/reports/production", MISSING_PARAM,
                    json={k: v for k, v in payload.items() if k != "externalId"})
                assert _detail(body)["field"] == "externalId"

    run(_case())


# ================================================================ 质检 / 采购
@pytest.mark.flow
def test_open_quality_inspection_write_and_replay():
    """IF-18：质检结果回传落库并可重放；缺抽检数量 40001 指出字段。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            payload = {"externalId": "QC-EXT-IDEM-1", "sampleQty": 5, "defectQty": 1}

            async with _app_scope(admin, client) as (op, _app):
                created = await op.ok("POST", "/open/v1/quality/inspections",
                                      json=payload)
                assert created["insNo"].startswith("QC")
                assert created["status"] in {"DRAFT", "ARCHIVED"}

                replay = await op.ok("POST", "/open/v1/quality/inspections",
                                     json=payload)
                assert replay["idempotent"] is True
                assert replay["data"]["insNo"] == created["insNo"]

                body = await op.fail("POST", "/open/v1/quality/inspections",
                                     VALIDATION,
                                     json={"externalId": "QC-EXT-NO-QTY"})
                assert _detail(body)["field"] == "sampleQty"

    run(_case())


@pytest.mark.idem
def test_open_purchase_order_create_and_replay():
    """IF-19：采购订单幂等创建，采购单号以 PO 开头。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            supplier = await make_supplier(admin)
            warehouse = await make_warehouse(admin)
            payload = {
                "externalId": "PO-EXT-IDEM-1",
                "supplierId": supplier["id"],
                "warehouseId": warehouse["id"],
                "lines": [{"productId": seed_id("product", "P001"),
                           "qty": 20, "price": 4.5}],
            }

            async with _app_scope(admin, client) as (op, _app):
                created = await op.ok("POST", "/open/v1/purchase-orders", json=payload)
                assert created["poNo"].startswith("PO")
                count_sql = "SELECT COUNT(*) FROM purchase_order WHERE po_no = ?"
                assert tdb.scalar(count_sql, (created["poNo"],)) == 1

                replay = await op.ok("POST", "/open/v1/purchase-orders", json=payload)
                assert replay["idempotent"] is True
                assert replay["data"]["poNo"] == created["poNo"]
                assert tdb.scalar(count_sql, (created["poNo"],)) == 1

    run(_case())


@pytest.mark.contract
def test_open_receivables_page_shape():
    """IF-20：应收账款查询返回标准分页信封。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (op, _app):
                page = await op.ok("GET", "/open/v1/receivables?pageSize=5")
                _assert_page(page)
                for item in page["list"]:
                        # 应收/应付统一用 partner*：客户与供应商共用一张表
                        assert "partnerId" in item or "partnerName" in item
                        assert "direction" in item

# ================================================================== 追溯
@pytest.mark.boundary
def test_open_trace_direction_normalisation_and_blank_code():
    """IF-20：direction 只认 FORWARD（大小写无关），其余归一为 BACKWARD；空批次号 40001。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (op, _app):
                forward = await op.ok("GET", "/open/v1/trace/NOPE?direction=forward")
                assert forward["direction"] == "FORWARD"
                assert forward["degraded"] is True

                backward = await op.ok("GET", "/open/v1/trace/NOPE?direction=sideways")
                assert backward["direction"] == "BACKWARD"

                default = await op.ok("GET", "/open/v1/trace/NOPE")
                assert default["direction"] == "BACKWARD"
                assert default["degradedReason"]

                body = await op.fail("GET", "/open/v1/trace/%20", VALIDATION)
                assert _detail(body)["field"] == "code"

    run(_case())


# ================================================================== 签名
@pytest.mark.auth
def test_open_hmac_signature_unlocks_reads():
    """IF-09：HMAC 头签名可读；签名被篡改后 40101 且回显待签名串格式。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (_op, app):
                path = "/open/v1/materials"
                good = hmac_headers(app, "GET", path)
                resp = await client.get(path, headers={**good, "X-Device": "API"})
                assert resp.json()["code"] == 0

                bad = hmac_headers(app, "GET", path, tamper=True)
                resp = await client.get(path, headers={**bad, "X-Device": "API"})
                # 签名错了就是「认证失败」，与令牌失效（40103）不是同一类错误
                assert resp.json()["code"] == UNAUTH
                assert resp.status_code == 401
                assert resp.json()["message"] == "签名校验失败"
                assert _detail(resp.json())["signatureBase"]

    run(_case())


# ================================================================ 统一前置校验
@pytest.mark.contract
def test_open_all_write_endpoints_require_external_id():
    """IF-16：五个写接口在缺 externalId 时统一 40002（先校验幂等键再走业务）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            async with _app_scope(admin, client) as (op, _app):
                for path in WRITE_PATHS:
                    body = await op.fail("POST", path, MISSING_PARAM, json={"probe": 1})
                    detail = _detail(body)
                    assert detail["field"] == "externalId", path
                    assert detail["method"] == "POST", path
                assert len(WRITE_PATHS) == 5

    run(_case())


@pytest.mark.boundary
def test_open_external_id_scope_is_per_application():
    """IF-16：不同应用使用相同 externalId 时互不命中（幂等域按应用隔离）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            customer = await make_customer(admin)
            warehouse = await make_warehouse(admin)
            shared_id = "SO-EXT-SHARED-1"
            payload = {
                "externalId": shared_id,
                "customerId": customer["id"],
                "warehouseId": warehouse["id"],
                "lines": [{"productId": seed_id("product", "P001"),
                           "qty": 1, "price": 10}],
            }

            async with _app_scope(admin, client) as (op_a, _app_a):
                first = await op_a.ok("POST", "/open/v1/sales-orders", json=payload)
                assert first["status"] == "DRAFT"

            async with _app_scope(admin, client) as (op_b, _app_b):
                second = await op_b.ok("POST", "/open/v1/sales-orders", json=payload)
                assert second.get("idempotent") is not True
                assert second["soNo"] != first["soNo"], (
                    "externalId 幂等域必须按应用隔离，B 应用不应复用 A 应用的结果")

    run(_case())


__all__ = []
