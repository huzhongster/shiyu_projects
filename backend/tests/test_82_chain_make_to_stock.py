"""L4 链路测试 #3：MTS 制造到入库（工单 → 任务 → 领料 → 报工 → 完工入库 → 批次追溯）。

链路全貌::

    产品/BOM/工艺路线 → 工单(DRAFT) ─plan→ PLANNED ─派工→ DISPATCHED ─start→ RUNNING
        ─issue-material→ WO_ISSUE(OUT, CONFIRMED)   → 原料余额 ↓
        ─逐序派工/开工/报工/审批→ 任务 DONE          → 工单 goodQty/outputQty ↑
        ─finish→ FINISHED ─auto_receive→ RECEIVED    → PROD_IN(IN, CONFIRMED) 成品余额 ↑ + 批次
        ─GET /stock/trace→ 正/反向台账（批次可追溯）
        ─withdraw-stock-in→ 入库单作废 + 成品余额 ↓

四条纪律（与 test_80/81 一致）：

1. **每一步都有一个失败点**：点错了必须报确定的错误码，而不是「反正报错了就算过」。
2. **每一步都有库内事实**：余额（``stock_balance``）、台账（``stock_txn``）、
   单据（``stock_order``）、批次（``batch``）四处互相印证。
3. **数量守恒**：原料净投入 = 领料 − 退料；成品产出 = 报工良品 = 入库量 = 批次量。
4. **错误码口径固定**：状态机拒绝 40013、规则拒绝 40014、数量规则 40018、
   必填缺失 40002、权限 40302。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from tests import factories as f
from tests.conftest import api_by_role, api_of, api_second_tenant, make_client, run, tdb
from tests.test_67_uat_regression import (
    _emp,
    _product_with_bom,
    _run_through,
    _work_order,
)

# ---- 错误码：与 app/core/errors.py 严格一致 -----------------------------------
MISSING_PARAM = 40002
VALIDATION = 40001
INVALID_STATE = 40013
RULE_VIOLATION = 40014
QTY_RULE = 40018
NOT_FOUND = 40401
FORBIDDEN_PERMISSION = 40302


# ---------------------------------------------------------------- 测试内小工具
def _d(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _balance_qty(product_id: int, warehouse_id: int | None = None) -> Decimal:
    if warehouse_id is None:
        return _d(tdb.scalar(
            "SELECT COALESCE(SUM(qty), 0) FROM stock_balance WHERE product_id = ?",
            (product_id,), 0))
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id), 0))


def _ledger_qty(product_id: int) -> Decimal:
    """台账净额：``stock_txn`` 只增不改，正数入、负数出。"""
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn WHERE product_id = ?",
        (product_id,), 0))


def _orders_of(wo_id: int, biz_type: str) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE biz_type = ? AND wo_id = ? "
        "AND is_deleted = 0 ORDER BY id", (biz_type, wo_id))


def _prod_in(wo_id: int) -> list[dict[str, Any]]:
    """完工入库单按 ``src_doc_id`` 归属。"""
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE biz_type = 'PROD_IN' "
        "AND src_doc_id = ? AND is_deleted = 0 ORDER BY id", (wo_id,))


def _batches_of(product_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM batch WHERE product_id = ? AND qty > 0 ORDER BY id",
        (product_id,))


# ============================================================ ① 主链：制造到入库
def test_chain_mts_from_work_order_to_batch_traceability() -> None:
    """主链：走完全流程，产出必须同时满足「余额 = 台账 = 批次 = 报工」。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5",
                                          stock=500, steps=2)
            finished = ctx["finished"]["id"]
            component = ctx["component"]["id"]
            component_before = _balance_qty(component)

            # ---------- ① 建单：草稿态、按工艺路线生成任务 ----------
            wo = await _work_order(api, finished, qty=10)
            assert wo["status"] == "DRAFT"
            tasks = await f.list_tasks(api, wo["id"])
            assert len(tasks) == 2, "两道工序 → 建单即生成两条任务"
            assert [task["status"] for task in tasks] == ["PENDING", "PENDING"]

            # 草稿态还没排产，直接「标记已派工」是非法状态迁移
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/dispatch",
                           INVALID_STATE, json={})

            # ---------- ② 排产 → 首序派人 → 工单派工 → 开工 ----------
            planned = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/plan", json={})
            assert planned["status"] == "PLANNED"

            # 排产了但没有任何任务指到人，「标记已派工」仍必须被拒（否则派工是假动作）
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/dispatch",
                           RULE_VIOLATION, json={})

            await api.ok("POST", f"/api/v1/tasks/{tasks[0]['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()})
            # 任务派到人之后，工单会自动跟进到「已派工」，不需要再手动标一次
            fetched = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}")
            assert fetched["status"] == "DISPATCHED", \
                "有任务指到人之后工单自动推进到已派工"

            running = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            assert running["status"] == "RUNNING"

            # ---------- ③ 领料：真实扣减原料余额 ----------
            issue = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/issue-material", json={})
            assert issue["orderType"] == "OUT" and issue["bizType"] == "WO_ISSUE"
            assert issue["status"] == "CONFIRMED", "领料必须直接确认出库"
            assert _balance_qty(component) == component_before - _d(10), \
                "1:1 用量 × 计划 10 → 原料余额必须减少 10"
            assert len(_orders_of(wo["id"], "WO_ISSUE")) == 1

            materials = await api.ok(
                "GET", f"/api/v1/work-orders/{wo['id']}/materials")
            item = materials["items"][0]
            assert _d(item["requireQty"]) == _d(10)
            assert _d(item["netIssuedQty"]) == _d(10)
            assert _d(item["remainingQty"]) == _d(0)
            assert materials["summary"]["allIssued"] is True

            # ---------- ④ 逐序报工（足量良品 + 自动审批） ----------
            await _run_through(api, wo["id"], 10)

            progress = await api.ok(
                "GET", f"/api/v1/work-orders/{wo['id']}/progress")
            assert progress["taskDone"] == progress["taskTotal"] == 2
            assert progress["percent"] == 100.0
            # 「良品合计」按工序累计（2 道工序 × 10），「成品产出」只取末道工序。
            # 这两个口径不能混用：完工入库取的是 outputQty，不是 goodQty。
            assert _d(progress["goodQty"]) == _d(20), "良品合计按工序累计"
            assert _d(progress["outputQty"]) == _d(10), "成品产出只取末道工序"
            assert _d(progress["defectQty"]) == _d(0)
            assert progress["reportCount"] == 2

            # ---------- ⑤ 完工：自动补一张完工入库单 + 落批次 ----------
            done = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/finish", json={})
            assert done["status"] == "FINISHED", "完工先到「已完工」"

            receipts = _prod_in(wo["id"])
            assert len(receipts) == 1, "完工自动入库（WM-009）应只补一张 PROD_IN"
            assert receipts[0]["order_type"] == "IN"
            assert receipts[0]["status"] == "CONFIRMED"
            assert _d(receipts[0]["total_qty"]) == _d(10)

            # 「已完工」→「已入库」是单独一步；重复入库必须幂等，不能补第二张单
            received = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/stock-in", json={})
            assert received["status"] == "RECEIVED"
            assert len(_prod_in(wo["id"])) == 1, "再入库不能重复补单"

            assert _balance_qty(finished) == _d(10), "成品余额必须等于入库量"

            batches = _batches_of(finished)
            assert batches, "成品必须落地批次，否则后续发货/追溯断链"
            assert sum(_d(row["qty"]) for row in batches) == _d(10)
            lot_no = batches[0]["batch_no"]
            assert lot_no, "批次号不能为空"

            # ---------- ⑥ 批次追溯：正向看到入库单，反向看到领料出库 ----------
            forward = await api.ok(
                "GET", "/api/v1/stock/trace",
                params={"productId": finished, "batchNo": lot_no,
                        "direction": "FORWARD"})
            assert forward["batchNo"] == lot_no
            assert forward["list"], "正向追溯必须有入库流水"
            assert all(row["direction"] > 0 for row in forward["list"])
            # 序列化之后键是驼峰，用小写键取值会静默拿到 None
            assert any(row["bizType"] == "PROD_IN" for row in forward["list"])
            assert any(row["bizId"] == receipts[0]["id"]
                       for row in forward["list"]), "追溯流水必须能回指完工入库单"

            backward = await api.ok(
                "GET", "/api/v1/stock/trace",
                params={"productId": component, "direction": "BACKWARD"})
            assert backward["list"], "原料必须有出库（领料）流水"
            assert all(row["direction"] < 0 for row in backward["list"])

            # ---------- ⑦ 双分录核对：余额表 == 台账 ----------
            assert _ledger_qty(finished) == _balance_qty(finished)
            assert _ledger_qty(component) == _balance_qty(component)

            # 幂等：重复完工必须被状态机拒绝，不能重复入库
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/finish",
                           INVALID_STATE, json={})
            assert len(_prod_in(wo["id"])) == 1
            assert _balance_qty(finished) == _d(10)

    run(_case())


