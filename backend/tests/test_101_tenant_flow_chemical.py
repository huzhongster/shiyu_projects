"""多租户跨行业流程验证 · 化工（MT-05 系列）。

化工的能力矩阵和别的行业差别很大：``FORMULA_BOM`` / ``MULTI_UNIT`` 是必选，
``EXPIRY`` 可选而 ``QUALITY`` 不要求——它真正的主场是**效期与批次**：

1. 已过期批次一律不能出库，除非单据上有书面覆盖原因（40014 带
   ``detail.field="expiryOverrideReason"``）；
2. 智能选批 FEFO 先到期先出，并把「已过期 / 已锁定」的批次放进 ``excluded``
   而不是静默跳过——这是效期行业最容易被写错的地方；
3. 效期扫描按分级自动锁定批次，锁定后连选批都用不了，人工解锁才恢复。

三个用例各自建自己的物料与批次，互不干扰（同一租户复用 token，但数据不共享）。
"""

from __future__ import annotations

import datetime as dt

import pytest

import tests.factories as f
from tests.conftest import make_client, run
from tests.support import tenants as mt

TENANT_CODE = "MTCHEMICAL"
INDUSTRY = mt.INDUSTRY_CHEMICAL

# ---------------------------------------------------------------- 错误码
MISSING_PARAM = 40002
RULE_VIOLATION = 40014


def _day(offset: int) -> str:
    return (dt.date.today() + dt.timedelta(days=offset)).isoformat()


async def _batch_product(t, name: str) -> dict:
    """化工物料：批次追溯开在物料上（traceMode=BATCH）。"""
    unit = await t.unit("KG")
    return await mt.make_product(t.api, unit_id=unit, traceMode="BATCH",
                                 category="RAW", name=name)


# ---------------------------------------------------------------- 自清理
@pytest.fixture(scope="module", autouse=True)
def _release_tenant():
    """模块跑完把本行业租户从库里删掉（会话级共享库，见 test_97 同名夹具）。"""
    yield
    mt.release(TENANT_CODE)


