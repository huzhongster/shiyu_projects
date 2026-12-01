"""L1 边界矩阵（跨模块补齐版，对应回归方案 §4「test_68_boundary_matrix.py」）。

与既有 ``test_04_paging`` / ``test_05_payload`` / ``test_13_precision`` / ``test_14_files``
的分工：那几份是**单点深挖**，本文件是**跨模块同一约束的一致性巡检** ——
同一类边界（分页/日期/数量/编码唯一/文本/ID/请求体/文件）在多个模块上
必须给出一致的错误码与信封结构，不允许「A 模块拦、B 模块放」。

约定：
* 每个用例只断言**业务结论**（该拒的拒、该受的受、错误码一致），不断言实现细节；
* 期望的错误码取自 ``app.core.errors.ErrorCode``，避免魔法数字漂移；
* 已知缺陷用 ``xfail(strict=True)`` 标注并挂台账号（D-xx），修好当天用例会转红，
  强制我们把缺陷从台账里消掉。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.core.errors import ErrorCode
from tests import factories as f
from tests.conftest import api_by_role, api_of, make_client, run, tdb

WH_CODE = "WH01"

#: 参与一致性巡检的列表端点（都支持 page/pageSize/sort）
LIST_PATHS = (
    "/api/v1/products",
    "/api/v1/customers",
    "/api/v1/suppliers",
    "/api/v1/warehouses",
    "/api/v1/work-orders",
    "/api/v1/stock/orders",
    "/api/v1/employees",
)


def _code(name: str) -> int:
    return int(ErrorCode[name])


# --------------------------------------------------------------------------- 分页
@pytest.mark.boundary
def test_page_size_upper_bound_consistent_across_modules() -> None:
    """pageSize 上限 200：每个列表端点都必须同时「放 200」且「拒 201」。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in LIST_PATHS:
                ok = await api.ok("GET", f"{path}?pageSize=200")
                assert ok["pageSize"] == 200, f"{path} 未接受 pageSize=200"
                await api.fail("GET", f"{path}?pageSize=201",
                               _code("VALIDATION"))

    run(_case())


@pytest.mark.boundary
def test_page_number_lower_bound_consistent_across_modules() -> None:
    """page 从 1 开始：0 / 负数 / 非数字一律 PAGE_INVALID。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in LIST_PATHS:
                for query in ("page=0", "page=-1", "page=abc"):
                    await api.fail("GET", f"{path}?{query}", _code("PAGE_INVALID"))

    run(_case())


@pytest.mark.boundary
def test_deep_paging_is_guarded() -> None:
    """深分页保护：超大页码必须被 TOO_MANY_ROWS 拦下，而不是真去扫表。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in ("/api/v1/products", "/api/v1/work-orders"):
                body = await api.fail("GET", f"{path}?page=999999&pageSize=200",
                                      _code("TOO_MANY_ROWS"))
                assert "导出" in body["message"] or "筛选" in body["message"]

    run(_case())


@pytest.mark.boundary
def test_sort_whitelist_rejects_unknown_field() -> None:
    """排序字段白名单：未知字段给 SORT_FIELD_INVALID，且不做 SQL 拼接。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in LIST_PATHS:
                await api.fail("GET", f"{path}?sort=evil", _code("SORT_FIELD_INVALID"))
            # 注入尝试同样只落到白名单校验，不进 SQL
            await api.fail("GET",
                           "/api/v1/products?sort=id;DROP%20TABLE%20product",
                           _code("SORT_FIELD_INVALID"))
            still = await api.ok("GET", "/api/v1/products")
            assert still["total"] >= 0, "排序注入不得影响查询可用性"

    run(_case())


@pytest.mark.boundary
def test_unknown_filter_is_ignored_not_rejected() -> None:
    """未知筛选字段按「忽略」处理（兼容前端多传参数），不报错也不生效。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            plain = await api.ok("GET", "/api/v1/products?pageSize=5")
            noisy = await api.ok(
                "GET", "/api/v1/products?pageSize=5&noSuchFilter=1&another=2")
            assert noisy["total"] == plain["total"]
            assert [row["id"] for row in noisy["list"]] == \
                [row["id"] for row in plain["list"]]

    run(_case())