# ======================================== ② 完工前置校验 + 撤回入库的正反两个方向
def test_chain_mts_finish_guard_and_withdraw_stock_in() -> None:
    """未完成的工序挡住完工；入库可撤回（作废单据、库存回流）且能再入库。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, stock=200, steps=2)
            finished = ctx["finished"]["id"]
            component = ctx["component"]["id"]

            wo = await _work_order(api, finished, qty=10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/plan", json={})
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                         json={})

            # 只跑完首序就完工 → 必须被「存在未完成的工序任务」挡住
            tasks = await f.list_tasks(api, wo["id"])
            first = tasks[0]
            await api.ok("POST", f"/api/v1/tasks/{first['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()})
            await api.ok("POST", f"/api/v1/tasks/{first['id']}/start", json={})
            await f.make_approved_report(api, first["id"], goodQty=10,
                                         defectQty=0)

            blocked = await api.fail(
                "POST", f"/api/v1/work-orders/{wo['id']}/finish",
                RULE_VIOLATION, json={})
            assert blocked["data"]["detail"]["pendingTaskIds"], \
                "必须指出还有哪些任务没完成"
            assert _prod_in(wo["id"]) == [], "被拒的完工不能留下入库单"
            assert _balance_qty(finished) == _d(0)

            # 补齐剩余工序 → 正常完工（自动补入库单）
            await _run_through(api, wo["id"], 10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/finish", json={})
            assert _balance_qty(finished) == _d(10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/stock-in", json={})

            # ---------- 撤回入库：原因必填，作废单据，库存回到 0 ----------
            await api.fail("POST",
                           f"/api/v1/work-orders/{wo['id']}/withdraw-stock-in",
                           MISSING_PARAM, json={})
            assert _balance_qty(finished) == _d(10), "被拒的撤回不能动库存"

            withdrawn = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/withdraw-stock-in",
                json={"reason": "入库批次录入错误"})
            assert withdrawn["status"] == "FINISHED", "撤回入库回到「已完工」"
            assert _balance_qty(finished) == _d(0), "撤回后成品余额必须归零"
            assert sum(_d(row["qty"]) for row in _batches_of(finished)) == _d(0), \
                "撤回后批次量必须清零"

            voided = _prod_in(wo["id"])
            assert len(voided) == 1 and voided[0]["status"] == "VOID", \
                "撤回是作废原入库单，不是偷偷删单"

            # 再入库：允许，且只新增一张有效单据
            again = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/stock-in", json={})
            assert again["status"] == "RECEIVED"
            assert _balance_qty(finished) == _d(10)

            receipts = _prod_in(wo["id"])
            assert len(receipts) == 2
            assert [row["status"] for row in receipts].count("CONFIRMED") == 1
            assert _ledger_qty(finished) == _balance_qty(finished), \
                "作废 + 重入库之后，台账净额仍要等于余额"
            assert _balance_qty(component) == _d(200) - _d(10)

    run(_case())


# ============================================ ③ 领料 / 退料：正向扣减与反向回补
def test_chain_mts_material_issue_and_return_keep_conservation() -> None:
    """领料和退料是一对反向动作：净投入 = 领料 − 退料，且都有上限保护。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=2, material_price="5",
                                          stock=500, steps=2)
            finished = ctx["finished"]["id"]
            component = ctx["component"]["id"]
            base = _balance_qty(component)

            wo = await _work_order(api, finished, qty=10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/plan", json={})
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})

            materials = await api.ok(
                "GET", f"/api/v1/work-orders/{wo['id']}/materials")
            assert _d(materials["items"][0]["requireQty"]) == _d(20), \
                "BOM 单位用量 2 × 计划 10 = 需求 20"

            # 防错 1：不在 BOM 里的物料不能领
            stray = await f.make_product(api, category="RAW",
                                         name=f"MTS非BOM料{f.uniq('M')}")
            await f.make_stock_order(
                api, order_type="IN", confirm=True,
                warehouse_id=f.seed_id("warehouse", "WH01"),
                lines=[{"productId": stray["id"], "qty": 100, "price": 3}])
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                           QTY_RULE,
                           json={"lines": [{"productId": stray["id"], "qty": 1}]})

            # 防错 2：超过 BOM 需求的数量不能领
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                           QTY_RULE,
                           json={"lines": [{"productId": component, "qty": 21}]})
            assert _balance_qty(component) == base, "被拒的领料不能动库存"

            # 正常领料：一次领齐
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                         json={})
            assert _balance_qty(component) == base - _d(20)

            # ---------- 退料：4 件回到仓库 ----------
            returned = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/return-material",
                json={"lines": [{"productId": component, "qty": 4}],
                      "reason": "领多了"})
            assert returned["orderType"] == "IN", "退料必须入库（方向写反就会继续扣库存）"
            assert returned["bizType"] == "WO_RETURN"
            assert _balance_qty(component) == base - _d(16)

            # 防错 3：退料不能超过「已领可退数量」
            await api.fail_any(
                "POST", f"/api/v1/work-orders/{wo['id']}/return-material",
                QTY_RULE, VALIDATION,
                json={"lines": [{"productId": component, "qty": 17}]})

            materials = await api.ok(
                "GET", f"/api/v1/work-orders/{wo['id']}/materials")
            item = materials["items"][0]
            assert _d(item["issuedQty"]) == _d(20)
            assert _d(item["returnedQty"]) == _d(4)
            assert _d(item["netIssuedQty"]) == _d(16), "净领用 = 20 − 4"
            assert _d(item["remainingQty"]) == _d(4), "还差 4 件没领"
            assert materials["summary"]["allIssued"] is False

            assert len(_orders_of(wo["id"], "WO_ISSUE")) == 1
            assert len(_orders_of(wo["id"], "WO_RETURN")) == 1
            assert _ledger_qty(component) == _balance_qty(component)

    run(_case())


