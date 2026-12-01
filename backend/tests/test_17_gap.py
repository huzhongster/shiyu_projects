"""已裁决差异与补齐能力的显式用例（F4 / F5 / F8）。

覆盖：
* ``Idempotency-Key`` 重放与隔离（同 key 不同接口互不影响、失败不缓存）
* 报工 ``clientUuid`` 重复提交返回 ``duplicated=true``
* ``/export-jobs`` 异步导出全链路
* ``/pay-schemes/{id}/simulate`` 与计薪引擎一致
"""

from __future__ import annotations

import uuid

import pytest

from tests import factories as f
from tests.conftest import api_by_role, api_second_tenant, make_client, run
from tests.support import db


def _key() -> str:
    return f"idem-{uuid.uuid4().hex}"


def test_idempotency_key_replays_first_response(seeded):
    """同一 key + 同一接口：第二次即使请求体不同，也返回首次结果。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = _key()
            first = await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/units",
                json={"code": f"IM{uuid.uuid4().hex[:6].upper()}", "name": "幂等单位",
                      "dimension": "COUNT", "decimalPlaces": 0},
            )
            replay = await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/units",
                json={"code": f"IM{uuid.uuid4().hex[:6].upper()}", "name": "第二次",
                      "dimension": "COUNT", "decimalPlaces": 0},
            )
            assert replay["id"] == first["id"]
            assert replay["code"] == first["code"]
            count = db.scalar(
                "SELECT COUNT(*) FROM unit WHERE tenant_id = ? AND code = ?",
                (first["tenantId"] if "tenantId" in first else 1, replay["code"]),
            )
            assert count == 1

    run(scenario())


def test_idempotency_key_is_scoped_per_endpoint(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = _key()
            unit = await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/units",
                json={"code": f"IM{uuid.uuid4().hex[:6].upper()}", "name": "同 key 单位",
                      "dimension": "COUNT", "decimalPlaces": 0},
            )
            product = await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/products",
                json={"code": f"PT{uuid.uuid4().hex[:6].upper()}", "name": "同 key 产品",
                      "unitId": f.seed_id("unit", "PCS"), "category": "FINISHED",
                      "status": "ACTIVE"},
            )
            assert product["id"] != unit["id"]
            assert product["code"] != unit["code"]

    run(scenario())


def test_failed_request_is_not_cached(seeded):
    """校验失败的请求不写幂等记录，修正后可用同一 key 重试。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = _key()
            await api.with_headers(**{"Idempotency-Key": key}).fail(
                "POST", "/api/v1/units", code=40001, json={"name": "缺编码"},
            )
            retry = await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/units",
                json={"code": f"IM{uuid.uuid4().hex[:6].upper()}", "name": "重试成功",
                      "dimension": "COUNT", "decimalPlaces": 0},
            )
            assert retry["name"] == "重试成功"

    run(scenario())


