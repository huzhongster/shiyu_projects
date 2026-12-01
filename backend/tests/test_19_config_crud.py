"""自定义配置引擎：字段、布局、校验规则、打印模板、事件、视图、筛选方案、
移动端卡片、编码规则。"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract


def test_custom_field_crud_and_active_list(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = f.uniq("attr")
            created = await api.ok("POST", "/api/v1/config/custom-fields", json={
                "entity": "work_order", "fieldKey": key, "label": "客户批次号",
                "fieldType": "TEXT", "required": True, "sortNo": 5,
                "options": [{"value": "A", "label": "A"}],
            })
            assert created["entity"] == "work_order"
            assert created["required"] in (1, True)

            # 同对象下重复 fieldKey → 40016
            await api.fail("POST", "/api/v1/config/custom-fields", code=40016, json={
                "entity": "work_order", "fieldKey": key, "label": "重复",
            })
            await api.fail("POST", "/api/v1/config/custom-fields", code=40001, json={
                "entity": "work_order",
            })

            updated = await api.ok(
                "PUT", f"/api/v1/config/custom-fields/{created['id']}",
                json={"label": "客户批次", "enabled": False, "sortNo": 9},
            )
            assert updated["label"] == "客户批次"
            assert updated["enabled"] in (0, False)

            active = await api.ok(
                "GET", "/api/v1/config/custom-fields/active",
                params={"entity": "work_order"},
            )
            assert all(row["enabled"] in (1, True) for row in active)

            listed = await api.ok("GET", "/api/v1/config/custom-fields",
                                  params={"entity": "work_order"})
            assert "list" in listed
            await api.ok("DELETE", f"/api/v1/config/custom-fields/{created['id']}")
            await api.fail("PUT", f"/api/v1/config/custom-fields/{created['id']}",
                           code=40401, json={"label": "不存在"})

    run(scenario())


def test_custom_field_batch_delete(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ids = []
            for index in range(3):
                row = await api.ok("POST", "/api/v1/config/custom-fields", json={
                    "entity": "product", "fieldKey": f.uniq(f"k{index}"),
                    "label": f"字段{index}",
                })
                ids.append(row["id"])
            result = await api.ok(
                "POST", "/api/v1/config/custom-fields/batch-delete",
                json={"ids": ids},
            )
            assert sorted(result["success"]) == sorted(ids)

    run(scenario())


def test_form_layout_save_and_default(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            first = await api.ok("POST", "/api/v1/config/layouts", json={
                "entity": "work_order", "name": "默认布局",
                "layout": [{"field": "woNo", "span": 12}], "isDefault": True,
            })
            second = await api.ok("POST", "/api/v1/config/layouts", json={
                "entity": "work_order", "name": "新版布局",
                "layout": [{"field": "productName"}], "isDefault": True,
            })
            layouts = await api.ok("GET", "/api/v1/config/layouts",
                                   params={"entity": "work_order"})
            default_ids = [row["id"] for row in layouts if row["isDefault"]]
            assert default_ids == [second["id"]]
            await api.ok("DELETE", f"/api/v1/config/layouts/{first['id']}")
            await api.fail("DELETE", f"/api/v1/config/layouts/{first['id']}",
                           code=40401)

    run(scenario())


def test_validate_rule_crud(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            rule = await api.ok("POST", "/api/v1/config/validate-rules", json={
                "entity": "work_order", "code": f.uniq("VR"),
                "name": "计划量必须大于 0", "expression": "planQty > 0",
                "message": "计划量非法", "enabled": True, "level": "ERROR",
            })
            updated = await api.ok(
                "PUT", f"/api/v1/config/validate-rules/{rule['id']}",
                json={"message": "计划量必须为正", "enabled": False},
            )
            assert updated["enabled"] in (0, False)
            listed = await api.ok("GET", "/api/v1/config/validate-rules",
                                  params={"entity": "work_order"})
            assert "list" in listed
            await api.ok("DELETE", f"/api/v1/config/validate-rules/{rule['id']}")
            await api.fail("POST", "/api/v1/config/validate-rules", code=40001,
                           json={"entity": "work_order"})

    run(scenario())


def test_print_template_crud(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            code = f.uniq("PT")
            template = await api.ok("POST", "/api/v1/config/print-templates", json={
                "code": code, "name": "工单打印", "entity": "work_order",
                "content": "<h1>{{woNo}}</h1>", "paper": "A4",
            })
            detail = await api.ok(
                "GET", f"/api/v1/config/print-templates/{template['id']}"
            )
            assert detail["code"] == code
            listed = await api.ok("GET", "/api/v1/config/print-templates",
                                  params={"page": 1, "pageSize": 10})
            assert "list" in listed
            await api.ok("DELETE", f"/api/v1/config/print-templates/{template['id']}")
            await api.fail("GET", f"/api/v1/config/print-templates/{template['id']}",
                           code=40401)

    run(scenario())


def test_custom_event_and_logs(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            event = await api.ok("POST", "/api/v1/config/custom-events", json={
                "code": f.uniq("EV"), "name": "工单开工通知",
                "event": "work_order.start", "action": "NOTIFY",
                "config": {"channel": "WEBHOOK"},
            })
            listed = await api.ok("GET", "/api/v1/config/custom-events")
            assert "list" in listed
            logs = await api.ok("GET", "/api/v1/config/custom-events/logs")
            assert "list" in logs
            await api.ok("DELETE", f"/api/v1/config/custom-events/{event['id']}")

    run(scenario())


def test_grid_views_and_filter_schemes(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            view = await api.ok("POST", "/api/v1/config/views", json={
                "entity": "work_order", "name": "我的待办",
                "columns": ["woNo", "productName"], "isDefault": True,
            })
            views = await api.ok("GET", "/api/v1/config/views",
                                 params={"entity": "work_order"})
            assert any(row["id"] == view["id"] for row in views)
            await api.ok("DELETE", f"/api/v1/config/views/{view['id']}")

            scheme = await api.ok("POST", "/api/v1/config/filter-schemes", json={
                "entity": "work_order", "name": "今日到期",
                "filters": [{"field": "planEndAt", "op": "today"}],
            })
            schemes = await api.ok("GET", "/api/v1/config/filter-schemes",
                                   params={"entity": "work_order"})
            assert any(row["id"] == scheme["id"] for row in schemes)
            await api.ok("DELETE",
                         f"/api/v1/config/filter-schemes/{scheme['id']}")

    run(scenario())


def test_mobile_cards_and_number_rules(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.ok("POST", "/api/v1/config/mobile-cards", json={
                "entity": "work_order", "cards": [{"field": "woNo", "order": 1}],
            })
            cards = await api.ok("GET", "/api/v1/config/mobile-cards",
                                  params={"entity": "work_order"})
            assert isinstance(cards, list)

            rules = await api.ok("GET", "/api/v1/config/number-rules")
            assert isinstance(rules, list) and rules
            rule = rules[0]
            updated = await api.ok("POST", "/api/v1/config/number-rules", json={
                "ruleKey": rule["ruleKey"], "prefix": "T",
                "datePattern": "yyyyMMdd", "serialLength": 3,
            })
            assert updated["prefix"] == "T"
            preview = await api.ok(
                "GET", "/api/v1/config/number-rules/preview",
                params={"ruleKey": rule["ruleKey"]},
            )
            assert isinstance(preview, str) and preview.startswith("T")

    run(scenario())


def test_number_rule_unknown_preview(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            preview = await api.ok(
                "GET", "/api/v1/config/number-rules/preview",
                params={"ruleKey": "__nope__"},
            )
            assert preview

    run(scenario())
