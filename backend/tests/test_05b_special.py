"""参数与通用能力边界：乐观锁、批量删除、下拉选项、按编码查询。

对应计划 item 15（``test_05b_special.py``）。这些语义在
``docs/02_接口总览与规范.md`` §1.6 / §1.8 有统一约定，所有 CRUD 资源共享。
"""

from __future__ import annotations

from tests.conftest import api_of, make_client, run
from tests.factories import make_unit, uniq


# --------------------------------------------------------------------------- 乐观锁
def test_update_with_stale_version_returns_40902() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            unit = await make_unit(api)
            detail = await api.ok("GET", f"/api/v1/units/{unit['id']}")
            assert detail["version"] == 1

            # 正常携带当前版本 → 成功且版本递增
            updated = await api.ok("PUT", f"/api/v1/units/{unit['id']}", json={
                "name": "改后单位", "version": detail["version"],
            })
            assert updated["name"] == "改后单位"
            assert updated["version"] == detail["version"] + 1

            # 再用旧版本提交 → 40902，并回吐当前版本
            body = await api.fail("PUT", f"/api/v1/units/{unit['id']}", 40902, json={
                "name": "冲突改名", "version": detail["version"],
            })
            assert body["data"]["detail"]["currentVersion"] == updated["version"]
            assert body["data"]["detail"]["yourVersion"] == detail["version"]

            # 数据未被覆盖
            fresh = await api.ok("GET", f"/api/v1/units/{unit['id']}")
            assert fresh["name"] == "改后单位"

    run(_case())


def test_update_without_version_skips_optimistic_lock() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            unit = await make_unit(api)
            first = await api.ok("PUT", f"/api/v1/units/{unit['id']}", json={"name": "甲"})
            second = await api.ok("PUT", f"/api/v1/units/{unit['id']}", json={"name": "乙"})
            assert second["name"] == "乙"
            assert second["version"] > first["version"]

    run(_case())


# --------------------------------------------------------------------------- 批量删除
def test_batch_delete_mixes_success_and_failure() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            alive = await make_unit(api)
            gone = await make_unit(api)
            await api.ok("DELETE", f"/api/v1/units/{gone['id']}")

            result = await api.ok("POST", "/api/v1/units/batch-delete", json={
                "ids": [alive["id"], gone["id"], 999999],
            })
            assert result["success"] == [alive["id"]]
            failed = {row["id"]: row for row in result["failed"]}
            assert set(failed) == {gone["id"], 999999}
            assert all(row["code"] == 40401 for row in failed.values())
            await api.fail("GET", f"/api/v1/units/{alive['id']}", 40401)

    run(_case())


def test_batch_delete_with_empty_list_is_noop() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            result = await api.ok("POST", "/api/v1/units/batch-delete", json={"ids": []})
            assert result == {"success": [], "failed": []}

    run(_case())


# --------------------------------------------------------------------------- 下拉选项
def test_options_limit_and_keyword() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            code = uniq("OPT")
            created = await make_unit(api, code=code, name="选项专用单位")

            # limit 生效（不同 limit 返回条数单调不减，且不超过 limit）
            small = await api.ok("GET", "/api/v1/units/options", params={"limit": 2})
            large = await api.ok("GET", "/api/v1/units/options", params={"limit": 200})
            assert len(small) <= 2
            assert len(small) <= len(large)

            # keyword 精确命中刚建的记录
            hit = await api.ok("GET", "/api/v1/units/options", params={"keyword": code})
            assert [row["id"] for row in hit] == [created["id"]]
            assert hit[0]["label"] == "选项专用单位"
            assert hit[0]["code"] == code

            # 关键字无命中 → 空数组（不是 404）
            miss = await api.ok("GET", "/api/v1/units/options",
                                params={"keyword": f"NOT-EXIST-{code}"})
            assert miss == []

    run(_case())


def test_options_extreme_limit_does_not_500() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            for limit in (0, -1, 1, 10000):
                body = await api.call("GET", "/api/v1/units/options",
                                      params={"limit": limit})
                assert body["code"] == 0, (limit, body)
                assert isinstance(body["data"], list)

    run(_case())


# --------------------------------------------------------------------------- 按编码查询
def test_by_code_hit_and_miss() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            code = uniq("BC")
            from tests.factories import make_product
            product = await make_product(api, code=code)

            found = await api.ok("GET", f"/api/v1/products/by-code/{code}")
            assert found["id"] == product["id"]
            assert found["code"] == code

            # 不存在 → 40401，只回吐请求的编码，不暴露内部信息
            body = await api.fail("GET", "/api/v1/products/by-code/NO-SUCH-CODE", 40401)
            assert set(body["data"]["detail"]) == {"code"}
            assert "Traceback" not in str(body)

    run(_case())


# --------------------------------------------------------------------------- 路径参数
def test_path_param_shapes_are_rejected_or_404() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            for raw in ("0", "-1", "abc", "1e9", "999999999", "%20"):
                body = await api.call("GET", f"/api/v1/units/{raw}")
                assert body["code"] in (40001, 40401), (raw, body)
                assert body["data"] is None or isinstance(body["data"], dict)

    run(_case())
