"""第三批验收 · 质检（QM-003 / QM-008 / QM-010 / QM-011 / QM-021）。

需求映射：

* QM-003 AQL 抽样：按 GB/T 2828.1 由批量推字码 → 样本量 → 接受数 ``Ac``，
  判定以「不良数 ≤ Ac」为准，CTQ 关键项不合格则无论计数一律判 ``FAIL``；
* QM-008 首检卡点：工序开启首检后，第二笔及以后的报工必须先有合格首检；
* QM-010/011 检验卡点：来料（IQC）/完工（FQC）/出货（OQC）环节可配置闸门，
  默认关闭，开启后无合格检验或已批让步即拦截业务单据审核；
* QM-021 让步接收：技术评审 → 客户确认的两段审批，通过后放行批次。

断言一律以「接口算出来的数」对「测试自己造的数」，不依赖演示数据。
"""

from __future__ import annotations

from unittest.mock import patch

import tests.factories as f
from app.core.config import settings
from app.services.sampling import build_plan
from tests.conftest import api_by_role, make_client, run, tdb

INVALID_STATE = 40013
MISSING_PARAM = 40002
VALIDATION = 40001
ENUM_INVALID = 40007
RULE_VIOLATION = 40014
QTY_RULE = 40018
NOT_FOUND = 40401

WH1 = "WH01"
WH2 = "WH02"


# --------------------------------------------------------------------------- 夹具
async def _receipt(api, product_id: int, qty: float = 40, *, batch_no: str | None = None) -> dict:
    """建采购单 → 审核 → 开收货单草稿（未审核）。"""
    po = await f.make_purchase_order(
        api, lines=[{"productId": product_id, "qty": qty, "price": 4.5}]
    )
    await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
    po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
    line: dict = {
        "productId": product_id,
        "poLineId": po["lines"][0]["id"],
        "qty": qty,
        "price": 4.5,
    }
    if batch_no:
        line["batchNo"] = batch_no
    return await api.ok(
        "POST",
        "/api/v1/purchase/receipts",
        json={"poId": po["id"], "warehouseId": f.seed_id("warehouse", WH1),
              "lines": [line]},
    )


async def _shipment(api, product_id: int, qty: float = 6) -> dict:
    """备货 → 建销售单 → 审核 → 开发货单草稿（未审核）。"""
    warehouse_id = f.seed_id("warehouse", WH2)
    await f.make_stock_order(
        api, order_type="IN", warehouse_id=warehouse_id,
        lines=[{"productId": product_id, "qty": 100, "price": 30}], confirm=True,
    )
    so = await f.make_sales_order(
        api, warehouseId=warehouse_id,
        lines=[{"productId": product_id, "qty": 10, "price": 50}],
    )
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
    so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
    return await api.ok(
        "POST",
        "/api/v1/sales/shipments",
        json={
            "soId": so["id"],
            "warehouseId": warehouse_id,
            "lines": [{
                "productId": product_id,
                "soLineId": so["lines"][0]["id"],
                "qty": qty,
                "price": 50,
            }],
        },
    )


def _lock_batch(batch_no: str, product_id: int) -> None:
    tdb.fixture_write(
        "UPDATE batch SET status = 'LOCKED', qc_status = 'FAIL', lock_source = 'QC', "
        "lock_reason = '来料不合格待评审' WHERE batch_no = ? AND product_id = ?",
        (batch_no, product_id),
    )


def _batch(batch_no: str, product_id: int) -> dict:
    row = tdb.fetch_one(
        "SELECT * FROM batch WHERE batch_no = ? AND product_id = ? ORDER BY id DESC LIMIT 1",
        (batch_no, product_id),
    )
    assert row is not None, f"批次 {batch_no} 不存在"
    return row