def test_idempotency_key_too_long_rejected(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.with_headers(**{"Idempotency-Key": "k" * 200}).fail(
                "POST", "/api/v1/units", code=40001,
                json={"code": "IMLONG", "name": "过长", "dimension": "COUNT"},
            )

    run(scenario())


def test_idempotency_records_are_persisted(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            key = _key()
            await api.with_headers(**{"Idempotency-Key": key}).ok(
                "POST", "/api/v1/units",
                json={"code": f"IM{uuid.uuid4().hex[:6].upper()}", "name": "落库",
                      "dimension": "COUNT", "decimalPlaces": 0},
            )
            row = db.fetch_one(
                "SELECT status, scope, expire_at FROM idempotency_key WHERE key = ?",
                (key,),
            )
            assert row is not None, "幂等记录未落库"
            assert row["status"] == "DONE"
            assert row["scope"] == "POST:/api/v1/units"
            assert row["expire_at"], "缺少过期时间（应 24h）"

    run(scenario())


def test_client_uuid_marks_duplicated(seeded):
    """首次提交 ``duplicated=false``，重复提交 ``duplicated=true`` 且不新增行。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await f.make_running_task(api, plan_qty=20)
            client_uuid = str(uuid.uuid4())
            first = await f.make_report(
                api, task["id"], goodQty=4, clientUuid=client_uuid
            )
            assert first["duplicated"] is False
            again = await f.make_report(
                api, task["id"], goodQty=4, clientUuid=client_uuid
            )
            assert again["duplicated"] is True
            assert again["id"] == first["id"]
            count = db.scalar(
                "SELECT COUNT(*) FROM work_report WHERE client_uuid = ?",
                (client_uuid,),
            )
            assert count == 1

    run(scenario())


@pytest.fixture(scope="module")
def produced(seeded):
    async def build():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await f.make_running_task(api, plan_qty=15)
            await f.make_approved_report(
                api, task["id"], goodQty=3, defectQty=0
            )
            return task

    return run(build())


def test_export_job_full_lifecycle(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R6")
            job = await api.ok("POST", "/api/v1/export-jobs", json={
                "type": "production_output",
                "format": "CSV",
                "params": {"dim": "date"},
            })
            assert job["status"] == "DONE"
            assert job["rowCount"] >= 1
            assert job["fileName"].endswith(".csv")
            assert job["fileSize"] > 0

            detail = await api.ok("GET", f"/api/v1/export-jobs/{job['id']}")
            assert detail["jobNo"] == job["jobNo"]

            listing = await api.ok("GET", "/api/v1/export-jobs")
            assert any(item["id"] == job["id"] for item in listing["list"])

            resp = await api.raw(
                "GET", f"/api/v1/export-jobs/{job['id']}/download"
            )
            assert resp.status_code == 200
            text = resp.content.decode("utf-8-sig")
            header = text.splitlines()[0]
            assert "goodQty" in header and "defectQty" in header

            await api.ok("DELETE", f"/api/v1/export-jobs/{job['id']}")
            await api.fail("GET", f"/api/v1/export-jobs/{job['id']}", code=40401)

    run(scenario())


def test_export_job_rejects_unknown_type(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R6")
            body = await api.fail("POST", "/api/v1/export-jobs", code=40401,
                                  json={"type": "not-a-report"})
            assert "supported" in body["data"]["detail"]
            await api.fail("POST", "/api/v1/export-jobs", code=40001, json={})

    run(scenario())


def test_export_job_requires_export_permission(produced):
    async def scenario():
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            await worker.fail("POST", "/api/v1/export-jobs", code=40302,
                              json={"type": "production_output"})
            await worker.fail("GET", "/api/v1/export-jobs", code=40302)

    run(scenario())


def test_export_job_isolated_between_tenants(produced, second_tenant):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R6")
            job = await api.ok("POST", "/api/v1/export-jobs",
                               json={"type": "task_progress"})
            other = await api_second_tenant(client)
            await other.fail("GET", f"/api/v1/export-jobs/{job['id']}", code=40401)
            await other.fail("GET", f"/api/v1/export-jobs/{job['id']}/download",
                             code=40401)

    run(scenario())


def test_simulate_matches_piece_template(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            scheme = await f.make_pay_scheme(api, unitPrice="2.0000")
            data = await api.ok(
                "GET", f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 10},
            )
            assert data["schemeId"] == scheme["id"]
            assert data["template"] == "PIECE"
            assert data["unitPrice"] == 2.0
            assert data["amount"] == 20.0

    run(scenario())


def test_simulate_applies_tiers(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            scheme = await f.make_pay_scheme(api, unitPrice="0.5000", tiers=[
                {"minQty": 0, "maxQty": 100, "price": "0.5000"},
                {"minQty": 100, "maxQty": None, "price": "0.3000"},
            ])
            data = await api.ok(
                "GET", f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 200},
            )
            assert data["tierMinQty"] == 100.0
            assert data["unitPrice"] == 0.3
            assert data["amount"] == 60.0

    run(scenario())


def test_simulate_splits_among_employees(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            scheme = await f.make_pay_scheme(api, unitPrice="1.0000")
            data = await api.ok(
                "GET", f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 100, "employees": "1,2,3"},
            )
            amounts = [item["amount"] for item in data["employees"]]
            assert len(amounts) == 3
            assert abs(sum(amounts) - data["amount"]) < 0.011
            assert data["amount"] == 100.0

    run(scenario())


def test_simulate_matches_actual_report_wage(seeded):
    """试算结果必须等于真实报工落库的工资（同一引擎）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await f.make_running_task(api, plan_qty=20)
            scheme = await f.make_pay_scheme(
                api, processId=task["processId"], unitPrice="1.2345", priority=500
            )
            sim = await api.ok(
                "GET", f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 8},
            )
            report = await f.make_report(api, task["id"], goodQty=8)
            assert abs(float(report["wageAmount"]) - sim["amount"]) < 0.011

    run(scenario())


def test_simulate_unknown_scheme_404(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", "/api/v1/pay-schemes/99999999/simulate", code=40401)

    run(scenario())
