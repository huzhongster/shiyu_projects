"""第 108 组 · 杂项接口：通用下拉、登录日志、术语别名删除、客诉责任判定。

这四块此前没有任何用例：

* ``GET /master/options/{entity}``：8 类实体的通用下拉，未知实体要报错而不是空表；
* ``GET /system/login-logs``：登录成功/失败都要留痕，且只有 ``system:view`` 能看；
* ``DELETE /terms/{pk}``：软删单条别名，重复删除 404；
* ``POST /after-sales/complaints/{id}/responsibility``：责任判定落库并进时间线。

另外锁定一个**已知缺陷**（D-14）：非管理员取消他人续费订单时走进了
``ErrorCode.FORBIDDEN``，而枚举里没有这个成员 —— 期望 403 的路径实际 500。
"""

from __future__ import annotations

import pytest

from tests.conftest import ROLE_ACCOUNTS, api_by_role, api_of, make_client, run
from tests.factories import uniq
from tests.support import db as tdb

VALIDATION = 40001
ENUM_INVALID = 40007
UNAUTHENTICATED = 40101
LOGIN_FAILED = 40104
FORBIDDEN = 40302
NOT_FOUND = 40401

OPTIONS = "/api/v1/options"
LOGIN_LOGS = "/api/v1/login-logs"
TERMS = "/api/v1/terms"
COMPLAINTS = "/api/v1/after-sales/complaints"

#: ``MasterDataService.options`` 支持的实体 → 编码列 ``code`` 用的业务编码
OPTION_ENTITIES = ("product", "customer", "supplier", "process", "warehouse",
                   "employee", "unit", "defectItem")


async def _complaint(api) -> dict:
    return await api.ok("POST", COMPLAINTS, json={
        "source": "PHONE",
        "customerName": "责任判定-" + uniq("C"),
        "contact": "王经理",
        "contactPhone": "13900000000",
        "description": "外观划伤 3 件",
        "category": "APPEARANCE",
        "severity": "L2",
        "qty": 3,
    })


# ================================================================ 通用下拉
@pytest.mark.contract
def test_master_options_cover_all_entities():
    """IF-52：8 类实体都能出下拉（``GET /options/{entity}``）；关键字过滤命中
    编码与名称；未知实体报 40001 而不是返回空表。

    注：``limit`` 在服务端**没有上限**（只有默认值 50），这里只锁“透传生效”，
    不把没有上限当成契约。
    """

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)

            for entity in OPTION_ENTITIES:
                rows = await admin.ok("GET", f"{OPTIONS}/{entity}")
                assert rows, entity
                row = rows[0]
                assert {"id", "code", "label"} <= set(row), entity
                assert row["label"], entity

            product = await admin.ok("GET", f"{OPTIONS}/product",
                                     params={"keyword": "P001"})
            assert product and all("P001" in (row["code"] or "") or
                                   "P001" in (row["label"] or "")
                                   for row in product)

            limited = await admin.ok("GET", f"{OPTIONS}/customer",
                                     params={"limit": 1})
            assert len(limited) == 1

            # 员工下拉的 code 是工号（employee_no），不是主键
            employees = await admin.ok("GET", f"{OPTIONS}/employee",
                                       params={"keyword": "E001"})
            assert any(row["code"] == "E001" for row in employees)

            body = await admin.fail("GET", f"{OPTIONS}/not_an_entity",
                                    VALIDATION)
            assert "不支持的选项类型" in body["message"]

    run(_case())