# ======================================================================== QM-003
def test_aql_plan_follows_gb2828_code_letter_and_acceptance():
    """QM-003：批量 → 字码 → 样本量 → Ac 的标准链路纯函数校验。"""

    plan = build_plan(500, level="II", aql=1.0)
    assert plan["codeLetter"] == "F"
    assert plan["sampleSize"] == 20
    assert plan["ac"] == 1
    assert plan["re"] == 2
    assert plan["fullInspection"] is False

    bigger = build_plan(3000, level="II", aql=1.0)
    assert bigger["codeLetter"] == "H"
    assert bigger["sampleSize"] == 50
    assert bigger["ac"] == 2

    # AQL 越严（数值越小）接受数越小
    strict = build_plan(500, level="II", aql=0.65)
    loose = build_plan(500, level="II", aql=4.0)
    assert strict["ac"] <= plan["ac"] <= loose["ac"]

    # 全检：样本量 = 批量，必然 Ac=0
    full = build_plan(10, level="FULL")
    assert full["fullInspection"] is True
    assert full["sampleSize"] == 10
    assert full["ac"] == 0

    # 固定抽样数
    fixed = build_plan(5000, level="FIXED", fixed_sample_size=32)
    assert fixed["sampleSize"] == 32
    assert fixed["ac"] == 1

    # 批量小于样本量时退化为全检
    tiny = build_plan(1, level="II")
    assert tiny["sampleSize"] == 1


def test_sampling_plan_crud_preview_and_default_lookup():
    """QM-003：抽样方案的增删改查、默认方案互斥与试算接口。"""

    async def _case():
        async with make_client() as client:
            qc = await api_by_role(client, "R5")
            code = f.uniq("SP")
            plan = await qc.ok("POST", "/api/v1/quality/sampling/plans", json={
                "code": code, "name": "来料二级抽查", "scope": "IQC",
                "level": "II", "aql": 1.0, "isDefault": True,
            })
            assert plan["scope"] == "IQC"
            assert plan["isDefault"] is True

            listed = await qc.ok("GET", "/api/v1/quality/sampling/plans",
                                 params={"keyword": code})
            assert listed["total"] >= 1
            assert any(item["id"] == plan["id"] for item in listed["list"])

            detail = await qc.ok("GET", f"/api/v1/quality/sampling/plans/{plan['id']}")
            assert detail["code"] == code

            default = await qc.ok("GET", "/api/v1/quality/sampling/plans/default",
                                  params={"scope": "IQC"})
            assert default["plan"]["id"] == plan["id"]

            preview = await qc.ok("POST", "/api/v1/quality/sampling/preview", json={
                "lotSize": 500, "samplingPlanId": plan["id"],
            })
            assert preview["sampleSize"] == 20
            assert preview["ac"] == 1
            assert preview["planCode"] == code
            assert preview["source"] == "PLAN"

            updated = await qc.ok(
                "PUT", f"/api/v1/quality/sampling/plans/{plan['id']}",
                json={"name": "来料二级抽查(改)", "aql": 2.5},
            )
            assert updated["name"] == "来料二级抽查(改)"
            assert float(updated["aql"]) == 2.5
            await qc.fail("PUT", f"/api/v1/quality/sampling/plans/{plan['id']}",
                          ENUM_INVALID, json={"level": "X"})

            table = await qc.ok("GET", "/api/v1/quality/sampling/aql-table")
            assert {"II", "FULL", "FIXED"} <= {item["value"] for item in table["levels"]}
            assert 1.0 in table["aqls"]

            await qc.ok("DELETE", f"/api/v1/quality/sampling/plans/{plan['id']}")
            await qc.fail("GET", f"/api/v1/quality/sampling/plans/{plan['id']}", NOT_FOUND)

    run(_case())


