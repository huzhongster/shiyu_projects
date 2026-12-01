"""第四批验收 · 售后整域（AS-001~023）与语音报工（AI-011~022）。

需求映射：

* AS-001~004 多渠道受理、自动分类分级、查重与 SLA 时限（2/8/24h）；
* AS-005~010 客诉流转、回访满意度、责任判定、升级与合并；
* AS-011~016 售后工单六类型 + 状态机 + 退货单联动、费用归属与成本汇总；
* AS-017~023 追溯/影响面/AI 归因、改进措施闭环、知识库召回、统计与客诉率；
* AI-011~022 中文数字归一、四槽位抽取、多义澄清、缺省补全、降级扫码、
  防误报与确认落库（生成正式报工）。
"""

from __future__ import annotations

import datetime as dt

import tests.factories as f
from app.core.config import settings
from tests.conftest import api_by_role, make_client, run
from tests.factories import uniq

VALIDATION = 40001
MISSING_PARAM = 40002
ENUM_INVALID = 40007
INVALID_STATE = 40013
RULE_VIOLATION = 40014
FORBIDDEN = 40302


def _values(items: list[dict]) -> set[str]:
    """``meta`` 里的枚举为 ``[{value,label}]``。"""
    return {str(item["value"]) for item in items}


async def _complaint(api, **overrides) -> dict:
    payload = {
        "source": "PHONE",
        "customerName": "客诉-" + uniq("C"),
        "contact": "王经理",
        "contactPhone": "13900000000",
        "description": "外观划伤 3 件",
        "category": "APPEARANCE",
        "severity": "L2",
        "qty": 3,
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/after-sales/complaints", json=payload)


async def _advance(api, complaint_id: int, *events: str) -> dict:
    detail = None
    for event in events:
        detail = await api.ok("POST", f"/api/v1/after-sales/complaints/{complaint_id}/{event}",
                              json={"note": event})
    return detail


# ======================================================================== AS-00
async def _report(api, reporter_id: int, **overrides) -> dict:
    payload = {"reporterId": reporter_id, "text": "做完了"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/voice/parse", json=payload)


# 1~4
def test_after_sales_meta_and_intake():
    """AS-001~004：字典齐全；缺客户/联系方式拒绝；分级决定首次响应时限。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/after-sales/meta")
            assert {"PHONE", "WECHAT", "EMAIL", "OPEN_API"} <= _values(meta["sources"])
            assert {"APPEARANCE", "DIMENSION", "FUNCTION"} <= _values(meta["categories"])
            assert _values(meta["severities"]) == {"L1", "L2", "L3"}
            assert {"RETURN", "EXCHANGE", "REPAIR", "REPLENISH", "ONSITE",
                    "CLAIM"} <= _values(meta["orderTypes"])
            assert {"FREIGHT", "REWORK"} <= _values(meta["costTypes"])
            assert meta["responseHours"] == {"L1": 2, "L2": 8, "L3": 24}
            assert meta["closeRequiresImprovement"] in (True, False)

            await api.fail("POST", "/api/v1/after-sales/complaints",
                           json={"customerName": "无联系方式", "description": "坏了"},
                           code=MISSING_PARAM)
            await api.fail("POST", "/api/v1/after-sales/complaints",
                           json={"contact": "王", "description": "坏了"},
                           code=MISSING_PARAM)
            await api.fail("POST", "/api/v1/after-sales/complaints",
                           json={"customerName": "X", "contact": "Y"},
                           code=MISSING_PARAM)
            await api.fail("POST", "/api/v1/after-sales/complaints",
                           json={"customerName": "X", "contact": "Y",
                                 "description": "坏", "category": "NOPE"},
                           code=ENUM_INVALID)

            l1 = await _complaint(api, severity="L1", reportedAt="2026-03-01T09:00:00")
            l3 = await _complaint(api, severity="L3", reportedAt="2026-03-01T09:00:00")
            assert l1["complaintNo"].startswith("CP")
            assert l1["status"] == "NEW"
            assert l1["statusLabel"] == "待受理"
            assert l1["responseDueAt"].startswith("2026-03-01T11:00:00")  # L1 = 2h
            assert l3["responseDueAt"].startswith("2026-03-02T09:00:00")  # L3 = 24h
            assert l1["visitDueAt"][:10] > "2026-03-01"
            assert l1["slaState"]["hours"] == 2

    run(_case())


def test_after_sales_classify_dedupe_repeat():
    """AS-003/AS-005/AS-021：关键词自动分类、同批次查重、重复问题标记。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            first = await _complaint(api, category=None, severity=None,
                                     description="尺寸超差，装不上")
            assert first["category"] == "DIMENSION"
            assert first["severity"] in {"L1", "L2", "L3"}
            assert any(str(tag).startswith("分类:") for tag in
                       first["aiSuggestion"]["tags"])

            customer = await f.make_customer(api)
            product = await f.make_product(api)
            batch = uniq("B")
            base = await _complaint(api, customerId=customer["id"],
                                    customerName=customer["name"],
                                    productId=product["id"],
                                    batchNo=batch, category="DIMENSION")
            assert base["repeatFlag"] is False
            second = await _complaint(api, customerId=customer["id"],
                                      customerName=customer["name"],
                                      productId=product["id"],
                                      batchNo=batch, category="DIMENSION")
            assert second["aiSuggestion"]["duplicates"], "同客户同批次应提示重单"
            assert second["repeatFlag"] is True
            assert second["repeatOfId"] == base["id"]

    run(_case())


def test_after_sales_lifecycle_and_close_guards():
    """AS-005~010：受理→分析→处理→响应→关闭；回访与改进验证是关闭前置。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            row = await _complaint(api)
            cid = row["id"]
            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                           json={}, code=INVALID_STATE)

            detail = await _advance(api, cid, "ACCEPT", "ANALYZE", "PROCESS", "RESPOND")
            assert detail["status"] == "PENDING_CUSTOMER"
            assert detail["acceptedAt"] and detail["respondedAt"]
            assert detail["respondedFlag"] is True
            assert detail["slaState"]["responded"] is True
            actions = [item["action"] for item in detail["actions"]]
            assert actions[0] == "CREATE" and "ACCEPT" in actions and "RESPOND" in actions

            # 关闭前置 1：未回访 → 40001
            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                           json={}, code=VALIDATION)
            await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/visit",
                         json={"satisfaction": 4, "visitNote": "客户认可"})

            closed = await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                                  json={})
            assert closed["status"] == "CLOSED"
            assert closed["closedAt"]
            assert closed["satisfaction"] == 4

            # 已关闭可重开
            reopened = await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/REOPEN",
                                    json={"note": "客户再反馈"})
            assert reopened["status"] == "PROCESSING"

    run(_case())


def test_after_sales_improvement_guard_and_verify():
    """AS-018/AS-019：改进措施 PENDING→DOING→DONE→VERIFIED，未验证不能关闭。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            row = await _complaint(api)
            cid = row["id"]
            await _advance(api, cid, "ACCEPT", "ANALYZE", "PROCESS", "RESPOND")

            await api.fail("POST",
                           f"/api/v1/after-sales/complaints/{cid}/improvements",
                           json={}, code=MISSING_PARAM)
            item = await api.ok("POST",
                                f"/api/v1/after-sales/complaints/{cid}/improvements",
                                json={"content": "更换刀具", "deptName": "生产部",
                                      "dueDate": "2026-06-30"})
            assert item["status"] == "PENDING"
            await api.fail("POST", f"/api/v1/after-sales/improvements/{item['id']}/verify",
                           json={"passed": True}, code=INVALID_STATE)
            doing = await api.ok("PUT", f"/api/v1/after-sales/improvements/{item['id']}",
                                 json={"status": "DOING"})
            assert doing["status"] == "DOING"
            done = await api.ok("PUT", f"/api/v1/after-sales/improvements/{item['id']}",
                                json={"status": "DONE"})
            assert done["status"] == "DONE"

            await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/visit",
                         json={"satisfaction": 5})
            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                           json={}, code=RULE_VIOLATION)

            verified = await api.ok("POST",
                                    f"/api/v1/after-sales/improvements/{item['id']}/verify",
                                    json={"passed": True, "verifyNote": "连续 3 批无异常"})
            assert verified["status"] == "VERIFIED"
            assert verified["verifiedAt"]
            closed = await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                                  json={})
            assert closed["status"] == "CLOSED"
            assert closed["improvements"][0]["status"] == "VERIFIED"

    run(_case())


