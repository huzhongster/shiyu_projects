"""第三批验收 · 工程变更（RD-017~023）。

需求映射：

* RD-017 变更单：``DRAFT → PENDING → APPROVED → EXECUTED → CLOSED`` 全链路，
  草稿/驳回态可改明细，提交前必须至少一条明细（图纸变更除外）；
* RD-018 影响分析：在制工单 / 在途采购 / 库存旧料 / 待发订单 四类对象，
  结果快照在 ``EcnImpact``，可重复分析且保留「已处理」标记；
* RD-019/020 审批链：按 ``settings.ecn_approval_chain`` 逐节点串行，
  高风险强制包含总经理节点，驳回后可直接重提交（重建审批链）；
* RD-021 执行：克隆新 BOM/工艺版本并切换 ``is_default``，旧版本保留，
  历史工单因 ``bom_id`` 钉住而继续按旧版本生产；
* RD-022 执行后核对：``ecn_verify_days`` 天为核对截止，核对时重算影响并逐条比对；
* RD-023 台账：已执行/已关闭的变更单可查，统计含逾期未核对数。

断言一律以「接口算出来的数」对「测试自己造的数」，不依赖演示数据。
"""

from __future__ import annotations

from unittest.mock import patch

import tests.factories as f
from app.core.config import settings
from tests.conftest import api_by_role, make_client, run, tdb
from tests.factories import seed_id

INVALID_STATE = 40013
MISSING_PARAM = 40002
VALIDATION = 40001
ENUM_INVALID = 40007
NOT_FOUND = 40401
FORBIDDEN = 40302

WH = "WH01"


# --------------------------------------------------------------------------- 夹具
async def _make_bom(api, product_id: int, materials: list[tuple[int, float]]) -> dict:
    """给成品挂一个 V1 BOM，默认生效。"""
    return await api.ok(
        "POST",
        "/api/v1/boms",
        json={
            "code": f.uniq("BOM"),
            "productId": product_id,
            "versionNo": "V1",
            "baseQty": 1,
            "unitId": seed_id("unit", "PCS"),
            "lines": [
                {"materialId": material_id, "qty": qty}
                for material_id, qty in materials
            ],
        },
    )


