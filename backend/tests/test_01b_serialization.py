"""序列化契约：camelCase、Decimal 字符串定标、ISO 时间、null 语义、分页骨架。"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.conftest import api_of, make_client, run
from tests.factories import make_product, make_stock_order, seed_id

DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _walk(value: Any):
    """深度遍历 JSON，产出 (路径, 值)。"""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def test_page_payload_skeleton() -> None:
    """列表必须是 ``list/total/page/pageSize/totalPages``。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in (
                "/api/v1/products?page=1&pageSize=5",
                "/api/v1/work-orders?page=1&pageSize=5",
                "/api/v1/stock/balances?page=1&pageSize=5",
                "/api/v1/audit-logs?page=1&pageSize=5",
            ):
                data = await api.ok("GET", path)
                assert set(data) >= {"list", "total", "page", "pageSize", "totalPages"}
                assert isinstance(data["list"], list)
                assert data["pageSize"] == 5
                expected = (data["total"] + 4) // 5 if data["total"] else 0
                assert data["totalPages"] == expected, (path, data["total"], data["totalPages"])

    run(_case())


@pytest.mark.contract
def test_all_keys_are_camel_case() -> None:
    """响应中不得出现 snake_case 键。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            await make_stock_order(api, order_type="IN", confirm=True)
            paths = [
                "/api/v1/products?page=1&pageSize=20",
                "/api/v1/work-orders?page=1&pageSize=20",
                "/api/v1/stock/balances?page=1&pageSize=20",
                "/api/v1/stock/transactions?page=1&pageSize=20",
                "/api/v1/reports/catalog",
                "/api/v1/users?page=1&pageSize=20",
            ]
            bad: list[tuple[str, str]] = []
            for path in paths:
                data = await api.ok("GET", path)
                bad.extend((path, key) for key, _ in _walk(data) if "_" in key)
            assert not bad, f"存在 snake_case 键: {bad[:20]}"

    run(_case())


@pytest.mark.contract
def test_decimal_is_string_with_column_scale() -> None:
    """数量 4 位、金额 2 位、成本 6 位小数，且必须是字符串。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", "WH01")
            order = await make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                lines=[{"productId": product["id"], "qty": 3, "price": "12.5"}],
                confirm=True,
            )
            line = order["lines"][0]
            assert isinstance(line["qty"], str) and re.fullmatch(r"\d+\.\d{4}", line["qty"]), line["qty"]
            assert isinstance(line["price"], str), line["price"]
            assert isinstance(line["amount"], str) and re.fullmatch(r"-?\d+\.\d{2}", line["amount"]), line

            balance = await api.ok("GET", f"/api/v1/stock/balances/product/{product['id']}")
            # 列值：字符串 + 列精度；聚合值：JSON 数字（口径见 var/doc-gaps.md）
            assert isinstance(balance["totalQty"], (int, float))
            entry = balance["list"][0]
            assert re.fullmatch(r"-?\d+\.\d{6}", entry["avgCost"]), entry["avgCost"]
            assert re.fullmatch(r"-?\d+\.\d{4}", entry["qty"]), entry["qty"]

    run(_case())


@pytest.mark.contract
def test_datetime_and_date_format() -> None:
    """时间带时区偏移、日期只有年月日。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            assert DATETIME_RE.match(product["createdAt"]), product["createdAt"]
            assert "T" not in product["createdAt"][:10]

            orders = await api.ok("GET", "/api/v1/work-orders?page=1&pageSize=5")
            for item in orders["list"]:
                for key, value in item.items():
                    if key.endswith("At") and value is not None:
                        assert DATETIME_RE.match(value), (key, value)
                    if key.endswith("Date") and value is not None:
                        assert DATE_RE.match(value), (key, value)

    run(_case())


@pytest.mark.contract
def test_null_never_becomes_empty_string() -> None:
    """空值是 null，不是 ``""``。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, spec=None, remark=None)
            for key in ("spec", "remark", "barcode", "safetyQty"):
                value = product.get(key)
                assert value is None or value != "", f"{key} 出现了空字符串"
            assert "spec" in product, "null 字段也要保留键"

    run(_case())


@pytest.mark.contract
def test_boolean_fields_are_json_booleans() -> None:
    """布尔字段必须是 true/false，不能是 0/1 或 "0"。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            roles = await api.ok("GET", "/api/v1/roles?page=1&pageSize=50")
            for role in roles["list"]:
                for key in ("isBuiltin", "isAdmin"):
                    if key in role:
                        assert isinstance(role[key], bool), (key, role[key])

    run(_case())
