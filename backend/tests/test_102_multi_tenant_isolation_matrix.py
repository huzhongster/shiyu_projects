"""多租户隔离矩阵：5 个行业共享同一套库、同一套表，行级隔离。

前面的 ``test_97`` ~ ``test_101`` 每个文件证明「某个行业的业务链路能在自己的租户里跑通」；
本文件反过来证明**共享**这件事本身是安全的——所有租户写的是同一张
``product`` / ``work_order`` / ``stock_balance`` 表，靠 ``tenant_id`` 一行一行隔开：

============================  ==================================================
MT-20  同一库里 5 个行业共存      主键互不相同，令牌各落各的租户
MT-21  相同编码可以并存           同叫 ``P001`` / ``E001``，各租户各取各的
MT-22  编号流水按租户独立          ``number_serial`` 一行一个租户，号码各自递增
MT-23  跨租户读一律 40401         14 个资源逐个探，且不改动属主数据
MT-24  跨租户写一律 40401         建单 / 派工 / 报工 / 改 / 删都拦
MT-25  能力开关按租户生效          A 关掉不影响 B
MT-26  同名账号可登录 5 个租户      5 张令牌 5 个 tenantId，互相看不到
MT-27  库存按租户分离且守恒        同一物料同仓库，各算各的账
============================  ==================================================

判断标准（与验收文档一致）：跨租户访问必须返回 ``40401`` 而不是 ``403``，
即**不泄露「这条数据存在」**这一信息。
"""

from __future__ import annotations

import pytest

import tests.factories as f
from tests.conftest import ADMIN_ACCOUNT, ADMIN_PASSWORD, make_client, run
from tests.support import tenants as mt

NOT_FOUND = 40401
FEATURE_DISABLED = 40307

#: 参与隔离矩阵的 5 个行业（食品饮料本轮不纳入）
COMPANY = [
    ("MTMETAL", mt.INDUSTRY_METAL),
    ("MTPLASTIC", mt.INDUSTRY_PLASTIC),
    ("MTGARMENT", mt.INDUSTRY_GARMENT),
    ("MTELECTRON", mt.INDUSTRY_ELECTRON),
    ("MTCHEMICAL", mt.INDUSTRY_CHEMICAL),
]


@pytest.fixture(scope="module", autouse=True)
def _release_tenants():
    """模块跑完把 5 个行业租户全部从库里删掉。

    测试库是**会话级共享**的：``test_11_invariants`` 会全库扫描台账/单号，
    ``test_95_agents_patrol`` 会扫业务数据找问题项。留下 5 个租户的数据，
    这两类用例就会把「别人的数据」当成脏数据报错——单跑绿、跑全量红。
    """
    yield
    mt.release(*(code for code, _industry in COMPANY))


async def _scenes(client) -> list[mt.Tenant]:
    """按需开户 5 个租户（进程内复用，不重复写库）。"""
    return [await mt.scene(client, industry=industry, tenant_code=code)
            for code, industry in COMPANY]


