# -*- coding: utf-8 -*-
"""供应商画像实时钻取路由离线测试（不连 DB）。

覆盖：

* 成功/失败包络（summary 走 ``ok``，records 走 ``ok_page``，export 为 CSV 附件）；
* ``ok_page`` extra_meta 字段（含 ``totalPages`` / ``datasets`` / ``columns``）；
* 角色权限矩阵（供应商/审计/未知角色禁止；sysadmin/ops 可查不可导出）；
* 参数校验（FastAPI ``RequestValidationError`` → 40001 BAD_PARAM）；
* 业务错误映射（``bad_time_range`` → 40002，``bad_param`` → 40001）。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from core.api_errors import bad_param, bad_time_range
from routes.api_v1 import register_error_handlers
from routes.api_v1.supplier_routes import router as supplier_router

PREFIX = "/api/v1/supplier/full/profiles"
CODE = "HW0005"


def _build_client(default_role: str = "quality") -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def _inject_user(request: Request, call_next):  # noqa: ANN001, ANN202
        if request.headers.get("x-test-anon") != "1":
            role = request.headers.get("x-test-role", default_role)
            request.state.user = {
                "userUid": "u-test",
                "username": "tester",
                "displayName": "Tester",
                "role": role,
            }
        return await call_next(request)

    app.include_router(supplier_router, prefix="/api/v1")
    register_error_handlers(app)
    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return _build_client()


def _headers(role: str) -> dict[str, str]:
    return {"X-Test-Role": role}


def _summary_payload() -> dict[str, Any]:
    return {
        "supplier": {"code": CODE, "name": "上海保隆汽车科技（安徽）有限公司"},
        "window": {
            "start": "2026-12-03", "end": "2026-12-03",
            "days": 1, "source": "explicit",
        },
        "metricSource": "live_ods",
        "queryAt": "2026-12-04 10:00:00",
        "metrics": {
            "iqc_pass_rate": 50.0,
            "iqc_ppm": 50000.0,
            "iqc_critical_cnt": 1.0,
            "iqc_repeat_rate": 100.0,
        },
        "cards": [{
            "key": "iqc_pass_rate", "name": "批次合格率", "unit": "%",
            "dataset": "inspection", "metric": "pass_rate", "value": 50.0,
            "available": True, "formula": "f", "rule": "r",
            "numerator": 2, "denominator": 4,
            "numeratorLabel": "合格批次", "denominatorLabel": "总批次",
            "extra": {},
        }],
        "counts": {"totalLots": 4, "okLots": 2, "ngLots": 2},
        "definitions": {
            "weightsVersion": "1.0", "criticalLevel": "致命",
            "repeatMinLots": 2, "formulas": [],
        },
        "badnessDiagnostics": {
            "rows": 4, "matched": 3, "unmatched": 1,
            "matchedSupplierRows": 3, "badnessPresent": True,
            "unmatchedWarning": True,
        },
        "datasets": [{"key": "inspection", "label": "来料检验主表"}],
        "freshness": {
            "queryAt": "2026-12-04 10:00:00",
            "dataAsOf": "2026-12-03 13:00:00",
            "latestSyncTime": "2026-12-03 12:31:00",
            "watermarkTime": "2026-12-03 12:00:00",
            "cursorAvailable": True, "runAvailable": True,
            "cursors": [], "recentRuns": [], "sources": {},
        },
        "snapshot": {
            "available": True, "reason": None,
            "snapshotDate": "2026-12-02", "supplierName":
                "上海保隆汽车科技（安徽）有限公司",
            "computedAt": "2026-12-03 23:00:00", "weightsVersion": "1.0",
            "window": {"start": "2026-12-03", "end": "2026-12-03"},
            "sameWindow": True, "matchesLive": True, "metrics": {},
            "comparison": [],
        },
        "warnings": [{
            "code": "badness_unmatched_fb_id",
            "message": "不良明细中有 1 行 fb_id 无法关联到检验主表，已忽略其供应商归属",
        }],
        "sources": {"inspections": {"table": "ods_qms_incoming_inspection"}},
        "resolver": {"codeByName": 1},
        "limits": {
            "maxRowsPerTable": 200000, "maxInQueryIds": 500,
            "maxExportRows": 10000,
        },
    }


def _records_payload() -> dict[str, Any]:
    items = [
        {"id": 102, "form_no": "F2", "_drilldown": {"lotIsNg": True}},
        {"id": 101, "form_no": "F1", "_drilldown": {"lotIsNg": False}},
    ]
    return {
        "supplier": {"code": CODE, "name": "上海保隆汽车科技（安徽）有限公司"},
        "window": {
            "start": "2026-12-03", "end": "2026-12-03",
            "days": 1, "source": "explicit",
        },
        "metricSource": "live_ods",
        "queryAt": "2026-12-04 10:00:00",
        "dataset": "inspection",
        "datasetLabel": "来料检验主表",
        "table": "ods_qms_incoming_inspection",
        "metric": "pass_rate",
        "requestedMetric": "pass_rate",
        "filters": {
            "q": "F", "ngOnly": True, "ngOnlyApplied": True,
            "level": None, "levelRaw": None, "order": "desc",
        },
        "items": items,
        "total": 120,
        "page": 2,
        "pageSize": 25,
        "totalPages": 5,
        "columns": ["id", "form_no"],
        "warnings": [{"code": "badness_unmatched_fb_id", "message": "x"}],
        "badnessDiagnostics": {
            "rows": 4, "matched": 3, "unmatched": 1,
            "matchedSupplierRows": 3, "badnessPresent": True,
            "unmatchedWarning": True,
        },
        "datasets": [{
            "key": "inspection", "label": "来料检验主表",
            "table": "ods_qms_incoming_inspection",
            "supportedMetrics": ["all", "pass_rate"], "rowCount": 4,
        }],
        "sources": {"inspections": {"table": "ods_qms_incoming_inspection"}},
        "limits": {
            "maxRowsPerTable": 200000, "maxInQueryIds": 500,
            "maxExportRows": 10000,
        },
    }


def _export_payload() -> dict[str, Any]:
    return {
        "csv": "\ufeffid,form_no,_drilldown_supplier_code\r\n102,F2,HW0005\r\n",
        "filename": "供应商_HW0005_批次合格率_2026-12-03_2026-12-03.csv",
        "asciiFilename": "supplier_HW0005_pass_rate_2026-12-03_2026-12-03.csv",
        "supplier": {"code": CODE},
        "window": {"start": "2026-12-03", "end": "2026-12-03"},
        "dataset": "inspection",
        "datasetLabel": "来料检验主表",
        "metric": "pass_rate",
        "total": 4,
        "exported": 2,
        "truncated": False,
        "warnings": [],
        "queryAt": "2026-12-04 10:00:00",
    }


@pytest.fixture
def mocked_services(monkeypatch):
    calls: dict[str, Any] = {}

    def _summary(code, **kwargs):  # noqa: ANN001
        calls["summary"] = {"code": code, **kwargs}
        return _summary_payload()

    def _records(code, **kwargs):  # noqa: ANN001
        calls["records"] = {"code": code, **kwargs}
        return _records_payload()

    def _export_csv(code, **kwargs):  # noqa: ANN001
        calls["export_csv"] = {"code": code, **kwargs}
        return _export_payload()

    monkeypatch.setattr(
        "services.supplier_profile_detail.summary", _summary,
    )
    monkeypatch.setattr(
        "services.supplier_profile_detail.records", _records,
    )
    monkeypatch.setattr(
        "services.supplier_profile_detail.export_csv", _export_csv,
    )
    return calls


# ============================================================
# summary
# ============================================================
def test_summary_success_envelope(client: TestClient, mocked_services):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary",
        params={
            "start": "2026-12-03",
            "end": "2026-12-03",
            "snapshot_date": "2026-12-02",
        },
        headers=_headers("quality"),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["message"] == ""
    assert body["data"] == _summary_payload()
    meta = body["meta"]
    assert isinstance(meta["query_ms"], (int, float))
    assert isinstance(meta["trace_id"], str) and len(meta["trace_id"]) >= 8
    assert meta["timezone"] == "Asia/Shanghai"
    assert meta["cached"] is False
    assert "page" not in meta and "total" not in meta
    assert mocked_services["summary"] == {
        "code": CODE,
        "start": "2026-12-03",
        "end": "2026-12-03",
        "snapshot_date": "2026-12-02",
    }


def test_summary_without_params_passes_none(client: TestClient, mocked_services):
    r = client.get(f"{PREFIX}/{CODE}/drilldown/summary", headers=_headers("ops"))
    assert r.status_code == 200
    assert mocked_services["summary"] == {
        "code": CODE, "start": None, "end": None, "snapshot_date": None,
    }


def test_summary_bad_time_range_maps_40002(client: TestClient, monkeypatch):
    def _raise(code, **kwargs):  # noqa: ANN001
        raise bad_time_range("start 不得晚于 end")

    monkeypatch.setattr("services.supplier_profile_detail.summary", _raise)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary",
        params={"start": "2026-12-04", "end": "2026-12-03"},
        headers=_headers("quality"),
    )
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == 40002
    assert body["data"] is None


def test_summary_bad_param_maps_40001(client: TestClient, monkeypatch):
    def _raise(code, **kwargs):  # noqa: ANN001
        raise bad_param("日期格式不支持")

    monkeypatch.setattr("services.supplier_profile_detail.summary", _raise)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary",
        params={"start": "2026/12/03"},
        headers=_headers("quality"),
    )
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == 40001
    assert body["data"] is None
    assert "日期格式不支持" in body["message"]


# ============================================================
# records
# ============================================================
def test_records_success_page_envelope_and_extra_meta(
    client: TestClient, mocked_services,
):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records",
        params={
            "dataset": "inspection",
            "metric": "pass_rate",
            "start": "2026-12-03",
            "end": "2026-12-03",
            "snapshot_date": "2026-12-02",
            "q": "F",
            "level": "A",
            "ng_only": "1",
            "order": "desc",
            "page": "2",
            "page_size": "25",
        },
        headers=_headers("engineer"),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["data"] == _records_payload()["items"]
    meta = body["meta"]
    assert meta["page"] == 2
    assert meta["page_size"] == 25
    assert meta["total"] == 120
    assert meta["pages"] == 5
    assert meta["totalPages"] == 5
    assert meta["supplier"] == _records_payload()["supplier"]
    assert meta["window"] == _records_payload()["window"]
    assert meta["metricSource"] == "live_ods"
    assert meta["queryAt"] == "2026-12-04 10:00:00"
    assert meta["dataset"] == "inspection"
    assert meta["datasetLabel"] == "来料检验主表"
    assert meta["table"] == "ods_qms_incoming_inspection"
    assert meta["metric"] == "pass_rate"
    assert meta["requestedMetric"] == "pass_rate"
    assert meta["filters"] == _records_payload()["filters"]
    assert meta["columns"] == ["id", "form_no"]
    assert meta["warnings"] == _records_payload()["warnings"]
    assert meta["badnessDiagnostics"] == _records_payload()["badnessDiagnostics"]
    assert meta["datasets"] == _records_payload()["datasets"]
    assert meta["sources"] == _records_payload()["sources"]
    assert meta["limits"] == _records_payload()["limits"]
    assert meta["timezone"] == "Asia/Shanghai"
    assert mocked_services["records"] == {
        "code": CODE,
        "dataset": "inspection",
        "metric": "pass_rate",
        "start": "2026-12-03",
        "end": "2026-12-03",
        "snapshot_date": "2026-12-02",
        "q": "F",
        "level": "A",
        "ng_only": True,
        "order": "desc",
        "page": 2,
        "page_size": 25,
    }


def test_records_defaults_and_service_clamped_page_meta(
    client: TestClient, monkeypatch,
):
    captured: dict[str, Any] = {}
    payload = _records_payload()
    payload.update({"page": 1, "pageSize": 10, "totalPages": 12, "total": 120})

    def _records(code, **kwargs):  # noqa: ANN001
        captured.update({"code": code, **kwargs})
        return payload

    monkeypatch.setattr("services.supplier_profile_detail.records", _records)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records",
        params={"page": "9", "page_size": "100"},
        headers=_headers("sysadmin"),
    )
    assert r.status_code == 200
    meta = r.json()["meta"]
    # 分页元数据以服务端返回的 page/pageSize/total 为准
    assert meta["page"] == 1
    assert meta["page_size"] == 10
    assert meta["total"] == 120
    assert meta["pages"] == 12
    assert meta["totalPages"] == 12
    assert captured == {
        "code": CODE,
        "dataset": "inspection",
        "metric": "all",
        "start": None,
        "end": None,
        "snapshot_date": None,
        "q": None,
        "level": None,
        "ng_only": False,
        "order": "desc",
        "page": 9,
        "page_size": 100,
    }


def test_records_validation_errors_return_40001(client: TestClient, mocked_services):
    base = f"{PREFIX}/{CODE}/drilldown/records"
    for params in (
        {"page": 0},
        {"page_size": 0},
        {"page_size": 501},
        {"ng_only": 2},
        {"ng_only": -1},
        {"q": "x" * 201},
        {"level": "x" * 65},
    ):
        r = client.get(base, params=params, headers=_headers("quality"))
        assert r.status_code == 400, params
        body = r.json()
        assert body["code"] == 40001, params
        assert body["data"] is None
    assert "records" not in mocked_services


def test_records_service_bad_param_maps_40001(client: TestClient, monkeypatch):
    def _raise(code, **kwargs):  # noqa: ANN001
        raise bad_param("不支持的数据集 mock")

    monkeypatch.setattr("services.supplier_profile_detail.records", _raise)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records",
        params={"dataset": "nope"},
        headers=_headers("quality"),
    )
    assert r.status_code == 400
    assert r.json()["code"] == 40001


# ============================================================
# export
# ============================================================
def test_export_csv_response_headers_and_body(client: TestClient, mocked_services):
    params = {
        "dataset": "inspection",
        "metric": "pass_rate",
        "start": "2026-12-03",
        "end": "2026-12-03",
        "snapshot_date": "2026-12-02",
        "q": "F",
        "level": "A",
        "ng_only": "1",
        "order": "asc",
    }
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export",
        params=params,
        headers=_headers("process"),
    )
    assert r.status_code == 200
    content_type = r.headers["content-type"]
    assert content_type.startswith("text/csv")
    assert "charset=utf-8" in content_type
    assert r.content.startswith(b"\xef\xbb\xbf")
    assert b"id,form_no,_drilldown_supplier_code\r\n102,F2,HW0005\r\n" in r.content
    disp = r.headers["content-disposition"]
    assert disp.startswith('attachment; filename="supplier_HW0005_pass_rate_2026-12-03_2026-12-03.csv"')
    assert "filename*=UTF-8''" in disp
    encoded = quote(
        "供应商_HW0005_批次合格率_2026-12-03_2026-12-03.csv", safe="",
    )
    assert f"filename*=UTF-8''{encoded}" in disp
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-export-rows"] == "2"
    assert r.headers["x-export-total"] == "4"
    assert r.headers["x-export-truncated"] == "0"
    assert "Content-Disposition" in r.headers["access-control-expose-headers"]
    assert "X-Export-Rows" in r.headers["access-control-expose-headers"]
    assert float(r.headers["x-query-ms"]) >= 0
    assert mocked_services["export_csv"] == {
        "code": CODE,
        "dataset": "inspection",
        "metric": "pass_rate",
        "start": "2026-12-03",
        "end": "2026-12-03",
        "snapshot_date": "2026-12-02",
        "q": "F",
        "level": "A",
        "ng_only": True,
        "order": "asc",
    }


def test_export_truncated_header_flag(client: TestClient, monkeypatch):
    payload = _export_payload()
    payload.update({"truncated": True, "exported": 1, "total": 4})

    def _export_csv(code, **kwargs):  # noqa: ANN001
        return payload

    monkeypatch.setattr("services.supplier_profile_detail.export_csv", _export_csv)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export",
        headers=_headers("quality"),
    )
    assert r.status_code == 200
    assert r.headers["x-export-rows"] == "1"
    assert r.headers["x-export-total"] == "4"
    assert r.headers["x-export-truncated"] == "1"


def test_export_validation_error_returns_40001(
    client: TestClient, mocked_services,
):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export",
        params={"ng_only": 2},
        headers=_headers("quality"),
    )
    assert r.status_code == 400
    assert r.json()["code"] == 40001
    assert "export_csv" not in mocked_services


def test_export_service_bad_param(client: TestClient, monkeypatch):
    def _raise(code, **kwargs):  # noqa: ANN001
        raise bad_param("不支持的数据集")

    monkeypatch.setattr("services.supplier_profile_detail.export_csv", _raise)
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export",
        headers=_headers("quality"),
    )
    assert r.status_code == 400
    assert r.json()["code"] == 40001


# ============================================================
# 权限矩阵
# ============================================================
_ALLOWED_READ_ROLES = ["sysadmin", "ops", "quality", "process", "engineer"]
_ALLOWED_EXPORT_ROLES = ["quality", "process", "engineer"]
_DENIED_ROLES = ["supplier", "auditor", "hacker", ""]


@pytest.mark.parametrize("role", _ALLOWED_READ_ROLES)
def test_summary_allowed_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary", headers=_headers(role),
    )
    assert r.status_code == 200, role
    assert r.json()["code"] == 0, role


@pytest.mark.parametrize("role", _DENIED_ROLES)
def test_summary_denied_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary", headers=_headers(role),
    )
    assert r.status_code == 403, role
    body = r.json()
    assert body["code"] == 40302, role
    assert body["data"] is None
    if role == "supplier":
        assert "供应商账号无权查看画像明细数据" in body["message"]
        assert "内部质量/工艺/工程/管理账号" in body["error"]["hint"]
    assert "summary" not in mocked_services


@pytest.mark.parametrize("role", _ALLOWED_READ_ROLES)
def test_records_allowed_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records", headers=_headers(role),
    )
    assert r.status_code == 200, role
    assert r.json()["code"] == 0, role


@pytest.mark.parametrize("role", _DENIED_ROLES)
def test_records_denied_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records", headers=_headers(role),
    )
    assert r.status_code == 403, role
    assert r.json()["code"] == 40302, role
    assert "records" not in mocked_services


@pytest.mark.parametrize("role", _ALLOWED_EXPORT_ROLES)
def test_export_allowed_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export", headers=_headers(role),
    )
    assert r.status_code == 200, role
    assert r.headers["content-type"].startswith("text/csv")


@pytest.mark.parametrize(
    "role", ["sysadmin", "ops", "supplier", "auditor", "hacker", ""],
)
def test_export_denied_roles(role: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export", headers=_headers(role),
    )
    assert r.status_code == 403, role
    body = r.json()
    assert body["code"] == 40302, role
    assert body["data"] is None
    assert "export_csv" not in mocked_services


@pytest.mark.parametrize("endpoint", ["summary", "records", "export"])
def test_missing_user_is_denied(endpoint: str, mocked_services):
    client = _build_client()
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/{endpoint}",
        headers={"X-Test-Anon": "1"},
    )
    assert r.status_code == 403
    body = r.json()
    assert body["code"] == 40302
    assert "缺少登录用户" in body["message"]
    assert set(mocked_services.keys()).isdisjoint(
        {"summary", "records", "export_csv"},
    )


def test_unknown_supplier_code_does_not_bypass_auth(client: TestClient):
    r = client.get(
        f"{PREFIX}/NOPE/drilldown/summary", headers=_headers("supplier"),
    )
    assert r.status_code == 403
    assert r.json()["code"] == 40302


# ============================================================
# 多维度钻取参数（不新增路径，保持旧默认行为）
# ============================================================
def test_summary_passes_dimension_when_provided(client: TestClient, mocked_services):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/summary",
        params={"dimension": "process"},
        headers=_headers("quality"),
    )
    assert r.status_code == 200, r.text
    assert mocked_services["summary"] == {
        "code": CODE,
        "start": None,
        "end": None,
        "snapshot_date": None,
        "dimension": "process",
    }


def test_records_dimension_selects_default_dataset_and_passes_through(
    client: TestClient, mocked_services,
):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/records",
        params={"dimension": "delivery", "metric": "otd_rate"},
        headers=_headers("quality"),
    )
    assert r.status_code == 200, r.text
    captured = mocked_services["records"]
    assert captured["dimension"] == "delivery"
    assert captured["dataset"] == "delivery"
    assert captured["metric"] == "otd_rate"
    assert r.json()["meta"]["dimension"] == "delivery"

    r2 = client.get(
        f"{PREFIX}/{CODE}/drilldown/records",
        params={"dimension": "process", "dataset": "process_param"},
        headers=_headers("quality"),
    )
    assert r2.status_code == 200
    assert mocked_services["records"]["dataset"] == "process_param"
    assert mocked_services["records"]["dimension"] == "process"


def test_export_dimension_selects_default_dataset_and_passes_through(
    client: TestClient, mocked_services,
):
    r = client.get(
        f"{PREFIX}/{CODE}/drilldown/export",
        params={"dimension": "process", "metric": "cpk_min"},
        headers=_headers("quality"),
    )
    assert r.status_code == 200, r.text
    captured = mocked_services["export_csv"]
    assert captured["dimension"] == "process"
    assert captured["dataset"] == "process_detail"
    assert captured["metric"] == "cpk_min"
