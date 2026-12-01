"""多租户 · 从「物料计量单位」开始的计件链路（MT-28…MT-33）。

为什么从单位测起
----------------

前面 6 个文件都是从「已有主单位的产品」直接建工单，等于**默认跳过了最容易算错钱
的那一步**：录入单位与计价单位不是同一个。真实车间里恰恰相反——

* 仓库按 **件** 记账，采购/发货按 **箱**（1 箱 = 12 件）；
* 注塑按 **KG** 入库，工资按 **模次/件** 结算；
* 同一物料今天按箱报、明天按件报。

只要这里换算错一次，工资、库存、任务累计三处会**同时错且都不报错**。
因此本文件的起点是 ``POST /units`` → ``PUT /products/{id}/units`` →
``POST /pay-schemes`` → 报工 → 工资，而不是直接建工单。

「正确」的 7 条判据（每条都能从接口或库里重算，不依赖写死的期望值）
--------------------------------------------------------------------

* **C1 主数据**：``1 箱 = 12 件`` 落在 ``product_unit.rate``，且每个产品**有且只有
  一个** ``is_base``；``unit.rate`` 只是兜底，不作为真相源。
* **C2 录入守恒**：报工填 ``goodQty=1, unitId=箱`` → 落库 ``good_qty=12``，
  同时留快照 ``input_qty=1 / input_unit_id=箱 / unit_rate_snapshot=12``。
  换算只发生在**入口**，主单位数量才是账。
* **C3 金额单位无关性**（最强判据）：同一产品、同一工序，
  「报 1 箱」与「报 12 件」得到的 ``wageAmount`` 必须**完全相等**。
  这条不预设单价，因此测的是换算逻辑本身，而不是我算得对不对。
* **C4 历史不可变**：改了换算率（12 → 14）之后，已存在报工的数量/金额/快照
  一个字节都不许变；新报工才按新率。
* **C5 无价不静默**：没有匹配的计价方案时 ``priceMissing=true``、
  ``wageAmount=0``，既不抛错也不"猜一个价"。
* **C6 账实守恒**：报工 12 件 → 任务 ``completedQty`` / 库存结存 / 台账净额
  都是 12，不是 1。
* **C7 租户隔离**：两个租户可以有同名单位码、同名物料码，换算率各按各的算。

C3 与 C2 的区别：C2 证明"存对了"，C3 证明"算对钱"。只有 C2 时，
一个把 ``good_qty`` 乘两次的实现照样能过。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

import tests.factories as f
from tests.conftest import make_client, run, tdb
from tests.support import tenants as mt

#: 本文件独占的租户（会话级共享临时库，跑完必须清场）
TENANT_CODE = "MTUOM"
PEER_CODE = "MTUOMB"
INDUSTRY = mt.INDUSTRY_PLASTIC

BOX_RATE = Decimal("12")
PALLET_RATE = Decimal("120")
PIECE_PRICE = Decimal("0.5")
NOT_FOUND = 40401


@pytest.fixture(scope="module", autouse=True)
def _release_tenants():
    """模块跑完把两个租户的数据删干净（含同行业对照租户）。"""
    yield
    mt.release(TENANT_CODE, PEER_CODE)


# ================================================================ 本地小工具
async def _make_unit(api, *, code: str, name: str, rate: Decimal,
                     base_id: int, dimension: str = "COUNT") -> dict:
    """建一个辅单位（如 箱/托）。``rate`` 语义：``1 <本单位> = rate <基准单位>``。"""
    return await api.ok("POST", "/api/v1/units", json={
        "code": code,
        "name": name,
        "dimension": dimension,
        "decimalPlaces": 0,
        "rate": str(rate),
        "baseUnitId": base_id,
        "status": "ACTIVE",
    })


async def _kit(t: mt.Tenant, *, price: Decimal | None = PIECE_PRICE,
               code_prefix: str = "UOM") -> dict:
    """建好「单位表 + 多单位物料 + 单工序路线 + 计件方案 + 员工」。

    刻意走**真实接口**而不是直写库：``product_unit`` 的写入路径本身
    （``PUT /products/{id}/units``）就是被测对象之一。
    """
    pcs = await t.unit("PCS")
    # 同一模块里会多次建 kit，单位码必须唯一（租户内唯一索引）
    box = await _make_unit(t.api, code=f.uniq(f"{code_prefix}-BOX"), name="箱",
                           rate=BOX_RATE, base_id=pcs)
    pallet = await _make_unit(t.api, code=f.uniq(f"{code_prefix}-PLT"), name="托",
                              rate=PALLET_RATE, base_id=pcs)

    product = await mt.make_product(
        t.api, unit_id=pcs, code=f.uniq(f"{code_prefix}-P"),
        name="注塑外壳", unitMode="MULTI", category="FINISHED",
    )
    await t.api.ok(
        "PUT", f"/api/v1/products/{product['id']}/units",
        json={"rows": [
            {"unitId": pcs, "rate": "1", "isBase": True},
            {"unitId": box["id"], "rate": str(BOX_RATE)},
            {"unitId": pallet["id"], "rate": str(PALLET_RATE)},
        ]},
    )

    process = await mt.make_process(t.api, name="注塑")
    route = await mt.make_route(
        t.api, product["id"], names=("注塑",), process_ids=[process["id"]],
    )
    scheme = None
    if price is not None:
        scheme = await mt.make_pay_scheme(
            t.api, name="注塑计件", metric="QTY", unitPrice=str(price),
            productId=product["id"],
        )
    employee = await mt.make_employee(t.api, name="计件工")
    return {
        "pcs": pcs, "box": box, "pallet": pallet,
        "product": product, "process": process, "route": route,
        "scheme": scheme, "employee": employee,
    }


async def _new_task(t: mt.Tenant, kit: dict, *, plan_qty: float = 100) -> tuple[dict, dict]:
    """建工单 → 派工 → 开工，返回 (工单, 任务)。"""
    wo = await mt.make_work_order(
        t.api, kit["product"]["id"], plan_qty, route_id=kit["route"]["id"],
    )
    tasks = await f.list_tasks(t.api, wo["id"])
    task = tasks[0]
    task = await t.api.ok(
        "POST", f"/api/v1/tasks/{task['id']}/dispatch",
        json={"assigneeType": "EMPLOYEE", "assigneeId": kit["employee"]["id"]},
    )
    # 任务开工前工单必须已开工（否则 40013「工单未开工，无法开始工序」）
    await f.start_work_order(t.api, wo["id"])
    if task["status"] != "RUNNING":
        task = await t.api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
    return wo, task


def _report_row(report_id: int, tenant_id: int) -> dict:
    """库内事实：报工行（必须带 tenant_id，避免串租）。"""
    row = tdb.fetch_all(
        "SELECT good_qty, report_qty, input_qty, input_unit_id, "
        "unit_rate_snapshot, wage_amount, metric_value, metric_unit_id, "
        "price_missing FROM work_report WHERE id = ? AND tenant_id = ?",
        (report_id, tenant_id),
    )
    assert row, f"报工行不存在 id={report_id} tenant={tenant_id}"
    return row[0]


def _dec(value) -> Decimal:
    return Decimal(str(value or 0))


# ============================================================ MT-28 单位主数据
def test_mt28_unit_matrix_is_per_tenant() -> None:
    """C1 + C7：单位换算表挂在产品上，且**同码单位在两个租户各算各的**。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            peer = await mt.scene(client, industry=INDUSTRY, tenant_code=PEER_CODE)

            kit = await _kit(t)

            # C1：接口回读——三条、基准唯一、率正确（该接口返回**裸数组**）
            rows = await t.api.ok(
                "GET", f"/api/v1/products/{kit['product']['id']}/units")
            assert isinstance(rows, list), rows
            assert len(rows) == 3, rows
            bases = [r for r in rows if r.get("isBase")]
            assert len(bases) == 1, f"基准单位必须唯一：{rows}"
            assert int(bases[0]["unitId"]) == int(kit["pcs"]), bases
            rates = {int(r["unitId"]): _dec(r["rate"]) for r in rows}
            assert rates[int(kit["box"]["id"])] == BOX_RATE, rates
            assert rates[int(kit["pallet"]["id"])] == PALLET_RATE, rates

            # C7：另一个租户用**同名单位码**建自己的箱，率不同（10 件/箱）
            peer_pcs = await peer.unit("PCS")
            peer_box = await _make_unit(
                peer.api, code=f"{kit['box']['code']}", name="箱",
                rate=Decimal("10"), base_id=peer_pcs)
            assert int(peer_box["id"]) != int(kit["box"]["id"]), (
                "同码单位在两个租户必须各自一行")

            # 两侧的库里事实互不相同，且都只属于自己
            mine = tdb.fetch_all(
                "SELECT rate, tenant_id FROM unit WHERE id = ?", (kit["box"]["id"],))
            theirs = tdb.fetch_all(
                "SELECT rate, tenant_id FROM unit WHERE id = ?", (peer_box["id"],))
            assert _dec(mine[0]["rate"]) == BOX_RATE, mine
            assert _dec(theirs[0]["rate"]) == Decimal("10"), theirs
            assert int(mine[0]["tenant_id"]) == t.id
            assert int(theirs[0]["tenant_id"]) == peer.id

    run(_case())