# ============================================================ MT-20 共存
def test_mt20_five_industries_coexist_in_one_database() -> None:
    """5 个行业租户共用同一个库：主键唯一、令牌各落各的、编码可区分。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            ids = [t.id for t in tenants]
            assert len(set(ids)) == 5, ids
            assert all(t.id > 0 for t in tenants), ids

            for t in tenants:
                profile = await mt.me(t.api)
                assert int(profile["tenantId"]) == t.id, profile
                assert profile["tenantCode"] == t.code, profile
                assert profile["tenantCode"] != "F001", profile

            # 落库位置：同一张 tenant 表、同一个库文件
            codes = [row["code"] for row in mt.tdb.fetch_all(
                "SELECT code FROM tenant ORDER BY id")]
            for t in tenants:
                assert t.code in codes, codes
            assert "F001" in codes, codes
            assert mt.tdb.scalar("SELECT COUNT(*) FROM tenant") >= 6

    run(_case())


# ============================================================ MT-21 同码并存
def test_mt21_same_master_codes_coexist_with_distinct_ids() -> None:
    """同叫 P001 / E001 的物料与员工，5 个租户各有一份，互不覆盖。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            # 主租户（F001）的播种 P001，先用主键记下来：下面要证明它没被动过
            main_p001 = mt.tdb.scalar(
                "SELECT p.id FROM product p JOIN tenant tt ON tt.id = p.tenant_id "
                "WHERE tt.code = 'F001' AND p.code = 'P001'")
            assert main_p001 is not None, "主租户没有播种产品 P001"
            product_ids: dict[int, int] = {}
            employee_ids: dict[int, int] = {}
            for t in tenants:
                unit = await t.unit("PCS")
                product = await mt.make_product(t.api, unit_id=unit, code="P001",
                                                name=f"P001-{t.code}")
                employee = await mt.make_employee(t.api, employee_no="E001",
                                                  name=f"E001-{t.code}")
                product_ids[t.id] = int(product["id"])
                employee_ids[t.id] = int(employee["id"])

            assert len(set(product_ids.values())) == 5, product_ids
            assert len(set(employee_ids.values())) == 5, employee_ids

            # 各租户按编码取回的只能是自己的那条
            for t in tenants:
                mine = await t.api.ok("GET", "/api/v1/products/by-code/P001")
                assert int(mine["id"]) == product_ids[t.id], (t.code, mine)
                assert mine["name"] == f"P001-{t.code}", mine

            # 库内事实：我建的 5 行 P001 各占一个主键，主租户那行原封不动。
            # 注意库里还有**别的用例**建的租户也带 P001，所以只能按主键比对，
            # 不能断言「全库的 P001 只有我 5 行 + 主租户 1 行」——那是顺序依赖。
            rows = mt.tdb.fetch_all(
                "SELECT id, tenant_id FROM product WHERE code = 'P001'")
            mine = [row for row in rows if int(row["tenant_id"]) in product_ids]
            assert len(mine) == 5, rows
            assert len({int(row["id"]) for row in mine}) == 5, "5 个租户共用了一行"
            assert any(int(row["id"]) == int(main_p001) and
                       int(row["tenant_id"]) not in product_ids
                       for row in rows), "主租户的 P001 丢了"
            assert len({int(row["id"]) for row in rows}) == len(rows), "主键重复"

    run(_case())


