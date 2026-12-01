"""第 107 组 · 配置项与自定义字段存储分层（``/api/v1/config``）。

自定义字段的 CRUD、值与投影双写已由 ``test_41`` / ``test_42`` / ``test_43`` 覆盖，
本组只守住**存储分层流水线**这段此前没有用例的链路：

* ``field-meta``：只有声明过用途的字段才有元数据行；
* **升列**：``promote`` 排队 → ``field-migrate-jobs/run`` 回填 → 字段进热层；
* **降级**：``demote`` 只允许 WARM/COLD，降冷后不再是可用报表维度，但物理列保留；
* **日粒度预聚合**：``report-agg/refresh`` 与 ``report-agg`` 的累加口径和幂等性。

判读口径以「字段自己」为准：断言只对本次创建的 ``fieldKey`` 生效，不依赖全局
计数（共享库里有别的用例留下的字段与任务）。
"""

from __future__ import annotations

import datetime as dt
import random
import uuid

import pytest

from tests.conftest import api_of, make_client, run
from tests.factories import make_approved_report, make_running_task, seed_id
from tests.support import db as tdb

ENUM_INVALID = 40007

CF = "/api/v1/config/custom-fields"
META = "/api/v1/config/field-meta"
JOBS = "/api/v1/config/field-migrate-jobs"
DIMS = "/api/v1/config/report-dimensions"
AGG = "/api/v1/config/report-agg"

#: 与 ``field_storage_service.AGG_METRICS`` 一致
AGG_METRICS = ("report_qty", "good_qty", "defect_qty", "duration_min",
               "wage_amount")

#: 本组固定用 ``customer`` / ``supplier`` 实体：``test_43`` 已把 ``work_order``
#: 的热层/可报表配额吃满，换实体才能稳定命中 HOT 分支。
ENTITY = "customer"
ENTITY2 = "supplier"


def field_key(prefix: str = "layer") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


async def make_field(api, *, entity: str = ENTITY,
                     field_type: str = "TEXT", **payload) -> dict:
    payload.setdefault("entity", entity)
    payload.setdefault("fieldType", field_type)
    payload.setdefault("fieldKey", field_key())
    payload.setdefault("label", "分层测试字段")
    return await api.ok("POST", CF, json=payload)


async def meta_of(api, key: str, *, entity: str = ENTITY) -> dict | None:
    rows = await api.ok("GET", META, params={"entity": entity})
    return next((row for row in rows if row["fieldKey"] == key), None)


async def job_of(api, job_no: str) -> dict | None:
    rows = await api.ok("GET", JOBS, params={"pageSize": 200})
    return next((row for row in rows if row["jobNo"] == job_no), None)


def dim_of(rows: list[dict], key: str) -> dict | None:
    return next((row for row in rows if row["fieldKey"] == key), None)


async def purge_field(api, field: dict) -> None:
    """用例收尾：删字段定义 + 手工字段迁移元数据。

    ``field_storage_meta.ddl_applied=1`` 每行计 10 分定制健康度，而
    ``test_28`` 导出配置包的上限是 60 分。共享库里的残留会把它的分数顶爆，
    所以本组字段一律即用即删（定义走 API，元数据行走库，因为删定义不会
    回收它）。
    """
    await api.call("DELETE", f"{CF}/{field['id']}")
    tdb.fixture_write("DELETE FROM field_storage_meta WHERE field_key = ?",
                      (field["fieldKey"],))


# ================================================================ 元数据
@pytest.mark.contract
def test_field_meta_rows_appear_only_after_declaring():
    """IF-47：新字段没有分层元数据；声明用途后才落一行 ``field-storage-meta``。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            field = await make_field(admin, label="客户等级")
            assert await meta_of(admin, field["fieldKey"]) is None

            declared = await admin.ok(
                "PUT", f"{CF}/{field['id']}/layer",
                json={"reportable": True})
            assert declared["layer"] == "WARM"
            assert declared["reportable"] is True
            assert declared["searchable"] is False
            assert declared["hotSaturated"] is False

            meta = await meta_of(admin, field["fieldKey"])
            assert meta is not None
            assert meta["layer"] == "WARM"
            assert meta["layerLabel"] == "温层"
            assert meta["note"].startswith("declare:")
            assert meta["fieldType"] == "TEXT"

            await purge_field(admin, field)

    run(_case())


# ================================================================ 升列
@pytest.mark.flow
def test_promote_queues_job_and_run_backfills_rows():
    """IF-48：``promote`` 排队升列任务，``run`` 后字段进热层并回填历史值。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            customer_id = seed_id("customer", "C001")
            field = await make_field(admin, label="客户信用等级")

            # 先有历史值，才能验证「回填了多少行」
            await admin.ok(
                "PUT", f"/api/v1/config/field-values/{ENTITY}/{customer_id}",
                json={"values": {field["fieldKey"]: "A"}})

            promoted = await admin.ok("POST", f"{CF}/{field['id']}/promote")
            assert promoted["layer"] == "HOT"
            assert promoted["reportable"] is True
            assert promoted["searchable"] is True
            job = promoted["job"]
            assert job["status"] == "QUEUED"
            assert job["toLayer"] == "HOT"
            assert job["jobNo"]

            queued = await job_of(admin, job["jobNo"])
            assert queued["status"] == "QUEUED"

            ran = await admin.ok("POST", f"{JOBS}/run", json={"limit": 200})
            assert ran["processed"] >= 1
            assert ran["movedRows"] >= 1

            done = await job_of(admin, job["jobNo"])
            assert done["status"] == "SUCCESS"
            assert done["movedRows"] >= 1
            assert "完成" in done["message"]

            meta = await meta_of(admin, field["fieldKey"])
            assert meta["layer"] == "HOT"
            assert meta["ddlApplied"] is True
            assert meta["hotColumn"] == f"cf_{field['fieldKey']}"
            assert meta["rowsTotal"] >= 1

            dims = await admin.ok("GET", DIMS, params={"entity": ENTITY})
            dim = dim_of(dims, field["fieldKey"])
            assert dim["usable"] is True
            assert dim["layer"] == "HOT"
            assert dim["reason"] is None

            # 空更新不刷新 job：已升列字段再 promote 不重复排队
            again = await admin.ok("POST", f"{CF}/{field['id']}/promote")
            assert again["layer"] == "HOT"
            assert again["job"] is None

            await purge_field(admin, field)

    run(_case())