def test_after_sales_escalate_and_scan():
    """AS-010：手动升级置高优先级；超时扫描批量升级且跳过已升级。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            row = await _complaint(api, severity="L2")
            cid = row["id"]
            escalated = await api.ok("POST",
                                     f"/api/v1/after-sales/complaints/{cid}/escalate",
                                     json={"note": "客户催办"})
            assert escalated["escalated"] is True
            assert escalated["priority"] == "HIGH"
            assert escalated["escalatedAt"]
            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/escalate",
                           json={}, code=INVALID_STATE)

            # 历史客诉（超出 SLA 未响应）应被扫描升级
            stale = await _complaint(api, severity="L1",
                                     reportedAt="2026-01-05T09:00:00")
            original = settings.andon_auto_escalate
            settings.andon_auto_escalate = False
            try:
                skipped = await api.ok("POST", "/api/v1/after-sales/escalate-scan", json={})
                assert skipped["scanned"] == 0
                assert skipped["escalated"] == []
            finally:
                settings.andon_auto_escalate = original

            settings.andon_auto_escalate = True
            try:
                scanned = await api.ok("POST", "/api/v1/after-sales/escalate-scan", json={})
                assert scanned["scanned"] >= 1
                ids = {item["id"] for item in scanned["escalated"]}
                assert stale["id"] in ids
                assert cid not in ids, "已升级的客诉不重复升级"
                again = await api.ok("POST", "/api/v1/after-sales/escalate-scan", json={})
                assert stale["id"] not in {item["id"] for item in again["escalated"]}
            finally:
                settings.andon_auto_escalate = original

    run(_case())


def test_after_sales_merge_and_history():
    """AS-022：重复客诉合并到主单，并保留双向履历。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = "合并-" + uniq("C")
            main = await _complaint(api, customerName=customer, description="主导问题")
            dup = await _complaint(api, customerName=customer, description="重复反馈")
            merged = await api.ok("POST",
                                  f"/api/v1/after-sales/complaints/{dup['id']}/merge",
                                  json={"targetId": main["id"], "note": "同一客户重复"})
            assert merged["id"] == main["id"]
            assert merged["mergedIntoId"] is None

            dup_detail = await api.ok("GET",
                                      f"/api/v1/after-sales/complaints/{dup['id']}")
            assert dup_detail["mergedIntoId"] == main["id"]
            assert dup_detail["status"] == "CANCELLED"

            await api.fail("POST", f"/api/v1/after-sales/complaints/{main['id']}/merge",
                           json={"targetId": dup["id"]}, code=INVALID_STATE)

    run(_case())


