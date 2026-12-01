"""自定义字段检索（``cf.<field_key>``）：筛选算子 + 关键词命中「可搜索」字段。

这一层是 PRD「自定义字段可搜索」的最后一环：

* 列表接口支持 ``?cf.grade=B``、``?cf.duration.Min=10`` 这类筛选，
  算子写在字段标识后面（``Like`` / ``Not`` / ``In`` / ``Min`` / ``Max`` / ``Empty``）；
* ``keyword`` 除了走系统字段白名单，还要能命中标记为 ``searchable`` 的自定义字段值；
* 未声明 / 非法的字段标识按「未知筛选项一律忽略」的契约处理，**不能报错**——
  前端多传一个参数就把列表打挂，代价太大。
"""

from __future__ import annotations

import uuid

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract

WO_LIST = "/api/v1/work-orders"
CF_BASE = "/api/v1/config/custom-fields"


def uniq(prefix: str = "attr") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


async def make_field(api, *, key: str, label: str, field_type: str = "TEXT",
                     options: list[str] | None = None) -> dict:
    payload: dict = {
        "entity": "work_order",
        "fieldKey": key,
        "label": label,
        "fieldType": field_type,
    }
    if options is not None:
        payload["options"] = options
    return await api.ok("POST", CF_BASE, json=payload)


async def ids_of(api, params: dict) -> set[int]:
    data = await api.ok("GET", WO_LIST, params={"pageSize": 100, **params})
    return {int(row["id"]) for row in data["list"]}


# ---------------------------------------------------------------- 文本算子
def test_cf_text_operators(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("attr_grade")
            await make_field(api, key=key, label="客户等级")

            urgent = await f.make_work_order(api, customFields={key: "B-加急"})
            normal = await f.make_work_order(api, customFields={key: "A-常规"})
            blank = await f.make_work_order(api)
            urgent_id, normal_id, blank_id = int(urgent["id"]), int(normal["id"]), int(blank["id"])

            # 精确相等
            assert urgent_id in await ids_of(api, {f"cf.{key}": "B-加急"})
            assert normal_id not in await ids_of(api, {f"cf.{key}": "B-加急"})

            # Like：模糊命中
            like_hits = await ids_of(api, {f"cf.{key}.Like": "加急"})
            assert urgent_id in like_hits and normal_id not in like_hits

            # In：一次多值（逗号分隔，允许带空格）
            in_hits = await ids_of(api, {f"cf.{key}.In": "A-常规, B-加急"})
            assert {urgent_id, normal_id} <= in_hits

            # Not：不等于某值的行（按业务直觉包含没填的）
            not_hits = await ids_of(api, {f"cf.{key}.Not": "B-加急"})
            assert normal_id in not_hits and blank_id in not_hits
            assert urgent_id not in not_hits

            # Empty：没填 / 填了
            empty_hits = await ids_of(api, {f"cf.{key}.Empty": "1"})
            assert blank_id in empty_hits
            assert urgent_id not in empty_hits and normal_id not in empty_hits
            filled_hits = await ids_of(api, {f"cf.{key}.Empty": "0"})
            assert {urgent_id, normal_id} <= filled_hits
            assert blank_id not in filled_hits

    run(scenario())


def test_cf_numeric_range(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("attr_hours")
            await make_field(api, key=key, label="老化时长", field_type="NUMBER")

            short = await f.make_work_order(api, customFields={key: 5})
            long_ = await f.make_work_order(api, customFields={key: 40})
            short_id, long_id = int(short["id"]), int(long_["id"])

            # 数字要按数值比，不能按字符串比（否则 "40" < "5"）
            min_hits = await ids_of(api, {f"cf.{key}.Min": "10"})
            assert long_id in min_hits and short_id not in min_hits

            max_hits = await ids_of(api, {f"cf.{key}.Max": "10"})
            assert short_id in max_hits and long_id not in max_hits

    run(scenario())


def test_cf_bool_and_multi(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            flag_key = uniq("attr_flag")
            tags_key = uniq("attr_tags")
            await make_field(api, key=flag_key, label="是否返工", field_type="BOOL")
            await make_field(api, key=tags_key, label="工艺标签", field_type="MULTI",
                             options=["电镀", "喷涂", "电镀A"])

            hit = await f.make_work_order(api, customFields={flag_key: "是",
                                                            tags_key: ["电镀", "喷涂"]})
            other = await f.make_work_order(api, customFields={flag_key: "否",
                                                              tags_key: ["电镀A"]})
            hit_id, other_id = int(hit["id"]), int(other["id"])

            # 布尔：true / 是 / 1 等价
            assert hit_id in await ids_of(api, {f"cf.{flag_key}": "是"})
            assert hit_id in await ids_of(api, {f"cf.{flag_key}": "true"})
            assert other_id not in await ids_of(api, {f"cf.{flag_key}": "是"})

            # 多选：按数组元素整体匹配，"电镀" 不能命中 "电镀A"
            multi_hits = await ids_of(api, {f"cf.{tags_key}": "电镀"})
            assert hit_id in multi_hits and other_id not in multi_hits

    run(scenario())


# ---------------------------------------------------------------- 契约兜底
def test_cf_unknown_keys_are_ignored(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("attr_known")
            await make_field(api, key=key, label="已知字段")
            wo = await f.make_work_order(api, customFields={key: "X1"})
            wo_id = int(wo["id"])

            # 未声明的字段 → 忽略（不筛掉任何行，也不报错）
            assert wo_id in await ids_of(api, {"cf.not_declared_yet": "whatever"})
            # 非法标识（含中划线）→ 忽略
            assert wo_id in await ids_of(api, {"cf.bad-key": "whatever"})
            # 空值不参与筛选
            assert wo_id in await ids_of(api, {f"cf.{key}": ""})

            # 别的实体声明过同名字段，也不该影响本实体（未声明 → 忽略）
            other_key = uniq("attr_customer_only")
            await api.ok("POST", CF_BASE, json={
                "entity": "customer", "fieldKey": other_key, "label": "客户专属",
                "fieldType": "TEXT",
            })
            assert wo_id in await ids_of(api, {f"cf.{other_key}": "不存在的值"})

    run(scenario())


# ---------------------------------------------------------------- 关键词检索
def test_keyword_searches_searchable_custom_field(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("attr_cust_no")
            field = await make_field(api, key=key, label="客户单号")
            token = f"CUST{uuid.uuid4().hex[:10].upper()}"
            wo = await f.make_work_order(api, customFields={key: token})
            wo_id = int(wo["id"])

            # 默认 searchable=0：关键词不命中自定义字段值
            assert wo_id not in await ids_of(api, {"keyword": token})

            # 声明为可搜索后立刻生效（元数据缓存由 metaApi 前端负责失效）
            declared = await api.ok("PUT", f"{CF_BASE}/{field['id']}/layer",
                                    json={"searchable": True})
            assert declared["searchable"] is True
            assert wo_id in await ids_of(api, {"keyword": token})
            # 大小写不敏感（LIKE）
            assert wo_id in await ids_of(api, {"keyword": token.lower()})

            # 关掉之后又搜不到
            await api.ok("PUT", f"{CF_BASE}/{field['id']}/layer", json={"searchable": False})
            assert wo_id not in await ids_of(api, {"keyword": token})

            # 系统字段关键词检索不受影响
            wo_no = wo["woNo"]
            assert wo_id in await ids_of(api, {"keyword": wo_no})

    run(scenario())
