"""分页、排序、筛选契约。

覆盖：默认值、上限、非法分页、深分页保护、排序白名单、未知筛选字段忽略。
"""

from __future__ import annotations

import pytest

from tests.conftest import api_of, make_client, run
from tests.factories import make_product, uniq

LIST_PATHS = (
    "/api/v1/products",
    "/api/v1/work-orders",
    "/api/v1/customers",
    "/api/v1/stock/transactions",
)


@pytest.mark.boundary
def test_default_page_size_is_twenty() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", "/api/v1/products")
            assert data["page"] == 1
            assert data["pageSize"] == 20

    run(_case())


@pytest.mark.boundary
def test_page_size_upper_bound() -> None:
    """200 允许，201 报 40001。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", "/api/v1/products?pageSize=200")
            assert data["pageSize"] == 200

            await api.fail("GET", "/api/v1/products?pageSize=201", 40001)
            await api.fail("GET", "/api/v1/products?pageSize=10000", 40001)

    run(_case())


@pytest.mark.boundary
def test_page_size_lower_bound() -> None:
    """pageSize=1 允许；0 / 负数 / 非数字都报 40004。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", "/api/v1/products?pageSize=1")
            assert data["pageSize"] == 1

            for query in ("pageSize=0", "pageSize=-5", "pageSize=abc"):
                await api.fail("GET", f"/api/v1/products?{query}", 40004)

    run(_case())


@pytest.mark.boundary
def test_page_number_boundaries() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for query in ("page=0", "page=-1", "page=abc"):
                await api.fail("GET", f"/api/v1/products?{query}", 40004)

            # 超出总数的页返回空列表而不是报错（offset 仍在深分页阈值内）
            data = await api.ok("GET", "/api/v1/products?page=999&pageSize=20")
            assert data["list"] == []
            assert data["total"] >= 0

    run(_case())


@pytest.mark.boundary
def test_deep_paging_guard() -> None:
    """page * pageSize 超过 10 万时提示改用导出（40012）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            await api.fail("GET", "/api/v1/products?page=100000&pageSize=200", 40012)

    run(_case())


@pytest.mark.boundary
def test_pages_do_not_overlap() -> None:
    """第一页与第二页的 id 集合必须不相交。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for _ in range(6):
                await make_product(api)
            page1 = await api.ok("GET", "/api/v1/products?page=1&pageSize=3&sort=id")
            page2 = await api.ok("GET", "/api/v1/products?page=2&pageSize=3&sort=id")
            ids1 = {row["id"] for row in page1["list"]}
            ids2 = {row["id"] for row in page2["list"]}
            assert ids1 and ids2
            assert not (ids1 & ids2), f"分页重叠: {ids1 & ids2}"

    run(_case())


@pytest.mark.boundary
def test_sort_whitelist() -> None:
    """合法排序生效，非法排序报 40003。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for _ in range(3):
                await make_product(api)

            asc = await api.ok("GET", "/api/v1/products?pageSize=50&sort=code")
            codes = [row["code"] for row in asc["list"]]
            assert codes == sorted(codes), codes[:10]

            desc = await api.ok("GET", "/api/v1/products?pageSize=50&sort=-code")
            desc_codes = [row["code"] for row in desc["list"]]
            assert desc_codes == sorted(desc_codes, reverse=True)

            await api.fail("GET", "/api/v1/products?sort=not_a_field", 40003)
            await api.fail("GET", "/api/v1/products?sort=id;drop", 40003)

    run(_case())


@pytest.mark.boundary
def test_unknown_filter_is_ignored() -> None:
    """未知筛选字段不报错、不生效（契约：宽松忽略）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            baseline = await api.ok("GET", "/api/v1/products?pageSize=5")
            filtered = await api.ok("GET", "/api/v1/products?pageSize=5&notAField=xyz")
            assert filtered["total"] == baseline["total"]

    run(_case())


@pytest.mark.boundary
def test_keyword_filter_narrows_result() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, name="关键字专用产品")
            hit = await api.ok(
                "GET", "/api/v1/products?pageSize=50&keyword=关键字专用产品"
            )
            assert any(row["id"] == product["id"] for row in hit["list"])

            miss = await api.ok(
                "GET", "/api/v1/products?pageSize=50&keyword=绝不存在的名字"
            )
            assert miss["list"] == []
            assert miss["total"] == 0

    run(_case())


@pytest.mark.boundary
def test_ids_filter_returns_exact_set() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            first = await make_product(api, code=uniq("ID"))
            second = await make_product(api, code=uniq("ID"))
            data = await api.ok(
                "GET",
                f"/api/v1/products?ids={first['id']},{second['id']}&pageSize=50",
            )
            ids = {row["id"] for row in data["list"]}
            assert ids == {first["id"], second["id"]}, ids

    run(_case())


@pytest.mark.boundary
def test_total_pages_math() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            for path in LIST_PATHS:
                data = await api.ok("GET", f"{path}?page=1&pageSize=7")
                total, size = data["total"], data["pageSize"]
                assert size == 7
                assert data["totalPages"] == ((total + 6) // 7 if total else 0)

    run(_case())