def test_inspection_uses_sampling_plan_and_judges_by_ac():
    """QM-003：检验单按方案自动定样本量与 Ac，并按不良数判定。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"抽样判定{f.uniq('P')}")
            plan = await qc.ok("POST", "/api/v1/quality/sampling/plans", json={
                "code": f.uniq("SP"), "name": "成品二级抽查", "scope": "FQC",
                "level": "II", "aql": 1.0, "isDefault": True,
            })
            try:
                passed = await qc.ok("POST", "/api/v1/quality/inspections", json={
                    "type": "FQC", "productId": product["id"],
                    "lotSize": 500, "useSampling": True, "defectQty": 1,
                })
                assert float(passed["sampleQty"]) == 20
                assert float(passed["sampleSize"]) == 20
                assert passed["ac"] == 1
                assert passed["re"] == 2
                assert passed["judgementSource"] == "AUTO"
                assert passed["gateScope"] == "FQC"
                assert passed["samplingLevel"] == "II"
                assert passed["result"] == "PASS"
                assert passed["samplingPlanId"] == plan["id"]

                failed = await qc.ok("POST", "/api/v1/quality/inspections", json={
                    "type": "FQC", "productId": product["id"],
                    "lotSize": 500, "useSampling": True, "defectQty": 2,
                })
                assert failed["result"] == "FAIL", "不良数 2 > Ac 1 必须判不合格"

                # 手填抽样数时按实际 n 反解 Ac，且与批量无关
                manual = await qc.ok("POST", "/api/v1/quality/inspections", json={
                    "type": "FQC", "productId": product["id"],
                    "sampleQty": 32, "defectQty": 1, "aql": 1.0,
                })
                assert float(manual["sampleQty"]) == 32
                assert manual["ac"] == 1
                assert manual["result"] == "PASS"

                detail = await qc.ok("GET", f"/api/v1/quality/inspections/{passed['id']}")
                assert detail["sampling"]["ac"] == 1
                assert detail["sampling"]["lotSize"] == "500.0000"
                assert detail["sampling"]["samplingLevelLabel"]
            finally:
                await qc.ok("DELETE", f"/api/v1/quality/sampling/plans/{plan['id']}")

    run(_case())


def test_key_inspection_item_forces_fail_even_within_ac():
    """QM-003：CTQ 关键项不合格时，计数即使未超 Ac 也判 FAIL。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"关键项{f.uniq('P')}")
            body = await qc.ok("POST", "/api/v1/quality/inspections", json={
                "type": "FQC", "productId": product["id"],
                "sampleQty": 20, "defectQty": 0, "ac": 1,
                "items": [
                    {"name": "外观", "result": "PASS"},
                    {"name": "耐压", "result": "FAIL", "isKey": True},
                ],
            })
            assert body["keyFailed"] is True
            assert body["result"] == "FAIL"

            normal = await qc.ok("POST", "/api/v1/quality/inspections", json={
                "type": "FQC", "productId": product["id"],
                "sampleQty": 20, "defectQty": 0, "ac": 1,
                "items": [{"name": "外观", "result": "PASS"}],
            })
            assert normal["keyFailed"] is False
            assert normal["result"] == "PASS"

    run(_case())


def test_pending_inspection_judged_by_ac():
    """QM-010：待判检验单出结论后归档，Ac 与结论同步刷新。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"待判{f.uniq('P')}")
            draft = await qc.ok("POST", "/api/v1/quality/inspections", json={
                "type": "FQC", "productId": product["id"],
                "sampleQty": 20, "status": "DRAFT", "ac": 1, "defectQty": 0,
            })
            assert draft["status"] == "DRAFT"

            judged = await qc.ok(
                "POST", f"/api/v1/quality/inspections/{draft['id']}/judge",
                json={"defectQty": 2},
            )
            assert judged["status"] == "ARCHIVED"
            assert judged["ac"] == 1
            assert judged["result"] == "FAIL"
            assert float(judged["qualifiedQty"]) == 18.0

            await qc.fail("POST", f"/api/v1/quality/inspections/{draft['id']}/judge",
                          INVALID_STATE, json={})

    run(_case())


def test_inspection_can_be_created_from_receipt_shipment_and_batch():
    """QM-011：收货/发货/批次一键发起检验，并回填来源与抽样数。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"一键检验{f.uniq('P')}")
            batch_no = f.uniq("B-QC")
            receipt = await _receipt(api, product["id"], 40, batch_no=batch_no)

            iqc = await qc.ok(
                "POST", f"/api/v1/quality/inspections/from-receipt/{receipt['id']}", json={}
            )
            assert iqc["type"] == "IQC"
            assert iqc["gateScope"] == "IQC"
            assert iqc["receiptId"] == receipt["id"]
            assert iqc["batchNo"] == batch_no
            assert iqc["productId"] == product["id"]
            assert float(iqc["lotSize"]) == 40.0
            assert float(iqc["sampleQty"]) > 0

            await qc.fail("POST", "/api/v1/quality/inspections/from-receipt/999999",
                          NOT_FOUND, json={})

            # 审核收货单后批次才落地，按批次发起检验才有据可依
            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit", json={})

            shipment = await _shipment(api, product["id"])
            oqc = await qc.ok(
                "POST", f"/api/v1/quality/inspections/from-shipment/{shipment['id']}", json={}
            )
            assert oqc["type"] == "OQC"
            assert oqc["gateScope"] == "OQC"
            assert oqc["shipmentId"] == shipment["id"]

            by_batch = await qc.ok(
                "POST",
                f"/api/v1/quality/inspections/from-batch/{batch_no}",
                json={"type": "FQC"},
            )
            assert by_batch["batchNo"] == batch_no
            assert by_batch["productId"] == product["id"]
            assert float(by_batch["lotSize"]) > 0

    run(_case())


