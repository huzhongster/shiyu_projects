"""跨模块一致性锁：把 `tools/audit_cross_module.py` 里最易回归的几条固定成 pytest。

审计工具跑的是演示库；这里跑的是测试库，断言的是「任何真实路径产生的数据都必须满足」：

* **I1** 已审核的采购/销售单据必须落下库存流水，且 ``biz_no`` 能回查到单据本身；
* **I2** 冗余字段 ``is_counted`` 必须与 ``counted_report_clause()`` 唯一口径一致；
* **GAP-9 相关** 返工回填（``source=REWORK``）只算工时成本，不进工序产出累计。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run
from tests.support import db

#: 计入产出的口径（与 app.repositories.production_repo.counted_report_clause 对齐）
COUNTED_SQL = (
    "is_deleted = 0 AND is_reverse = 0 "
    "AND approve_status IN ('NONE','APPROVED') "
    "AND COALESCE(source,'') <> 'REWORK'"
)


@pytest.fixture(scope="module")
def world(seeded):
    """造一条真实链路：采购收货/退货、销售发货/退货、报工审核、返工回填。"""

    async def build() -> dict:
        out: dict = {}
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            # 销售侧用自建产品/仓库，避免依赖种子库存
            product = await f.make_product(api)
            warehouse = await f.make_warehouse(api)
            pid, wid = product["id"], warehouse["id"]
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=wid,
                lines=[{"productId": pid, "qty": 50, "price": 10}], confirm=True,
            )

            so = await f.make_sales_order(
                api, warehouseId=wid,
                lines=[{"productId": pid, "qty": 6, "price": 100}],
            )
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            ship = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": wid,
                "lines": [{
                    "productId": pid, "soLineId": so["lines"][0]["id"],
                    "qty": 4, "price": 100,
                }],
            })
            out["shipment"] = await api.ok(
                "POST", f"/api/v1/sales/shipments/{ship['id']}/audit"
            )
            sret = await api.ok("POST", "/api/v1/sales/returns", json={
                "customerId": so["customerId"], "warehouseId": wid,
                "reason": "客户退货",
                "lines": [{"productId": pid, "qty": 1, "price": 100}],
            })
            out["sales_return"] = await api.ok(
                "POST", f"/api/v1/sales/returns/{sret['id']}/audit"
            )

            # 采购侧
            po = await f.make_purchase_order(api)
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": po["warehouseId"],
                "lines": [{
                    "productId": po["lines"][0]["productId"],
                    "poLineId": po["lines"][0]["id"],
                    "qty": 40, "price": 4.5,
                }],
            })
            out["receipt"] = await api.ok(
                "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit"
            )
            pret = await api.ok("POST", "/api/v1/purchase/returns", json={
                "supplierId": po["supplierId"], "warehouseId": po["warehouseId"],
                "reason": "来料不良",
                "lines": [{
                    "productId": po["lines"][0]["productId"], "qty": 5, "price": 4.5,
                }],
            })
            out["purchase_return"] = await api.ok(
                "POST", f"/api/v1/purchase/returns/{pret['id']}/audit"
            )

            # 报工：审核通过 → 计入产出
            order, task = await f.make_running_task(api, plan_qty=20)
            out["report"] = await f.make_approved_report(api, task["id"], goodQty=6)
            out["task"], out["wo"] = task, order

            # 返工回填：只算工时，不计产出
            prd = f.seed_id("product", "P001")
            rework = await api.ok("POST", "/api/v1/quality/reworks", json={
                "productId": prd, "qty": 3, "defectItemName": "尺寸超差",
                "processName": "下料", "reason": "跨模块一致性用例",
                "woId": order["id"], "woNo": order["woNo"],
                "taskId": task["id"], "processId": task["processId"],
            })
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start")
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                         json={"doneQty": 3, "scrapQty": 0, "hours": 1, "cost": 20})
            backfill = await api.ok(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/backfill", json={}
            )
            out["rework_report_id"] = backfill["reportId"]
        return out

    return run(build())


# ------------------------------------------------------------------ I1 单据 → 流水
TRACE_SQL = (
    "SELECT t.id, t.biz_no, t.qty, t.direction, o.order_no, o.src_doc_no "
    "FROM stock_txn t LEFT JOIN stock_order o ON o.order_no = t.biz_no "
    "WHERE t.biz_type = ? AND (o.src_doc_no = ? OR t.biz_no = ?)"
)


@pytest.mark.parametrize("key,biz_type,no_field", [
    ("receipt", "PUR_IN", "receiptNo"),
    ("purchase_return", "PUR_RETURN", "returnNo"),
    ("shipment", "SALES_OUT", "shipmentNo"),
    ("sales_return", "SALES_RETURN", "returnNo"),
])


def test_audited_document_writes_traceable_ledger(world, key, biz_type, no_field):
    """已审核单据必须留下可回查的库存流水。

    服务层约定：流水 ``biz_no`` 写**库存单号**，上游单据号记在
    ``stock_order.src_doc_no`` 上（历史/演示数据也可能直接把单据号写进 ``biz_no``）。
    因此追溯路径是：单据号 → stock_order.src_doc_no → stock_order.order_no → 流水。
    """
    doc = world[key]
    doc_no = doc[no_field]
    rows = db.fetch_all(TRACE_SQL, (biz_type, doc_no, doc_no))
    assert rows, f"{biz_type} 未落流水：{doc_no}"
    assert all(int(row["direction"]) in (1, -1) for row in rows)
    assert all(float(row["qty"]) > 0 for row in rows)
    linked = [row for row in rows if row["src_doc_no"] == doc_no]
    assert linked, f"{biz_type} 流水未通过 src_doc_no 关联单一据：{doc_no}"


def test_ledger_biz_no_all_resolvable(world):
    """所有业务单据类流水的 biz_no 都能回查（库存单号或上游单据号，I4-9）。"""
    orphans = db.fetch_all(
        "SELECT DISTINCT t.biz_type, t.biz_no FROM stock_txn t "
        "WHERE t.biz_type IN ('PUR_IN','PUR_RETURN','SALES_OUT','SALES_RETURN') "
        "AND t.biz_no NOT IN (SELECT order_no FROM stock_order) "
        "AND NOT EXISTS (SELECT 1 FROM purchase_receipt d WHERE d.receipt_no = t.biz_no) "
        "AND NOT EXISTS (SELECT 1 FROM purchase_return d WHERE d.return_no = t.biz_no) "
        "AND NOT EXISTS (SELECT 1 FROM shipment d WHERE d.shipment_no = t.biz_no) "
        "AND NOT EXISTS (SELECT 1 FROM sales_return d WHERE d.return_no = t.biz_no)"
    )
    assert orphans == [], f"流水 biz_no 无法回查: {orphans[:5]}"


def test_stock_order_links_upstream_document(world):
    """单据驱动的库存单必须回填 srcDocType/srcDocNo（I4-10）。"""
    missing = db.fetch_all(
        "SELECT order_no FROM stock_order "
        "WHERE src_doc_type = 'PURCHASE_RECEIPT' AND (src_doc_no IS NULL OR src_doc_no = '')"
    )
    assert missing == [], f"库存单缺 src_doc_no: {missing[:5]}"


# ------------------------------------------------------- I2 冗余标记与唯一口径
def test_is_counted_matches_counted_clause(world):
    """``is_counted`` 不得与 ``counted_report_clause()`` 漂移（I2-12）。"""
    drift = db.fetch_all(
        f"SELECT report_no, approve_status, is_reverse, source, is_counted "
        f"FROM work_report WHERE is_counted != (CASE WHEN {COUNTED_SQL} THEN 1 ELSE 0 END)"
    )
    assert drift == [], f"is_counted 与审核状态口径不一致: {drift[:5]}"


def test_task_good_qty_equals_counted_reports(world):
    """任务良品 == Σ该任务计入产出的报工（I2-11），返工回填不参与。"""
    task_id = world["task"]["id"]
    stored = db.scalar("SELECT good_qty FROM work_order_task WHERE id = ?",
                       (task_id,), default=0)
    counted = db.scalar(
        f"SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
        f"WHERE task_id = ? AND {COUNTED_SQL}",
        (task_id,), default=0,
    )
    assert round(float(stored), 4) == round(float(counted), 4), (
        f"任务 {task_id} 良品 {stored} != Σ计入报工 {counted}"
    )


def test_rework_backfill_not_counted(world):
    """返工回填报工：is_counted=0，且不被计入工序产出累计。"""
    row = db.fetch_one(
        "SELECT source, is_counted, good_qty FROM work_report WHERE id = ?",
        (world["rework_report_id"],),
    )
    assert row is not None
    assert row["source"] == "REWORK"
    assert int(row["is_counted"]) == 0
    task_id = world["task"]["id"]
    counted = db.scalar(
        f"SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
        f"WHERE task_id = ? AND {COUNTED_SQL}",
        (task_id,), default=0,
    )
    task_good = db.scalar("SELECT good_qty FROM work_order_task WHERE id = ?",
                          (task_id,), default=0)
    assert round(float(task_good), 4) == round(float(counted), 4)


def test_wo_good_qty_equals_counted_reports(world):
    """工单良品累计 == Σ该工单计入产出的报工（I2-10）。"""
    wo_id = world["wo"]["id"]
    stored = db.scalar("SELECT good_qty_total FROM work_order WHERE id = ?",
                       (wo_id,), default=0)
    counted = db.scalar(
        f"SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
        f"WHERE wo_id = ? AND {COUNTED_SQL}",
        (wo_id,), default=0,
    )
    assert round(float(stored), 4) == round(float(counted), 4)
