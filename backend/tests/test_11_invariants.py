"""全库不变量测试（守恒 / 汇总一致 / 只增账本 / 编号唯一）。

该模块先通过真实接口造出一套覆盖"库存、采购、销售、报工、工资"的业务数据，
再对整个库做恒等式体检。断言不针对单条用例，而是跨用例的兜底网：
任何路径写入的数据（包括其它模块留下的）都必须满足这些不变量。
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run
from tests.support import db


def _dec(value) -> Decimal:
    return Decimal(str(value or 0))


def _close(a, b, tol: str = "0.01") -> bool:
    return abs(_dec(a) - _dec(b)) <= _dec(tol)


def _cols(table: str) -> set[str]:
    return db.table_columns(table)


@pytest.fixture(scope="module")
def biz(seeded):
    """造出各业务域的真实数据，返回关键主键。"""

    async def build():
        out: dict = {}
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            warehouse = await f.make_warehouse(api)
            out["product"], out["warehouse"] = product, warehouse
            pid, wid = product["id"], warehouse["id"]

            # 1) 库存：入库 → 出库
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=wid,
                lines=[{"productId": pid, "qty": 37.5, "price": 8}], confirm=True,
            )
            await f.make_stock_order(
                api, order_type="OUT", warehouse_id=wid,
                lines=[{"productId": pid, "qty": 7.5, "price": 8}], confirm=True,
            )

            # 2) 采购：订单 → 入库 → 退货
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
            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
            pret = await api.ok("POST", "/api/v1/purchase/returns", json={
                "supplierId": po["supplierId"], "warehouseId": po["warehouseId"],
                "reason": "来料不良",
                "lines": [{
                    "productId": po["lines"][0]["productId"],
                    "qty": 5, "price": 4.5,
                }],
            })
            await api.ok("POST", f"/api/v1/purchase/returns/{pret['id']}/audit")

            # 3) 销售：订单 → 发货 → 退货（复用有库存的自建产品/仓库）
            so = await f.make_sales_order(
                api, warehouseId=wid,
                lines=[{"productId": pid, "qty": 10, "price": 100}],
            )
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            ship = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": so["warehouseId"],
                "lines": [{
                    "productId": so["lines"][0]["productId"],
                    "soLineId": so["lines"][0]["id"],
                    "qty": 6, "price": 100,
                }],
            })
            await api.ok("POST", f"/api/v1/sales/shipments/{ship['id']}/audit")
            sret = await api.ok("POST", "/api/v1/sales/returns", json={
                "customerId": so["customerId"], "warehouseId": so["warehouseId"],
                "reason": "客户退货",
                "lines": [{
                    "productId": so["lines"][0]["productId"],
                    "qty": 2, "price": 100,
                }],
            })
            await api.ok("POST", f"/api/v1/sales/returns/{sret['id']}/audit")
            out["so"] = so

            # 4) 报工：工单 → 任务 → 报工（含不良）→ 审核
            order, task = await f.make_running_task(api, plan_qty=20)
            await f.make_approved_report(
                api, task["id"], goodQty=6, defectQty=1,
                defectItems=[{"defectItemId": f.seed_id("defect_item"), "qty": 1}],
            )
            out["wo"], out["task"] = order, task

            # 5) 工资核算
            await api.ok("POST", "/api/v1/wage/recalc", json={})
        return out

    return run(build())


# ---------------------------------------------------------------- 库存守恒
def test_stock_balance_equals_ledger(biz):
    """余额表 == 流水账 Σ(direction × qty)，逐 (产品, 仓库) 对账。"""
    rows = db.fetch_all(
        """
        SELECT product_id, warehouse_id, SUM(qty) AS bal
        FROM stock_balance GROUP BY product_id, warehouse_id
        """
    )
    assert rows
    for row in rows:
        ledger = db.scalar(
            "SELECT COALESCE(SUM(direction * qty), 0) FROM stock_txn "
            "WHERE product_id = ? AND warehouse_id = ?",
            (row["product_id"], row["warehouse_id"]),
            default=0,
        )
        assert _close(row["bal"], ledger, "0.0001"), (
            f"产品 {row['product_id']} 仓库 {row['warehouse_id']} "
            f"余额 {row['bal']} != 流水 {ledger}"
        )


def test_ledger_append_only_and_wellformed(biz):
    bad = db.fetch_all(
        "SELECT id, direction, qty FROM stock_txn WHERE qty <= 0 OR direction NOT IN (1, -1)"
    )
    assert bad == [], f"非法流水行: {bad[:5]}"


def test_latest_txn_balance_after_matches_balance(biz):
    rows = db.fetch_all(
        """
        SELECT t.product_id, t.warehouse_id, t.balance_after, b.qty AS bal
        FROM stock_txn t
        JOIN (
            SELECT product_id, warehouse_id, MAX(id) AS mid
            FROM stock_txn GROUP BY product_id, warehouse_id
        ) last ON last.mid = t.id
        JOIN (
            SELECT product_id, warehouse_id, SUM(qty) AS qty
            FROM stock_balance GROUP BY product_id, warehouse_id
        ) b ON b.product_id = t.product_id AND b.warehouse_id = t.warehouse_id
        """
    )
    assert rows
    for row in rows:
        assert _close(row["balance_after"], row["bal"], "0.0001"), (
            f"产品 {row['product_id']} 仓库 {row['warehouse_id']} "
            f"流水余额 {row['balance_after']} != 余额表 {row['bal']}"
        )


def test_no_negative_balance(biz):
    neg = db.fetch_all("SELECT id, product_id, warehouse_id, qty FROM stock_balance WHERE qty < 0")
    assert neg == [], f"出现负库存: {neg[:5]}"


# ---------------------------------------------------------------- 单据汇总
@pytest.mark.parametrize(
    "order_table, line_table, fk",
    [
        ("stock_order", "stock_order_line", "order_id"),
        ("purchase_order", "purchase_order_line", "order_id"),
        ("purchase_receipt", "purchase_receipt_line", "receipt_id"),
        ("purchase_return", "purchase_return_line", "return_id"),
        ("sales_order", "sales_order_line", "order_id"),
        ("shipment", "shipment_line", "shipment_id"),
        ("sales_return", "sales_return_line", "return_id"),
    ],
)
def test_order_totals_equal_line_sums(biz, order_table, line_table, fk):
    """表头 totalQty / totalAmount == 明细行合计（金额容差 0.01）。"""
    cols = _cols(line_table)
    assert {"qty", fk} <= cols, f"{line_table} 缺少必要列"
    # 明细行是软删（改草稿会 is_deleted=1 留痕），不参与合计
    alive = f" AND {line_table}.is_deleted = 0" if "is_deleted" in cols else ""
    amount_col = next(
        (c for c in ("amount", "line_amount", "total_amount") if c in cols), None
    )
    rows = db.fetch_all(
        f"SELECT id, total_qty, total_amount FROM {order_table}"
        + (" WHERE is_deleted = 0" if "is_deleted" in _cols(order_table) else "")
    )
    assert rows, f"{order_table} 应有用例数据"
    for row in rows:
        qty = db.scalar(
            f"SELECT COALESCE(SUM(qty), 0) FROM {line_table} WHERE {fk} = ?{alive}",
            (row["id"],), default=0,
        )
        assert _close(row["total_qty"], qty, "0.0001"), (
            f"{order_table}#{row['id']} totalQty {row['total_qty']} != Σ行 {qty}"
        )
        if amount_col:
            amount = db.scalar(
                f"SELECT COALESCE(SUM({amount_col}), 0)"
                f" FROM {line_table} WHERE {fk} = ?{alive}",
                (row["id"],), default=0,
            )
            assert _close(row["total_amount"], amount, "0.01"), (
                f"{order_table}#{row['id']} totalAmount {row['total_amount']} != Σ行 {amount}"
            )


# ---------------------------------------------------------------- 报工守恒
def test_report_qty_good_plus_defect(biz):
    bad = db.fetch_all(
        "SELECT id, report_qty, good_qty, defect_qty FROM work_report "
        "WHERE report_qty <> good_qty + defect_qty"
    )
    assert bad == [], f"报工数量不自洽: {bad[:5]}"


def test_report_defect_items_sum_matches_defect_qty(biz):
    rows = db.fetch_all(
        "SELECT id, defect_qty, defect_items FROM work_report WHERE defect_qty > 0"
    )
    for row in rows:
        items = row["defect_items"]
        if not items:
            continue
        items = json.loads(items) if isinstance(items, str) else items
        total = sum(_dec(it.get("qty")) for it in items)
        assert _close(total, row["defect_qty"], "0.0001"), (
            f"报工 {row['id']} 不良明细合计 {total} != defectQty {row['defect_qty']}"
        )


def test_task_good_qty_clamped_to_plan(biz):
    """任务累计良品数被钳制在 [0, 计划量]：超报 WARN 时任务统计不越界。"""
    rows = db.fetch_all("SELECT id, plan_qty, good_qty FROM work_order_task")
    assert rows
    for row in rows:
        good = _dec(row["good_qty"])
        assert good >= 0, f"任务 {row['id']} goodQty 为负: {good}"
        assert good <= _dec(row["plan_qty"]) + _dec("0.0001"), (
            f"任务 {row['id']} goodQty {good} 超过计划 {row['plan_qty']}"
        )


def test_task_good_qty_not_exceed_counted_reports(biz):
    """任务累计良品数不得超过已计数的报工良品之和（超报/冲销只会更小）。"""
    rows = db.fetch_all("SELECT id, good_qty FROM work_order_task")
    for row in rows:
        total = db.scalar(
            "SELECT COALESCE(SUM(r.good_qty), 0) FROM work_report r "
            "WHERE r.task_id = ? AND r.is_deleted = 0 AND r.is_counted = 1",
            (row["id"],), default=0,
        )
        assert _dec(row["good_qty"]) <= max(_dec(total), Decimal(0)) + _dec("0.0001"), (
            f"任务 {row['id']} goodQty {row['good_qty']} 超过 Σ计数报工 {total}"
        )


def test_report_wage_amount_non_negative(biz):
    """正常报工工资非负；只有冲销（红字）报工允许为负。"""
    bad = db.fetch_all(
        "SELECT id, wage_amount, is_reverse FROM work_report "
        "WHERE wage_amount < 0 AND COALESCE(is_reverse, 0) = 0"
    )
    assert bad == [], f"非冲销报工工资为负: {bad[:5]}"


# ---------------------------------------------------------------- 工资守恒
def test_wage_detail_total_matches_components(biz):
    """工资明细 totalAmount == 计件+计时+计点+调整-扣款+圆整。"""
    rows = db.fetch_all(
        """
        SELECT id, piece_amount, time_amount, point_amount, adjust_amount,
               deduct_amount, round_adjust, total_amount
        FROM wage_detail
        """
    )
    assert rows, "工资核算后应产生明细"
    for row in rows:
        expected = (
            _dec(row["piece_amount"]) + _dec(row["time_amount"])
            + _dec(row["point_amount"]) + _dec(row["adjust_amount"])
            - _dec(row["deduct_amount"]) + _dec(row["round_adjust"])
        )
        assert _close(expected, row["total_amount"], "0.01"), (
            f"工资明细 {row['id']} 合计 {row['total_amount']} != 分项 {expected}"
        )


def test_wage_piece_qty_not_exceed_reports(biz):
    """工资计件数量不应超过全部有效报工良品数。

    口径说明：``wage_detail`` 在**报工落库时**就按 sign=+1 写入（含待审批），
    所以这里的分母必须覆盖「未删除、非冲销」的全部报工，而不是只看
    ``is_counted=1`` 的已生效报工 —— 否则一条 PENDING 报工就能让等式失败。
    PENDING 报工驳回后工资明细不回冲是待修缺陷（D-13），本用例只守住
    「明细不能超过报工量」这条底线。
    """
    detail_sum = db.scalar(
        "SELECT COALESCE(SUM(piece_qty), 0) FROM wage_detail", default=0
    )
    report_sum = db.scalar(
        "SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
        "WHERE is_deleted = 0 AND is_reverse = 0",
        default=0,
    )
    assert _dec(detail_sum) <= _dec(report_sum) + _dec("0.0001")


# ---------------------------------------------------------------- 编号唯一
@pytest.mark.parametrize(
    "table, column",
    [
        ("work_order", "wo_no"),
        ("work_report", "report_no"),
        ("stock_order", "order_no"),
        ("stock_txn", "txn_no"),
        ("purchase_order", "po_no"),
        ("purchase_receipt", "receipt_no"),
        ("purchase_return", "return_no"),
        ("sales_order", "so_no"),
        ("shipment", "shipment_no"),
        ("sales_return", "return_no"),
    ],
)
def test_document_numbers_unique(biz, table, column):
    if column not in _cols(table):
        pytest.skip(f"{table} 无 {column}")
    dup = db.fetch_all(
        f"SELECT {column} AS no, COUNT(*) AS c FROM {table} "
        f"WHERE {column} IS NOT NULL GROUP BY {column} HAVING c > 1"
    )
    assert dup == [], f"{table}.{column} 存在重复编号: {dup[:5]}"


# ---------------------------------------------------------------- 引用完整
@pytest.mark.parametrize(
    "child, fk, parent",
    [
        ("stock_order_line", "order_id", "stock_order"),
        ("purchase_order_line", "order_id", "purchase_order"),
        ("purchase_receipt_line", "receipt_id", "purchase_receipt"),
        ("purchase_return_line", "return_id", "purchase_return"),
        ("sales_order_line", "order_id", "sales_order"),
        ("shipment_line", "shipment_id", "shipment"),
        ("sales_return_line", "return_id", "sales_return"),
        ("work_order_task", "wo_id", "work_order"),
        ("work_report", "task_id", "work_order_task"),
    ],
)
def test_no_orphan_rows(biz, child, fk, parent):
    if fk not in _cols(child):
        pytest.skip(f"{child} 无 {fk}")
    orphans = db.fetch_all(
        f"SELECT c.id FROM {child} c LEFT JOIN {parent} p ON p.id = c.{fk} "
        f"WHERE p.id IS NULL"
    )
    assert orphans == [], f"{child} 存在孤儿行: {[o['id'] for o in orphans][:5]}"


# ---------------------------------------------------------------- 动态守恒
def test_live_operations_keep_stock_invariant(biz):
    """在已有多轮写入后，再核对自建产品的余额 == 流水（37.5 入 -7.5 出 -6 发 +2 退）。"""
    pid = biz["product"]["id"]
    wid = biz["warehouse"]["id"]
    bal = db.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?", (pid, wid), default=0,
    )
    ledger = db.scalar(
        "SELECT COALESCE(SUM(direction * qty), 0) FROM stock_txn "
        "WHERE product_id = ? AND warehouse_id = ?", (pid, wid), default=0,
    )
    assert _close(bal, ledger, "0.0001")
    assert _close(bal, 26, "0.0001"), f"口径异常: 余额 {bal}"