def test_after_sales_orders_and_return_document():
    """AS-011~016：售后工单六类型、状态机、退货单联动（草稿）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await f.make_customer(api)
            product = await f.make_product(api)
            row = await _complaint(api, customerId=customer["id"],
                                   customerName=customer["name"])
            await api.fail("POST", "/api/v1/after-sales/orders",
                           json={"type": "NOPE", "reason": "x",
                                 "customerName": customer["name"]}, code=ENUM_INVALID)
            await api.fail("POST", "/api/v1/after-sales/orders",
                           json={"type": "RETURN", "customerName": customer["name"]},
                           code=MISSING_PARAM)

            order = await api.ok("POST", "/api/v1/after-sales/orders",
                                 json={"orderType": "RETURN", "reason": "成品开裂",
                                       "qty": 2, "complaintId": row["id"],
                                       "customerId": customer["id"],
                                       "productId": product["id"]})
            assert order["asoNo"].startswith("AS")
            assert order["status"] == "DRAFT"
            assert order["typeLabel"] == "退货"
            assert order["complaintId"] == row["id"]

            await api.fail("POST", f"/api/v1/after-sales/orders/{order['id']}/APPROVE",
                           json={}, code=INVALID_STATE)
            await api.ok("POST", f"/api/v1/after-sales/orders/{order['id']}/SUBMIT", json={})
            await api.ok("POST", f"/api/v1/after-sales/orders/{order['id']}/APPROVE", json={})
            await api.ok("POST", f"/api/v1/after-sales/orders/{order['id']}/START", json={})
            completed = await api.ok(
                "POST", f"/api/v1/after-sales/orders/{order['id']}/COMPLETE",
                json={"createDocument": True})
            assert completed["status"] == "COMPLETED"
            assert completed["finishedAt"]
            assert completed["linkType"] == "SALES_RETURN"
            assert completed["linkNo"]
            closed = await api.ok("POST", f"/api/v1/after-sales/orders/{order['id']}/CLOSE",
                                  json={})
            assert closed["status"] == "CLOSED"

            page = await api.ok("GET", "/api/v1/after-sales/orders",
                                params={"page": 1, "pageSize": 10, "type": "RETURN"})
            assert page["total"] >= 1
            assert all(item["type"] == "RETURN" for item in page["list"])

    run(_case())


def test_after_sales_costs_and_stats():
    """AS-013/AS-023：费用登记回写成本、统计与客诉率口径。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            row = await _complaint(api, qty=4)
            cid = row["id"]
            await api.fail("POST", "/api/v1/after-sales/costs",
                           json={"complaintId": cid, "costType": "NOPE",
                                 "amount": 1}, code=ENUM_INVALID)
            await api.fail("POST", "/api/v1/after-sales/costs",
                           json={"costType": "REWORK", "amount": 1},
                           code=MISSING_PARAM)
            cost1 = await api.ok("POST", "/api/v1/after-sales/costs",
                                 json={"complaintId": cid, "costType": "REWORK",
                                       "amount": 120.5, "bearer": "COMPANY"})
            assert cost1["amount"] == "120.50"
            cost2 = await api.ok("POST", "/api/v1/after-sales/costs",
                                 json={"complaintId": cid, "costType": "FREIGHT",
                                       "amount": 30, "bearer": "COMPANY"})
            detail = await api.ok("GET", f"/api/v1/after-sales/complaints/{cid}")
            assert float(detail["costTotal"]) == 150.5
            assert detail["costSummary"]["total"] == 150.5
            assert detail["costSummary"]["byType"]["REWORK"] == 120.5
            assert detail["costSummary"]["byBearer"]["COMPANY"] == 150.5

            updated = await api.ok("PUT", f"/api/v1/after-sales/costs/{cost2['id']}",
                                   json={"amount": 40})
            assert updated["amount"] == "40.00"
            detail = await api.ok("GET", f"/api/v1/after-sales/complaints/{cid}")
            assert float(detail["costTotal"]) == 160.5
            await api.ok("DELETE", f"/api/v1/after-sales/costs/{cost2['id']}")
            detail = await api.ok("GET", f"/api/v1/after-sales/complaints/{cid}")
            assert float(detail["costTotal"]) == 120.5

            stats = await api.ok("GET", "/api/v1/after-sales/stats")
            assert stats["total"] >= 1
            assert "byStatus" in stats and "byCategory" in stats
            assert stats["avgResponseMinutes"] is None or stats["avgResponseMinutes"] >= 0
            rate = await api.ok("GET", "/api/v1/after-sales/rate")
            assert set(rate) >= {"complaintCount", "ratePer10k", "topCustomers"}

    run(_case())