# ================================================================ 登录日志
@pytest.mark.invariant
def test_login_logs_record_success_and_failure():
    """IF-53：登录成功与失败都入库；只有 ``system:view`` 能查。"""

    async def _case() -> None:
        async with make_client() as client:
            planner = await api_by_role(client, "R2")
            account = ROLE_ACCOUNTS["R2"]

            admin = await api_of(client)
            listed = await admin.ok("GET", LOGIN_LOGS,
                                    params={"account": account, "pageSize": 50})
            assert listed["list"], "登录成功后应留下一条登录日志"
            hit = listed["list"][0]
            assert hit["account"] == account
            assert int(hit["success"]) == 1
            assert hit["action"] == "LOGIN"
            assert hit["userId"]

            # 未知账号的失败尝试也要留痕（成功=0 且带原因）
            ghost = uniq("ghost_")
            resp = await client.post("/api/v1/auth/login",
                                     json={"account": ghost, "password": "Aa123456"})
            assert resp.json()["code"] == LOGIN_FAILED
            row = tdb.fetch_one(
                "SELECT account, success, reason FROM login_log "
                "WHERE account = ? ORDER BY id DESC LIMIT 1", (ghost,))
            assert row is not None
            assert int(row["success"]) == 0
            assert row["reason"]

            # 计划岗没有 system:view，看不到别人的登录痕迹
            await planner.fail("GET", LOGIN_LOGS, FORBIDDEN)

    run(_case())


# ================================================================ 术语别名
@pytest.mark.flow
def test_term_alias_delete_is_scoped_to_one_row():
    """IF-54：删除单条别名只影响该行，字典回落到默认文案，重复删除 404。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            alias = "刻" + uniq("")[:2]

            saved = await admin.ok("POST", TERMS, json={
                "entity": "work_order", "fieldKey": "code", "alias": alias})
            assert saved["map"]["work_order.code"] == alias

            listed = await admin.ok("GET", TERMS,
                                    params={"entity": "work_order"})
            rows = listed["list"] if isinstance(listed, dict) else listed
            target = next(row for row in rows if row.get("alias") == alias)
            assert target["id"]

            after = await admin.ok("DELETE", f"{TERMS}/{target['id']}")
            assert after["map"]["work_order.code"] == "工单号"
            assert after["customizedCount"] == 0

            await admin.fail("DELETE", f"{TERMS}/{target['id']}", NOT_FOUND)

    run(_case())


# ================================================================ 责任判定
@pytest.mark.flow
def test_complaint_responsibility_round_trip():
    """IF-55：责任判定落库并写时间线；非法枚举 40007。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            complaint = await _complaint(admin)

            judged = await admin.ok(
                "POST", f"{COMPLAINTS}/{complaint['id']}/responsibility",
                json={"responsibility": "supplier", "responsibilityNote": "来料划伤",
                      "supplierName": "某钢材厂"})
            assert judged["responsibility"] == "SUPPLIER"
            assert judged["responsibilityNote"] == "来料划伤"
            assert judged["supplierName"] == "某钢材厂"

            detail = await admin.ok("GET", f"{COMPLAINTS}/{complaint['id']}")
            assert detail["responsibility"] == "SUPPLIER"

            body = await admin.fail(
                "POST", f"{COMPLAINTS}/{complaint['id']}/responsibility",
                ENUM_INVALID, json={"responsibility": "NOBODY"})
            assert body["data"]["detail"]["field"] == "responsibility"

    run(_case())


# ================================================================ D-14
@pytest.mark.xfail(strict=True, reason=(
    "D-14：billing_service.cancel 用 ErrorCode.FORBIDDEN（枚举不存在），"
    "非管理员取消他人订单直接 AttributeError → 500"))
def test_cancel_other_users_order_is_forbidden():
    """IF-56：取消别人的续费订单必须 403，不能 500。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            # 套餐不是种子数据，先建一个（金额/时长无所谓，只要状态可用）
            plan = await admin.ok("POST", "/api/v1/billing/admin/plans", json={
                "code": uniq("D14").upper().replace("_", ""),
                "name": "越权取消-套餐",
                "durationDays": 30,
                "priceCents": 990,
                "status": "ON",
            })
            order = await admin.ok("POST", "/api/v1/billing/orders",
                                   json={"planId": plan["id"]})

            planner = await api_by_role(client, "R2")
            await planner.fail("POST",
                               f"/api/v1/billing/orders/{order['orderNo']}/cancel",
                               FORBIDDEN,
                               json={"reason": "越权取消"})

    run(_case())