# ======================================================================== QM-021
def test_concession_full_flow_releases_locked_batch():
    """QM-021：技术评审 → 客户确认 → 放行批次并回写检验单结论。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"让步接收{f.uniq('P')}")
            batch_no = f.uniq("B-RC")
            await f.make_stock_order(
                api, order_type="IN",
                warehouse_id=f.seed_id("warehouse", WH1),
                lines=[{"productId": product["id"], "qty": 30, "price": 8,
                        "batchNo": batch_no}],
                confirm=True,
            )
            _lock_batch(batch_no, product["id"])
            assert _batch(batch_no, product["id"])["status"] == "LOCKED"

            inspection = await qc.ok("POST", "/api/v1/quality/inspections", json={
                "type": "IQC", "productId": product["id"], "batchNo": batch_no,
                "sampleQty": 20, "defectQty": 3, "ac": 1,
            })
            assert inspection["result"] == "FAIL"

            row = await qc.ok("POST", "/api/v1/quality/concessions", json={
                "inspectionId": inspection["id"], "qty": 30, "severity": "MINOR",
                "defectDesc": "外观轻微划伤，不影响装配",
            })
            assert row["status"] == "DRAFT"
            assert row["batchNo"] == batch_no
            assert row["inspectionId"] == inspection["id"]
            assert row["concessionNo"].startswith("RC")

            row = await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/submit", json={})
            assert row["status"] == "PENDING_TECH"

            await qc.fail("POST", f"/api/v1/quality/concessions/{row['id']}/tech-approve",
                          MISSING_PARAM, json={})
            row = await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/tech-approve",
                              json={"comment": "尺寸在公差带内，可让步使用"})
            assert row["status"] == "PENDING_CUSTOMER"
            assert row["techUserName"], "技术确认人必须留痕"
            assert row["validUntil"], "通过时应给出默认有效期"

            row = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/customer-approve",
                json={"comment": "客户邮件同意", "customerContact": "王工"},
            )
            assert row["status"] == "APPROVED"
            assert float(row["releasedQty"]) == 30.0
            assert row["releasedAt"]

            batch = _batch(batch_no, product["id"])
            assert batch["status"] == "ACTIVE", "放行后批次应解除锁定"
            assert batch["qc_status"] == "CONCESSION"
            assert batch["lock_source"] is None

            refreshed = await qc.ok("GET", f"/api/v1/quality/inspections/{inspection['id']}")
            assert refreshed["result"] == "CONCESSION"
            assert refreshed["concessionId"] == row["id"]

            linked = await qc.ok(
                "GET", f"/api/v1/quality/inspections/{inspection['id']}/concessions"
            )
            assert any(item["id"] == row["id"] for item in linked["list"])

            closed = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/close", json={}
            )
            assert closed["status"] == "CLOSED"

            stats = await qc.ok("GET", "/api/v1/quality/concessions/stats")
            assert stats["total"] >= 1
            meta = await qc.ok("GET", "/api/v1/quality/concessions/meta")
            assert "MINOR" in meta["severity"]

    run(_case())


def test_concession_tech_reject_then_resubmit_and_skip_customer():
    """QM-021：技术驳回可重新提交；内部件可跳过客户确认直接放行。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"内部让步{f.uniq('P')}")
            row = await qc.ok("POST", "/api/v1/quality/concessions", json={
                "source": "REWORK", "productId": product["id"],
                "productName": product["name"], "qty": 5,
                "severity": "MINOR", "defectDesc": "返工后轻微色差",
            })
            await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/submit", json={})
            rejected = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/tech-reject",
                json={"comment": "需补充检测报告"},
            )
            assert rejected["status"] == "TECH_REJECTED"

            updated = await qc.ok(
                "PUT", f"/api/v1/quality/concessions/{row['id']}",
                json={"defectDesc": "已补充检测报告，色差 ΔE=1.2"},
            )
            assert "ΔE" in updated["defectDesc"]

            await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/submit", json={})
            approved = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/tech-approve",
                json={"comment": "内部返工件，可让步"},
            )
            assert approved["status"] == "APPROVED", "REWORK + MINOR 默认免客户确认"
            assert approved["releasedQty"]

            listed = await qc.ok("GET", "/api/v1/quality/concessions",
                                 params={"keyword": product["name"]})
            assert listed["total"] >= 1

    run(_case())