# ============================================================ MT-16 过期批次
def test_mt16_chemical_expired_batch_blocked_unless_override() -> None:
    """过期批次出库被拦；填写覆盖原因后放行，且拦截时不留下半张单据。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            warehouse = await t.warehouse("WH01")
            product = await _batch_product(t, f"环氧树脂{f.uniq('C')}")
            batch_no = f.uniq("BT-EXP")

            await mt.stock_in(api, product["id"], 10, warehouse_id=warehouse,
                              batch_no=batch_no, expire_at=_day(-3))
            assert mt.balance_of(t.id, product["id"]) == mt.d(10)

            # 1) 直接出库过期批次 → 40014，并指明缺失的是哪个字段
            orders_before = mt.count_of("stock_order", t.id)
            body = await api.fail(
                "POST", "/api/v1/stock/orders",
                RULE_VIOLATION,
                params={"confirm": "true"},
                json={"orderType": "OUT", "warehouseId": warehouse,
                      "lines": [{"productId": product["id"], "qty": 3,
                                 "batchNo": batch_no}]},
            )
            detail = body["data"]["detail"]
            assert detail["field"] == "expiryOverrideReason", detail
            assert detail["batchNo"] == batch_no, detail
            # 事务回滚：没多出单据，库存也没被扣
            assert mt.count_of("stock_order", t.id) == orders_before
            assert mt.balance_of(t.id, product["id"]) == mt.d(10)

            # 2) 带覆盖原因出库成功
            order = await api.ok(
                "POST", "/api/v1/stock/orders",
                params={"confirm": "true"},
                json={"orderType": "OUT", "warehouseId": warehouse,
                      "expiryOverrideReason": "客户让步接收，QA 已签字",
                      "lines": [{"productId": product["id"], "qty": 3,
                                 "batchNo": batch_no}]},
            )
            assert order["status"] == "CONFIRMED", order
            assert mt.balance_of(t.id, product["id"]) == mt.d(7)
            mt.assert_conserved(t.id, product["id"], expected=7, label="过期覆盖出库")

    run(_case())


# ============================================================ MT-17 FEFO 选批
def test_mt17_chemical_fefo_picks_earliest_expiry_and_excludes_expired() -> None:
    """FEFO 试算：先到期先出、过期批次进 excluded、缺口如实报短缺。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            warehouse = await t.warehouse("WH01")
            product = await _batch_product(t, f"固化剂{f.uniq('C')}")
            far, near, dead = f.uniq("BT-FAR"), f.uniq("BT-NEAR"), f.uniq("BT-DEAD")

            for batch_no, offset, qty in ((far, 200, 10), (near, 5, 10), (dead, -1, 10)):
                await mt.stock_in(api, product["id"], qty, warehouse_id=warehouse,
                                  batch_no=batch_no, expire_at=_day(offset))

            # 1) 要 12：先吃临期的 10，再从远期批次补 2
            result = await api.ok("POST", "/api/v1/stock/batches/recommend",
                                  json={"productId": product["id"],
                                        "warehouseId": warehouse, "qty": 12,
                                        "policy": "FEFO"})
            assert result["policy"] == "FEFO", result
            assert result["policyLabel"] == "先到期先出", result
            assert result["complete"] is True, result
            assert mt.d(result["pickedQty"]) == mt.d(12), result
            assert mt.d(result["shortQty"]) == mt.d(0), result
            picks = result["picks"]
            assert [pick["batchNo"] for pick in picks] == [near, far], picks
            assert mt.d(picks[0]["qty"]) == mt.d(10), picks[0]
            assert mt.d(picks[1]["qty"]) == mt.d(2), picks[1]
            assert picks[0]["tier"] in ("D7", "D15"), picks[0]

            # 2) 过期批次不参与选批，而是显式列进 excluded
            excluded = {row["batchNo"]: row for row in result["excluded"]}
            assert dead in excluded, result["excluded"]
            assert excluded[dead]["reason"] == "EXPIRED", excluded[dead]
            assert excluded[dead]["reasonLabel"] == "批次已过期", excluded[dead]

            # 3) 要 25（可用只有 20）→ 报缺口，不静默截断
            short = await api.ok("POST", "/api/v1/stock/batches/recommend",
                                 json={"productId": product["id"],
                                       "warehouseId": warehouse, "qty": 25,
                                       "policy": "FEFO"})
            assert short["complete"] is False, short
            assert mt.d(short["pickedQty"]) == mt.d(20), short
            assert mt.d(short["shortQty"]) == mt.d(5), short
            assert any("仍缺" in text for text in short["warnings"]), short["warnings"]

            # 4) 效期清单里同一批数据的分级一致
            expiry = await api.ok("GET", "/api/v1/stock/expiry",
                                  params={"productId": product["id"]})
            rows = {row["batchNo"]: row for row in mt.rows_of(expiry)}
            assert set(rows) == {far, near, dead}, rows.keys()
            assert rows[dead]["tier"] == "EXPIRED", rows[dead]
            assert rows[far]["tier"] == "FRESH", rows[far]
            assert int(expiry["summary"]["EXPIRED"]) >= 1, expiry["summary"]

    run(_case())


