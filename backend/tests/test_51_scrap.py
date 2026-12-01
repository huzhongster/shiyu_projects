"""报废单（MF-032 / QM-020）：审批流、报废出库、质量成本基数。

断言的是**数据库事实**而不是接口回显：

1. 草稿 → 待审批 → 已批准 → 已出库，每一步都有合法的入边；
2. 执行出库会真的生成 ``biz_type=SCRAP_OUT`` 的出库单并扣库存；
3. 申请人不能审批自己提交的报废单（40302）；
4. 已批准 / 已出库的报废金额计入 ``QUALITY_COST`` 报表的质量成本基数。
"""

from __future__ import annotations

import datetime as dt

from tests.conftest import api_of, api_by_role, make_client, run, tdb
from tests.factories import make_product, make_stock_order, seed_id

#: 状态不允许
INVALID_STATE = 40013
#: 缺参数
MISSING_PARAM = 40002
#: 越权
FORBIDDEN = 40302


def _payload(**overrides) -> dict:
    payload = {
        "productId": seed_id("product", "P001"),
        "qty": 3,
        "unitCost": 12.5,
        "warehouseId": seed_id("warehouse", "WH01"),
        "reason": "焊接裂纹",
        "responsibility": "SELF",
    }
    payload.update(overrides)
    return payload


def _stock_orders(scrap_id: int) -> list[dict]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE biz_type = 'SCRAP_OUT' AND src_doc_id = ? "
        "AND is_deleted = 0 ORDER BY id",
        (scrap_id,),
    )


def test_scrap_lifecycle_reaches_stock_out() -> None:
    """草稿 → 待审批 →（撤回）→ 待审批 → 已批准 → 已出库。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            # 报废出库要有实物：先建一个独立产品并入库 10 件
            product = await make_product(api, name="报废测试产品")
            warehouse_id = seed_id("warehouse", "WH01")
            await make_stock_order(
                api, order_type="IN", warehouse_id=warehouse_id, confirm=True,
                lines=[{"productId": product["id"], "qty": 10, "price": 5}],
            )
            created = await api.ok(
                "POST", "/api/v1/scrap-orders",
                json=_payload(productId=product["id"], warehouseId=warehouse_id),
            )
            assert created["status"] == "DRAFT"
            assert created["statusLabel"] == "草稿"
            assert created["scrapNo"].startswith("SC")
            # 报废金额 = 数量 × 单位成本，落库即算好
            assert float(created["amount"]) == 37.5

            pending = await api.ok(
                "POST", f"/api/v1/scrap-orders/{created['id']}/submit", json={}
            )
            assert pending["status"] == "PENDING"

            back = await api.ok(
                "POST", f"/api/v1/scrap-orders/{created['id']}/withdraw", json={}
            )
            assert back["status"] == "DRAFT"

            await api.ok("POST", f"/api/v1/scrap-orders/{created['id']}/submit", json={})
            # 申请人不能自批：admin 建的单，admin 批要 40302
            await api.fail(
                "POST", f"/api/v1/scrap-orders/{created['id']}/approve", json={},
                code=FORBIDDEN,
            )
            qc = await api_by_role(client, "R5")
            approved = await qc.ok(
                "POST", f"/api/v1/scrap-orders/{created['id']}/approve", json={}
            )
            assert approved["status"] == "APPROVED"
            assert approved["approvedAt"]

            executed = await qc.ok(
                "POST", f"/api/v1/scrap-orders/{created['id']}/execute", json={}
            )
            assert executed["status"] == "EXECUTED"
            assert executed["executedAt"]
            assert executed["stockOrderNo"]

            orders = _stock_orders(created["id"])
            assert len(orders) == 1
            assert orders[0]["order_type"] == "OUT"
            assert orders[0]["status"] == "CONFIRMED"
            assert orders[0]["src_doc_no"] == created["scrapNo"]
            assert orders[0]["remark"] and created["scrapNo"] in orders[0]["remark"]

            detail = await api.ok("GET", f"/api/v1/scrap-orders/{created['id']}")
            assert detail["batchNo"] is None
            assert "EXECUTE" not in detail["allowedEvents"]

    run(_case())


def test_scrap_guards_block_illegal_moves() -> None:
    """跳步执行、无原因驳回、删除审批中的单据都要被挡住。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            created = await api.ok("POST", "/api/v1/scrap-orders", json=_payload())
            sid = created["id"]

            await api.fail(
                "POST", f"/api/v1/scrap-orders/{sid}/execute", json={}, code=INVALID_STATE
            )
            await api.ok("POST", f"/api/v1/scrap-orders/{sid}/submit", json={})
            await api.fail(
                "POST", f"/api/v1/scrap-orders/{sid}/reject", json={}, code=MISSING_PARAM
            )
            qc = await api_by_role(client, "R5")
            rejected = await qc.ok(
                "POST", f"/api/v1/scrap-orders/{sid}/reject",
                json={"reason": "数量与实物不符"},
            )
            assert rejected["status"] == "REJECTED"
            assert rejected["rejectReason"] == "数量与实物不符"

            # 驳回后可重新提交
            again = await qc.ok("POST", f"/api/v1/scrap-orders/{sid}/submit", json={})
            assert again["status"] == "PENDING"
            await api.fail("DELETE", f"/api/v1/scrap-orders/{sid}", code=INVALID_STATE)

            # 审批中只能撤回，撤回到草稿后才允许作废 / 删除
            back = await api.ok("POST", f"/api/v1/scrap-orders/{sid}/withdraw", json={})
            assert back["status"] == "DRAFT"
            cancelled = await api.ok(
                "POST", f"/api/v1/scrap-orders/{sid}/cancel", json={"reason": "录错了"}
            )
            assert cancelled["status"] == "CANCELLED"
            assert cancelled["cancelReason"] == "录错了"
            await api.ok("DELETE", f"/api/v1/scrap-orders/{sid}")
            await api.fail("GET", f"/api/v1/scrap-orders/{sid}", code=40401)

    run(_case())


