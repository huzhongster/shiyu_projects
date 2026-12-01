"""接口契约：统一响应信封、traceId、错误码与 OpenAPI 一致性。"""

from __future__ import annotations

from tests.conftest import auth_headers, make_client, run
from app.main import app

ENVELOPE_KEYS = {"code", "message", "data", "traceId"}


def test_success_envelope_shape() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            for path in ("/api/v1/work-orders?page=1&pageSize=2",
                         "/api/v1/tasks?page=1&pageSize=2",
                         "/api/v1/work-reports?page=1&pageSize=2",
                         "/api/v1/reports/catalog",
                         "/api/v1/stock/balances",
                         "/api/v1/products?page=1&pageSize=2"):
                resp = await client.get(path, headers=headers)
                body = resp.json()
                assert resp.headers.get("X-Trace-Id"), path
                assert resp.headers.get("X-Response-Time") is not None, path
                keys = set(body)
                assert ENVELOPE_KEYS <= keys, (path, keys)
                assert body["code"] == 0, (path, body)
                assert resp.status_code == 200, path

    run(_case())


def test_error_envelope_shape() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.get("/api/v1/work-orders")
            body = resp.json()
            assert ENVELOPE_KEYS <= set(body)
            assert body["code"] != 0
            assert isinstance(body["message"], str) and body["message"]
            assert body["traceId"] == resp.headers.get("X-Trace-Id")

    run(_case())


def test_unknown_route_returns_envelope() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.get("/api/v1/not-exist-route")
            body = resp.json()
            assert resp.status_code == 404
            assert "code" in body and "traceId" in body

    run(_case())


def test_health_endpoints_are_open() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.get("/health")
            assert resp.status_code == 200
            health = resp.json()
            payload = health.get("data") if "data" in health else health
            assert payload["status"] == "ok"

            resp = await client.get("/api/v1/open/health")
            assert resp.status_code == 200

    run(_case())


def test_openapi_document_builds() -> None:
    schema = app.openapi()
    assert schema["info"]["title"]
    paths = schema["paths"]
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/work-orders" in paths
    assert len(paths) > 100