# ============================================================ MT-22 号码独立
def test_mt22_numbering_sequence_is_per_tenant() -> None:
    """工单号由各租户自己的 ``number_serial`` 计数器发放，互不占号。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            for t in tenants:
                unit = await t.unit("PCS")
                product = await mt.make_product(t.api, unit_id=unit)

                # 先建一张：流水记录行由第一次取号时才落库
                first = await mt.make_work_order(t.api, product["id"], qty=1)
                rows = mt.number_serial_rows(t.id, "work_order")
                assert len(rows) == 1, (t.code, rows)     # 一个租户一条计数器
                before = int(rows[0]["next_value"])

                second = await mt.make_work_order(t.api, product["id"], qty=1)
                after = int(mt.number_serial_rows(t.id, "work_order")[0]["next_value"])

                assert after == before + 1, (t.code, before, after)
                assert first["woNo"].endswith(f"{before - 1:04d}"), (
                    t.code, first["woNo"], before - 1)
                assert second["woNo"].endswith(f"{before:04d}"), (
                    t.code, second["woNo"], before)
                assert first["woNo"][:2] == "WO", first["woNo"]
                assert int(second.get("tenantId") or t.id) == t.id

            # 5 个租户各占一行计数器：规则键相同，tenant_id 与主键都不同
            owner_rows = [mt.number_serial_rows(t.id, "work_order") for t in tenants]
            assert all(len(rows) == 1 for rows in owner_rows), owner_rows
            assert len({int(rows[0]["id"]) for rows in owner_rows}) == 5, owner_rows

    run(_case())


# ============================================================ MT-23 跨租户读
async def _metal_probe_kit(t: mt.Tenant) -> list[tuple[str, str]]:
    """在金属租户里造一份「全资源样本」，返回 [(标签, GET 路径)]。"""
    api = t.api
    unit = await t.unit("PCS")
    warehouse = await t.warehouse("WH01")
    product = await mt.make_product(api, unit_id=unit, traceMode="BATCH")
    process = await mt.make_process(api, name="隔离验证工序")
    route = await mt.make_route(api, product["id"], names=("隔离验证工序",),
                                process_ids=[process["id"]])
    bom = await mt.make_bom(api, product["id"],
                            [{"materialId": product["id"], "qty": 1}])
    employee = await mt.make_employee(api)
    scheme = await mt.make_pay_scheme(api)
    customer = await t.customer("C001")
    supplier = await t.supplier("S001")
    stock = await mt.stock_in(api, product["id"], 5, warehouse_id=warehouse,
                             batch_no=f"BT-PROBE-{t.code}")
    wo = await mt.make_work_order(api, product["id"], qty=3, route_id=route["id"])
    await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
    task = (await f.list_tasks(api, wo["id"]))[0]
    task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                        json={"assigneeType": "EMPLOYEE",
                              "assigneeId": employee["id"]})
    if task["status"] != "RUNNING":
        task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
    report = await f.make_report(api, task["id"], goodQty=1,
                                 reporterId=employee["id"])

    return [
        ("产品", f"/api/v1/products/{product['id']}"),
        ("工序", f"/api/v1/processes/{process['id']}"),
        ("工艺路线", f"/api/v1/routes/{route['id']}"),
        ("BOM", f"/api/v1/boms/{bom['id']}"),
        ("员工", f"/api/v1/employees/{employee['id']}"),
        ("计件方案", f"/api/v1/pay-schemes/{scheme['id']}"),
        ("客户", f"/api/v1/customers/{customer}"),
        ("供应商", f"/api/v1/suppliers/{supplier}"),
        ("单位", f"/api/v1/units/{unit}"),
        ("仓库", f"/api/v1/warehouses/{warehouse}"),
        ("出入库单", f"/api/v1/stock/orders/{stock['id']}"),
        ("工单", f"/api/v1/work-orders/{wo['id']}"),
        ("工序任务", f"/api/v1/tasks/{task['id']}"),
        ("报工单", f"/api/v1/work-reports/{report['id']}"),
    ]


def test_mt23_cross_tenant_reads_are_not_found() -> None:
    """14 个资源逐个从「别的租户」读取：一律 40401，且属主数据完好。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            metal = tenants[0]
            probes = await _metal_probe_kit(metal)

            product_probe = probes[0][1]
            before = await metal.api.ok("GET", product_probe)

            for other in tenants[1:]:
                for label, path in probes:
                    body = await other.api.fail("GET", path, NOT_FOUND)
                    assert body["code"] == NOT_FOUND, (other.code, label, body)

            after = await metal.api.ok("GET", product_probe)
            assert after["id"] == before["id"]
            assert after["name"] == before["name"]
            assert after["code"] == before["code"]

            # 属主仍然读得到它们（不是被误删/误改）
            for label, path in probes:
                row = await metal.api.ok("GET", path)
                assert row.get("id"), (label, row)

    run(_case())