async def _make_ecn(api, product_id: int, bom_id: int, **overrides) -> dict:
    payload = {
        "title": "变更验证",
        "changeType": "BOM",
        "source": "INTERNAL",
        "riskLevel": "MID",
        "effectMode": "IMMEDIATE",
        "productId": product_id,
        "bomId": bom_id,
        "reason": "测试变更",
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/ecn", json=payload)


async def _approved(api, ecn_id: int) -> dict:
    await api.ok("POST", f"/api/v1/ecn/{ecn_id}/submit", json={})
    return await api.ok("POST", f"/api/v1/ecn/{ecn_id}/approve", json={})


# ======================================================================== RD-017
def test_ecn_meta_and_list_shape():
    """RD-017：字典与列表结构（空库也返回稳定字段）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/ecn/meta")
            assert {"BOM", "ROUTE", "DRAWING", "MATERIAL"} <= set(meta["changeType"])
            assert {"DRAFT", "PENDING", "APPROVED", "EXECUTED"} <= set(meta["status"])
            assert meta["approvalChain"], "审批链不能为空"
            assert meta["approvalChain"][0] == "PROCESS"
            assert meta["approvalChainText"].count("→") == len(meta["approvalChain"]) - 1
            assert meta["verifyDays"] >= 1
            assert {"LOW", "MID", "HIGH"} <= set(meta["riskLevel"])

            page = await api.ok("GET", "/api/v1/ecn", params={"page": 1, "pageSize": 5})
            assert {"list", "total", "page", "pageSize"} <= set(page)

            stats = await api.ok("GET", "/api/v1/ecn/stats")
            assert set(stats["buckets"][0]) == {"code", "label", "count"}
            assert stats["verifyDays"] >= 1

    run(_case())


def test_ecn_create_update_delete_draft():
    """RD-017：草稿可改可删，枚举非法拦 40007。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            ecn = await _make_ecn(api, product["id"], 0, bomId=None)
            assert ecn["ecnNo"].startswith("ECN")
            assert ecn["status"] == "DRAFT"
            assert ecn["statusLabel"] == "草稿"
            assert ecn["changeTypeLabel"] == "BOM 变更"
            assert "DELETE" in ecn["allowedEvents"]
            assert ecn["lineCount"] == 0

            updated = await api.ok(
                "PUT", f"/api/v1/ecn/{ecn['id']}",
                json={"title": "改后的标题", "riskLevel": "HIGH", "urgent": True},
            )
            assert updated["title"] == "改后的标题"
            assert updated["riskLevel"] == "HIGH"
            assert updated["riskLabel"] == "高"
            assert updated["urgentFlag"] is True

            await api.fail("PUT", f"/api/v1/ecn/{ecn['id']}", ENUM_INVALID,
                           json={"riskLevel": "EXTREME"})
            await api.fail("POST", "/api/v1/ecn", VALIDATION, json={"changeType": "BOM"})

            deleted = await api.ok("DELETE", f"/api/v1/ecn/{ecn['id']}")
            assert deleted["success"] is True
            await api.fail("GET", f"/api/v1/ecn/{ecn['id']}", NOT_FOUND)

    run(_case())


def test_ecn_lines_crud_and_editable_window():
    """RD-017：明细增删改；提交后明细锁定。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            m1 = await f.make_product(api, category="MATERIAL")
            m2 = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(m1["id"], 2)])
            ecn = await _make_ecn(api, product["id"], bom["id"])

            line = await api.ok(
                "POST", f"/api/v1/ecn/{ecn['id']}/lines",
                json={"action": "UPDATE", "materialId": m1["id"], "oldQty": 2,
                      "newQty": 3, "newLossRate": 0.02},
            )
            assert line["seq"] == 1
            assert line["actionLabel"] == "修改"
            assert float(line["newQty"]) == 3.0

            second = await api.ok(
                "POST", f"/api/v1/ecn/{ecn['id']}/lines",
                json={"action": "ADD", "materialId": m2["id"], "newQty": 1},
            )
            assert second["seq"] == 2

            detail = await api.ok("GET", f"/api/v1/ecn/{ecn['id']}")
            assert detail["lineCount"] == 2
            assert detail["lines"][1]["action"] == "ADD"

            patched = await api.ok(
                "PUT", f"/api/v1/ecn/lines/{second['id']}", json={"newQty": 5}
            )
            assert float(patched["newQty"]) == 5.0

            await api.ok("DELETE", f"/api/v1/ecn/lines/{second['id']}")
            remaining = await api.ok("GET", f"/api/v1/ecn/{ecn['id']}/lines")
            assert len(remaining) == 1

            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
            await api.fail(
                "POST", f"/api/v1/ecn/{ecn['id']}/lines", INVALID_STATE,
                json={"action": "ADD", "materialId": m2["id"], "newQty": 1},
            )

    run(_case())


# ======================================================================== RD-019
def test_ecn_submit_builds_serial_approval_chain():
    """RD-019：提交生成串行审批链，逐节点通过后转已批准。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(material["id"], 1)])
            ecn = await _make_ecn(api, product["id"], bom["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": material["id"],
                               "oldQty": 1, "newQty": 2})

            submitted = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
            assert submitted["status"] == "PENDING"
            assert submitted["submittedAt"]
            chain = [item["node"] for item in submitted["approvals"]]
            assert chain == settings.ecn_approval_chain.split(",")
            assert all(item["status"] == "PENDING" for item in submitted["approvals"])
            assert submitted["currentNode"]["node"] == "PROCESS"
            assert {"NODE", "REJECT", "WITHDRAW"} <= set(submitted["allowedEvents"])

            for index, node in enumerate(chain, start=1):
                result = await api.ok(
                    "POST", f"/api/v1/ecn/{ecn['id']}/node-approve",
                    json={"comment": f"{node} 同意"},
                )
                statuses = [item["status"] for item in result["approvals"]]
                assert statuses[:index] == ["APPROVED"] * index
                if index < len(chain):
                    assert result["status"] == "PENDING"
                    assert result["currentNode"]["node"] == chain[index]
                else:
                    assert result["status"] == "APPROVED"
                    assert result["approvedAt"]
                    assert result["currentNode"] is None

            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/node-approve",
                           INVALID_STATE, json={})

    run(_case())


