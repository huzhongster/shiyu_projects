"""第三批验收 · 库存批次 / 效期 / 账龄 / 呆滞（WM-019 / WM-022 / WM-031 / WM-034）。

需求映射：

* WM-019 智能选批：``FEFO`` 先到期先出、``FIFO`` 先进先出、``AUTO`` 按保质期自动判定，
  数量超过单批次可供应量时按批次拆分；
* WM-022 效期分级与锁定：``EXPIRED / D7 / D15 / WARN / FRESH`` 五级，锁定批次禁止出库，
  效期扫描按 ``settings.expiry_auto_lock`` 自动锁定；
* WM-031 呆滞库存：``daysNoOut >= settings.slow_moving_days`` 且结存大于阈值；
* WM-034 库龄分析：FIFO 队列分解，分桶边界取 ``settings.inv_aging_buckets``。

断言一律以「接口算出来的数」对「测试自己造的数」，不依赖演示数据。
"""

from __future__ import annotations

import datetime as dt

import tests.factories as f
from app.core.config import settings
from tests.conftest import api_by_role, make_client, run, tdb

INVALID_STATE = 40013
MISSING_PARAM = 40002
VALIDATION = 40001
RULE_VIOLATION = 40014
QTY_RULE = 40018

WAREHOUSE = "WH01"


def _day(offset: int) -> str:
    return (dt.date.today() + dt.timedelta(days=offset)).isoformat()


def _backdate_txn(txn_id: int, days_ago: int) -> None:
    """把某条库存流水的时间挪到 N 天前（仅用于夹具摆位，业务断言仍走接口）。"""
    moment = dt.datetime.now() - dt.timedelta(days=days_ago)
    tdb.fixture_write(
        "UPDATE stock_txn SET occurred_at = ? WHERE id = ?",
        (moment.strftime("%Y-%m-%d %H:%M:%S"), txn_id),
    )


def _txn_ids(product_id: int) -> list[int]:
    rows = tdb.fetch_all(
        "SELECT id FROM stock_txn WHERE product_id = ? ORDER BY id", (product_id,)
    )
    return [int(row["id"]) for row in rows]


async def _inbound(api, product_id: int, batches: list[tuple[str | None, float, str | None]],
                   *, price: float = 5.0) -> dict:
    """按批次入库：``batches = [(batchNo | None, qty, expireAt | None), ...]``。"""
    lines: list[dict] = []
    for batch_no, qty, expire_at in batches:
        line: dict = {"productId": product_id, "qty": qty, "price": price}
        if batch_no:
            line["batchNo"] = batch_no
        if expire_at:
            line["expireAt"] = expire_at
        lines.append(line)
    return await f.make_stock_order(
        api, order_type="IN", lines=lines, confirm=True,
        warehouse_id=f.seed_id("warehouse", WAREHOUSE),
    )


async def _outbound_draft(api, product_id: int, qty: float, *,
                          batch_no: str | None = None) -> dict:
    line: dict = {"productId": product_id, "qty": qty, "price": 0}
    if batch_no:
        line["batchNo"] = batch_no
    return await api.ok("POST", "/api/v1/stock/orders", json={
        "orderType": "OUT",
        "warehouseId": f.seed_id("warehouse", WAREHOUSE),
        "lines": [line],
    })


