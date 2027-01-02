import pytest

from src.client import UpstreamClient, UpstreamHttpError


class FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


API_ROWS = {
    "key": "demo",
    "path": "/demo",
    "table": "ods_demo",
    "body_style": "pageSize",
    "resp_style": "rows",
    "time_format": "datetime",
    "page_size": 2,
}
API_LIST = {
    "key": "demo_list",
    "path": "/demo_list",
    "table": "ods_demo_list",
    "body_style": "page_size",
    "resp_style": "list",
    "time_format": "date",
    "page_size": 2,
}


def test_pagination_rows_style_collects_all_pages():
    calls = []

    def fake_post(url, json, headers, timeout):
        calls.append({"url": url, "json": json, "headers": headers})
        if json["page"] == 1:
            return FakeResp(payload={"code": 200, "message": "ok", "totalCount": 3,
                                     "data": {"rows": [{"id": 1}, {"id": 2}]}})
        return FakeResp(payload={"code": 200, "message": "ok", "totalCount": 3,
                                 "data": {"rows": [{"id": 3}]}})

    client = UpstreamClient(base_url="http://host:8000", post_func=fake_post)
    pages = []
    page_count, fetched = client.fetch_pages(API_ROWS, "tok", "2026-12-01 00:00:00", "2026-12-01 01:00:00",
                                             lambda p, rows: pages.append((p, rows)))
    assert (page_count, fetched) == (2, 3)
    assert [len(rows) for _, rows in pages] == [2, 1]
    assert calls[0]["url"] == "http://host:8000/demo"
    assert calls[0]["headers"]["Authorization"] == "tok"
    assert calls[0]["json"] == {
        "start_time": "2026-12-01 00:00:00",
        "end_time": "2026-12-01 01:00:00",
        "page": 1,
        "pageSize": 2,
    }
    assert calls[1]["json"]["page"] == 2


def test_pagination_list_style_uses_page_size_field():
    calls = []

    def fake_post(url, json, headers, timeout):
        calls.append(json)
        if json["page"] == 1:
            return FakeResp(payload={"code": 200, "msg": "ok", "totalCount": 1,
                                     "data": [{"id": 10}]})
        return FakeResp(payload={"code": 200, "msg": "ok", "totalCount": 1, "data": []})

    client = UpstreamClient(base_url="http://host:8000", post_func=fake_post)
    collected = []
    page_count, fetched = client.fetch_pages(API_LIST, "tok", "2026-12-01", "2026-12-02",
                                             lambda p, rows: collected.extend(rows))
    assert (page_count, fetched) == (1, 1)
    assert collected == [{"id": 10}]
    assert "page_size" in calls[0] and "pageSize" not in calls[0]


def test_retry_on_5xx_then_success():
    attempts = {"n": 0}
    sleeps = []

    def fake_post(url, json, headers, timeout):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return FakeResp(status_code=500, text="boom")
        return FakeResp(payload={"code": 200, "data": {"rows": []}})

    client = UpstreamClient(base_url="http://h", max_retries=2, backoff_base=0.1,
                            post_func=fake_post, sleep_func=sleeps.append)
    body = client.post_json("/x", "tok", {"a": 1}, api_key="demo")
    assert body["code"] == 200
    assert attempts["n"] == 2
    assert sleeps == [0.1]


def test_non_retryable_4xx_raises_immediately():
    attempts = {"n": 0}

    def fake_post(url, json, headers, timeout):
        attempts["n"] += 1
        return FakeResp(status_code=404, text="not found")

    client = UpstreamClient(base_url="http://h", max_retries=3, post_func=fake_post)
    with pytest.raises(UpstreamHttpError):
        client.post_json("/x", "tok", {}, api_key="demo")
    assert attempts["n"] == 1


def test_business_code_not_200_raises():
    def fake_post(url, json, headers, timeout):
        return FakeResp(payload={"code": 500, "message": "查询失败"})

    client = UpstreamClient(base_url="http://h", post_func=fake_post)
    with pytest.raises(UpstreamHttpError) as ei:
        client.fetch_pages(API_ROWS, "tok", "2026-12-01 00:00:00", "2026-12-01 01:00:00", lambda p, r: None)
    assert "code=500" in str(ei.value)


def test_stops_at_max_pages():
    def fake_post(url, json, headers, timeout):
        return FakeResp(payload={"code": 200, "totalCount": 10000,
                                 "data": {"rows": [{"id": json["page"]}, {"id": json["page"] + 100}]}})

    client = UpstreamClient(base_url="http://h", post_func=fake_post)
    page_count, fetched = client.fetch_pages(API_ROWS, "tok", "a", "b", lambda p, r: None, max_pages=3)
    assert page_count == 3
    assert fetched == 6
