"""自定义字段引擎（F-PLT-009）：元数据契约、定义加固、值与投影双写。

覆盖存储方案 B 的三条主线：

1. **元数据**：``GET /meta/{entity}`` 一次给前端「系统字段 + 自定义字段 + 布局 + 权限」；
2. **定义加固**：实体白名单、字段类型白名单、``field_key`` 规整、软删复活；
3. **值与投影**：``custom_field_value`` 是真相源，主表 ``cf_ext`` 是加速投影，
   两者必须一致；未提交 ``customFields`` 时不得覆盖既有值。
"""

from __future__ import annotations

import json
import uuid

import pytest

from tests import factories as f
from tests.conftest import api_by_role, api_second_tenant, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract


def field_key(prefix: str = "attr") -> str:
    """生成合法且唯一的 ``field_key``（全小写，避免被规整逻辑改写）。"""
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


async def make_field(api, **payload) -> dict:
    payload.setdefault("entity", "work_order")
    payload.setdefault("fieldType", "TEXT")
    return await api.ok("POST", "/api/v1/config/custom-fields", json=payload)


def _cf_value_rows(entity: str, biz_id: int) -> list[dict]:
    return tdb.fetch_all(
        "SELECT field_key, value_text, value_num, is_deleted FROM custom_field_value "
        "WHERE entity = ? AND biz_id = ? ORDER BY id",
        (entity, biz_id),
    )


def _projection(table: str, row_id: int) -> dict | None:
    raw = tdb.scalar(f"SELECT cf_ext FROM {table} WHERE id = ?", (row_id,))
    return json.loads(raw) if raw else None