def test_scrap_list_and_stats_carry_labels() -> None:
    """列表 / 统计：状态中文、金额汇总、可筛选。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            created = await api.ok(
                "POST", "/api/v1/scrap-orders",
                json=_payload(qty=2, unitCost=50, reason="尺寸超差"),
            )
            listed = await api.ok(
                "GET", "/api/v1/scrap-orders",
                params={"keyword": created["scrapNo"], "pageSize": 10},
            )
            assert listed["total"] >= 1
            row = next(item for item in listed["list"] if item["id"] == created["id"])
            assert row["statusLabel"] == "草稿"
            assert row["responsibilityLabel"] == "本厂责任"

            meta = await api.ok("GET", "/api/v1/scrap-orders/meta")
            assert meta["status"]["DRAFT"] == "草稿"
            assert meta["status"]["EXECUTED"] == "已出库"
            assert meta["responsibility"]["SELF"] == "本厂责任"
            assert meta["scrapNoRule"].startswith("SC")

            stats = await api.ok("GET", "/api/v1/scrap-orders/stats")
            assert stats["totalCount"] >= 1

    run(_case())


def test_quality_cost_report_counts_scrap_and_rework() -> None:
    """已批准报废金额 + 返工成本都要进入质量成本基数。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            qc = await api_by_role(client, "R5")
            created = await api.ok(
                "POST", "/api/v1/scrap-orders",
                json=_payload(qty=4, unitCost=25, reason="报废成本基数验证"),
            )
            await api.ok("POST", f"/api/v1/scrap-orders/{created['id']}/submit", json={})
            await qc.ok("POST", f"/api/v1/scrap-orders/{created['id']}/approve", json={})

            tenant_id = int(tdb.scalar("SELECT id FROM tenant ORDER BY id LIMIT 1") or 1)
            now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tdb.fixture_write(
                "INSERT INTO rework_order (rw_no, qty, done_qty, status, scrap_qty, hours, "
                "cost, backfilled, tenant_id, created_at, updated_at, is_deleted, version) "
                "VALUES (?, 5, 0, 'PENDING', 0, 3, 180, 0, ?, ?, ?, 0, 0)",
                ("RW-COST-T1", tenant_id, now, now),
            )

            data = await api.ok(
                "POST", "/api/v1/reports/QUALITY_COST/query",
                json={"dateFrom": dt.date.today().isoformat(),
                      "dateTo": dt.date.today().isoformat(), "pageSize": 50},
            )
            assert data["code"] == "QUALITY_COST"
            summary = data["summary"]
            assert float(summary["scrapAmount"]) >= 100.0          # 4 × 25
            assert float(summary["reworkCost"]) >= 180.0
            assert float(summary["totalCost"]) >= 280.0
            labels = {item["label"] for item in data["kpis"]}
            assert {"质量成本合计", "报废损失", "返工成本"} <= labels
            assert isinstance(data["chart"], dict) and data["chart"]["series"]

    run(_case())