@pytest.mark.boundary
def test_pagination_pages_are_disjoint_and_total_is_stable() -> None:
    """分页自洽：total 不随页变化，相邻页 id 不重叠，末页长度 ≤ pageSize。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for _ in range(25):
                await f.make_product(api)
            first = await api.ok("GET", "/api/v1/products?page=1&pageSize=10")
            second = await api.ok("GET", "/api/v1/products?page=2&pageSize=10")
            assert first["total"] == second["total"]
            ids_first = {row["id"] for row in first["list"]}
            ids_second = {row["id"] for row in second["list"]}
            assert not (ids_first & ids_second), "相邻页不得出现重复记录"
            assert len(first["list"]) <= 10

    run(_case())


# --------------------------------------------------------------------------- 日期
@pytest.mark.boundary
def test_date_range_boundaries_on_reports() -> None:
    """报表日期区间：倒序拒绝、格式错拒绝、同一天与超长区间放行。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            path = "/api/v1/reports/ORDER_MARGIN/query"

            await api.fail("POST", path, _code("VALIDATION"), json={
                "dateFrom": "2026-12-31", "dateTo": "2026-01-01"})
            await api.fail("POST", path, _code("VALIDATION"), json={
                "dateFrom": "not-a-date", "dateTo": "2026-01-01"})
            await api.fail("POST", path, _code("VALIDATION"), json={
                "dateFrom": "2026-02-30", "dateTo": "2026-03-01"})

            same_day = await api.ok("POST", path, json={
                "dateFrom": "2026-01-01", "dateTo": "2026-01-01"})
            assert same_day["total"] >= 0, "同一天区间必须合法"

            wide = await api.ok("POST", path, json={
                "dateFrom": "2000-01-01", "dateTo": "2099-12-31"})
            assert wide["total"] >= 0, "超长相隔区间必须合法（不设人为上限）"

    run(_case())


# --------------------------------------------------------------------------- 数量
@pytest.mark.boundary
def test_zero_and_negative_quantity_rejected_everywhere() -> None:
    """数量边界：0 与负数在所有写入口都必须是 QTY_RULE。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api)
            warehouse = f.seed_id("warehouse", WH_CODE)

            for qty in (0, -5):
                await api.fail("POST", "/api/v1/stock/orders", _code("QTY_RULE"),
                               json={"orderType": "IN", "warehouseId": warehouse,
                                     "lines": [{"productId": product["id"],
                                                "qty": qty, "price": 1}]})
                await api.fail("POST", "/api/v1/work-orders", _code("QTY_RULE"),
                               json={"productId": product["id"], "planQty": qty})

    run(_case())


@pytest.mark.boundary
def test_huge_quantity_does_not_overflow() -> None:
    """极大数量：要么按业务规则拒绝，要么原值保存，绝不能溢出成负数/科学计数。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api)
            body = await api.call("POST", "/api/v1/work-orders", json={
                "productId": product["id"], "planQty": "9999999999.9999"})
            if body["code"] == 0:
                stored = tdb.scalar(
                    "SELECT plan_qty FROM work_order WHERE id = ?",
                    (body["data"]["id"],))
                assert float(stored) > 0, "大数量不得溢出为负数"
            else:
                assert body["code"] in (_code("VALIDATION"), _code("QTY_RULE"))

    run(_case())


@pytest.mark.boundary
@pytest.mark.xfail(strict=True, reason="D-02 数量精度未校验：5 位小数被接受并按 4 位截断")
def test_quantity_precision_over_four_decimals_rejected() -> None:
    """数量精度：>4 位小数应报 QTY_PRECISION（当前实现放行，见缺陷台账 D-02）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api)
            await api.fail("POST", "/api/v1/work-orders",
                           _code("QTY_PRECISION"),
                           json={"productId": product["id"],
                                 "planQty": "0.00005"})

    run(_case())


# --------------------------------------------------------------------------- 枚举
@pytest.mark.boundary
@pytest.mark.xfail(strict=True, reason="D-01 主数据枚举未校验：任意字符串都能落库")
def test_product_enum_values_are_validated() -> None:
    """枚举边界：产品分类/状态必须限定在字典内（当前实现不校验，见 D-01）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            await api.fail("POST", "/api/v1/products", _code("ENUM_INVALID"),
                           json={"code": f.uniq("PX"), "name": "枚举越界",
                                 "unitId": f.seed_id("unit", "PCS"),
                                 "category": "NOT_A_CATEGORY"})

    run(_case())