def test_concession_customer_reject_and_cancel():
    """QM-021：客户拒绝后可重提；驳回态可再提交，草稿可删除。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"客户驳回{f.uniq('P')}")
            row = await qc.ok("POST", "/api/v1/quality/concessions", json={
                "source": "OQC", "productId": product["id"], "qty": 2,
                "severity": "MAJOR", "defectDesc": "包装破损",
            })
            await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/submit", json={})
            await qc.ok("POST", f"/api/v1/quality/concessions/{row['id']}/tech-approve",
                        json={"comment": "可让步"})
            rejected = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/customer-reject",
                json={"comment": "客户不接受"},
            )
            assert rejected["status"] == "CUSTOMER_REJECTED"

            resubmitted = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/submit", json={}
            )
            assert resubmitted["status"] == "PENDING_TECH"
            cancelled = await qc.ok(
                "POST", f"/api/v1/quality/concessions/{row['id']}/cancel",
                json={"reason": "客户改单"},
            )
            assert cancelled["status"] == "CANCELLED"

            await qc.fail("POST", f"/api/v1/quality/concessions/{row['id']}/submit",
                          INVALID_STATE, json={})

            draft = await qc.ok("POST", "/api/v1/quality/concessions", json={
                "productId": product["id"], "qty": 1,
            })
            assert draft["severity"] == "MINOR"
            await qc.ok("DELETE", f"/api/v1/quality/concessions/{draft['id']}")
            await qc.fail("GET", f"/api/v1/quality/concessions/{draft['id']}", NOT_FOUND)

    run(_case())


# =================================================================== QM-008/011
def test_gate_is_off_by_default_so_receipt_audit_passes():
    """QM-011：卡点默认关闭时，收货单审核不受质检影响。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"免检来料{f.uniq('P')}")
            receipt = await _receipt(api, product["id"], 12)
            audited = await api.ok(
                "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit", json={}
            )
            assert audited["status"] == "AUDITED"

            verdict = await api.ok("POST", "/api/v1/quality/gate/check",
                                   json={"scope": "IQC", "productId": product["id"]})
            assert verdict["required"] is False
            assert verdict["passed"] is True

            scopes = await api.ok("GET", "/api/v1/quality/gate/scopes")
            assert scopes["enabled"] is False
            assert {"IQC", "FQC", "OQC", "FIRST"} == {i["value"] for i in scopes["list"]}

    run(_case())