def test_after_sales_knowledge_and_ai():
    """AS-017/AS-020/AS-023：知识库召回、AI 归因、追溯与影响面。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            topic = "裂纹" + uniq("")
            item = await api.ok("POST", "/api/v1/after-sales/knowledge",
                                json={"title": f"{topic}处理方案",
                                      "category": "APPEARANCE", "symptom": topic,
                                      "cause": "注塑压力过高", "solution": "降低压力",
                                      "keywords": f"{topic},裂纹"})
            assert item["id"]
            await api.fail("POST", "/api/v1/after-sales/knowledge", json={},
                           code=MISSING_PARAM)
            hit = await api.ok("GET", "/api/v1/after-sales/knowledge/suggest",
                               params={"text": topic})
            assert hit["list"], "知识库应按症状词召回"
            assert hit["list"][0]["id"] == item["id"]
            assert hit["list"][0]["hitCount"] >= 1

            row = await _complaint(api, description=f"{topic} 3 件",
                                   batchNo=uniq("B"))
            ai = await api.ok("GET",
                              f"/api/v1/after-sales/complaints/{row['id']}/ai-suggest")
            assert "keywords" in ai
            assert "actions" in ai
            assert ai["confidence"] > 0
            assert any(entry["id"] == item["id"] for entry in ai["knowledge"])

            plain = await _complaint(api)
            await api.fail("GET",
                           f"/api/v1/after-sales/complaints/{plain['id']}/trace",
                           code=MISSING_PARAM)
            trace = await api.ok("GET",
                                 f"/api/v1/after-sales/complaints/{row['id']}/trace",
                                 params={"code": "NO-SUCH-BATCH"})
            assert trace["code"] == "NO-SUCH-BATCH"
            impact = await api.ok("GET",
                                  f"/api/v1/after-sales/complaints/{row['id']}/impact")
            assert "shipments" in impact
            assert impact["totalQty"] >= 0
            assert impact["batchNo"] == row["batchNo"]

    run(_case())


def test_after_sales_permissions():
    """售后权限：仅查看岗位不能建单；关闭动作要求 after_sales:close。"""

    async def _case():
        async with make_client() as client:
            keeper = await api_by_role(client, "R4")
            await keeper.fail("POST", "/api/v1/after-sales/complaints",
                              json={"customerName": "X", "contact": "Y",
                                    "description": "坏了"}, code=FORBIDDEN)
            await keeper.ok("GET", "/api/v1/after-sales/meta")

            admin = await api_by_role(client, "R1")
            row = await _complaint(admin)
            qc = await api_by_role(client, "R5")
            await _advance(qc, row["id"], "ACCEPT", "ANALYZE", "PROCESS", "RESPOND")
            await qc.ok("POST", f"/api/v1/after-sales/complaints/{row['id']}/visit",
                        json={"satisfaction": 5})
            await qc.ok("POST", f"/api/v1/after-sales/complaints/{row['id']}/CLOSE",
                        json={})

    run(_case())


# ===================================================================== AI-011
# ~022 语音报工
def test_voice_parse_slots_and_chinese_numbers():
    """AI-011~014：中文数字归一、四槽位抽取、缺省补全与置信度。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            admin = await api_by_role(client, "R1")
            reporter_id = f.seed_id("employee")
            meta = await api.ok("GET", "/api/v1/voice/meta")
            assert set(meta["statusLabels"]) >= {"PARSED", "NEED_INFO", "CONFIRMED"}
            assert meta["slots"]

            order, task = await f.make_running_task(admin, plan_qty=120,
                                                    assignee_id=reporter_id)
            parsed = await _report(api, reporter_id, taskId=task["id"],
                                   text="三号工序整了一百二十件")
            assert parsed["slots"]["goodQty"] == 120
            assert "完成" in parsed["normalizedText"]
            assert parsed["status"] == "PARSED"
            assert parsed["confidence"] > 0.6
            assert parsed["wo"]["id"] == order["id"]
            assert parsed["task"]["taskId"] == task["id"]
            assert parsed["task"]["remainingQty"] >= 0

            _, idle = await f.make_running_task(admin, plan_qty=60,
                                                assignee_id=reporter_id)
            filled = await _report(api, reporter_id, taskId=idle["id"], text="做完了")
            assert "goodQty" in filled["filled"], "缺省应回填剩余量"
            assert filled["slots"]["goodQty"] == 60
            assert filled["slots"]["defectQty"] == 0
            assert "defectQty" in filled["filled"]

    run(_case())


