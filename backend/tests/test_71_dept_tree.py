"""F-SYS-002 部门管理（`/depts/*`）契约与边界用例。

补齐 `var/traceability.md` 中唯一「接口在、用例缺」的需求：
部门树物化路径（`level` / `levelPath`）、分页筛选、唯一性、删除守卫。

对齐 `docs/02` §7.1 —— 部门实现路径为 `/depts/*`（详设原写 `/departments/*`），
「移动」由 `PUT /depts/{pk}` 更新 `parentId` 覆盖。
"""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import api_of, make_client, run, tdb

CODE_DUPLICATED = 40016
REFERENCED = 40015
NOT_FOUND = 40401
VALIDATION = 40001


def _code() -> str:
    return f"D{uuid.uuid4().hex[:8].upper()}"


@pytest.mark.smoke
def test_dept_tree_materializes_parent_child(seeded):
    """T2/T4：父子部门建好后 `level` 与 `levelPath` 正确物化，树接口能还原层级。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            root_code, child_code = _code(), _code()
            root = await api.ok("POST", "/api/v1/depts",
                                json={"code": root_code, "name": "回归-一级"})
            child = await api.ok("POST", "/api/v1/depts",
                                 json={"code": child_code, "name": "回归-二级",
                                       "parentId": root["id"]})
            assert child["parentId"] == root["id"]
            assert child["level"] == 2
            assert str(child["levelPath"]).endswith(f"/{child['id']}/")
            assert str(child["levelPath"]).startswith(f"/{root['id']}/")

            tree = await api.ok("GET", "/api/v1/depts/tree")
            roots = {node["id"]: node for node in tree}
            assert root["id"] in roots
            kids = {node["id"] for node in roots[root["id"]]["children"]}
            assert child["id"] in kids

    run(_case())


@pytest.mark.contract
def test_dept_list_filter_and_detail_contract(seeded):
    """T2：列表筛选（编码精确）、详情、改名、选项四个读路径都回吐 `data`。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = _code()
            created = await api.ok("POST", "/api/v1/depts",
                                   json={"code": code, "name": "回归-筛选"})

            page = await api.ok("GET", "/api/v1/depts",
                                params={"page": 1, "pageSize": 20, "code": code})
            assert page["total"] >= 1
            assert any(row["id"] == created["id"] for row in page["list"])

            detail = await api.ok("GET", f"/api/v1/depts/{created['id']}")
            assert detail["code"] == code

            renamed = await api.ok("PUT", f"/api/v1/depts/{created['id']}",
                                   json={"name": "回归-改名"})
            assert renamed["name"] == "回归-改名"

            options = await api.ok("GET", "/api/v1/depts/options",
                                   params={"keyword": code})
            assert any(int(item["id"]) == int(created["id"])
                       for item in options)
            assert all(item["label"] for item in options)

    run(_case())


@pytest.mark.boundary
def test_dept_code_duplicate_rejected(seeded):
    """T6 边界：同租户内部门编码重复必须 40016，不产生脏数据。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = _code()
            await api.ok("POST", "/api/v1/depts",
                         json={"code": code, "name": "回归-唯一"})
            await api.fail("POST", "/api/v1/depts",
                           json={"code": code, "name": "回归-唯一-重复"},
                           code=CODE_DUPLICATED)
            rows = tdb.fetch_all(
                "SELECT id FROM dept WHERE code = ? AND is_deleted = 0", (code,))
            assert len(rows) == 1

    run(_case())


@pytest.mark.boundary
def test_dept_delete_guarded_by_children_and_users(seeded):
    """T6 边界：有下级 → 40015；不存在 → 40401；空叶子可删。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            root = await api.ok("POST", "/api/v1/depts",
                                json={"code": _code(), "name": "回归-父"})
            await api.ok("POST", "/api/v1/depts",
                         json={"code": _code(), "name": "回归-子",
                               "parentId": root["id"]})
            await api.fail("DELETE", f"/api/v1/depts/{root['id']}",
                           code=REFERENCED)
            await api.fail("DELETE", "/api/v1/depts/99999999", code=NOT_FOUND)

            leaf = await api.ok("POST", "/api/v1/depts",
                                json={"code": _code(), "name": "回归-叶"})
            await api.ok("DELETE", f"/api/v1/depts/{leaf['id']}")
            await api.fail("GET", f"/api/v1/depts/{leaf['id']}", code=NOT_FOUND)

    run(_case())


@pytest.mark.boundary
def test_dept_create_requires_name(seeded):
    """T6 边界：缺必填 `name` 必须 40001，而不是落库空名。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            await api.fail("POST", "/api/v1/depts",
                           json={"code": _code()}, code=VALIDATION)

    run(_case())
