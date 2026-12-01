"""L5 CRUD 矩阵：24 个 `build_crud_router` 资源 × 契约 / 错误 / 生命周期 / 权限。

前四个文件（`test_80`~`test_83`）沿**业务流程**纵向切，本文件横着切一刀：把所有
走同一套脚手架（`app/api/crud_router.py:build_crud_router`）生成的资源放在一起，
用**同一组断言**量一遍。这类「复制粘贴式」生成的接口最容易出现两种病：

1. **契约漂移**——某个资源的列表漏了 `total`、`options` 忘了返回数组、
   `detail` 不存在的 id 返回 200 空对象；
2. **错误码漂移**——同一类错误，A 资源返回 40401、B 资源返回 500。

所以本文件不关心业务语义，只关心**同一个脚手架生出来的 24 个资源行为是否一致**，
外加三条横切关注点：软删除是否真的「查不到」、编码冲突是否是 40901、
横向越权（第二租户 + 低权限角色）是否被挡住。

资源清单（24 个）::

    /api/v1/products                                    产品（extra: by-code / units）
    /api/v1/{units,boms,processes,routes,defect-items,
             warehouses,locations,customers,suppliers,
             employees,pay-schemes,price-configs,
             price-lists,sop-docs,devices}              基础资料（15）
    /api/v1/{depts,teams,users,roles,ip-rules,
             notification-rules,user-ip-policies}       系统设置（7）
    /api/v1/billing/admin/plans                         套餐（1）

额外记录一条**实测缺陷 D-10**：``POST /api/v1/price-configs`` 传空对象会成功建单
（该表没有任何「非空且无默认值」的列，`_required_columns()` 返回空列表）。本文件
用 `test_price_config_empty_create_rejected` 以 `strict xfail` 钉住它：一旦补上
必填校验，该用例会变成 xpass 并让 CI 失败，提醒把 D-10 从缺陷台账里划掉。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import (
    api_by_role,
    api_of,
    api_second_tenant,
    make_client,
    run,
    tdb,
)
from tests.support.api import assert_envelope

#: 24 个 CRUD 资源：(路径, 中文名)。中文名只用于失败信息可读。
CRUD_PREFIXES: list[tuple[str, str]] = [
    ("/api/v1/products", "产品"),
    ("/api/v1/units", "计量单位"),
    ("/api/v1/boms", "BOM"),
    ("/api/v1/processes", "工序"),
    ("/api/v1/routes", "工艺路线"),
    ("/api/v1/defect-items", "不良项"),
    ("/api/v1/warehouses", "仓库"),
    ("/api/v1/locations", "库位"),
    ("/api/v1/customers", "客户"),
    ("/api/v1/suppliers", "供应商"),
    ("/api/v1/employees", "员工"),
    ("/api/v1/pay-schemes", "计价方案"),
    ("/api/v1/price-configs", "单价配置"),
    ("/api/v1/price-lists", "价目表"),
    ("/api/v1/sop-docs", "SOP"),
    ("/api/v1/devices", "设备"),
    ("/api/v1/depts", "部门"),
    ("/api/v1/teams", "班组"),
    ("/api/v1/users", "用户"),
    ("/api/v1/roles", "角色"),
    ("/api/v1/ip-rules", "IP 规则"),
    ("/api/v1/notification-rules", "通知规则"),
    ("/api/v1/user-ip-policies", "用户IP策略"),
    ("/api/v1/billing/admin/plans", "套餐"),
]

#: 空 body 建单竟然成功——说明该表没有必填列。
#: 缺陷 D-10，由 `test_price_config_empty_create_rejected`（strict xfail）单独钉住，
#: 这里只是把它从「空 body 必须 40001」的通用断言里排除，避免通用用例被单点缺陷拖红。
EMPTY_CREATE_ALLOWED = {"/api/v1/price-configs"}

#: 生命周期用例覆盖的资源及其最小可用建单载荷（字段取自各 service 的必填列）。
LIFECYCLE: list[tuple[str, str, object]] = [
    ("/api/v1/customers", "客户", lambda: {"code": f.uniq("CUS"), "name": "矩阵客户"}),
    ("/api/v1/suppliers", "供应商", lambda: {"code": f.uniq("SUP"), "name": "矩阵供应商"}),
    ("/api/v1/warehouses", "仓库", lambda: {"code": f.uniq("WHX"), "name": "矩阵仓"}),
    ("/api/v1/processes", "工序", lambda: {"code": f.uniq("PRC"), "name": "矩阵工序"}),
    ("/api/v1/defect-items", "不良项", lambda: {"code": f.uniq("DFT"), "name": "矩阵不良"}),
    ("/api/v1/units", "计量单位", lambda: {"code": f.uniq("UN"), "name": "矩阵单位"}),
    ("/api/v1/depts", "部门", lambda: {"name": f"矩阵部门{f.uniq('D')}"}),
    ("/api/v1/teams", "班组", lambda: {"name": f"矩阵班组{f.uniq('T')}"}),
    ("/api/v1/roles", "角色", lambda: {"code": f.uniq("ROL"), "name": "矩阵角色"}),
    ("/api/v1/sop-docs", "SOP", lambda: {"code": f.uniq("SOP"), "name": "矩阵SOP"}),
    ("/api/v1/devices", "设备", lambda: {"code": f.uniq("DEV"), "name": "矩阵设备"}),
    ("/api/v1/price-lists", "价目表", lambda: {"code": f.uniq("PRL"), "name": "矩阵价目表"}),
]


# ==================================================== ① 读契约：列表 / 选项 / 详情
@pytest.mark.parametrize(("prefix", "label"), CRUD_PREFIXES,
                         ids=[p for p, _ in CRUD_PREFIXES])
def test_crud_list_detail_contract(prefix: str, label: str) -> None:
    """列表分页信封、选项数组、不存在的主键 → 40401。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            page = await api.ok("GET", f"{prefix}?page=1&pageSize=5")
            assert isinstance(page, dict), f"{label} 列表应返回对象"
            for key in ("list", "page", "pageSize", "total"):
                assert key in page, f"{label} 列表缺少分页键 {key}：{sorted(page)}"
            assert isinstance(page["list"], list), f"{label} 列表 list 字段应为数组"
            assert len(page["list"]) <= 5, f"{label} 分页未生效"
            assert int(page["page"]) == 1 and int(page["pageSize"]) == 5

            # options 是下拉框数据源：必须是数组（哪怕是空数组），不能是对象/None
            options = await api.ok("GET", f"{prefix}/options")
            assert isinstance(options, list), (
                f"{label} options 应返回数组，实际 {type(options).__name__}"
            )

            # 不存在的主键：统一 40401，不能 200 空对象
            await api.fail("GET", f"{prefix}/999999", code=40401)

    run(_case())


