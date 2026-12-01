"""阶段 B 验收：能力开关（F-PLT-003）、行业能力矩阵与开通申请。

覆盖：
- ``GET /features`` 目录与 ``FEATURE_CATALOG`` 完全一致、有效状态、行业必选/推荐标记；
- ``PUT /tenant/features/{code}`` 切换开关并影响能力校验（关闭后接口 40307）；
- 关闭行业必选能力需审批工单（BR-PLT-103）：无工单 40002、带工单放行；
- ``POST /feature-requests``：理由为空 40002、未知编码 40007、action 非法 40007、
  正常提交生成 PENDING 记录；
- ``GET /industry-matrix``：行业过滤、名称与目录一致、required 标记；
- 租户行业文本（``金属加工``）能归一到矩阵编码（``METAL``）。
"""

from __future__ import annotations

import pytest

from app.cli import INDUSTRY_MATRIX
from app.services.feature_gate import FEATURE_CATALOG
from tests.conftest import api_of, make_client, run
from tests.support import db as tdb
from tests.support.api import Api

FEATURES = "/api/v1/features"
FEATURE_URL = "/api/v1/tenant/features/{code}"
REQUESTS = "/api/v1/feature-requests"
MATRIX = "/api/v1/industry-matrix"
TENANT = "/api/v1/tenant"


@pytest.fixture()
def metal_tenant(seeded):
    """把租户行业固定为种子值，用后还原（其它用例可能改过行业）。"""

    state: dict[str, str] = {}

    async def switch(industry: str) -> None:
        async with make_client() as client:
            api = await api_of(client)
            state["before"] = (await api.ok("GET", TENANT))["industry"]
            if industry and state["before"] != industry:
                await api.ok("PUT", TENANT, json={"industry": industry})

    run(switch("金属加工"))
    yield state.get("before")
    if "before" in state:
        run(switch(state["before"] or "金属加工"))


def _first_required(code: str) -> str:
    """取该行业矩阵里第一个必选能力编码。"""

    for feature_code, _, required in INDUSTRY_MATRIX[code][1]:
        if required:
            return feature_code
    raise AssertionError(f"行业 {code} 没有必选能力")


async def _set_feature(api: Api, code: str, enabled: bool, **extra) -> dict:
    payload = {"enabled": enabled, "reason": "自动化测试"}
    payload.update(extra)
    return await api.ok("PUT", FEATURE_URL.format(code=code), json=payload)


# --------------------------------------------------------------------- 目录
def test_feature_catalog_matches_constant(metal_tenant) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", FEATURES)

            codes = [item["featureCode"] for item in data["list"]]
            assert codes == list(FEATURE_CATALOG), "目录顺序应与常量一致"
            assert data["total"] == len(FEATURE_CATALOG)

            disabled = [item["featureCode"] for item in data["list"]
                        if not item["enabled"]]
            assert data["disabledCount"] == len(disabled)
            assert "PRODUCTION" not in disabled

            # 租户行业存中文文本，需归一为矩阵编码才能命中行业组合
            assert data["industry"] == "金属加工"
            assert data["industryCode"] == "METAL"

            by_code = {item["featureCode"]: item for item in data["list"]}
            assert by_code["PRODUCTION"]["industryRequired"] is True
            assert by_code["QUALITY"]["industryRequired"] is False
            assert by_code["QUALITY"]["industryRecommended"] is True
            # 行业矩阵里没有的能力不应被推荐
            assert by_code["SALES"]["industryRecommended"] is False
            # 目录项自带名称/分组/依赖，前端与审计都依赖它们
            assert by_code["EXPIRY"]["dependsOn"] == ["BATCH"]
            assert by_code["CONFIG_PACK"]["group"] == "增强"

    run(scenario())