def test_voice_clarify_and_degrade():
    """AI-015/AI-020/AI-021：多义澄清列出候选；识别失败降级扫码。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            admin = await api_by_role(client, "R1")
            reporter_id = f.seed_id("employee")
            first, _ = await f.make_running_task(admin, plan_qty=10,
                                                 assignee_id=reporter_id)
            second, _ = await f.make_running_task(admin, plan_qty=10,
                                                  assignee_id=reporter_id)

            ambiguous = await _report(api, reporter_id, text="做完了")
            assert ambiguous["status"] == "NEED_INFO"
            question = ambiguous["questions"][0]
            assert question["field"] in {"woId", "taskId"}
            assert question["options"], "澄清应给出候选"
            answers: dict[str, int] = {}
            resolved = None
            for _ in range(3):
                if question["field"] == "taskId":
                    answers["taskId"] = int(question["options"][0]["taskId"])
                else:
                    answers["woId"] = int(question["options"][0]["id"])
                step = await _report(api, reporter_id, text="做了五件", **answers)
                if step["status"] == "PARSED":
                    resolved = step
                    break
                assert step["status"] == "NEED_INFO"
                question = step["questions"][0]
            assert resolved is not None
            assert resolved["slots"]["goodQty"] == 5

            empty = await _report(api, reporter_id, text="")
            assert empty["status"] == "FAILED"
            assert empty["degraded"] is True
            assert empty["fallback"] == "SCAN"
            assert empty["questions"][0]["field"] == "scanCode"

            scanned = await _report(api, reporter_id, text="",
                                    scanCode="NO-SUCH-QR")
            assert scanned["status"] == "FAILED"

    run(_case())


def test_voice_confirm_creates_report():
    """AI-016/AI-022：确认生成正式报工、防误报、代理报工标记、不可重复确认。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            admin = await api_by_role(client, "R1")
            reporter_id = f.seed_id("employee")
            _, task = await f.make_running_task(admin, plan_qty=50,
                                               assignee_id=reporter_id)

            pending = await _report(api, reporter_id, taskId=task["id"],
                                    text="打磨做了十件")
            assert pending["status"] == "PARSED"
            confirmed = await api.ok(
                "POST", f"/api/v1/voice/logs/{pending['logId']}/confirm",
                json={"sopAcknowledged": True})
            assert confirmed["status"] == "CONFIRMED"
            assert confirmed["reportId"]
            assert float(confirmed["report"]["goodQty"]) == 10
            assert confirmed["report"]["reportNo"].startswith("RP")

            again = await api.fail(
                "POST", f"/api/v1/voice/logs/{pending['logId']}/confirm",
                json={}, code=INVALID_STATE)
            assert again["data"]["detail"]["reportId"] == confirmed["reportId"]
            await api.fail("POST",
                           f"/api/v1/voice/logs/{pending['logId']}/cancel",
                           json={}, code=INVALID_STATE)

            # 超过剩余量 1.5 倍 → 需复核；force 跳过
            over = await _report(api, reporter_id, taskId=task["id"],
                                 text="打磨做了一千件")
            assert over["warnings"], "超量应给出复核提示"
            await api.fail("POST", f"/api/v1/voice/logs/{over['logId']}/confirm",
                           json={}, code=RULE_VIOLATION)
            forced = await api.ok("POST", f"/api/v1/voice/logs/{over['logId']}/confirm",
                                  json={"force": True, "sopAcknowledged": True})
            assert forced["status"] == "CONFIRMED"

            loose = await _report(api, reporter_id, taskId=task["id"],
                                  text="打磨做了两件")
            cancelled = await api.ok("POST",
                                     f"/api/v1/voice/logs/{loose['logId']}/cancel",
                                     json={"note": "误报"})
            assert cancelled["status"] == "CANCELLED"

    run(_case())