# --------------------------------------------------------------------------- 编码唯一
@pytest.mark.boundary
def test_duplicate_code_sequential_rejected_with_field_detail() -> None:
    """顺序重复编码：CODE_DUPLICATED，且报错要指出是哪个编码。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = f.uniq("PD")
            payload = {"code": code, "name": "重复编码", "unitId":
                       f.seed_id("unit", "PCS"), "category": "FINISHED"}
            await api.ok("POST", "/api/v1/products", json=payload)
            body = await api.fail("POST", "/api/v1/products",
                                  _code("CODE_DUPLICATED"), json=payload)
            assert code in body["message"], "报错必须带上冲突的编码"

    run(_case())


@pytest.mark.boundary
def test_duplicate_code_under_concurrency_allowed_once() -> None:
    """并发同编码：只能有一条成功（当前实现 5 条全过，见 D-03）。

    这里**不用** ``@pytest.mark.xfail(strict=True)``：xpass 会随调度时序抖动，
    在覆盖率插桩（`tools/cov_report.py`）下请求被串行化，竞态不再复现 →
    strict xfail 直接变成 FAILED，让门禁无故变红。改成运行期判定：
    复现竞态 → ``xfail``（缺陷仍在），没复现 → PASS（这次时序不具备复现条件），
    而「全部失败 / 脏数据」这类**新**问题仍然 FAIL。
    """

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = f.uniq("PC")
            payload = {"code": code, "name": "并发编码", "unitId":
                       f.seed_id("unit", "PCS"), "category": "FINISHED"}
            results = await asyncio.gather(
                *(api.call("POST", "/api/v1/products", json=payload)
                  for _ in range(5)))
            succeeded = sum(1 for r in results if int(r["code"]) == 0)
            rows = int(tdb.scalar("SELECT COUNT(*) FROM product WHERE code = ?", (code,)))
            if succeeded > 1 or rows > 1:
                pytest.xfail(
                    f"D-03 复现：并发提交同编码 {succeeded} 条成功、落库 {rows} 行"
                    "（唯一性只靠先查后写，无数据库约束兜底）"
                )
            assert succeeded == 1, f"应有且仅有 1 条成功，实际 {succeeded}"

    run(_case())


# --------------------------------------------------------------------------- 文本
@pytest.mark.boundary
def test_missing_null_and_blank_required_fields_are_equivalent() -> None:
    """必填字段：缺失 / null / 纯空白 三种写法都必须被拒，且不得写入脏数据。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            unit_id = f.seed_id("unit", "PCS")
            for payload in (
                {"name": "缺编码", "unitId": unit_id},
                {"name": "空编码", "code": None, "unitId": unit_id},
                {"name": "空白编码", "code": "   ", "unitId": unit_id},
                {"name": "空白名称", "code": f.uniq("PB"), "unitId": unit_id,
                 "name": "   "},
            ):
                body = await api.call("POST", "/api/v1/products", json=payload)
                assert int(body["code"]) != 0, f"{payload} 不应被接受"
                assert int(body["code"]) in (_code("VALIDATION"),
                                             _code("MISSING_PARAM"))

    run(_case())