# ======================================================================== 智能选批
def test_fefo_picks_earliest_expiry_and_splits():
    """WM-019：FEFO 先到期先出；数量超过首批可供应量时拆分成多个批次。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(
                api, name=f"选批FEFO{f.uniq('P')}", expiryWarningDays=30
            )
            warehouse_id = f.seed_id("warehouse", WAREHOUSE)
            await _inbound(api, product["id"], [
                (f.uniq("B-late"), 10, _day(120)),
                (f.uniq("B-soon"), 4, _day(20)),
                (f.uniq("B-mid"), 6, _day(60)),
            ])

            result = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"],
                "warehouseId": warehouse_id,
                "qty": 9,
                "policy": "FEFO",
            })
            assert result["policy"] == "FEFO"
            assert result["policySource"] == "REQUEST"
            assert result["pickedQty"] == 9
            assert result["complete"] is True
            picks = result["picks"]
            assert [pick["qty"] for pick in picks] == [4, 5]
            expiries = [pick["expireAt"] for pick in picks]
            assert expiries == sorted(expiries), "FEFO 必须按到期日升序"
            assert picks[0]["tier"] == "WARN"
            assert picks[0]["daysLeft"] <= picks[1]["daysLeft"]

    run(_case())


def test_fifo_picks_earliest_received_and_reports_shortage():
    """WM-019：FIFO 先进先出；库存不足时返回短缺数量而非静默成功。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"选批FIFO{f.uniq('P')}")
            warehouse_id = f.seed_id("warehouse", WAREHOUSE)
            first = f.uniq("B1")
            second = f.uniq("B2")
            await _inbound(api, product["id"], [(first, 5, None)])
            await _inbound(api, product["id"], [(second, 5, None)])

            result = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"],
                "warehouseId": warehouse_id,
                "qty": 8,
                "policy": "FIFO",
            })
            assert [pick["batchNo"] for pick in result["picks"]] == [first, second]
            assert [pick["qty"] for pick in result["picks"]] == [5, 3]

            short = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"],
                "warehouseId": warehouse_id,
                "qty": 25,
                "policy": "FIFO",
            })
            assert short["complete"] is False
            assert short["pickedQty"] == 10
            assert short["shortQty"] == 15
            assert short["warnings"]

    run(_case())


def test_auto_policy_follows_shelf_life_and_validates_params():
    """WM-019：AUTO 有保质期走 FEFO、无保质期走 FIFO；参数校验。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            warehouse_id = f.seed_id("warehouse", WAREHOUSE)
            perishable = await f.make_product(
                api, name=f"生鲜{f.uniq('P')}", shelfLifeDays=10, expiryWarningDays=30
            )
            durable = await f.make_product(api, name=f"五金{f.uniq('P')}")
            await _inbound(api, perishable["id"], [(f.uniq("PF"), 5, _day(9))])
            await _inbound(api, durable["id"], [(f.uniq("PD"), 5, None)])

            fresh = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": perishable["id"], "warehouseId": warehouse_id, "qty": 1,
            })
            assert fresh["policy"] == "FEFO"
            assert fresh["policySource"] == "AUTO"

            solid = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": durable["id"], "warehouseId": warehouse_id, "qty": 1,
            })
            assert solid["policy"] == "FIFO"
            assert solid["policySource"] == "AUTO"

            await api.fail("POST", "/api/v1/stock/batches/recommend", VALIDATION,
                           json={"warehouseId": warehouse_id, "qty": 1})
            await api.fail("POST", "/api/v1/stock/batches/recommend", QTY_RULE,
                           json={"productId": durable["id"],
                                 "warehouseId": warehouse_id, "qty": 0})

    run(_case())


def test_expired_and_locked_batches_are_excluded_unless_overridden():
    """WM-019 + WM-022：过期/锁定批次不参与选批；覆盖原因可放行过期批次。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"过期选批{f.uniq('P')}")
            warehouse_id = f.seed_id("warehouse", WAREHOUSE)
            stale = f.uniq("B-stale")
            good = f.uniq("B-good")
            await _inbound(api, product["id"], [
                (stale, 6, _day(-2)),
                (good, 6, _day(200)),
            ])

            plain = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"], "warehouseId": warehouse_id, "qty": 6,
                "policy": "FEFO",
            })
            assert [pick["batchNo"] for pick in plain["picks"]] == [good]
            excluded = {item["batchNo"]: item["reason"] for item in plain["excluded"]}
            assert excluded.get(stale) == "EXPIRED"

            forced = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"], "warehouseId": warehouse_id, "qty": 6,
                "policy": "FEFO", "expiryOverrideReason": "客户书面同意使用临期料",
            })
            assert [pick["batchNo"] for pick in forced["picks"]] == [stale]

            locked = await api.ok("POST", "/api/v1/stock/batches/lock", json={
                "batchNos": [good], "reason": "客诉隔离",
            })
            assert locked["count"] == 1

            after = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"], "warehouseId": warehouse_id, "qty": 1,
                "policy": "FIFO",
            })
            assert all(pick["batchNo"] != good for pick in after["picks"])
            assert "LOCKED" in {item["reason"] for item in after["excluded"]}

            # 锁定批次禁止出库（服务层门禁）
            order = await _outbound_draft(api, product["id"], 1)
            await api.ok("PUT", f"/api/v1/stock/orders/{order['id']}", json={
                "lines": [{"productId": product["id"], "qty": 1, "price": 0,
                           "batchNo": good}],
            })
            body = await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/confirm",
                                  RULE_VIOLATION)
            assert "锁定" in body["message"] or "lock" in str(body["detail"]).lower()

            # 解锁后重新可用
            released = await api.ok("POST", "/api/v1/stock/batches/unlock", json={
                "batchNos": [good],
            })
            assert released["count"] == 1
            again = await api.ok("POST", "/api/v1/stock/batches/recommend", json={
                "productId": product["id"], "warehouseId": warehouse_id, "qty": 12,
                "policy": "FIFO", "allowExpired": True,
            })
            assert {pick["batchNo"] for pick in again["picks"]} == {stale, good}
            assert again["complete"] is True

            await api.fail("POST", "/api/v1/stock/batches/lock", MISSING_PARAM,
                           json={"batchNos": [good]})
            await api.fail("POST", "/api/v1/stock/batches/lock", 40401,
                           json={"batchNos": ["NOT-EXIST-BATCH"], "reason": "测试"})

    run(_case())


