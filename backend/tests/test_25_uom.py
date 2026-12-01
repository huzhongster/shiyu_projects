"""通用计量内核（F-PLT-001 / F-PLT-002）。

覆盖 PRD-15 验收条款：

* AC-PLT-020：辅助单位（1 卷 = 500 米）入库 2 卷 → 库存主单位 1000 米；
* AC-PLT-021：事后把换率改成 480，历史单据仍按快照 500 结算，新单按 480；
* AC-PLT-022：跨类别换算（件 → kg）被拒绝；
* BR-PLT-021：换率变更留痕（``unit_change_log``）；
* 单位删除守卫（``/units/{id}/usage``）。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support import db as tdb
from tests.support.api import Api

pytestmark = pytest.mark.contract

QTY_EPS = 1e-6


async def _make_length_pair(api: Api) -> tuple[dict, dict]:
    """主单位「米」+ 辅助单位「卷」，1 卷 = 500 米。"""
    base = await f.make_unit(api, name="米", dimension="LENGTH", decimalPlaces=2, isBase=1)
    aux = await f.make_unit(
        api,
        name="卷",
        dimension="LENGTH",
        decimalPlaces=0,
        rate=500,
        baseUnitId=base["id"],
    )
    return base, aux


def test_aux_unit_conversion_on_stock_in(seeded):
    """AC-PLT-020：2 卷入库 ⇒ 库存 1000 米，且行/流水保留录入口径快照。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            base, aux = await _make_length_pair(api)

            product = await f.make_product(
                api, name="钢丝", unitId=base["id"], unitMode="MULTI"
            )
            warehouse_id = f.seed_id("warehouse", "WH01")

            saved = await api.ok(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                json={"rows": [{"unitId": aux["id"], "rate": 500}]},
            )
            unit_ids = {row["unitId"] for row in saved}
            assert unit_ids == {base["id"], aux["id"]}, saved

            order = await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 2,
                        "unitId": aux["id"],
                        "price": 10,
                    }
                ],
            )
            assert order["orderType"] == "IN"

            balance = await f.product_balance(product["id"], warehouse_id)
            assert balance is not None
            assert abs(float(balance["qty"]) - 1000) < QTY_EPS
            assert int(balance["unit_id"]) == base["id"]

            line = tdb.fetch_one(
                "SELECT * FROM stock_order_line WHERE order_id = ?", (order["id"],)
            )
            assert line is not None
            assert abs(float(line["qty"]) - 1000) < QTY_EPS
            assert abs(float(line["input_qty"]) - 2) < QTY_EPS
            assert int(line["input_unit_id"]) == aux["id"]
            assert abs(float(line["unit_rate_snapshot"]) - 500) < QTY_EPS

            txn = tdb.fetch_one(
                "SELECT * FROM stock_txn WHERE product_id = ? ORDER BY id DESC LIMIT 1",
                (product["id"],),
            )
            assert txn is not None
            assert abs(float(txn["qty"]) - 1000) < QTY_EPS
            assert int(txn["unit_id"]) == base["id"]

    run(scenario())


def test_rate_change_does_not_rewrite_history(seeded):
    """AC-PLT-021 / BR-PLT-021：换率只影响之后的单据。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            base, aux = await _make_length_pair(api)
            product = await f.make_product(
                api, name="铜线", unitId=base["id"], unitMode="MULTI"
            )
            warehouse_id = f.seed_id("warehouse", "WH01")
            await api.ok(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                json={"rows": [{"unitId": aux["id"], "rate": 500}]},
            )
            first = await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[
                    {"productId": product["id"], "qty": 2, "unitId": aux["id"], "price": 1}
                ],
            )

            # 换率 500 → 480
            await api.ok(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                json={"rows": [{"unitId": aux["id"], "rate": 480}]},
            )
            logs = tdb.fetch_all(
                "SELECT * FROM unit_change_log WHERE product_id = ? ORDER BY id",
                (product["id"],),
            )
            assert len(logs) == 1, logs
            assert abs(float(logs[0]["old_rate"]) - 500) < QTY_EPS
            assert abs(float(logs[0]["new_rate"]) - 480) < QTY_EPS

            second = await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[
                    {"productId": product["id"], "qty": 2, "unitId": aux["id"], "price": 1}
                ],
            )

            old_line = tdb.fetch_one(
                "SELECT * FROM stock_order_line WHERE order_id = ?", (first["id"],)
            )
            new_line = tdb.fetch_one(
                "SELECT * FROM stock_order_line WHERE order_id = ?", (second["id"],)
            )
            assert abs(float(old_line["qty"]) - 1000) < QTY_EPS
            assert abs(float(old_line["unit_rate_snapshot"]) - 500) < QTY_EPS
            assert abs(float(new_line["qty"]) - 960) < QTY_EPS
            assert abs(float(new_line["unit_rate_snapshot"]) - 480) < QTY_EPS

            balance = await f.product_balance(product["id"], warehouse_id)
            assert abs(float(balance["qty"]) - 1960) < QTY_EPS

    run(scenario())


def test_cross_dimension_unit_rejected(seeded):
    """AC-PLT-022：件 → kg 跨类别换算直接拒绝。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            piece = await f.make_unit(api, name="件", dimension="COUNT", isBase=1)
            weight = await f.make_unit(api, name="千克", dimension="WEIGHT", isBase=1)
            product = await f.make_product(api, name="包装盒", unitId=piece["id"])

            resp = await api.fail(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                code=40001,
                json={"rows": [{"unitId": weight["id"], "rate": 1}]},
            )
            assert "类别" in resp["message"]

            # 换算表未被污染：只允许补充主单位自身
            rows = await api.ok("GET", f"/api/v1/products/{product['id']}/units")
            assert {row["unitId"] for row in rows} == {piece["id"]}

    run(scenario())