# ============================================================ MT-24 跨租户写
def test_mt24_cross_tenant_writes_are_rejected_without_side_effects() -> None:
    """拿别人的主键做写操作：建单 / 派工 / 报工 / 改 / 删全部 40401 且不留痕。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            metal, plastic = tenants[0], tenants[1]
            probes = await _metal_probe_kit(metal)
            paths = dict(probes)
            product_id = int(paths["产品"].rsplit("/", 1)[1])
            wo_id = int(paths["工单"].rsplit("/", 1)[1])
            task_id = int(paths["工序任务"].rsplit("/", 1)[1])
            report_id = int(paths["报工单"].rsplit("/", 1)[1])

            snapshot = {
                "products": mt.count_of("product", metal.id),
                "work_orders": mt.count_of("work_order", metal.id),
                "work_reports": mt.count_of("work_report", metal.id),
            }
            wo_before = await metal.api.ok("GET", f"/api/v1/work-orders/{wo_id}")

            # 对照：塑料租户读自己的主数据是正常的（避免把 40401 归因到权限上）
            assert int(await plastic.unit("PCS")) > 0

            # 1) 拿别人的物料建单
            await plastic.api.fail("POST", "/api/v1/work-orders", NOT_FOUND,
                                   json={"productId": product_id, "planQty": 5})
            # 2) 拿别人的任务派工
            await plastic.api.fail(
                "POST", f"/api/v1/tasks/{task_id}/dispatch", NOT_FOUND,
                json={"assigneeType": "EMPLOYEE", "assigneeId": 1})
            # 3) 往别人的任务报工
            employee = await mt.make_employee(plastic.api)
            await plastic.api.fail("POST", "/api/v1/work-reports", NOT_FOUND,
                                   json={"taskId": task_id, "goodQty": 1,
                                         "reporterId": employee["id"]})
            # 4) 改 / 删别人的资料
            await plastic.api.fail("PUT", f"/api/v1/products/{product_id}", NOT_FOUND,
                                   json={"name": "被别的租户改掉了"})
            await plastic.api.fail("DELETE", f"/api/v1/products/{product_id}", NOT_FOUND)
            # 5) 审批别人的报工
            await plastic.api.fail("POST",
                                   f"/api/v1/work-reports/{report_id}/approve",
                                   NOT_FOUND, json={})
            # 6) 用别人的产品做库存单
            warehouse = await plastic.warehouse("WH01")
            await plastic.api.fail("POST", "/api/v1/stock/orders", NOT_FOUND,
                                   params={"confirm": "true"},
                                   json={"orderType": "IN", "warehouseId": warehouse,
                                         "lines": [{"productId": product_id, "qty": 1,
                                                    "price": 1}]})

            assert mt.count_of("product", metal.id) == snapshot["products"]
            assert mt.count_of("work_order", metal.id) == snapshot["work_orders"]
            assert mt.count_of("work_report", metal.id) == snapshot["work_reports"]
            wo_after = await metal.api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert wo_after["status"] == wo_before["status"], wo_after
            product_after = await metal.api.ok("GET", f"/api/v1/products/{product_id}")
            assert product_after["name"] != "被别的租户改掉了", product_after

    run(_case())


# ============================================================ MT-25 能力开关
def test_mt25_feature_toggle_is_per_tenant() -> None:
    """服装关掉 SERIAL 只影响服装：电子租户的序列号入库照旧。"""

    async def _case() -> None:
        async with make_client() as client:
            garment = await mt.scene(client, industry=mt.INDUSTRY_GARMENT,
                                     tenant_code="MTGARMENT")
            electron = await mt.scene(client, industry=mt.INDUSTRY_ELECTRON,
                                      tenant_code="MTELECTRON")
            try:
                await mt.ensure_features(garment.api, SERIAL=False)
                assert (await mt.feature_map(garment.api)).get("SERIAL") is False
                assert (await mt.feature_map(electron.api)).get("SERIAL") is True

                g_unit = await garment.unit("PCS")
                g_product = await mt.make_product(garment.api, unit_id=g_unit,
                                                 traceMode="SERIAL")
                g_warehouse = await garment.warehouse("WH01")
                await garment.api.fail(
                    "POST", "/api/v1/stock/orders", FEATURE_DISABLED,
                    params={"confirm": "true"},
                    json={"orderType": "IN", "warehouseId": g_warehouse,
                          "lines": [{"productId": g_product["id"], "qty": 1,
                                     "price": 1, "serialNos": [f"SN-{f.uniq('G')}"]}]})

                e_unit = await electron.unit("PCS")
                e_product = await mt.make_product(electron.api, unit_id=e_unit,
                                                  traceMode="SERIAL")
                e_warehouse = await electron.warehouse("WH01")
                serial = f.uniq("SN-E-")
                await mt.stock_in(electron.api, e_product["id"], 1,
                                  warehouse_id=e_warehouse, serial_nos=[serial])
                assert serial in mt.serial_nos(electron.id, e_product["id"])
            finally:
                await mt.ensure_features(garment.api, SERIAL=True)
            assert (await mt.feature_map(garment.api)).get("SERIAL") is True

    run(_case())


# ============================================================ MT-26 同名账号
def test_mt26_same_account_can_log_into_five_tenants() -> None:
    """同一个账号名 + 同一个密码，在 5 个租户下各登录一次，各拿一张自己的令牌。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            tokens: set[str] = set()
            tenant_ids: set[int] = set()
            fresh: list[mt.Api] = []
            for t in tenants:
                # 登录会吊销该账号的旧会话，所以这里必须用新令牌继续，不能再拿 t.api
                api = await mt.login_into(client, t.code, account=mt.DEFAULT_ADMIN,
                                          password=mt.DEFAULT_PASSWORD, device="WEB")
                profile = await mt.me(api)
                assert int(profile["tenantId"]) == t.id, (t.code, profile)
                assert profile["account"] == mt.DEFAULT_ADMIN, profile
                tokens.add(api.token)
                tenant_ids.add(int(profile["tenantId"]))
                fresh.append(api)
            assert len(tokens) == 5, "同名账号在 5 个租户下应拿到 5 张不同令牌"
            assert len(tenant_ids) == 5, tenant_ids

            # 令牌各看各的：同一个令牌只能看到自己租户的 P001
            for t, api in zip(tenants, fresh):
                mine = await api.ok("GET", "/api/v1/products/by-code/P001")
                assert mine["name"] == f"P001-{t.code}", (t.code, mine)

            # 不带租户码时按「默认主租户 + 主租户账号」解析：验证租户的账号登不进去
            body = await mt.Api(client).fail(
                "POST", "/api/v1/auth/login", 40104,
                json={"account": mt.DEFAULT_ADMIN, "password": mt.DEFAULT_PASSWORD})
            assert body["code"] == 40104, body

            default_login = await mt.Api(client).ok(
                "POST", "/api/v1/auth/login",
                json={"account": ADMIN_ACCOUNT, "password": ADMIN_PASSWORD})
            assert default_login.get("accessToken"), default_login
            default_profile = await mt.me(
                mt.Api(client, default_login["accessToken"]))
            assert default_profile["tenantCode"] not in {t.code for t in tenants}, (
                "未指定 tenantCode 时不应落到验证租户上", default_profile)

    run(_case())