# ================================================================ 降级
@pytest.mark.invariant
def test_demote_keeps_column_but_drops_report_dimension():
    """IF-49：降级只允许 WARM/COLD；降冷后维度不可用，物理列保留。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            field = await make_field(admin, label="客户备注分层")
            await admin.ok("POST", f"{CF}/{field['id']}/promote")
            await admin.ok("POST", f"{JOBS}/run", json={"limit": 200})

            # 非法目标层：只允许降级到 WARM / COLD
            for bad in ("HOT", "FROZEN", ""):
                body = await admin.fail(
                    "POST", f"{CF}/{field['id']}/demote", ENUM_INVALID,
                    json={"layer": bad})
                assert body["data"]["detail"]["field"] == "layer"

            warm = await admin.ok("POST", f"{CF}/{field['id']}/demote",
                                  json={"layer": "warm"})
            assert warm["layer"] == "WARM"
            assert warm["reportable"] is True and warm["searchable"] is True

            meta = await meta_of(admin, field["fieldKey"])
            # 已升列的物理列不回收（BR-PLT-093）
            assert meta["ddlApplied"] is True
            assert "keep-ddl" in meta["note"]

            dims = await admin.ok("GET", DIMS, params={"entity": ENTITY})
            assert dim_of(dims, field["fieldKey"])["usable"] is True

            cold = await admin.ok("POST", f"{CF}/{field['id']}/demote")
            assert cold["layer"] == "COLD"
            assert cold["reportable"] is False and cold["searchable"] is False

            dims = await admin.ok("GET", DIMS, params={"entity": ENTITY})
            dim = dim_of(dims, field["fieldKey"])
            assert dim["usable"] is False
            assert dim["layerLabel"] == "冷层"
            assert dim["reason"]

            await purge_field(admin, field)

    run(_case())


@pytest.mark.invariant
def test_deleted_field_terminates_queued_migration_job():
    """IF-50：字段在任务排队后被删除，任务必须置 FAILED，不得把字段复活。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            field = await make_field(admin, entity=ENTITY2, label="供应商分层")
            job_no = (await admin.ok(
                "POST", f"{CF}/{field['id']}/promote"))["job"]["jobNo"]

            await admin.ok("DELETE", f"{CF}/{field['id']}")
            await admin.ok("POST", f"{JOBS}/run", json={"limit": 200})

            job = await job_of(admin, job_no)
            assert job["status"] == "FAILED"
            assert "已删除" in job["message"]

            await purge_field(admin, field)

    run(_case())


# ================================================================ 预聚合
@pytest.mark.invariant
def test_report_daily_agg_sums_and_is_idempotent():
    """IF-51：日粒度预聚合按天累加报工，重复刷新幂等（不产生重复行）。"""

    async def _case() -> None:
        # 随机挑一个很久以前的日期，避免与其它用例「今天」的报工互相污染
        day = dt.date(2019, 1, 1) + dt.timedelta(days=random.randint(0, 900))
        stamp = f"{day.isoformat()}T10:00:00"

        async with make_client() as client:
            admin = await api_of(client)
            _order, task = await make_running_task(admin, plan_qty=50)
            await make_approved_report(admin, task["id"], goodQty=4,
                                       endAt=stamp)
            await make_approved_report(
                admin, task["id"], goodQty=6, defectQty=1, endAt=stamp,
                defectItems=[{"defectItemId": seed_id("defect_item"), "qty": 1}])

            first = await admin.ok("POST", f"{AGG}/refresh",
                                   json={"date": day.isoformat()})
            assert first["statDate"] == day.isoformat()
            values = {item["metric"]: item for item in first["metrics"]}
            assert set(values) == set(AGG_METRICS)
            assert float(values["good_qty"]["value"]) == 10.0
            assert float(values["defect_qty"]["value"]) == 1.0
            assert int(values["good_qty"]["cnt"]) == 2

            second = await admin.ok("POST", f"{AGG}/refresh",
                                    json={"date": day.isoformat()})
            assert second["metrics"] == first["metrics"]
            assert second["refreshedAt"] >= first["refreshedAt"]

            window = {"startDate": day.isoformat(), "endDate": day.isoformat()}
            listed = await admin.ok("GET", AGG, params=window)
            assert listed["metrics"] == list(AGG_METRICS)
            assert listed["count"] == len(AGG_METRICS), "重复刷新不得写入重复行"
            assert {item["statDate"] for item in listed["items"]} == {
                day.isoformat()}

            only = await admin.ok("GET", AGG,
                                  params={**window, "metric": "good_qty"})
            assert only["count"] == 1
            assert only["items"][0]["metric"] == "good_qty"
            assert float(only["items"][0]["value"]) == 10.0

    run(_case())