def test_auto_pick_splits_order_lines_and_records_snapshot():
    """WM-019：自动选批把单行按批次拆成多行，并写入 pickResult 快照。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"拆分行{f.uniq('P')}")
            first = f.uniq("SP1")
            second = f.uniq("SP2")
            await _inbound(api, product["id"], [(first, 4, _day(30))])
            await _inbound(api, product["id"], [(second, 10, _day(120))])

            order = await _outbound_draft(api, product["id"], 10)
            picked = await api.ok(
                "POST", f"/api/v1/stock/orders/{order['id']}/auto-pick", json={}
            )
            assert picked["policy"] in ("FEFO", "FIFO")
            assert picked["splitLines"] == 1
            assert picked["lineCount"] == 2
            detail = await api.ok("GET", f"/api/v1/stock/orders/{order['id']}")
            assert len(detail["lines"]) == 2
            assert {line["batchNo"] for line in detail["lines"]} == {first, second}
            assert sum(float(line["qty"]) for line in detail["lines"]) == 10
            assert float(detail["totalQty"]) == 10
            assert detail["pickResult"]["policy"] == picked["policy"]
            assert detail["pickPolicy"] == picked["policy"]

            confirmed = await api.ok(
                "POST", f"/api/v1/stock/orders/{order['id']}/confirm"
            )
            assert confirmed["status"] == "CONFIRMED"
            balances = await api.ok(
                "GET", f"/api/v1/stock/balances?productId={product['id']}"
            )
            assert sum(float(row["qty"]) for row in balances["list"]) == 4.0

            # 已确认单据不能再选批
            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/auto-pick",
                           INVALID_STATE, json={})

    run(_case())


# ==================================================================== 效期分级锁定
def test_expiry_tiers_expose_five_levels_with_legacy_state():
    """WM-022：效期清单给出五级分级，同时保留旧契约的 state（NEAR/FRESH/EXPIRED）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(
                api, name=f"效期五级{f.uniq('P')}", expiryWarningDays=30
            )
            batch_expired = f.uniq("T-EXP")
            batch_d7 = f.uniq("T-D7")
            batch_d15 = f.uniq("T-D15")
            batch_warn = f.uniq("T-WARN")
            batch_fresh = f.uniq("T-FRESH")
            await _inbound(api, product["id"], [
                (batch_expired, 1, _day(-1)),
                (batch_d7, 1, _day(int(settings.expiry_level_d7 or 7) - 2)),
                (batch_d15, 1, _day(int(settings.expiry_level_d15 or 15) - 2)),
                (batch_warn, 1, _day(25)),
                (batch_fresh, 1, _day(365)),
            ])

            listing = await api.ok(
                "GET", f"/api/v1/stock/expiry?productId={product['id']}"
            )
            tiers = {row["batchNo"]: row["tier"] for row in listing["list"]}
            assert tiers[batch_expired] == "EXPIRED"
            assert tiers[batch_d7] == "D7"
            assert tiers[batch_d15] == "D15"
            assert tiers[batch_warn] == "WARN"
            assert tiers[batch_fresh] == "FRESH"
            states = {row["batchNo"]: row["state"] for row in listing["list"]}
            assert states[batch_expired] == "EXPIRED"
            assert states[batch_d7] == "NEAR"
            assert states[batch_warn] == "NEAR"
            assert states[batch_fresh] == "FRESH"
            assert {item["tier"] for item in listing["tiers"]} == {
                "EXPIRED", "D7", "D15", "WARN", "FRESH"
            }
            assert listing["summary"]["EXPIRED"] >= 1
            assert listing["summary"]["NEAR"] >= 3
            assert listing["settings"]["d7"] == int(settings.expiry_level_d7 or 7)

            only_d7 = await api.ok(
                "GET", f"/api/v1/stock/expiry?productId={product['id']}&tier=D7"
            )
            assert [row["batchNo"] for row in only_d7["list"]] == [batch_d7]

            only_near = await api.ok(
                "GET", f"/api/v1/stock/expiry?productId={product['id']}&state=NEAR"
            )
            assert {row["state"] for row in only_near["list"]} == {"NEAR"}
            assert len(only_near["list"]) == 3

    run(_case())