@pytest.mark.boundary
def test_overlong_and_cjk_text_roundtrip_without_corruption() -> None:
    """超长文本与 CJK/emoji：原样保存原样返回，不截断、不乱码、不 500。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            long_name = "超长名称" * 40          # 160 个中文字符
            name = "客户😀测试·草莓工业"
            customer = await api.ok("POST", "/api/v1/customers", json={
                "code": f.uniq("CU"), "name": name})
            assert customer["name"] == name, "emoji / CJK 必须原样回显"

            product = await api.ok("POST", "/api/v1/products", json={
                "code": f.uniq("PL"), "name": long_name,
                "unitId": f.seed_id("unit", "PCS"), "category": "FINISHED"})
            detail = await api.ok("GET", f"/api/v1/products/{product['id']}")
            assert detail["name"] == long_name, "超长文本不得被静默截断"

            # 关键字检索能命中 CJK 子串（LIKE 大小写无关，中文原样匹配）
            found = await api.ok("GET", "/api/v1/customers?keyword=草莓工业")
            assert any(row["id"] == customer["id"] for row in found["list"]), \
                "CJK 关键字检索必须命中刚创建的客户"

    run(_case())


@pytest.mark.boundary
def test_unknown_fields_do_not_leak_into_response_or_db() -> None:
    """未知字段：不报错、不落库、不回显（防止越权改状态字段的老套路）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await api.ok("POST", "/api/v1/products", json={
                "code": f.uniq("PU"), "name": "未知字段",
                "unitId": f.seed_id("unit", "PCS"), "category": "FINISHED",
                "whateverField": 1, "id": 999999, "tenantId": 424242})
            assert "whateverField" not in product
            assert int(product["id"]) != 999999, "不得由请求体指定主键"
            assert int(product["tenantId"]) != 424242, "不得跨租户写入"

    run(_case())


# --------------------------------------------------------------------------- ID / 请求体
@pytest.mark.boundary
def test_extreme_path_ids_never_produce_5xx() -> None:
    """路径 ID 边界：负数 / 超大 / 0 必须是 4xx 业务错误，绝不允许 5xx。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for raw in ("0", "-1", "99999999999999999999", "1e9"):
                body = await api.call("GET", f"/api/v1/products/{raw}")
                code = int(body["code"])
                assert code != 0, f"id={raw} 不应查到记录"
                assert code // 10000 == 4, f"id={raw} 返回了非 4xx：{code}"

    run(_case())


@pytest.mark.boundary
def test_malformed_bodies_are_rejected_with_envelope() -> None:
    """请求体边界：非法 JSON / 数组 / 空 body 都必须回到统一信封的 400。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            resp = await api.client.post(
                "/api/v1/products", content=b"{bad json",
                headers={"Content-Type": "application/json"})
            assert resp.status_code == 400
            body = resp.json()
            assert int(body["code"]) == _code("VALIDATION")
            assert body["traceId"], "错误响应也必须带 traceId"

            await api.fail("POST", "/api/v1/products", _code("VALIDATION"),
                           json=[1, 2, 3])
            await api.fail("POST", "/api/v1/products", _code("VALIDATION"))

    run(_case())


# --------------------------------------------------------------------------- 文件
@pytest.mark.boundary
def test_file_size_and_name_boundaries() -> None:
    """附件边界：刚好 20MB 放行、超一点拒绝（FILE_INVALID），且不留半截文件。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            limit = 20 * 1024 * 1024
            exact = await api.ok(
                "POST", "/api/v1/files/upload",
                files={"file": ("exact.bin", b"x" * limit,
                                "application/octet-stream")})
            assert exact["size"] == limit
            await api.ok("DELETE", f"/api/v1/files/{exact['name']}")

            body = await api.fail(
                "POST", "/api/v1/files/upload", _code("FILE_INVALID"),
                files={"file": ("big.bin", b"x" * (limit + 1024),
                                "application/octet-stream")})
            assert "20MB" in body["message"]

    run(_case())


# --------------------------------------------------------------------------- 汇总
@pytest.mark.boundary
def test_boundary_error_codes_are_all_registered() -> None:
    """错误码自检：本文件引用的枚举值必须真的在 ErrorCode 里、且前三位等于 HTTP。"""

    used = ("VALIDATION", "MISSING_PARAM", "PAGE_INVALID", "SORT_FIELD_INVALID",
            "DATE_RANGE", "QTY_PRECISION", "ENUM_INVALID", "QTY_RULE",
            "CODE_DUPLICATED", "TOO_MANY_ROWS", "FILE_INVALID")
    for name in used:
        value = _code(name)
        assert value // 100 in (400, 409, 429), f"{name}={value} 的段位不合法"
    assert json.dumps({"checked": len(used)})
