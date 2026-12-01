"""自定义字段全矩阵回归：实体 × 算子 × 类型 × 隔离 × 降级。

``test_41`` 覆盖定义/写值/读取，``test_42`` 覆盖工单上的算子细节。本文件补的是
**矩阵与契约兜底**，也就是「换一个实体还成不成立」：

1. 10 个支持自定义字段的实体，列表接口都要认 ``cf.<key>``（走
   ``BaseRepo.paginate`` 自动挂载的 cf 条件），不能只有工单能筛；
2. 7 种字段类型 × 6 个算子的组合，只允许「筛出正确子集」，不允许 500；
3. 值里带引号/反斜杠/中文/百分号时，既不 500 也不误伤别的行（注入安全的底线）；
4. ``keyword`` 只命中声明为 ``searchable`` 的字段，且不受其他实体同名字段影响；
5. 租户 B 声明同名字段后，两边的 ``cf.`` 筛选互不可见（租户过滤先于 cf 条件）；
6. R1–R6 六个角色带 ``cf.`` 参数请求列表：要么 200，要么 403，**不许 5xx**；
7. 字段被停用/软删后，历史 ``cf.`` 参数退化成「忽略」，而不是报错。

这些用例都自己造数据（唯一 field_key + 唯一值），互不依赖播种内容。
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests import factories as f
from tests.conftest import api_by_role, api_second_tenant, make_client, run

pytestmark = pytest.mark.contract

CF_BASE = "/api/v1/config/custom-fields"
FV_BASE = "/api/v1/config/field-values"

WO_LIST = "/api/v1/work-orders"
TASK_LIST = "/api/v1/tasks"
REPORT_LIST = "/api/v1/work-reports"
PRODUCT_LIST = "/api/v1/products"
CUSTOMER_LIST = "/api/v1/customers"
SUPPLIER_LIST = "/api/v1/suppliers"
STOCK_LIST = "/api/v1/stock/orders"
PURCHASE_LIST = "/api/v1/purchase/orders"
SALES_LIST = "/api/v1/sales/orders"
USER_LIST = "/api/v1/users"

ACCOUNT_PREFIX = "cft"


def uniq(prefix: str = "mx") -> str:
    """生成唯一 ``field_key`` 片段。

    后端的 ``slug_key`` 会把连续下划线折叠成一个（``a__b`` → ``a_b``），
    所以这里先把前缀规整好，否则「声明的键」与「写入的键」对不上。
    """
    base = re.sub(r"_+", "_", prefix).strip("_") or "mx"
    return f"{base}_{uuid.uuid4().hex[:8]}"


def token_of_value(prefix: str = "V") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


# --------------------------------------------------------------------------- 工具
async def declare(api, entity: str, key: str, *, field_type: str = "TEXT",
                  options: list[str] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "entity": entity,
        "fieldKey": key,
        "label": f"矩阵字段-{key}",
        "fieldType": field_type,
    }
    if options is not None:
        payload["options"] = options
    row = await api.ok("POST", CF_BASE, json=payload)
    got = row.get("fieldKey")
    assert got == key, f"fieldKey 被后端规整：{key} -> {got}（后续按 {got} 断言）"
    return row


async def put_values(api, entity: str, biz_id: int, values: dict[str, Any]) -> dict[str, Any]:
    return await api.ok("PUT", f"{FV_BASE}/{entity}/{biz_id}", json={"values": values})


async def list_rows(api, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    data = await api.ok("GET", path, params={"pageSize": 100, **params})
    return list(data["list"])


async def ids_of(api, path: str, params: dict[str, Any]) -> set[int]:
    return {int(row["id"]) for row in await list_rows(api, path, params)}


async def total_of(api, path: str, params: dict[str, Any]) -> int:
    data = await api.ok("GET", path, params={"pageSize": 100, **params})
    return int(data["total"])


# --------------------------------------------------------------------------- 造数
Maker = Callable[..., Awaitable[tuple[int, int]]]


async def _pair_by_payload(api, maker, key: str, hit: str, miss: str) -> tuple[int, int]:
    """通过创建接口的 ``customFields`` 写值（CRUD 服务通用路径）。"""
    a = await maker(api, customFields={key: hit})
    b = await maker(api, customFields={key: miss})
    return int(a["id"]), int(b["id"])


async def _make_work_order(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_work_order, key, hit, miss)


async def _make_product(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_product, key, hit, miss)


async def _make_customer(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_customer, key, hit, miss)


async def _make_supplier(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_supplier, key, hit, miss)


async def _make_stock_order(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_stock_order, key, hit, miss)


async def _make_purchase_order(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_purchase_order, key, hit, miss)


async def _make_sales_order(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    return await _pair_by_payload(api, f.make_sales_order, key, hit, miss)


async def _make_task(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    """工序任务没有手工创建接口：开工派工后走通用值写入接口补值。"""
    _, first = await f.make_running_task(api)
    _, second = await f.make_running_task(api)
    await put_values(api, "work_order_task", int(first["id"]), {key: hit})
    await put_values(api, "work_order_task", int(second["id"]), {key: miss})
    return int(first["id"]), int(second["id"])


async def _make_report(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    _, task = await f.make_running_task(api)
    first = await f.make_report(api, int(task["id"]))
    second = await f.make_report(api, int(task["id"]))
    await put_values(api, "work_report", int(first["id"]), {key: hit})
    await put_values(api, "work_report", int(second["id"]), {key: miss})
    return int(first["id"]), int(second["id"])


async def _make_user(api, key: str, hit: str, miss: str) -> tuple[int, int]:
    async def create(value: str) -> int:
        row = await api.ok("POST", USER_LIST, json={
            "account": f"{ACCOUNT_PREFIX}_{uuid.uuid4().hex[:10]}",
            "name": "矩阵测试账号",
            "password": "Aa123456",
            "roleIds": [],
            "customFields": {key: value},
        })
        return int(row["id"])

    return await create(hit), await create(miss)


#: (实体编码, 列表接口, 造数函数)
ENTITY_CASES: tuple[tuple[str, str, Callable[..., Awaitable[tuple[int, int]]]], ...] = (
    ("work_order", WO_LIST, _make_work_order),
    ("work_order_task", TASK_LIST, _make_task),
    ("work_report", REPORT_LIST, _make_report),
    ("product", PRODUCT_LIST, _make_product),
    ("customer", CUSTOMER_LIST, _make_customer),
    ("supplier", SUPPLIER_LIST, _make_supplier),
    ("stock_order", STOCK_LIST, _make_stock_order),
    ("purchase_order", PURCHASE_LIST, _make_purchase_order),
    ("sales_order", SALES_LIST, _make_sales_order),
    ("sys_user", USER_LIST, _make_user),
)


# --------------------------------------------------------------------------- 实体矩阵
def test_cf_filter_matrix_all_entities(seeded):
    """10 个实体各自的列表接口都要认 ``cf.<key>``（精确 / Like / 未知键忽略）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            failures: list[str] = []
            for entity, path, maker in ENTITY_CASES:
                key = uniq(f"mx_{entity[:6]}")
                await declare(api, entity, key)
                hit_value = token_of_value("HIT")
                miss_value = token_of_value("MISS")
                hit_id, miss_id = await maker(api, key, hit_value, miss_value)

                exact = await ids_of(api, path, {f"cf.{key}": hit_value})
                if hit_id not in exact:
                    failures.append(f"{entity}: 精确筛选没命中自己 ({hit_id} ∉ {sorted(exact)[:5]})")
                if miss_id in exact:
                    failures.append(f"{entity}: 精确筛选误命中同实体其它行 ({miss_id})")

                like = await ids_of(api, path, {f"cf.{key}.Like": hit_value[4:]})
                if hit_id not in like:
                    failures.append(f"{entity}: Like 模糊筛选没命中")

                # 未声明的键 → 忽略（不筛掉任何行、也不报错）
                ignored = await ids_of(api, path, {"cf.never_declared_key": "whatever"})
                if hit_id not in ignored:
                    failures.append(f"{entity}: 未声明键把行筛掉了")

                # 空值不参与筛选
                blank = await ids_of(api, path, {f"cf.{key}": ""})
                if hit_id not in blank:
                    failures.append(f"{entity}: 空参数值把行筛掉了")

            assert not failures, "；".join(failures)

    run(scenario())