def test_ecn_high_risk_forces_boss_node():
    """RD-020：高风险 + 配置开关 → 审批链补总经理节点。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(material["id"], 1)])
            ecn = await _make_ecn(api, product["id"], bom["id"], riskLevel="HIGH")
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "DELETE", "materialId": material["id"]})
            with patch.object(settings, "ecn_approval_chain", "PROCESS,PRODUCTION"):
                submitted = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit",
                                         json={})
                chain = [item["node"] for item in submitted["approvals"]]
                assert chain == ["PROCESS", "PRODUCTION", "BOSS"]
                assert "BOSS" in chain

            # 低风险同样配置下不多加节点
            low = await _make_ecn(api, product["id"], bom["id"], riskLevel="LOW")
            await api.ok("POST", f"/api/v1/ecn/{low['id']}/lines",
                         json={"action": "DELETE", "materialId": material["id"]})
            with patch.object(settings, "ecn_approval_chain", "PROCESS,PRODUCTION"):
                submitted = await api.ok("POST", f"/api/v1/ecn/{low['id']}/submit",
                                         json={})
                assert [item["node"] for item in submitted["approvals"]] == [
                    "PROCESS",
                    "PRODUCTION",
                ]

    run(_case())


def test_ecn_reject_requires_reason_and_allows_resubmit():
    """RD-019：驳回必须写原因；驳回后可改明细并重新提交（重建审批链）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(material["id"], 1)])
            ecn = await _make_ecn(api, product["id"], bom["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": material["id"],
                               "oldQty": 1, "newQty": 2})
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})

            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/reject", MISSING_PARAM,
                           json={})
            rejected = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/reject",
                                    json={"reason": "成本未核算"})
            assert rejected["status"] == "REJECTED"
            assert rejected["rejectedReason"] == "成本未核算"
            assert rejected["approvals"][0]["status"] == "REJECTED"
            assert "SUBMIT" in rejected["allowedEvents"]

            await api.ok("PUT", f"/api/v1/ecn/{ecn['id']}",
                         json={"description": "补充成本测算"})
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "ADD", "materialId": material["id"],
                               "newQty": 4})
            resubmitted = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit",
                                       json={})
            assert resubmitted["status"] == "PENDING"
            assert resubmitted["rejectedReason"] is None
            assert all(item["status"] == "PENDING" for item in resubmitted["approvals"])

    run(_case())