# ---------------------------------------------------------------- 元数据契约
def test_meta_entities_and_entity_contract(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            listed = await api.ok("GET", "/api/v1/meta/entities")
            codes = {row["entity"] for row in listed["list"]}
            assert {"work_order", "product", "customer", "sys_user"} <= codes
            assert all(row["fields"] for row in listed["list"])

            meta = await api.ok("GET", "/api/v1/meta/work_order")
            assert meta["entity"] == "work_order"
            assert meta["keyColumn"] == "id"
            keys = {field["key"] for field in meta["fields"]}
            assert {"woNo", "planQty", "status", "id"} <= keys
            # 投影列属于实现细节，不得暴露给前端
            assert "cfExt" not in keys and "cf_ext" not in keys

            wo_no = next(field for field in meta["fields"] if field["key"] == "woNo")
            assert wo_no["source"] == "system" and wo_no["type"] == "TEXT"
            ident = next(field for field in meta["fields"] if field["key"] == "id")
            assert ident["readOnly"] is True
            plan_qty = next(field for field in meta["fields"] if field["key"] == "planQty")
            assert plan_qty["type"] in ("NUMBER", "MONEY")

            assert isinstance(meta["customFieldKeys"], list)
            assert isinstance(meta["groups"], list)
            assert meta["version"]

            # 未注册的业务对象 → 40401
            await api.fail("GET", "/api/v1/meta/not_an_entity", code=40401)

    run(scenario())


def test_meta_includes_custom_fields(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = field_key("attr_meta")
            created = await make_field(
                api, fieldKey=key, label="终端类型", fieldType="SELECT",
                required=True, sortNo=7,
                options=[{"value": "SMT", "label": "贴片"}],
            )
            try:
                meta = await api.ok("GET", "/api/v1/meta/work_order")
                custom = next(f for f in meta["fields"] if f.get("fieldKey") == key)
                assert custom["source"] == "custom"
                assert custom["type"] == "SELECT"
                assert custom["required"] is True
                assert custom["sortNo"] == 7
                assert custom["options"] == [{"value": "SMT", "label": "贴片"}]
                assert custom["layer"] in ("HOT", "WARM", "COLD")
                # 自定义字段永远排在系统字段之后
                order = [field["source"] for field in meta["fields"]]
                assert order.index("custom") > 0
            finally:
                # 必填字段会拦住后续用例的建单，必须清理干净
                await api.ok("DELETE", f"/api/v1/config/custom-fields/{created['id']}")

    run(scenario())


# ---------------------------------------------------------------- 定义加固
def test_field_definition_hardening_and_revive(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            # 中文标签 + 不传 fieldKey → 自动生成合法标识
            auto = await make_field(api, label="终端类型")
            assert auto["fieldKey"].startswith("f_")
            assert auto["entity"] == "work_order"

            # 驼峰/空格 fieldKey → 规整为下划线小写
            assert (await make_field(
                api, fieldKey="Terminal Type", label="终端类型", fieldType="text",
            ))["fieldKey"] == "terminal_type"

            await api.fail("POST", "/api/v1/config/custom-fields", code=40016, json={
                "entity": "work_order", "fieldKey": "terminal_type", "label": "重复",
            })
            await api.fail("POST", "/api/v1/config/custom-fields", code=40001, json={
                "entity": "not_an_entity", "label": "幽灵字段",
            })
            await api.fail("POST", "/api/v1/config/custom-fields", code=40001, json={
                "entity": "work_order", "fieldKey": "bad_type", "label": "坏类型",
                "fieldType": "GEO",
            })

            # 删除后再用同一标识新建 → 复活原行而不是撞唯一键
            field_id = auto["id"]
            await api.ok("DELETE", f"/api/v1/config/custom-fields/{field_id}")
            revived = await make_field(api, fieldKey=auto["fieldKey"], label="终端型号")
            assert revived["id"] == field_id
            assert revived["label"] == "终端型号"
            rows = tdb.fetch_all(
                "SELECT id, is_deleted FROM custom_field WHERE entity = 'work_order' "
                "AND field_key = ?", (auto["fieldKey"],),
            )
            assert len(rows) == 1 and int(rows[0]["is_deleted"]) == 0

    run(scenario())


# ---------------------------------------------------------------- 值与投影
def test_work_order_custom_fields_roundtrip(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            text_key = field_key("attr_text")
            num_key = field_key("attr_num")
            await make_field(api, fieldKey=text_key, label="终端型号", fieldType="TEXT")
            await make_field(api, fieldKey=num_key, label="老化时长", fieldType="NUMBER")

            created = await f.make_work_order(api, customFields={
                text_key: "SMT-A1", num_key: "12.5",
            })
            wo_id = int(created["id"])
            assert created["customFields"][text_key] == "SMT-A1"
            assert float(created["customFields"][num_key]) == 12.5

            # 明细回读
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert detail["customFields"][text_key] == "SMT-A1"

            # 列表回读（批量一次查询，不是 N+1）
            listed = await api.ok("GET", "/api/v1/work-orders", params={"pageSize": 50})
            row = next(item for item in listed["list"] if int(item["id"]) == wo_id)
            assert row["customFields"][text_key] == "SMT-A1"

            # EAV 是真相源
            stored = {item["field_key"]: item for item in _cf_value_rows("work_order", wo_id)}
            assert stored[text_key]["value_text"] == "SMT-A1"
            assert float(stored[num_key]["value_num"]) == 12.5
            assert all(int(item["is_deleted"]) == 0 for item in stored.values())

            # cf_ext 投影覆盖全部有值字段
            assert _projection("work_order", wo_id) == {text_key: "SMT-A1", num_key: 12.5}

            # 不提交 customFields 的普通编辑不得覆盖既有值
            await api.ok("PUT", f"/api/v1/work-orders/{wo_id}", json={"remark": "改备注"})
            kept = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert kept["customFields"][text_key] == "SMT-A1"

            # 局部更新：只改一个字段，另一个保持不变
            await api.ok("PUT", f"/api/v1/work-orders/{wo_id}", json={
                "customFields": {text_key: "SMT-B2"},
            })
            partial = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert partial["customFields"][text_key] == "SMT-B2"
            assert float(partial["customFields"][num_key]) == 12.5

            # 提交 null 等价于清空该字段
            await api.ok("PUT", f"/api/v1/work-orders/{wo_id}", json={
                "customFields": {num_key: None},
            })
            cleared = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert num_key not in (cleared["customFields"] or {})
            assert _projection("work_order", wo_id) == {text_key: "SMT-B2"}

            # 未知字段标识 → 40001
            await api.fail("PUT", f"/api/v1/work-orders/{wo_id}", code=40001, json={
                "customFields": {field_key("ghost"): "x"},
            })

    run(scenario())


def test_select_and_bool_coercion(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            pick_key = field_key("attr_pick")
            flag_key = field_key("attr_flag")
            await make_field(api, fieldKey=pick_key, label="产线", fieldType="SELECT",
                             options=["A线", "B线"])
            await make_field(api, fieldKey=flag_key, label="是否返工", fieldType="BOOL")

            wo = await f.make_work_order(api, customFields={pick_key: "A线", flag_key: "是"})
            wo_id = int(wo["id"])
            assert wo["customFields"][pick_key] == "A线"
            assert wo["customFields"][flag_key] is True

            # SELECT 选项外的值必须被拒绝
            await api.fail("PUT", f"/api/v1/work-orders/{wo_id}", code=40001, json={
                "customFields": {pick_key: "C线"},
            })

    run(scenario())


def test_required_custom_field_blocks_missing_value(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = field_key("attr_req")
            field = await make_field(api, fieldKey=key, label="必须填", required=True)
            try:
                await api.fail("POST", "/api/v1/work-orders", code=40001, json={
                    "productId": f.seed_id("product", "P001"), "planQty": 5,
                    "customFields": {},
                })
                ok = await f.make_work_order(api, customFields={key: "已填"})
                assert ok["customFields"][key] == "已填"
            finally:
                await api.ok("DELETE", f"/api/v1/config/custom-fields/{field['id']}")

    run(scenario())


def test_empty_payload_clears_values(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = field_key("attr_clear")
            await make_field(api, fieldKey=key, label="可清空字段")

            wo = await f.make_work_order(api, customFields={key: "X"})
            wo_id = int(wo["id"])
            assert _projection("work_order", wo_id) == {key: "X"}

            # 空对象 = 显式清空（表单把最后一个字段也清掉后提交就是这种形态），
            # 不能当成「本次没提交」而放过。
            await api.ok("PUT", f"/api/v1/work-orders/{wo_id}", json={"customFields": {}})
            after = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert after["customFields"] == {}
            assert _projection("work_order", wo_id) is None
            rows = _cf_value_rows("work_order", wo_id)
            assert rows and all(int(row["is_deleted"]) == 1 for row in rows)

    run(scenario())


def test_deleting_field_purges_values_and_projection(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = field_key("attr_del")
            field = await make_field(api, fieldKey=key, label="即将删除")

            wo = await f.make_work_order(api, customFields={key: "Y"})
            wo_id = int(wo["id"])
            assert _projection("work_order", wo_id) == {key: "Y"}

            await api.ok("DELETE", f"/api/v1/config/custom-fields/{field['id']}")

            # 定义没了，值和投影都必须一起消失，否则前端会收到幽灵字段
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert key not in (detail["customFields"] or {})
            assert _projection("work_order", wo_id) is None
            rows = _cf_value_rows("work_order", wo_id)
            assert all(int(row["is_deleted"]) == 1 for row in rows)
            meta = await api.ok("GET", "/api/v1/meta/work_order")
            assert key not in meta["customFieldKeys"]

    run(scenario())


# ---------------------------------------------------------------- 多租户
def test_custom_fields_are_tenant_scoped(seeded, second_tenant):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = field_key("attr_scope")
            await make_field(api, fieldKey=key, label="租户隔离字段")
            created = await f.make_work_order(api, customFields={key: "A-O"})
            wo_id = int(created["id"])

            other = await api_second_tenant(client)
            meta = await other.ok("GET", "/api/v1/meta/work_order")
            assert key not in meta["customFieldKeys"]
            # 租户 B 也读不到 A 的工单
            await other.fail("GET", f"/api/v1/work-orders/{wo_id}", code=40401)

            rows = tdb.fetch_all(
                "SELECT tenant_id FROM custom_field WHERE field_key = ?", (key,)
            )
            assert rows and all(int(row["tenant_id"]) == 1 for row in rows)

    run(scenario())