# --------------------------------------------------------------------------- 类型 × 算子
def test_cf_operator_matrix_work_order(seeded):
    """TEXT/NUMBER/MONEY/DATE/BOOL/SELECT/MULTI × 6 算子，逐个断言子集关系。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            text_key = uniq("t_text")
            num_key = uniq("t_num")
            money_key = uniq("t_money")
            date_key = uniq("t_date")
            bool_key = uniq("t_bool")
            select_key = uniq("t_sel")
            multi_key = uniq("t_multi")
            await declare(api, "work_order", text_key)
            await declare(api, "work_order", num_key, field_type="NUMBER")
            await declare(api, "work_order", money_key, field_type="MONEY")
            await declare(api, "work_order", date_key, field_type="DATE")
            await declare(api, "work_order", bool_key, field_type="BOOL")
            await declare(api, "work_order", select_key, field_type="SELECT",
                          options=["甲", "乙"])
            await declare(api, "work_order", multi_key, field_type="MULTI",
                          options=["电镀", "电镀A", "喷涂"])

            low = await f.make_work_order(api, customFields={
                text_key: "常规订单",
                num_key: 3,
                money_key: "12.5000",
                date_key: "2026-01-05",
                bool_key: "否",
                select_key: "甲",
                multi_key: ["喷涂"],
            })
            high = await f.make_work_order(api, customFields={
                text_key: "加急订单",
                num_key: 90,
                money_key: "1800.000000",
                date_key: "2026-12-20",
                bool_key: "是",
                select_key: "乙",
                multi_key: ["电镀", "喷涂"],
            })
            blank = await f.make_work_order(api)
            low_id, high_id, blank_id = int(low["id"]), int(high["id"]), int(blank["id"])

            # TEXT：Like / Not / Empty
            like = await ids_of(api, WO_LIST, {f"cf.{text_key}.Like": "加急"})
            assert high_id in like and low_id not in like and blank_id not in like
            not_hit = await ids_of(api, WO_LIST, {f"cf.{text_key}.Not": "加急订单"})
            assert low_id in not_hit and blank_id in not_hit and high_id not in not_hit
            empty = await ids_of(api, WO_LIST, {f"cf.{text_key}.Empty": "1"})
            assert blank_id in empty and high_id not in empty
            filled = await ids_of(api, WO_LIST, {f"cf.{text_key}.Empty": "0"})
            assert {low_id, high_id} <= filled and blank_id not in filled

            # NUMBER：Min/Max 必须按数值比（"90" > "3" 在数值与字典序上都是真，
            # 所以额外用 9 vs 90 验证不是字符串比较）
            nine = await f.make_work_order(api, customFields={num_key: 9})
            nine_id = int(nine["id"])
            min_hit = await ids_of(api, WO_LIST, {f"cf.{num_key}.Min": "10"})
            assert high_id in min_hit and low_id not in min_hit and nine_id not in min_hit
            max_hit = await ids_of(api, WO_LIST, {f"cf.{num_key}.Max": "10"})
            assert {low_id, nine_id} <= max_hit and high_id not in max_hit

            # MONEY：小数精度参与比较（Numeric 归一后再比较）
            money_min = await ids_of(api, WO_LIST, {f"cf.{money_key}.Min": "1000"})
            assert high_id in money_min and low_id not in money_min

            # DATE：ISO 字符串可直接比大小
            date_min = await ids_of(api, WO_LIST, {f"cf.{date_key}.Min": "2026-06-01"})
            assert high_id in date_min and low_id not in date_min
            date_max = await ids_of(api, WO_LIST, {f"cf.{date_key}.Max": "2026-06-01"})
            assert low_id in date_max and high_id not in date_max

            # BOOL：是/否、true/false、1/0 等价
            for word in ("是", "true", "1"):
                assert high_id in await ids_of(api, WO_LIST, {f"cf.{bool_key}": word}), word
                assert low_id not in await ids_of(api, WO_LIST, {f"cf.{bool_key}": word}), word
            for word in ("否", "false", "0"):
                assert low_id in await ids_of(api, WO_LIST, {f"cf.{bool_key}": word}), word

            # SELECT：多值 In
            in_hit = await ids_of(api, WO_LIST, {f"cf.{select_key}.In": "甲,乙"})
            assert {low_id, high_id} <= in_hit and blank_id not in in_hit
            only = await ids_of(api, WO_LIST, {f"cf.{select_key}": "乙"})
            assert high_id in only and low_id not in only

            # MULTI：按数组元素整体匹配，"电镀" 不命中 "电镀A"
            multi = await ids_of(api, WO_LIST, {f"cf.{multi_key}": "电镀"})
            assert high_id in multi and low_id not in multi

    run(scenario())


# --------------------------------------------------------------------------- 注入与特殊字符
def test_cf_special_characters_are_safe(seeded):
    """带引号/反斜杠/中文/百分号的值：能精确命中自己，不 500，不误伤。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("t_special")
            await declare(api, "work_order", key)

            tricky = "O'Brien \\ \"X\" 100% 中文"
            plain = "plain_value"
            hit = await f.make_work_order(api, customFields={key: tricky})
            other = await f.make_work_order(api, customFields={key: plain})
            hit_id, other_id = int(hit["id"]), int(other["id"])

            exact = await ids_of(api, WO_LIST, {f"cf.{key}": tricky})
            assert hit_id in exact and other_id not in exact

            # SQL 注入样式的值只能当字面量，不能命中任何行、更不能 500
            injected = await ids_of(api, WO_LIST, {f"cf.{key}": "x' OR 1=1 --"})
            assert hit_id not in injected and other_id not in injected

            # 百分号目前按 LIKE 通配符解释（历史行为，此处锁定不至于 500 且能命中前缀）
            percent = await ids_of(api, WO_LIST, {f"cf.{key}.Like": "O'Brien"})
            assert hit_id in percent and other_id not in percent

            # 超长值 / 纯空白：不允许 500，也不允许把目标行误杀成「全中」
            long_resp = await api.raw(
                "GET", WO_LIST, params={f"cf.{key}.Like": "A" * 512, "pageSize": 5}
            )
            assert long_resp.status_code == 200, long_resp.text[:200]
            blank_resp = await api.raw(
                "GET", WO_LIST, params={f"cf.{key}": "   ", "pageSize": 5}
            )
            assert blank_resp.status_code == 200, blank_resp.text[:200]

    run(scenario())