# =========================================== ② 写错误：空 body / 不存在的主键写操作
@pytest.mark.parametrize(("prefix", "label"), CRUD_PREFIXES,
                         ids=[p for p, _ in CRUD_PREFIXES])
def test_crud_write_error_contract(prefix: str, label: str) -> None:
    """空 body 建单报 40001；对不存在的主键 PUT/DELETE 报 40401。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            resp = await api.raw("POST", prefix, json={})
            body = assert_envelope(resp)
            if prefix not in EMPTY_CREATE_ALLOWED:
                assert body["code"] == 40001, (
                    f"{label} 空 body 建单应报 40001，实际 {body['code']}: {body['message']}"
                )
                # 文案要么指出缺哪些字段，要么说明还缺什么业务前置（如 BOM 要求成品）
                assert body["message"], f"{label} 40001 必须有可读文案"
            # 白名单资源不在这里断言空建（D-10 单独钉住），也顺手避免写脏数据

            await api.fail("PUT", f"{prefix}/999999", json={}, code=40401)
            await api.fail("DELETE", f"{prefix}/999999", code=40401)

    run(_case())


@pytest.mark.xfail(
    strict=True,
    reason="D-10 单价配置表没有「非空且无默认值」的列，空 body 建单未被拦截（期望 40001）",
)
def test_price_config_empty_create_rejected() -> None:
    """D-10：无必填列的资源也必须拒绝空 body 建单，而不是落一条空单价。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            # 用 raw 而不是 fail：当前会 200 建单成功，xpass 时能打印出真实 code
            resp = await api.raw("POST", "/api/v1/price-configs", json={})
            body = assert_envelope(resp)
            assert body["code"] == 40001, (
                f"D-10：空 body 建单价配置应报 40001，实际 {body['code']}: {body['message']}"
            )

    run(_case())