def test_voice_defect_items_and_stats_config():
    """AI-017/AI-019：不良现象命中主数据；统计口径与语音配置读写。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await f.make_running_task(api, plan_qty=300)
            reporter_id = f.seed_id("employee")
            parsed = await _report(api, reporter_id, taskId=task["id"],
                                   text="打磨做了十件，外观划伤报废两件")
            assert parsed["slots"]["defectQty"] == 2
            payload = {"sopAcknowledged": True}
            if parsed["status"] == "NEED_INFO":
                fields = {q["field"] for q in parsed["questions"]}
                assert "defectItems" in fields
                defect_q = next(q for q in parsed["questions"]
                                if q["field"] == "defectItems")
                assert defect_q["options"], "应给出不良项候选"
                payload["defectItemId"] = defect_q["options"][0]["defectItemId"]
            ok = await api.ok("POST", f"/api/v1/voice/logs/{parsed['logId']}/confirm",
                              json=payload)
            assert ok["status"] == "CONFIRMED"
            assert float(ok["report"]["defectQty"]) == 2

            stats = await api.ok("GET", "/api/v1/voice/stats")
            assert stats["total"] >= 1
            assert stats["reportCount"] >= 1
            assert 0 <= stats["confirmRate"] <= 1
            assert "byStatus" in stats

            config = await api.ok("GET", "/api/v1/voice/config")
            assert {"enabled", "asrProvider", "confirmRequired", "maxRounds",
                    "overQtyRatio"} <= set(config)
            saved = await api.ok("PUT", "/api/v1/voice/config",
                                 json={"confirmRequired": False, "maxRounds": 3,
                                       "overQtyRatio": 2})
            assert saved["confirmRequired"] is False
            assert saved["maxRounds"] == 3
            assert saved["overQtyRatio"] == 2
            reread = await api.ok("GET", "/api/v1/voice/config")
            assert reread["maxRounds"] == 3
            await api.ok("PUT", "/api/v1/voice/config",
                         json={"confirmRequired": True, "maxRounds": 2,
                               "overQtyRatio": 1.5})

            page = await api.ok("GET", "/api/v1/voice/logs",
                                params={"page": 1, "pageSize": 5})
            assert page["total"] >= 1
            assert page["list"][0]["statusLabel"]

    run(_case())


def test_voice_permissions():
    """语音权限：无岗位权限不能访问；班组长可报工但改不了配置。"""

    async def _case():
        async with make_client() as client:
            finance = await api_by_role(client, "R6")
            await finance.fail("GET", "/api/v1/voice/meta", code=FORBIDDEN)
            await finance.fail("POST", "/api/v1/voice/parse",
                               json={"text": "做完了"}, code=FORBIDDEN)
            await finance.fail("PUT", "/api/v1/voice/config",
                               json={"maxRounds": 2}, code=FORBIDDEN)

            worker = await api_by_role(client, "R3")
            await worker.ok("GET", "/api/v1/voice/meta")
            await worker.fail("PUT", "/api/v1/voice/config",
                              json={"maxRounds": 2}, code=FORBIDDEN)

    run(_case())


def test_after_sales_rate_window():
    """AS-023：客诉率按时间窗口聚合，Top 客户排行可用。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            today = dt.date.today()
            start = (today - dt.timedelta(days=6)).isoformat()
            rate = await api.ok("GET", "/api/v1/after-sales/rate",
                                params={"startDate": start, "endDate": today.isoformat()})
            assert rate["from"] == start
            assert rate["to"] == today.isoformat()
            assert isinstance(rate["topCustomers"], list)
            assert isinstance(rate["topProducts"], list)
            assert rate["ratePer10k"] >= 0

    run(_case())