def test_ecn_withdraw_and_cancel_transitions():
    """RD-017：撤回回到草稿、取消终态，非法流转拦 40013。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(material["id"], 1)])
            ecn = await _make_ecn(api, product["id"], bom["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": material["id"],
                               "oldQty": 1, "newQty": 2})

            # 草稿不能撤回/执行
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/withdraw", INVALID_STATE,
                           json={})
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/execute", INVALID_STATE,
                           json={})

            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
            withdrawn = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/withdraw", json={})
            assert withdrawn["status"] == "DRAFT"
            assert withdrawn["approvals"] == []
            assert withdrawn["submittedAt"] is None

            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
            cancelled = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/cancel",
                                     json={"reason": "客户取消需求"})
            assert cancelled["status"] == "CANCELLED"
            assert cancelled["allowedEvents"] == []
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/submit", INVALID_STATE,
                           json={})

    run(_case())


# ======================================================================== RD-018
def test_ecn_impact_analysis_covers_four_object_types():
    """RD-018：四类影响对象（工单/采购/库存/发货）都能被算出来。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(material["id"], 1)])

            # 在制工单（草稿工单也属于未领料）
            await f.make_work_order(api, productId=product["id"], planQty=20)
            # 在途采购（审核后未收货）
            po = await f.make_purchase_order(
                api, lines=[{"productId": material["id"], "qty": 12, "price": 5}]
            )
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit", json={})
            # 库存旧料 40
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=f.seed_id("warehouse", WH),
                lines=[{"productId": material["id"], "qty": 40, "price": 3}],
                confirm=True,
            )
            # 待发订单
            warehouse_id = f.seed_id("warehouse", "WH02")
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=warehouse_id,
                lines=[{"productId": product["id"], "qty": 50, "price": 30}],
                confirm=True,
            )
            so = await f.make_sales_order(
                api, warehouseId=warehouse_id,
                lines=[{"productId": product["id"], "qty": 8, "price": 60}],
            )
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
            await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": warehouse_id,
                "lines": [{"productId": product["id"], "qty": 8, "price": 60}],
            })

            ecn = await _make_ecn(api, product["id"], bom["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": material["id"],
                               "oldQty": 1, "newQty": 2})

            result = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/analyze", json={})
            assert result["count"] >= 4
            kinds = {item["objectType"] for item in result["items"]}
            assert kinds == {"WORK_ORDER", "PURCHASE", "STOCK", "SHIPMENT"}

            by_type = {item["code"]: item["count"] for item in result["summary"]["byType"]}
            assert by_type["WORK_ORDER"] >= 1
            assert by_type["PURCHASE"] >= 1
            assert by_type["STOCK"] == 1
            assert by_type["SHIPMENT"] >= 1

            stock_row = next(i for i in result["items"] if i["objectType"] == "STOCK")
            assert float(stock_row["qty"]) == 40.0
            assert float(stock_row["amount"]) == 120.0
            assert stock_row["stage"] == "REMAINING"

            po_row = next(i for i in result["items"] if i["objectType"] == "PURCHASE")
            assert float(po_row["qty"]) == 12.0
            assert float(po_row["amount"]) == 60.0
            assert po_row["stage"] == "ISSUED"

            wo_row = next(i for i in result["items"] if i["objectType"] == "WORK_ORDER")
            assert wo_row["stage"] == "NOT_ISSUED"

            # 标记已处理 + 重复分析保留处理标记
            handled = await api.ok("POST", f"/api/v1/ecn/impacts/{po_row['id']}/handle",
                                   json={"note": "已通知采购改单"})
            assert handled["handled"] == 1
            again = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/analyze", json={})
            kept = next(i for i in again["items"] if i["objectType"] == "PURCHASE")
            assert kept["handledFlag"] is True
            assert kept["note"] == "已通知采购改单"
            assert again["summary"]["handled"] >= 1

            listed = await api.ok("GET", f"/api/v1/ecn/{ecn['id']}/impacts")
            assert listed["count"] == again["count"]

    run(_case())