# ============================================================ MT-27 库存分离
def test_mt27_stock_balances_are_isolated_and_conserved() -> None:
    """同一物料编码、同一仓库编码，两个租户各算各的账，互不串味。"""

    async def _case() -> None:
        async with make_client() as client:
            tenants = await _scenes(client)
            metal, chemical = tenants[0], tenants[4]
            plan = {t.id: 10 for t in tenants}
            plan[metal.id] = 100
            plan[chemical.id] = 200
            product_codes = "X-ISOLATION"
            product_ids: dict[int, int] = {}
            for t in tenants:
                unit = await t.unit("KG" if t.id == chemical.id else "PCS")
                product = await mt.make_product(t.api, unit_id=unit,
                                                code=product_codes,
                                                name=f"{product_codes}-{t.code}",
                                                traceMode="NONE")
                product_ids[t.id] = int(product["id"])
                warehouse = await t.warehouse("WH01")
                await mt.stock_in(t.api, product["id"], plan[t.id],
                                  warehouse_id=warehouse,
                                  batch_no=f"BT-ISO-{t.code}")

            for t in tenants:
                expected = plan[t.id]
                assert mt.balance_of(t.id, product_ids[t.id]) == mt.d(expected), t.code
                mt.assert_conserved(t.id, product_ids[t.id], expected=expected,
                                    label=f"库存隔离-{t.code}")
                # 库存列表里只出现自己的物料主键
                payload = await t.api.ok("GET", "/api/v1/stock/balances",
                                         params={"pageSize": 200})
                ids = {int(row["productId"]) for row in mt.rows_of(payload)
                       if row.get("productId")}
                assert product_ids[t.id] in ids, (t.code, ids)
                foreign = ids - {product_ids[t.id]}
                own = {int(row["id"]) for row in mt.tdb.fetch_all(
                    "SELECT id FROM product WHERE tenant_id = ?", (t.id,))}
                assert foreign <= own, (t.code, foreign - own)

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