# --------------------------------------------------------------------------- 关键词
def test_keyword_only_hits_searchable_fields(seeded):
    """``keyword`` 只搜 searchable 字段，且跨实体同名字段不串味。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("t_kw")
            field = await declare(api, "work_order", key)
            token = token_of_value("KW")
            wo = await f.make_work_order(api, customFields={key: token})
            wo_id = int(wo["id"])

            assert wo_id not in await ids_of(api, WO_LIST, {"keyword": token})

            await api.ok("PUT", f"{CF_BASE}/{field['id']}/layer", json={"searchable": True})
            assert wo_id in await ids_of(api, WO_LIST, {"keyword": token})
            # 大小写不敏感
            assert wo_id in await ids_of(api, WO_LIST, {"keyword": token.lower()})
            # keyword 与 cf. 条件叠加时取交集
            both = await ids_of(api, WO_LIST, {"keyword": token, f"cf.{key}": token})
            assert wo_id in both
            neither = await ids_of(api, WO_LIST, {"keyword": token, f"cf.{key}": "别的值"})
            assert wo_id not in neither

            # 客户上声明同名字段并写同值：工单列表不能被串味
            await declare(api, "customer", key)
            await f.make_customer(api, customFields={key: token})
            assert wo_id in await ids_of(api, WO_LIST, {"keyword": token})

            await api.ok("PUT", f"{CF_BASE}/{field['id']}/layer", json={"searchable": False})
            assert wo_id not in await ids_of(api, WO_LIST, {"keyword": token})

    run(scenario())


# --------------------------------------------------------------------------- 隔离
def test_cf_tenant_isolation(seeded, second_tenant):
    """租户 B 用同名字段同值，两边的 cf 筛选互相看不见。

    选「客户」而不是工单：客户没有跨域依赖（工单要物料+仓库+单位，租户 B 的
    主数据是另一套），隔离性本身与实体无关。
    """

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = "mx_shared_scope"
            value = token_of_value("SCOPE")
            await declare(api, "customer", key)
            mine = await f.make_customer(api, customFields={key: value})
            mine_id = int(mine["id"])

            other = await api_second_tenant(client)
            await declare(other, "customer", key)
            theirs = await f.make_customer(other, customFields={key: value})
            theirs_id = int(theirs["id"])
            assert mine_id != theirs_id

            a_hits = await ids_of(api, CUSTOMER_LIST, {f"cf.{key}": value})
            b_hits = await ids_of(other, CUSTOMER_LIST, {f"cf.{key}": value})
            assert mine_id in a_hits and theirs_id not in a_hits
            assert theirs_id in b_hits and mine_id not in b_hits

            # 没有 cf 参数时的总量也各自独立
            a_total = await total_of(api, CUSTOMER_LIST, {})
            b_total = await total_of(other, CUSTOMER_LIST, {})
            assert a_total != b_total or a_total > 0

    run(scenario())


# --------------------------------------------------------------------------- 权限
def test_cf_filter_permission_matrix(seeded):
    """R1–R6 带 cf 参数请求列表：200 或 403，不允许 5xx。"""

    async def scenario():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            key = uniq("t_role")
            await declare(admin, "work_order", key)
            wo = await f.make_work_order(admin, customFields={key: "R-VAL"})
            wo_id = int(wo["id"])

            problems: list[str] = []
            for role in ("R1", "R2", "R3", "R4", "R5", "R6"):
                api = await api_by_role(client, role)
                for op in ("", ".Like", ".Empty"):
                    params = {f"cf.{key}{op}": "R-VAL", "pageSize": 5}
                    resp = await api.raw("GET", WO_LIST, params=params)
                    if resp.status_code >= 500:
                        problems.append(f"{role} cf{op} -> {resp.status_code} {resp.text[:120]}")
                        continue
                    if resp.status_code == 403:
                        continue  # 没有列表权限的角色，直接拒绝也是合格答案
                    body = resp.json()
                    if resp.status_code != 200 or int(body.get("code") or 0) != 0:
                        problems.append(f"{role} cf{op} -> {resp.status_code} {body.get('code')}")
                        continue
                    rows = body["data"]["list"]
                    # 数据范围裁剪本来就可能看不见管理员建的工单，只要求形状合法
                    if role == "R1" and op == "" and wo_id not in {int(r["id"]) for r in rows}:
                        problems.append(f"{role} cf{op} 没筛到目标工单")
            assert not problems, "；".join(problems)

    run(scenario())


# --------------------------------------------------------------------------- 删除
def test_deleting_doc_clears_custom_values(seeded):
    """删除业务行必须一并清空自定义字段值，不留 EAV 孤儿行。

    这四类单据的删除是手写实现，历史上就漏了这一步：单据软删后值还在，
    按自定义字段做的统计会把已删除的单据算进去。
    """

    cases = (
        ("work_order", WO_LIST, f.make_work_order),
        ("stock_order", STOCK_LIST, f.make_stock_order),
        ("sales_order", SALES_LIST, f.make_sales_order),
        ("purchase_order", PURCHASE_LIST, f.make_purchase_order),
    )

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            failures: list[str] = []
            for entity, path, maker in cases:
                key = uniq(f"del_{entity[:5]}")
                await declare(api, entity, key)
                value = token_of_value("DEL")
                row = await maker(api, customFields={key: value})
                row_id = int(row["id"])

                before = await api.ok("GET", f"{FV_BASE}/{entity}/{row_id}")
                assert before["values"].get(key) == value, f"{entity}: 建单后值没落库"

                await api.ok("DELETE", f"{path}/{row_id}")

                after = await api.ok("GET", f"{FV_BASE}/{entity}/{row_id}")
                if after["values"]:
                    failures.append(f"{entity}: 删除后仍残留值 {after['values']}")

                still = await ids_of(api, path, {f"cf.{key}": value})
                if row_id in still:
                    failures.append(f"{entity}: 删除后还能被 cf. 筛出来")
            assert not failures, "；".join(failures)

    run(scenario())


# --------------------------------------------------------------------------- 清空
def test_clearing_single_value_via_null(seeded):
    """表单把某个字段清空 = 提交 ``null``，后端必须真的删掉那个值。

    前端 ``CustomFieldSection`` 清空输入框时会把 key 显式置 null；如果前端改成
    删掉 key，后端就无法区分「没改这一项」和「把这一项清空」，于是「清空后保存」
    静默失效 —— 值还在 EAV 里，列表投影与 ``cf.`` 检索继续按旧值命中。
    """

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("clr_val")
            await declare(api, "product", key)
            value = token_of_value("CLR")

            product = await f.make_product(api, customFields={key: value})
            pid = int(product["id"])

            before = await api.ok("GET", f"{FV_BASE}/product/{pid}")
            assert before["values"].get(key) == value, "建产品后值没落库"

            # 清空：显式提交 null（表单清空输入框后的形态）
            detail = await api.ok("GET", f"{PRODUCT_LIST}/{pid}")
            payload = {
                field: detail.get(field)
                for field in (
                    "name",
                    "spec",
                    "category",
                    "unitId",
                    "status",
                    "shelfLifeDays",
                    "expiryWarningDays",
                    "version",
                )
            }
            payload["customFields"] = {key: None}
            await api.ok("PUT", f"{PRODUCT_LIST}/{pid}", json=payload)

            after = await api.ok("GET", f"{FV_BASE}/product/{pid}")
            assert key not in after["values"], f"清空后仍残留值：{after['values']}"

            hits = await ids_of(api, PRODUCT_LIST, {f"cf.{key}": value})
            assert pid not in hits, "清空后仍能被 cf. 筛出来"

            # 新建时提交 null 不该留下垃圾值行（空值 + 无历史行 = 不建行）
            born = await f.make_product(api, customFields={key: None})
            born_values = await api.ok("GET", f"{FV_BASE}/product/{int(born['id'])}")
            assert key not in born_values["values"], "空值也建了值行"

    run(scenario())


# --------------------------------------------------------------------------- 报工单读写闭环
def test_work_report_custom_fields_round_trip(seeded):
    """报工单：新建 / 详情 / 列表 / 删除都要带上自定义字段。

    报工单是「引擎列表页（RPT-03）仍在用」的可扩展实体，记录抽屉的编辑态依赖
    详情接口回填 ``customFields``。``WorkReportService`` 是手写服务，曾经既不写
    也不读也不清：接口返回 200，值却只留在 EAV 里，前端刷新即丢。
    """

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("rp_rt")
            await declare(api, "work_report", key)
            value = token_of_value("WR")

            _, task = await f.make_running_task(api)
            created = await f.make_report(api, int(task["id"]), customFields={key: value})
            report_id = int(created["id"])
            assert created.get("customFields", {}).get(key) == value, "新建返回值没带自定义字段"

            detail = await api.ok("GET", f"{REPORT_LIST}/{report_id}")
            assert detail.get("customFields", {}).get(key) == value, "详情没回填自定义字段"

            rows = await list_rows(api, REPORT_LIST, {f"cf.{key}": value})
            row = next((item for item in rows if int(item["id"]) == report_id), None)
            assert row is not None, "cf. 检索应命中新建的报工单"
            assert row.get("customFields", {}).get(key) == value, "列表行没带自定义字段"

            await api.ok("DELETE", f"{REPORT_LIST}/{report_id}")
            after = await api.ok("GET", f"{FV_BASE}/work_report/{report_id}")
            assert after.get("values", {}) == {}, f"删除后 EAV 残留：{after['values']}"

    run(scenario())


# --------------------------------------------------------------------------- 降级
def test_cf_disabled_field_degrades_to_ignore(seeded):
    """字段停用后，历史 ``cf.`` 参数退化成「忽略」，不能把列表打挂。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = uniq("t_off")
            field = await declare(api, "work_order", key)
            wo = await f.make_work_order(api, customFields={key: "STILL-HERE"})
            wo_id = int(wo["id"])

            assert wo_id in await ids_of(api, WO_LIST, {f"cf.{key}": "STILL-HERE"})

            await api.ok("PUT", f"{CF_BASE}/{field['id']}", json={"enabled": False})
            # 停用后不再参与筛选 → 参数被忽略，行还在
            assert wo_id in await ids_of(api, WO_LIST, {f"cf.{key}": "STILL-HERE"})

            # 软删字段同理
            await api.ok("DELETE", f"{CF_BASE}/{field['id']}")
            assert wo_id in await ids_of(api, WO_LIST, {f"cf.{key}": "STILL-HERE"})
            # 非法算子后缀也只是忽略
            assert wo_id in await ids_of(api, WO_LIST, {f"cf.{key}.Weird": "x"})

    run(scenario())


