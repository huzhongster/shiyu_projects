"""请求体与查询串的边界/脏数据测试。

目标：**任何输入都只能得到 4xx 业务错误或正常结果，永远不会 5xx**，
且错误必须是统一信封、错误码与 HTTP 状态一致。
"""

from __future__ import annotations

import pytest

from tests.conftest import api_of, make_client, run
from tests.factories import make_product, seed_id, uniq


@pytest.mark.boundary
def test_malformed_json_body() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            resp = await api.raw(
                "POST",
                "/api/v1/products",
                content=b"{not-json",
                headers={"Content-Type": "application/json"},
            )
            assert resp.status_code == 400
            body = resp.json()
            assert body["code"] == 40001
            assert body["traceId"] == resp.headers.get("X-Trace-Id")

    run(_case())


@pytest.mark.boundary
def test_empty_body_on_create() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            body = await api.fail("POST", "/api/v1/products", 40001, json={})
            fields = {item["field"] for item in (body.get("errors") or [])}
            assert {"code", "name"} <= fields, body

    run(_case())


@pytest.mark.boundary
def test_missing_single_required_field_is_reported() -> None:
    """逐个抽掉必填字段，错误必须精确指向缺失字段。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            base = {
                "code": uniq("MISS"),
                "name": "缺字段产品",
                "unitId": seed_id("unit", "PCS"),
                "category": "FINISHED",
            }
            for field in ("code", "name", "unitId"):
                payload = {k: v for k, v in base.items() if k != field}
                body = await api.fail("POST", "/api/v1/products", 40001, json=payload)
                fields = {item["field"] for item in (body.get("errors") or [])}
                assert field in fields, (field, body)

    run(_case())


@pytest.mark.boundary
def test_duplicate_code_conflict() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = uniq("DUP")
            await make_product(api, code=code)
            await api.fail(
                "POST",
                "/api/v1/products",
                40016,
                json={
                    "code": code,
                    "name": "重复编码",
                    "unitId": seed_id("unit", "PCS"),
                    "category": "FINISHED",
                },
            )

    run(_case())


@pytest.mark.boundary
def test_unknown_body_fields_are_ignored() -> None:
    """多余字段不报错，也不能写进库（防越权字段写入）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(
                api,
                code=uniq("EXTRA"),
                name="多余字段",
                hackField="x",
                tenantId=999,
                id=123456,
            )
            assert product["name"] == "多余字段"
            assert product["tenantId"] != 999
            assert product["id"] != 123456
            assert "hackField" not in product

    run(_case())


@pytest.mark.boundary
def test_wrong_type_on_numeric_field() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for value in ("abc", [], {}, True):
                body = await api.fail_any(
                    "POST",
                    "/api/v1/work-orders",
                    40001,
                    40007,
                    40018,
                    json={"productId": seed_id("product", "P001"), "planQty": value},
                )
                assert body["code"] != 0

    run(_case())


@pytest.mark.boundary
def test_negative_and_zero_quantities_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", "WH01")
            for qty in (0, -1, -0.0001):
                await api.fail_any(
                    "POST",
                    "/api/v1/stock/orders",
                    40018,
                    40001,
                    40014,
                    json={
                        "orderType": "IN",
                        "warehouseId": warehouse_id,
                        "lines": [{"productId": product["id"], "qty": qty, "price": 1}],
                    },
                )

    run(_case())


@pytest.mark.boundary
def test_special_characters_roundtrip() -> None:
    """引号、emoji、换行、SQL 片段都要原样存取。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            nasty = "O'Reilly \"测试\"; DROP TABLE product;--\n🎯"
            product = await make_product(api, code=uniq("SP"), name=nasty[:60])
            detail = await api.ok("GET", f"/api/v1/products/{product['id']}")
            assert detail["name"] == nasty[:60]

            # 表还在，且没有被注入影响
            again = await api.ok("GET", "/api/v1/products?pageSize=1")
            assert again["total"] >= 1

    run(_case())


@pytest.mark.boundary
def test_overlong_string_does_not_crash() -> None:
    """超长字符串不得 5xx（允许 4xx 或截断）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            resp = await api.raw(
                "POST",
                "/api/v1/products",
                json={
                    "code": "L" * 5,
                    "name": "长" * 5000,
                    "unitId": seed_id("unit", "PCS"),
                    "category": "FINISHED",
                },
            )
            assert resp.status_code < 500, resp.text[:200]

    run(_case())


@pytest.mark.boundary
def test_overflowing_primary_key() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in (
                "/api/v1/products/999999999999999999999",
                "/api/v1/products/0",
                "/api/v1/products/-1",
            ):
                body = await api.fail_any("GET", path, 40401, 40001, 40004)
                assert body["code"] != 0

    run(_case())


@pytest.mark.boundary
def test_null_and_empty_string_values() -> None:
    """显式传 null / 空串的选择性字段应被容忍或精确拒绝。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            resp = await api.raw(
                "POST",
                "/api/v1/products",
                json={
                    "code": uniq("NUL"),
                    "name": "空值测试",
                    "unitId": seed_id("unit", "PCS"),
                    "category": "FINISHED",
                    "spec": None,
                    "remark": "",
                },
            )
            assert resp.status_code < 500, resp.text[:200]

    run(_case())