# ============================================================ MT-29 录入守恒
def test_mt29_input_unit_is_converted_to_base_qty() -> None:
    """C2 + C6：按箱报工 → 主单位数量、快照、任务累计三处都必须是 12。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            kit = await _kit(t)
            # 计划量 = 1 箱，报完即完工，才会触发完工入库（PROD_IN）
            _, task = await _new_task(t, kit, plan_qty=float(BOX_RATE))

            report = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 1,
                "defectQty": 0,
                "unitId": kit["box"]["id"],      # ← 按「箱」录入
            })
            row = _report_row(int(report["id"]), t.id)

            # C2：主单位数量 = 录入数量 × 换算率
            assert _dec(row["good_qty"]) == BOX_RATE, row
            assert _dec(row["input_qty"]) == Decimal("1"), row
            assert int(row["input_unit_id"]) == int(kit["box"]["id"]), row
            assert _dec(row["unit_rate_snapshot"]) == BOX_RATE, row

            # 审核后才计入任务累计（未审核的报工不推进任务）
            await t.api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit",
                           json={})
            await t.api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve",
                           json={})

            # C6：任务累计 / 库存结存同样是 12（单位只在入口存在）
            task_row = tdb.fetch_all(
                "SELECT good_qty FROM work_order_task "
                "WHERE id = ? AND tenant_id = ?",
                (task["id"], t.id),
            )[0]
            assert _dec(task_row["good_qty"]) == BOX_RATE, task_row
            assert mt.balance_of(t.id, kit["product"]["id"]) == BOX_RATE, (
                "完工入库数量应为 12 件，不是 1 箱")

    run(_case())


# ============================================================ MT-30 金额单位无关
def test_mt30_wage_is_unit_independent() -> None:
    """C3：同一产品报「1 箱」与报「12 件」，工资金额必须一模一样。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            kit = await _kit(t)

            _, task_by_box = await _new_task(t, kit)
            by_box = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task_by_box["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 1, "defectQty": 0,
                "unitId": kit["box"]["id"],
            })

            _, task_by_pcs = await _new_task(t, kit)
            by_pcs = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task_by_pcs["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 12, "defectQty": 0,
            })

            assert _dec(by_box["wageAmount"]) == _dec(by_pcs["wageAmount"]), (
                "工资与录入单位无关："
                f"1箱={by_box['wageAmount']} / 12件={by_pcs['wageAmount']}")

            # 同时确认金额本身 = 12 件 × 0.5 元/件（不是 1 × 0.5）
            assert _dec(by_box["wageAmount"]) == BOX_RATE * PIECE_PRICE, (
                by_box["wageAmount"])

            # 库内再核一遍：两行的 metric（计价数量）一致
            r1 = _report_row(int(by_box["id"]), t.id)
            r2 = _report_row(int(by_pcs["id"]), t.id)
            assert _dec(r1["metric_value"]) == _dec(r2["metric_value"]) == BOX_RATE
            assert _dec(r1["wage_amount"]) == _dec(r2["wage_amount"])

    run(_case())


