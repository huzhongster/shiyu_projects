"""保质期 / 效期管理（F-PLT-003）。

覆盖：

* 产品维护保质期后，入库未填到期日时按「当天 + 保质期」自动推算批次到期日；
* 手工填写的到期日优先于自动推算；
* 过期批次出库被拦截，填写覆盖原因后可放行（留痕）；
* 作废入库单不做效期拦截；
* ``GET /stock/expiry`` 按 ``EXPIRED / NEAR / FRESH`` 归类并给出汇总。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support import db as tdb
from tests.support.api import Api

pytestmark = pytest.mark.contract


def _today() -> dt.date:
    return dt.date.today()


def _batch_row(batch_no: str) -> dict | None:
    return tdb.fetch_one("SELECT * FROM batch WHERE batch_no = ?", (batch_no,))


def _expire_date(row: dict | None) -> dt.date | None:
    if not row or not row.get("expire_at"):
        return None
    return dt.date.fromisoformat(str(row["expire_at"])[:10])


def test_inbound_derives_expiry_from_shelf_life(seeded):
    """未填到期日 ⇒ 批次到期日 = 入库日 + 保质期。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(
                api, name="鲜奶", shelfLifeDays=45, expiryWarningDays=30
            )
            await f.make_stock_order(
                api,
                order_type="IN",
                confirm=True,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 100,
                        "price": 3,
                        "batchNo": "SL-DERIVED",
                    }
                ],
            )
            expire = _expire_date(_batch_row("SL-DERIVED"))
            assert expire is not None, "入库应自动推算批次到期日"
            assert expire == _today() + dt.timedelta(days=45)

            listing = await api.ok("GET", "/api/v1/stock/expiry")
            row = next(r for r in listing["list"] if r["batchNo"] == "SL-DERIVED")
            assert row["state"] == "FRESH"
            assert row["warningDays"] == 30
            assert row["stateLabel"] == "正常"

    run(scenario())


def test_explicit_expiry_wins_over_shelf_life(seeded):
    """行上填了到期日 ⇒ 以填写值为准。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api, name="罐头", shelfLifeDays=365)
            await f.make_stock_order(
                api,
                order_type="IN",
                confirm=True,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 10,
                        "price": 8,
                        "batchNo": "SL-EXPLICIT",
                        "expireAt": "2030-06-30",
                    }
                ],
            )
            assert _expire_date(_batch_row("SL-EXPLICIT")) == dt.date(2030, 6, 30)

    run(scenario())


def test_no_shelf_life_keeps_expiry_empty(seeded):
    """未维护保质期且未填到期日 ⇒ 批次无到期日，不进效期清单。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api, name="螺丝")
            await f.make_stock_order(
                api,
                order_type="IN",
                confirm=True,
                lines=[
                    {"productId": product["id"], "qty": 5, "price": 1, "batchNo": "SL-NONE"}
                ],
            )
            assert _expire_date(_batch_row("SL-NONE")) is None
            listing = await api.ok("GET", "/api/v1/stock/expiry")
            assert all(r["batchNo"] != "SL-NONE" for r in listing["list"])

    run(scenario())


def test_expired_batch_blocks_outbound_and_override_releases(seeded):
    """过期批次不能出库；填写覆盖原因后放行并留痕。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api, name="酸奶")
            yesterday = (_today() - dt.timedelta(days=1)).isoformat()
            warehouse_id = f.seed_id("warehouse", "WH01")
            await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 20,
                        "price": 4,
                        "batchNo": "SL-EXPIRED",
                        "expireAt": yesterday,
                    }
                ],
            )

            blocked = await api.raw(
                "POST",
                "/api/v1/stock/orders?confirm=true",
                json={
                    "orderType": "OUT",
                    "warehouseId": warehouse_id,
                    "lines": [
                        {
                            "productId": product["id"],
                            "qty": 1,
                            "price": 4,
                            "batchNo": "SL-EXPIRED",
                        }
                    ],
                },
            )
            assert blocked.status_code >= 400, blocked.text
            body = blocked.json()
            assert "过期" in body["message"]
            detail = body.get("data", {}).get("detail", {})
            assert detail.get("field") == "expiryOverrideReason"
            assert detail.get("batchNo") == "SL-EXPIRED"

            released = await f.make_stock_order(
                api,
                order_type="OUT",
                warehouse_id=warehouse_id,
                confirm=True,
                expiryOverrideReason="客户试机，品控已确认可发",
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 1,
                        "price": 4,
                        "batchNo": "SL-EXPIRED",
                    }
                ],
            )
            assert released["status"] == "CONFIRMED"

    run(scenario())


def test_voiding_inbound_is_not_blocked_by_expiry(seeded):
    """作废入库单会把批次量退回，即使批次已过期也不拦截。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(api, name="面包")
            yesterday = (_today() - dt.timedelta(days=2)).isoformat()
            order = await f.make_stock_order(
                api,
                order_type="IN",
                confirm=True,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 6,
                        "price": 2,
                        "batchNo": "SL-VOID",
                        "expireAt": yesterday,
                    }
                ],
            )
            voided = await api.ok(
                "POST", f"/api/v1/stock/orders/{order['id']}/void",
                json={"reason": "来料检验不合格，整批退回"},
            )
            assert voided["status"] == "VOID"

    run(scenario())


def test_expiry_list_classifies_near_expiry(seeded):
    """``GET /stock/expiry``：临期按产品预警天数判定，并可按状态过滤。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            product = await f.make_product(
                api, name="短保面包", shelfLifeDays=5, expiryWarningDays=7
            )
            await f.make_stock_order(
                api,
                order_type="IN",
                confirm=True,
                lines=[
                    {"productId": product["id"], "qty": 3, "price": 6, "batchNo": "SL-NEAR"}
                ],
            )
            full = await api.ok("GET", "/api/v1/stock/expiry")
            row = next(r for r in full["list"] if r["batchNo"] == "SL-NEAR")
            assert row["state"] == "NEAR"
            assert row["stateLabel"] == "临期"
            assert full["summary"]["NEAR"] >= 1

            only_near = await api.ok("GET", "/api/v1/stock/expiry?state=NEAR")
            assert all(r["state"] == "NEAR" for r in only_near["list"])
            assert only_near["total"] == len(only_near["list"])

    run(scenario())