# ============================================================ MT-18 效期锁定
def test_mt18_chemical_expiry_scan_locks_batches_and_manual_unlock() -> None:
    """效期扫描（可演练）自动锁定命中批次；锁定后选批排除，解锁后恢复。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            warehouse = await t.warehouse("WH01")
            product = await _batch_product(t, f"颜料{f.uniq('C')}")
            dead, d7 = f.uniq("BT-DEAD"), f.uniq("BT-D7")
            await mt.stock_in(api, product["id"], 8, warehouse_id=warehouse,
                              batch_no=dead, expire_at=_day(-2))
            await mt.stock_in(api, product["id"], 9, warehouse_id=warehouse,
                              batch_no=d7, expire_at=_day(3))

            # 1) 演练模式：只统计不锁定
            preview = await api.ok("POST", "/api/v1/stock/batches/expiry/scan",
                                   json={"tiers": ["EXPIRED"], "dryRun": True})
            assert preview["dryRun"] is True, preview
            assert int(preview["locked"]) == 0, preview
            assert int(preview["byTier"]["EXPIRED"]) >= 1, preview["byTier"]
            assert all(not row["locked"] for row in preview["items"]), preview["items"]

            # 2) 正式扫描：过期 + 7 天内两档一起锁
            scan = await api.ok("POST", "/api/v1/stock/batches/expiry/scan",
                                json={"tiers": ["EXPIRED", "D7"], "dryRun": False})
            assert scan["dryRun"] is False, scan
            assert int(scan["locked"]) >= 2, scan
            locked_nos = {row["batchNo"] for row in scan["items"] if row["locked"]}
            assert {dead, d7} <= locked_nos, locked_nos

            rows = {row["batch_no"]: row for row in
                    mt.batch_rows(t.id, product["id"])}
            assert rows[dead]["lock_reason"], rows[dead]
            assert rows[dead]["lock_source"] == "EXPIRY", rows[dead]
            assert rows[d7]["lock_reason"], rows[d7]

            # 3) 锁定后选批一个都用不了，原因说清楚是「已锁定」
            result = await api.ok("POST", "/api/v1/stock/batches/recommend",
                                  json={"productId": product["id"],
                                        "warehouseId": warehouse, "qty": 5,
                                        "policy": "FEFO"})
            assert result["complete"] is False, result
            assert result["picks"] == [], result["picks"]
            reasons = {row["batchNo"]: row["reason"] for row in result["excluded"]}
            assert reasons.get(dead) == "LOCKED", reasons
            assert reasons.get(d7) == "LOCKED", reasons

            # 4) 人工解锁后，未过期的批次重新可用
            unlocked = await api.ok("POST", "/api/v1/stock/batches/unlock",
                                    json={"batchNos": [dead, d7]})
            assert int(unlocked["count"]) == 2, unlocked
            again = await api.ok("POST", "/api/v1/stock/batches/recommend",
                                 json={"productId": product["id"],
                                       "warehouseId": warehouse, "qty": 5,
                                       "policy": "FEFO"})
            assert again["complete"] is True, again
            assert [pick["batchNo"] for pick in again["picks"]] == [d7], again["picks"]

    run(_case())


# ============================================================ MT-19 必选能力
def test_mt19_chemical_required_features_guard() -> None:
    """必选能力「开着关不掉」：关闭 FORMULA_BOM 必须挂审批工单号。

    注意：注册流程按 ``FEATURE_SPECS`` 发默认值，**不套用行业矩阵**，
    所以化工租户刚建好时 ``FORMULA_BOM`` 其实是关的（矩阵只决定"关不掉"这层保护）。
    本用例先把它打开，再验证保护，最后关回默认值。
    """

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            flags = await mt.feature_map(api)
            # 行业必选/推荐的能力（矩阵语义）与注册默认值（FEATURE_SPECS）是两回事
            for code in ("MULTI_UNIT", "EXPIRY", "BATCH", "PRODUCTION"):
                assert flags.get(code) is True, f"{code} 在化工应默认开启：{flags}"

            try:
                await mt.ensure_features(api, FORMULA_BOM=True)
                body = await api.fail("PUT", "/api/v1/tenant/features/FORMULA_BOM",
                                      MISSING_PARAM,
                                      json={"enabled": False,
                                            "reason": "多租户验证：尝试关闭必选能力"})
                assert body["data"]["detail"]["field"] == "ticketNo", body
                still_on = await mt.feature_map(api)
                assert still_on.get("FORMULA_BOM") is True, still_on
            finally:
                await mt.ensure_features(api, FORMULA_BOM=False,
                                         ticket_no=f.uniq("T"))
            after = await mt.feature_map(api)
            assert after.get("FORMULA_BOM") is False, after

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