# ============================================================ MT-31 历史不可变
def test_mt31_rate_change_does_not_rewrite_history() -> None:
    """C4：换算率 12 → 14 后，老报工数量/金额/快照不变，新报工按 14。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            kit = await _kit(t)
            _, task = await _new_task(t, kit)

            old = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 1, "defectQty": 0,
                "unitId": kit["box"]["id"],
            })
            before = _report_row(int(old["id"]), t.id)

            # 改率：1 箱 = 14 件
            await t.api.ok(
                "PUT", f"/api/v1/products/{kit['product']['id']}/units",
                json={"rows": [
                    {"unitId": kit["pcs"], "rate": "1", "isBase": True},
                    {"unitId": kit["box"]["id"], "rate": "14"},
                    {"unitId": kit["pallet"]["id"], "rate": str(PALLET_RATE)},
                ]},
            )

            after = _report_row(int(old["id"]), t.id)
            assert _dec(after["good_qty"]) == _dec(before["good_qty"]) == BOX_RATE
            assert _dec(after["unit_rate_snapshot"]) == BOX_RATE, "老单快照被改写"
            assert _dec(after["wage_amount"]) == _dec(before["wage_amount"])

            # 新报工按新率
            _, task2 = await _new_task(t, kit)
            new = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task2["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 1, "defectQty": 0,
                "unitId": kit["box"]["id"],
            })
            assert _dec(_report_row(int(new["id"]), t.id)["good_qty"]) == Decimal("14")

    run(_case())


# ============================================================ MT-32 无价不静默
def test_mt32_no_scheme_marks_price_missing_and_zero_wage() -> None:
    """C5：没有匹配的计价方案时 ``priceMissing=true`` + ``wageAmount=0``。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            kit = await _kit(t, price=None)          # ← 故意不建方案
            _, task = await _new_task(t, kit)

            report = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task["id"],
                "reporterId": kit["employee"]["id"],
                "goodQty": 1, "defectQty": 0,
                "unitId": kit["box"]["id"],
            })
            row = _report_row(int(report["id"]), t.id)
            assert int(row["price_missing"]) == 1, row
            assert _dec(row["wage_amount"]) == 0, "无价时不许凭空算钱"
            # 数量仍然照常落库（无价 ≠ 不许报工）
            assert _dec(row["good_qty"]) == BOX_RATE, row

    run(_case())