def test_toggle_feature_and_gate(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            try:
                off = await _set_feature(api, "PURCHASE", False)
                assert off["enabled"] == 0
                assert off["featureCode"] == "PURCHASE"

                matrix = await api.ok("GET", FEATURES)
                item = next(row for row in matrix["list"]
                            if row["featureCode"] == "PURCHASE")
                assert item["enabled"] is False
                assert item["configured"] is True
                assert matrix["disabledCount"] >= 1

                # 关闭增强能力后，对应接口被闸门拦下
                await _set_feature(api, "IMPORT_TEMPLATE", False)
                await api.fail("POST", "/api/v1/imports/execute",
                               json={"templateType": "product",
                                     "mode": "ADD_ONLY", "rows": []},
                               code=40307)
            finally:
                await _set_feature(api, "IMPORT_TEMPLATE", True)
                await _set_feature(api, "PURCHASE", True)

            await api.ok("GET", "/api/v1/imports/templates")
            back = await _set_feature(api, "PURCHASE", True)
            assert back["enabled"] == 1
            assert back["enabledAt"]

    run(scenario())


# --------------------------------------------------------------- 行业必选闸门
def test_industry_required_needs_ticket(metal_tenant) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            code = _first_required("METAL")
            try:
                blocked = await api.fail(
                    "PUT", FEATURE_URL.format(code=code),
                    json={"enabled": False, "reason": "关掉试试"}, code=40002,
                )
                detail = blocked["data"]["detail"]
                assert detail["field"] == "ticketNo"
                assert detail["featureCode"] == code
                assert "审批工单" in blocked["message"]

                # 无工单被拒时不应落库：能力仍为开启
                matrix = await api.ok("GET", FEATURES)
                item = next(row for row in matrix["list"]
                            if row["featureCode"] == code)
                assert item["enabled"] is True

                done = await _set_feature(
                    api, code, False, ticketNo="CHG-20260401-001",
                )
                assert done["enabled"] == 0
                assert done["ticketNo"] == "CHG-20260401-001"

                logs = tdb.fetch_all(
                    "SELECT feature_code, action, after_enabled, ticket_no, status"
                    " FROM feature_activation_log WHERE feature_code = ?"
                    " ORDER BY id DESC LIMIT 1", (code,),
                )
                assert logs and logs[0]["action"] == "DISABLE"
                assert logs[0]["status"] == "APPLIED"
                assert logs[0]["after_enabled"] == 0
                assert logs[0]["ticket_no"] == "CHG-20260401-001"
            finally:
                await _set_feature(api, code, True)

    run(scenario())


# ------------------------------------------------------------------ 开通申请
def test_feature_request_flow(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)

            await api.fail("POST", REQUESTS,
                           json={"featureCode": "SALES", "reason": "  "}, code=40002)
            await api.fail("POST", REQUESTS,
                           json={"featureCode": "NOT_EXIST", "reason": "要买"},
                           code=40007)
            await api.fail("POST", REQUESTS,
                           json={"featureCode": "SALES", "reason": "要买",
                                 "action": "MAYBE"}, code=40007)

            created = await api.ok("POST", REQUESTS, json={
                "featureCode": "sales",
                "reason": "客户需要下单",
                "action": "ENABLE",
                "ticketNo": "REQ-0001",
            })
            assert created["featureCode"] == "SALES"
            assert created["action"] == "REQUEST"
            assert created["status"] == "PENDING"
            assert created["ticketNo"] == "REQ-0001"
            assert created["afterEnabled"] == 1

            rows = tdb.fetch_all(
                "SELECT status FROM feature_activation_log"
                " WHERE feature_code = 'SALES' AND action = 'REQUEST'"
            )
            assert rows and all(row["status"] == "PENDING" for row in rows)

    run(scenario())


# ------------------------------------------------------------------ 行业矩阵
def test_industry_matrix_api(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)

            data = await api.ok("GET", MATRIX)
            assert data["total"] == len(INDUSTRY_MATRIX)
            codes = [row["industryCode"] for row in data["list"]]
            assert codes == sorted(INDUSTRY_MATRIX), codes
            for row in data["list"]:
                name, features = INDUSTRY_MATRIX[row["industryCode"]]
                assert row["industryName"] == name
                assert len(row["features"]) == len(features)

            metal = await api.ok("GET", MATRIX, params={"industryCode": "METAL"})
            assert metal["total"] == 1
            bucket = metal["list"][0]
            assert bucket["industryName"] == "五金机加工"
            mapping = {
                code: (default, required)
                for code, default, required in INDUSTRY_MATRIX["METAL"][1]
            }
            assert len(bucket["features"]) == len(mapping)
            for feature in bucket["features"]:
                assert feature["featureCode"] in FEATURE_CATALOG
                assert feature["name"] == FEATURE_CATALOG[feature["featureCode"]][0]
                expected = mapping[feature["featureCode"]]
                assert feature["defaultEnabled"] is bool(expected[0])
                assert feature["required"] is bool(expected[1])

            empty = await api.ok("GET", MATRIX, params={"industryCode": "NOPE"})
            assert empty["list"] == [] and empty["total"] == 0

    run(scenario())