def test_iqc_gate_blocks_receipt_audit_until_inspection_passes():
    """QM-011：开启卡点后，无合格来料检验禁止审核收货单；强制放行需填原因。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"卡点来料{f.uniq('P')}")
            batch_no = f.uniq("B-GATE")
            receipt = await _receipt(api, product["id"], 60, batch_no=batch_no)

            with patch.object(settings, "qc_gate_enabled", True):
                blocked = await api.fail(
                    "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                    RULE_VIOLATION, json={},
                )
                assert "来料检验" in blocked["message"], blocked

                # 不合格检验单同样不能放行
                bad = await qc.ok("POST", "/api/v1/quality/inspections/from-receipt/"
                                  f"{receipt['id']}", json={"defectQty": 5, "sampleQty": 8,
                                                            "ac": 0})
                assert bad["result"] == "FAIL"
                await api.fail("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                               RULE_VIOLATION, json={})

                # 合格检验单放行
                good = await qc.ok("POST", "/api/v1/quality/inspections/from-receipt/"
                                   f"{receipt['id']}", json={"defectQty": 0})
                assert good["result"] == "PASS"
                audited = await api.ok(
                    "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit", json={}
                )
                assert audited["status"] == "AUDITED"

                verdict = await api.ok(
                    "POST", "/api/v1/quality/gate/check",
                    json={"scope": "IQC", "receiptId": receipt["id"],
                          "productId": product["id"], "batchNo": batch_no},
                )
                assert verdict["passed"] is True
                assert verdict["inspectionResult"] == "PASS"

    run(_case())


def test_iqc_gate_allows_override_with_reason():
    """QM-011：未检验时填强制放行原因可通过卡点（原因过短仍拦截）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api, name=f"强制放行{f.uniq('P')}")
            receipt = await _receipt(api, product["id"], 15)

            with patch.object(settings, "qc_gate_enabled", True):
                await api.fail("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                               VALIDATION, json={"qcOverrideReason": "急"})
                audited = await api.ok(
                    "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                    json={"qcOverrideReason": "客户急件，先入库后补检"},
                )
                assert audited["status"] == "AUDITED"

                verdict = await api.ok(
                    "POST", "/api/v1/quality/gate/check",
                    json={"scope": "IQC", "receiptId": receipt["id"],
                          "overrideReason": "客户急件，先入库后补检"},
                )
                assert verdict["overridden"] is True
                assert verdict["passed"] is True

    run(_case())


def test_oqc_gate_blocks_shipment_audit_until_inspection_passes():
    """QM-011：开启卡点后，未出货检验禁止审核发货单。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            product = await f.make_product(api, name=f"卡点出货{f.uniq('P')}")
            shipment = await _shipment(api, product["id"])

            with patch.object(settings, "qc_gate_enabled", True):
                await api.fail("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit",
                               RULE_VIOLATION, json={})
                await qc.ok("POST", f"/api/v1/quality/inspections/from-shipment/"
                            f"{shipment['id']}", json={"defectQty": 0})
                audited = await api.ok(
                    "POST", f"/api/v1/sales/shipments/{shipment['id']}/audit", json={}
                )
                assert audited["stockOrderId"], "放行后应照常出库"

    run(_case())


def test_first_article_gate_blocks_follow_up_reports():
    """QM-008：工序开启首检后，第二笔报工前必须先有合格首件检验。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            order, task = await f.make_running_task(api, plan_qty=20)
            process_id = tdb.scalar(
                "SELECT process_id FROM work_order_task WHERE id = ?", (task["id"],)
            )
            assert process_id, "工序任务应绑定工序"
            tdb.fixture_write(
                "UPDATE process SET require_first_inspection = 1 WHERE id = ?",
                (process_id,),
            )
            try:
                with patch.object(settings, "qc_gate_enabled", True):
                    # 首件报工不受卡点限制
                    first = await f.make_report(api, task["id"], goodQty=1)
                    assert first["id"]

                    blocked = await api.fail(
                        "POST", "/api/v1/work-reports", RULE_VIOLATION,
                        json={"taskId": task["id"],
                              "reporterId": f.seed_id("employee", "E001"),
                              "goodQty": 2, "defectQty": 0},
                    )
                    assert "首件" in str(blocked)

                    await qc.ok("POST", f"/api/v1/quality/inspections/from-work-order/"
                                f"{order['id']}", json={"type": "FIRST",
                                                        "gateScope": "FIRST",
                                                        "defectQty": 0})
                    after = await f.make_report(api, task["id"], goodQty=2)
                    assert after["id"], "首件合格后应允许继续报工"
            finally:
                tdb.fixture_write(
                    "UPDATE process SET require_first_inspection = 0 WHERE id = ?",
                    (process_id,),
                )

    run(_case())