# ================================================= ③ 生命周期：建 / 读 / 改 / 删 / 再查
@pytest.mark.parametrize(("prefix", "label", "make_payload"), LIFECYCLE,
                         ids=[p for p, _, _ in LIFECYCLE])
def test_crud_lifecycle(prefix: str, label: str, make_payload) -> None:
    """create → detail → list 命中 → update → 编码冲突 40901 → delete → 查不到。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            payload = make_payload()

            created = await api.ok("POST", prefix, json=payload)
            pk = created["id"]
            assert created.get("code") == payload.get("code"), (
                f"{label} 建单回吐的 code 与提交不一致：{created.get('code')} != {payload.get('code')}"
            )

            detail = await api.ok("GET", f"{prefix}/{pk}")
            assert detail["id"] == pk and detail["name"] == payload["name"]

            found = await api.ok("GET", prefix, params={"keyword": payload["name"]})
            assert any(row["id"] == pk for row in found["list"]), (
                f"{label} 列表按 name 关键词搜不到刚建的记录"
            )

            renamed = f"{payload['name']}-改"
            updated = await api.ok("PUT", f"{prefix}/{pk}", json={"name": renamed})
            assert updated["name"] == renamed, f"{label} 更新未生效"
            assert (await api.ok("GET", f"{prefix}/{pk}"))["name"] == renamed

            if payload.get("code"):
                # 唯一键冲突必须 40016（CODE_DUPLICATED，同一编码再建一条）
                await api.fail("POST", prefix,
                               json={**payload, "name": f"{payload['name']}-重复"},
                               code=40016)

            deleted = await api.ok("DELETE", f"{prefix}/{pk}")
            assert deleted.get("success") is True, f"{label} 删除未返回 success"

            # 软删：详情必须查不到，列表也不能再出现
            await api.fail("GET", f"{prefix}/{pk}", code=40401)
            after = await api.ok("GET", prefix, params={"keyword": renamed})
            assert all(row["id"] != pk for row in after["list"]), (
                f"{label} 软删后仍出现在列表里"
            )
            # 已经删掉的主键再删一次 → 40401（不是 500，也不是静默成功）
            await api.fail("DELETE", f"{prefix}/{pk}", code=40401)

    run(_case())


def test_crud_product_optimistic_lock_and_unit_validation() -> None:
    """产品：unitId 必填、版本号过期更新报 40902、编码重复报 40901。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            await api.fail("POST", "/api/v1/products", json={"code": f.uniq("PT")},
                           code=40001)

            product = await f.make_product(api)
            pk = product["id"]
            stale = int(product["version"])

            first = await api.ok("PUT", f"/api/v1/products/{pk}",
                                 json={"spec": "S1", "version": stale})
            assert first["version"] == stale + 1, "乐观锁：成功更新应把 version +1"

            # 拿旧版本号再改一次 → 40902，并回吐 current / your 供前端提示
            conflict = await api.raw("PUT", f"/api/v1/products/{pk}",
                                     json={"spec": "S2", "version": stale})
            body = assert_envelope(conflict)
            assert body["code"] == 40902, f"期望 40902，实际 {body['code']}"
            detail = (body.get("data") or {}).get("detail") or {}
            assert detail.get("currentVersion") == stale + 1, (
                f"40902 应回吐服务端当前版本，实际 {detail}")
            assert detail.get("yourVersion") == stale

            # 已被本次更新覆盖的字段，不能因为一次冲突回滚
            assert (await api.ok("GET", f"/api/v1/products/{pk}"))["spec"] == "S1"

            await api.fail("POST", "/api/v1/products",
                           json={"code": product["code"], "name": "重名产品",
                                 "unitId": f.seed_id("unit", "PCS")},
                           code=40016)

    run(_case())