# ================================ ④ 暂停/恢复、拆分/复制/合并：数量必须守恒
def test_chain_mts_pause_split_copy_merge_keep_quantity() -> None:
    """工单的派生动作（拆分/复制/合并）加总必须等于原数量，不能凭空增减。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, stock=100, steps=2)
            finished = ctx["finished"]["id"]

            wo = await _work_order(api, finished, qty=10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})

            # ---------- 暂停：原因必填 ----------
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/pause",
                           MISSING_PARAM, json={})
            paused = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/pause",
                json={"reason": "设备待修"})
            assert paused["status"] == "PAUSED"
            resumed = await api.ok(
                "POST", f"/api/v1/work-orders/{wo['id']}/resume", json={})
            assert resumed["status"] == "RUNNING"

            # ---------- 拆分：4 + 6 = 10，源单转 SPLIT ----------
            split = await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/split",
                                 json={"parts": [{"qty": 4}, {"qty": 6}]})
            assert split["source"]["status"] == "SPLIT"
            children = split["created"]
            assert len(children) == 2
            assert sum(_d(child["planQty"]) for child in children) == _d(10), \
                "拆分后子单数量之和必须等于原计划数量"
            for child in children:
                assert child["status"] == "DRAFT"
                assert child["splitFromId"] == wo["id"], "子单必须回指源单"
                assert len(await f.list_tasks(api, child["id"])) == 2, \
                    "子单也要按工艺路线生成任务"

            # 拆分数量之和超过原计划 → 拒绝
            other = await _work_order(api, finished, qty=5)
            await api.fail("POST", f"/api/v1/work-orders/{other['id']}/split",
                           QTY_RULE, json={"parts": [{"qty": 4}, {"qty": 4}]})
            # 拆分数量非正 → 拒绝
            await api.fail("POST", f"/api/v1/work-orders/{other['id']}/split",
                           QTY_RULE, json={"parts": [{"qty": 0}, {"qty": 5}]})

            # ---------- 复制：新单 DRAFT、数量一致、任务齐全 ----------
            copied = await api.ok(
                "POST", f"/api/v1/work-orders/{other['id']}/copy",
                json={"planQty": 8})
            assert copied["status"] == "DRAFT"
            assert _d(copied["planQty"]) == _d(8), "复制可指定新数量"
            assert copied["woNo"] != other["woNo"]
            assert len(await f.list_tasks(api, copied["id"])) == 2

            # ---------- 合并：4 + 6 = 10，源单转 MERGED ----------
            a = await _work_order(api, finished, qty=4)
            b = await _work_order(api, finished, qty=6)
            merged = await api.ok("POST", "/api/v1/work-orders/merge",
                                 json={"ids": [a["id"], b["id"]]})
            assert _d(merged["created"]["planQty"]) == _d(10), \
                "合并后数量必须等于两张源单之和"
            assert merged["created"]["status"] == "DRAFT"
            for wo_id in (a["id"], b["id"]):
                row = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
                assert row["status"] == "MERGED"
                assert row["mergedIntoId"] == merged["created"]["id"]

            # 不同产品不许合并
            other_product = await f.make_product(api, category="FINISHED",
                                                 name=f"MTS别家{f.uniq('C')}")
            c = await _work_order(api, finished, qty=1)
            d = await _work_order(api, other_product["id"], qty=1)
            await api.fail("POST", "/api/v1/work-orders/merge", RULE_VIOLATION,
                           json={"ids": [c["id"], d["id"]]})
            # 只给一张单 → 参数校验失败
            await api.fail("POST", "/api/v1/work-orders/merge", VALIDATION,
                           json={"ids": [c["id"]]})

    run(_case())


# ================================================== ⑤ 权限与租户隔离
def test_chain_mts_permission_and_tenant_isolation(second_tenant) -> None:
    """制造链的写权限在计划员手里，工人只能看自己的任务；跨租户一律不可见。"""

    async def _case() -> None:
        assert second_tenant["tenantId"] != 1, "第二租户必须真的不是 F001"
        async with make_client() as client:
            admin = await api_of(client)
            ctx = await _product_with_bom(api=admin, need=1, stock=50, steps=2)
            wo = await _work_order(admin, ctx["finished"]["id"], qty=5)

            # R3 工人：没有 work_order:* 权限，读取工单也要被拒
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", f"/api/v1/work-orders/{wo['id']}",
                              FORBIDDEN_PERMISSION)
            await worker.fail("POST", "/api/v1/work-orders",
                              FORBIDDEN_PERMISSION,
                              json={"productId": ctx["finished"]["id"],
                                    "planQty": 1})
            # 但「我的任务」是工人的合法入口
            mine = await worker.ok("GET", "/api/v1/tasks/mine")
            assert isinstance(mine.get("list", mine), list)

            # R2 计划员：可以建单、可以排产
            planner = await api_by_role(client, "R2")
            created = await planner.ok("POST", "/api/v1/work-orders",
                                       json={"productId": ctx["finished"]["id"],
                                             "planQty": 3})
            assert created["status"] == "DRAFT"
            planned = await planner.ok(
                "POST", f"/api/v1/work-orders/{created['id']}/plan", json={})
            assert planned["status"] == "PLANNED"

            # 其他租户：看不到别人的工单（不存在或无权）
            other = await api_second_tenant(client)
            await other.fail_any("GET", f"/api/v1/work-orders/{wo['id']}",
                                 NOT_FOUND, FORBIDDEN_PERMISSION)

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