# ==================================================== MT-33 计价单位不校验（缺陷）
def test_mt33_qty_metric_ignores_metric_unit() -> None:
    """C3 的边界：``metric=QTY`` 时**计价单位被忽略**，单价必须锚定主单位。

    这是当前实现的**已知口径缺陷**（只登记，不修）：给注塑产品（主单位 KG）
    配「按件计薪」（``metric=QTY, metricUnitId=件, unitPrice=0.5 元/件``）时，
    系统不会把 KG 折算成件，而是直接拿 ``good_qty``（KG 数）× 件单价。

    这里把现状**锁死**：一旦修成"校验/折算"，本用例会变红，提醒去更新 GAP。
    """

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            pcs = await t.unit("PCS")
            kg = await t.unit("KG")
            assert kg > 0

            product = await mt.make_product(
                t.api, unit_id=kg, code=f.uniq("UOM-KG"),
                name="注塑粒子", category="FINISHED",
            )
            process = await mt.make_process(t.api, name="造粒")
            route = await mt.make_route(
                t.api, product["id"], names=("造粒",),
                process_ids=[process["id"]])
            await mt.make_pay_scheme(
                t.api, name="按件计薪", metric="QTY",
                metricUnitId=pcs, unitPrice="0.5", productId=product["id"])
            employee = await mt.make_employee(t.api, name="造粒工")

            wo = await mt.make_work_order(
                t.api, product["id"], 100, route_id=route["id"])
            task = (await f.list_tasks(t.api, wo["id"]))[0]
            task = await t.api.ok(
                "POST", f"/api/v1/tasks/{task['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": employee["id"]})
            await f.start_work_order(t.api, wo["id"])
            if task["status"] != "RUNNING":
                task = await t.api.ok(
                    "POST", f"/api/v1/tasks/{task['id']}/start", json={})

            report = await t.api.ok("POST", "/api/v1/work-reports", json={
                "taskId": task["id"],
                "reporterId": employee["id"],
                "goodQty": 10, "defectQty": 0,
            })
            row = _report_row(int(report["id"]), t.id)

            # 现状：按 KG 数 × 件单价 = 5.0 元
            assert _dec(row["good_qty"]) == Decimal("10")
            assert _dec(row["metric_value"]) == Decimal("10"), row
            assert _dec(row["wage_amount"]) == Decimal("5.0"), row

            # 若按「1 件 = 0.25 KG」折算，应是 40 件 × 0.5 = 20 元；
            # 系统既没有折算，也没有拒绝保存 → 工资被少算 4 倍且不报错。
            assert _dec(row["wage_amount"]) != Decimal("20.0")

    run(_case())