def test_expiry_scan_locks_automatically_and_is_idempotent():
    """WM-022：效期扫描按配置自动锁定命中批次，重复扫描不再重复锁定。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"效期扫描{f.uniq('P')}")
            stale = f.uniq("S-EXP")
            soon = f.uniq("S-D7")
            await _inbound(api, product["id"], [
                (stale, 3, _day(-5)),
                (soon, 3, _day(2)),
                (f.uniq("S-OK"), 3, _day(365)),
            ])

            dry = await api.ok("POST", "/api/v1/stock/batches/expiry/scan", json={
                "tiers": ["EXPIRED"], "dryRun": True,
            })
            assert dry["dryRun"] is True
            assert dry["locked"] == 0
            assert any(item["batchNo"] == stale for item in dry["items"])

            first = await api.ok("POST", "/api/v1/stock/batches/expiry/scan", json={
                "tiers": ["EXPIRED", "D7"],
            })
            assert first["locked"] >= 2
            assert first["byTier"]["EXPIRED"] >= 1
            locked_rows = tdb.fetch_all(
                "SELECT batch_no, lock_reason, lock_source, locked_at FROM batch "
                "WHERE product_id = ? AND lock_reason IS NOT NULL",
                (product["id"],),
            )
            assert {row["batch_no"] for row in locked_rows} == {stale, soon}
            assert {row["lock_source"] for row in locked_rows} == {"EXPIRY"}
            assert all(row["locked_at"] for row in locked_rows)

            second = await api.ok("POST", "/api/v1/stock/batches/expiry/scan", json={
                "tiers": ["EXPIRED", "D7"],
            })
            assert second["locked"] == 0, "已锁定批次不应被重复计数"
            assert all(item["alreadyLocked"] for item in second["items"])

            ledger = await api.ok(
                "GET", f"/api/v1/stock/batches?productId={product['id']}"
            )
            locked = {row["batchNo"]: row for row in ledger["list"] if row["locked"]}
            assert set(locked) == {stale, soon}
            assert locked[stale]["lockSourceLabel"]
            assert ledger["summary"]["lockedCount"] >= 2

    run(_case())


# ======================================================================== 库龄账龄
def test_aging_decomposes_stock_by_fifo_buckets():
    """WM-034：库龄按 FIFO 队列分解；出库优先冲销最老层位。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"库龄{f.uniq('P')}")
            await _inbound(api, product["id"], [(None, 20, None)], price=4)
            await _inbound(api, product["id"], [(None, 10, None)], price=5)
            old_txn, new_txn = _txn_ids(product["id"])[:2]
            _backdate_txn(old_txn, 100)
            _backdate_txn(new_txn, 10)

            before = await api.ok("GET", f"/api/v1/stock/aging?productId={product['id']}")
            row = next(item for item in before["list"] if item["productId"] == product["id"])
            assert float(row["qty"]) == 30.0
            assert float(row["bucketQty"]["b90"]) == 20.0
            assert float(row["bucketQty"]["b0"]) == 10.0
            assert row["oldestDays"] == 100
            assert row["slowFlag"] is True
            assert before["summary"]["totalQty"] >= 30
            assert sum(item["qty"] for item in before["buckets"]) >= 30

            order = await _outbound_draft(api, product["id"], 25)
            await api.ok("POST", f"/api/v1/stock/orders/{order['id']}/confirm")

            after = await api.ok("GET", f"/api/v1/stock/aging?productId={product['id']}")
            row = next(item for item in after["list"] if item["productId"] == product["id"])
            assert float(row["qty"]) == 5.0, "出库应冲销最老的 20 件 + 新批次 5 件"
            assert float(row["bucketQty"]["b90"]) == 0.0
            assert float(row["bucketQty"]["b0"]) == 5.0
            assert row["oldestDays"] == 10

            report = await api.ok(
                "POST", "/api/v1/reports/INV_AGING/query",
                json={"productId": product["id"],
                      "dateTo": dt.date.today().isoformat()},
            )
            keys = {col["key"] for col in report["columns"]}
            assert {"qty", "amount", "b0", "b90", "oldestDays"} <= keys, keys
            target = next(r for r in report["rows"] if int(r["productId"]) == product["id"])
            assert float(target["b0"]) == 5.0
            assert float(target["b90"]) == 0.0
            assert float(target["qty"]) == 5.0
            assert report["meta"]["agingMethod"] == "FIFO"
            assert report["kpis"]

    run(_case())