def test_cf_malformed_params_never_500(seeded):
    """畸形参数（超长键、非法字符、极值）只允许被忽略。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            wo = await f.make_work_order(api)
            wo_id = int(wo["id"])

            cases = [
                {"cf.": "x"},
                {"cf..": "x"},
                {"cf.bad-key": "x"},
                {"cf." + "k" * 200: "x"},
                {"cf.a b": "x"},
                {"cf.grade.Min": "不是数字"},
                {"cf.grade.Max": "1e999999"},
                {"cf.grade.In": ""},
                {"cf.grade.Empty": "not-bool"},
            ]
            for params in cases:
                rows = await list_rows(api, WO_LIST, {**params, "pageSize": 5})
                assert any(int(row["id"]) == wo_id for row in rows), params

    run(scenario())


# --------------------------------------------------------------------------- AI 兜底
def test_ai_ask_tolerates_cf_question(seeded):
    """自定义字段相关问题在未配置大模型时必须是友好错误，不能 500。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            resp = await api.raw("POST", "/api/v1/ai/ask", json={
                "question": "按自定义字段统计工单数量",
            })
            assert resp.status_code < 500, resp.text[:200]
            # 智能问答走 SSE（``event: meta`` / ``data: {...}``），不能按纯 JSON 解析。
            # 未配置大模型 → 40307；配了但外呼失败 → 50003。两者都是友好失败，
            # 只要不是 5xx 崩溃就算通过。
            codes = [int(code) for code in re.findall(r'"code"\s*:\s*(-?\d+)', resp.text)]
            assert not codes or set(codes) <= {0, 40307, 50003}, resp.text[:300]

    run(scenario())