def test_product_unit_config_guards(seeded):
    """产品单位表：唯一主单位 / 重复单位 / 单位必须存在。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            base = await f.make_unit(api, name="箱", dimension="COUNT", isBase=1)
            other = await f.make_unit(api, name="托", dimension="COUNT", rate=10,
                                      baseUnitId=base["id"])
            product = await f.make_product(api, name="整箱产品", unitId=base["id"])

            # 两个主单位
            await api.fail(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                code=40014,
                json={
                    "rows": [
                        {"unitId": base["id"], "rate": 1, "isBase": True},
                        {"unitId": other["id"], "rate": 10, "isBase": True},
                    ]
                },
            )
            # 主单位换算率必须为 1
            await api.fail(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                code=40014,
                json={"rows": [{"unitId": base["id"], "rate": 2, "isBase": True}]},
            )
            # 重复单位
            await api.fail(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                code=40014,
                json={
                    "rows": [
                        {"unitId": base["id"], "rate": 1, "isBase": True},
                        {"unitId": base["id"], "rate": 10},
                    ]
                },
            )
            # 单位不存在
            await api.fail(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                code=40001,
                json={"rows": [{"unitId": 99999999, "rate": 1}]},
            )

            ok = await api.ok(
                "PUT",
                f"/api/v1/products/{product['id']}/units",
                json={"rows": [{"unitId": other["id"], "rate": 10}]},
            )
            assert {row["unitId"]: float(row["rate"]) for row in ok} == {
                base["id"]: 1.0,
                other["id"]: 10.0,
            }

    run(scenario())


def test_unit_usage_guard_blocks_delete(seeded):
    """被引用的单位不允许删除，`/units/{id}/usage` 给出引用明细。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            unit = await f.make_unit(api, name="桶", dimension="COUNT", isBase=1)
            await f.make_product(api, name="涂料", unitId=unit["id"])

            usage = await api.ok("GET", f"/api/v1/units/{unit['id']}/usage")
            assert usage["used"] is True
            assert usage["productCount"] == 1
            await api.fail("DELETE", f"/api/v1/units/{unit['id']}", code=40014)

            free = await f.make_unit(api, name="空单位", dimension="COUNT")
            usage2 = await api.ok("GET", f"/api/v1/units/{free['id']}/usage")
            assert usage2["used"] is False
            await api.ok("DELETE", f"/api/v1/units/{free['id']}")

    run(scenario())


def test_unit_validation_rejects_bad_values(seeded):
    """单位维度的枚举与数值校验。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            await api.fail(
                "POST",
                "/api/v1/units",
                code=40007,
                json={"code": f.uniq("U"), "name": "坏类别", "dimension": "MONEY"},
            )
            await api.fail(
                "POST",
                "/api/v1/units",
                code=40001,
                json={"code": f.uniq("U"), "name": "零换算率", "rate": 0},
            )
            await api.fail(
                "POST",
                "/api/v1/units",
                code=40001,
                json={"code": f.uniq("U"), "name": "小数位过多", "decimalPlaces": 9},
            )
            created = await f.make_unit(api, name="浮动卷", convertType="FLOAT",
                                        allowEntry=1)
            assert created["convertType"] == "FLOAT"
            assert created["allowEntry"] in (1, True)

    run(scenario())