def test_slow_moving_flags_idle_stock_only():
    """WM-031：只在库无出库超过 ``slow_moving_days`` 的物料被判定呆滞。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            idle = await f.make_product(api, name=f"呆滞{f.uniq('P')}")
            active = await f.make_product(api, name=f"活跃{f.uniq('P')}")
            idle_batch = f.uniq("SM-idle")
            active_batch = f.uniq("SM-act")
            await _inbound(api, idle["id"], [(idle_batch, 12, None)], price=8)
            await _inbound(api, active["id"], [(active_batch, 12, None)], price=8)
            idle_txn = _txn_ids(idle["id"])[0]
            active_in = _txn_ids(active["id"])[0]
            _backdate_txn(idle_txn, 150)
            _backdate_txn(active_in, 150)
            out = await _outbound_draft(api, active["id"], 2, batch_no=active_batch)
            await api.ok("POST", f"/api/v1/stock/orders/{out['id']}/confirm")

            listing = await api.ok("GET", "/api/v1/stock/slow-moving?days=90")
            rows = {row["productId"]: row for row in listing["list"]}
            assert idle["id"] in rows, "150 天无出库应判为呆滞"
            assert rows[idle["id"]]["daysNoOut"] >= 90
            assert rows[idle["id"]]["neverOut"] is True
            assert active["id"] not in rows, "近期有出库不应判为呆滞"
            assert listing["summary"]["days"] == 90
            assert listing["summary"]["totalAmount"] >= 0

            # 阈值过滤：结存数量必须大于 minQty
            high = await api.ok("GET", "/api/v1/stock/slow-moving?days=90&minQty=9999")
            assert idle["id"] not in {row["productId"] for row in high["list"]}

    run(_case())