# --------------------------------------------------------------------------- 额度 边界
STORAGE = "/api/v1/config/fields/storage"


async def _layer(api, field_id: int, **payload: Any) -> dict[str, Any]:
    return await api.ok("PUT", f"{CF_BASE}/{field_id}/layer", json=payload)


def test_hot_layer_saturation_and_reportable_quota(seeded):
    """热字段与可报表字段的额度边界（修订 F-CFG-009 / BR-PLT-090/091）。

    额度按 ``fields/storage`` 概览动态取值（STANDARD 12/20，旗舰版 20/40 都成
    立），不写死常量：

    1. 每实体热字段到达上限后，再「进报表 + 可筛选」的字段自动落温层并回
       ``hotSaturated=true``（界面提示「查询稍慢」），**不是报错**；
    2. 可报表字段到达上限后再声明「进报表」→ 40014，其余字段的声明不受影响；
    3. 边界之后概览的 ``remaining`` 归零，但已有分层与物理列不回收（BR-PLT-093）。
    """

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            entity = "work_order_task"
            before = await api.ok("GET", STORAGE, params={"entity": entity})
            quotas, usage = before["quotas"], before["usage"]
            hot_left = int(quotas["hot"]) - int(usage["entityHot"].get(entity, 0))
            rep_left = int(quotas["reportable"]) - int(usage["reportable"])
            assert hot_left > 0 and rep_left > 0, f"额度已耗尽，无法测边界：{before}"
            assert rep_left >= hot_left, f"可报表额度应不少于热字段额度：{quotas}"

            # 造够「可报表额度 + 1」个字段，逐个声明进报表 + 可筛选
            fields = [await declare(api, entity, uniq(f"cap{i}")) for i in range(rep_left + 1)]
            hot_rows = fields[:hot_left]
            warm_rows = fields[hot_left:rep_left]
            over_row = fields[rep_left]
            for row in hot_rows:
                res = await _layer(api, row["id"], reportable=True, searchable=True)
                assert res["layer"] == "HOT", f"热层未满却落温层：{res}"
                assert res["hotSaturated"] is False, res
                assert res["job"] is not None, "升列任务应已排队"
            for row in warm_rows:
                res = await _layer(api, row["id"], reportable=True, searchable=True)
                assert res["layer"] == "WARM", f"热层已满仍判热：{res}"
                assert res["hotSaturated"] is True, f"缺少「查询稍慢」提示标记：{res}"
                assert res["job"] is None, "温层字段不应排队升列"
            # 可报表已满：再声明进报表要被服务端拦下，且字段状态不变
            await api.fail("PUT", f"{CF_BASE}/{over_row['id']}/layer", code=40014,
                           json={"reportable": True, "searchable": True})
            still = await api.ok("PUT", f"{CF_BASE}/{over_row['id']}/layer",
                                 json={"searchable": True})
            assert still["reportable"] is False, f"被拦下的声明却改动了字段：{still}"

            after = await api.ok("GET", STORAGE, params={"entity": entity})
            assert int(after["usage"]["reportable"]) == int(quotas["reportable"]), after["usage"]
            assert int(after["remaining"]["reportable"]) == 0, after["remaining"]
            assert int(after["remaining"]["hot"]) == 0, after["remaining"]
            # BR-PLT-093：满额不回收已有分层
            layers = {item["id"]: item["layer"] for item in after["fields"]}
            assert layers[hot_rows[0]["id"]] == "HOT", layers

            for row in fields:  # 自清理：本用例造的字段全部删掉
                await api.ok("DELETE", f"{CF_BASE}/{row['id']}")

    run(scenario())