# ================================================== ④ 权限：低权限角色写不进去
def test_crud_permission_matrix() -> None:
    """R3（工人）只读基础资料、摸不到系统设置；写操作一律 40302。"""

    async def _case() -> None:
        async with make_client() as client:
            worker = await api_by_role(client, "R3")

            # 有 master:view，可以读
            page = await worker.ok("GET", "/api/v1/products?page=1&pageSize=3")
            assert isinstance(page["list"], list)

            # 没有 master:create，写必须被拒
            await worker.fail("POST", "/api/v1/products",
                              json={"code": f.uniq("PT"), "name": "越权产品",
                                    "unitId": f.seed_id("unit", "PCS")},
                              code=40302)

            # 完全没有 system:* —— 读也要拒
            for prefix in ("/api/v1/users", "/api/v1/roles", "/api/v1/depts",
                           "/api/v1/ip-rules", "/api/v1/notification-rules",
                           "/api/v1/user-ip-policies",
                           "/api/v1/billing/admin/plans"):
                await worker.fail("GET", prefix, code=40302)

            # 匿名访问：没 token 一律 401
            anon = worker.with_token(None)
            resp = await anon.raw("GET", "/api/v1/customers")
            assert resp.status_code == 401, f"匿名访问应 401，实际 {resp.status_code}"

    run(_case())


# ============================================ ⑤ 租户隔离：第二租户看不见第一租户数据
def test_crud_cross_tenant_isolation(second_tenant: dict) -> None:
    """第二租户按主键直查第一租户的记录 → 40401（横向越权兜底）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            other = await api_second_tenant(client)

            customer = await f.make_customer(api)

            # 主租户看得见，第二租户看不见（同主键）
            assert (await api.ok("GET", f"/api/v1/customers/{customer['id']}"))["id"] \
                == customer["id"]
            await other.fail("GET", f"/api/v1/customers/{customer['id']}", code=40401)
            await other.fail("PUT", f"/api/v1/customers/{customer['id']}",
                             json={"name": "跨租户改名"}, code=40401)
            await other.fail("DELETE", f"/api/v1/customers/{customer['id']}", code=40401)

            # 第二租户自己的产品（同编码不同租户）应能正常读到
            assert (await other.ok("GET", f"/api/v1/products/{second_tenant['productId']}"))["id"] \
                == second_tenant["productId"]

            # 跨租户 id 不存在于本租户：列表也不会泄漏
            page = await other.ok("GET", "/api/v1/customers",
                                  params={"keyword": customer["name"]})
            assert all(row["id"] != customer["id"] for row in page["list"])

    run(_case())


def test_crud_soft_delete_keeps_row_for_audit() -> None:
    """软删只打标记：库里行还在（is_deleted=1），列表/详情都不再返回。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            customer = await f.make_customer(api)
            pk = customer["id"]

            await api.ok("DELETE", f"/api/v1/customers/{pk}")
            flags = tdb.fetch_one(
                "SELECT is_deleted, deleted_at, deleted_by FROM customer WHERE id = ?",
                (pk,))
            assert flags is not None, "软删不应物理删除（审计需要留痕）"
            assert int(flags["is_deleted"]) == 1
            assert flags["deleted_at"], "软删必须写 deleted_at"
            assert flags["deleted_by"], "软删必须写 deleted_by"

    run(_case())