# ======================================================================== RD-021
def test_ecn_execute_clones_bom_and_flips_default():
    """RD-021：执行发布新 BOM 版本，旧版本保留且不再默认。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            m1 = await f.make_product(api, category="MATERIAL")
            m2 = await f.make_product(api, category="MATERIAL")
            m3 = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(m1["id"], 2), (m2["id"], 1)])
            assert bom["isDefault"] is True

            ecn = await _make_ecn(api, product["id"], bom["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": m1["id"],
                               "oldQty": 2, "newQty": 3})
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "DELETE", "materialId": m2["id"]})
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "ADD", "materialId": m3["id"], "newQty": 0.5})
            await _approved(api, ecn["id"])

            executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute", json={})
            assert executed["status"] == "EXECUTED"
            assert executed["executedAt"]
            assert executed["newBomVersion"] == "V2"
            assert executed["verifyResult"] == "PENDING"
            assert executed["verifyDueAt"]

            new_bom = await api.ok("GET", f"/api/v1/boms/{executed['newBomId']}")
            assert new_bom["versionNo"] == "V2"
            assert new_bom["isDefault"] is True
            assert new_bom["productId"] == product["id"]
            assert len(new_bom["lines"]) == 2
            quantities = {line["materialId"]: float(line["qty"]) for line in new_bom["lines"]}
            assert quantities[m1["id"]] == 3.0
            assert quantities[m3["id"]] == 0.5
            assert m2["id"] not in quantities

            old_bom = await api.ok("GET", f"/api/v1/boms/{bom['id']}")
            assert old_bom["isDefault"] is False
            assert old_bom["versionNo"] == "V1"
            assert len(old_bom["lines"]) == 2, "旧版本必须原样保留"

            # 执行后再核对：影响应与执行时快照一致
            verified = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/verify", json={})
            assert verified["verifyResult"] == "DONE"
            assert verified["diff"]["added"] == 0
            assert verified["diff"]["removed"] == 0
            assert verified["diff"]["changed"] == 0

            closed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/close", json={})
            assert closed["status"] == "CLOSED"
            assert closed["closedAt"]
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/execute", INVALID_STATE,
                           json={})

            ledger = await api.ok("GET", "/api/v1/ecn/ledger", params={"pageSize": 200})
            assert any(item["id"] == ecn["id"] for item in ledger["list"])

    run(_case())


def test_ecn_execute_use_up_writes_switch_threshold():
    """RD-021：旧料用尽生效时回写旧料可用量。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            old_material = await f.make_product(api, category="MATERIAL")
            new_material = await f.make_product(api, category="MATERIAL")
            bom = await _make_bom(api, product["id"], [(old_material["id"], 1)])
            await f.make_stock_order(
                api, order_type="IN", warehouse_id=f.seed_id("warehouse", WH),
                lines=[{"productId": old_material["id"], "qty": 44, "price": 2}],
                confirm=True,
            )
            ecn = await _make_ecn(api, product["id"], bom["id"],
                                  effectMode="USE_UP", changeType="MATERIAL")
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": old_material["id"],
                               "newMaterialId": new_material["id"], "newQty": 1})
            await _approved(api, ecn["id"])
            executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute", json={})
            assert executed["status"] == "EXECUTED"
            assert float(executed["switchWhenQty"]) == 44.0
            assert "旧料可用" in (executed["executeNote"] or "")
            new_bom = await api.ok("GET", f"/api/v1/boms/{executed['newBomId']}")
            assert new_bom["lines"][0]["materialId"] == new_material["id"]

    run(_case())


# ======================================================================== 权限
def test_ecn_permissions_and_tenant_fields():
    """RD-017：质检/工人角色无工程变更权限；单号与租户字段落库正确。"""

    async def _case():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            product = await f.make_product(admin)
            ecn = await _make_ecn(admin, product["id"], 0, bomId=None)

            await (await api_by_role(client, "R5")).fail("GET", "/api/v1/ecn", FORBIDDEN)
            await (await api_by_role(client, "R3")).fail("GET", "/api/v1/ecn", FORBIDDEN)
            await (await api_by_role(client, "R5")).fail(
                "POST", "/api/v1/ecn", FORBIDDEN, json={"title": "越权"}
            )

            planner = await api_by_role(client, "R2")
            mine = await planner.ok("GET", "/api/v1/ecn", params={"pageSize": 5})
            assert isinstance(mine["list"], list)

            row = tdb.fetch_one("SELECT * FROM ecn_doc WHERE id = ?", (ecn["id"],))
            assert row is not None
            assert row["ecn_no"] == ecn["ecnNo"]
            assert int(row["tenant_id"]) >= 1
            assert row["status"] == "DRAFT"
            assert row["applicant_name"], "申请人姓名应留痕"

    run(_case())
