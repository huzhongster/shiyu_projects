from datetime import datetime
from types import SimpleNamespace

from src.client import UpstreamHttpError
from src.sync import compute_window, sync_api


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []
        self.rowcount = 0

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self.conn.executed.append((s, params))
        self._rows = []
        self.rowcount = 1
        if "information_schema.columns" in s:
            table = params[1]
            self._rows = list(self.conn.meta.get(table, []))
        elif s.startswith("SELECT last_end_time"):
            key = params[0]
            self._rows = [(self.conn.cursors.get(key),)]
        elif s.startswith("SELECT id FROM"):
            table = s.split()[3]
            existing = self.conn.existing.get(table, set())
            self._rows = [(int(i),) for i in params if int(i) in existing]
        elif s.startswith("UPDATE etl_sync_cursor"):
            key = params[-1]
            self.rowcount = 1 if key in self.conn.cursors else 0
            if self.rowcount:
                self.conn.cursors[key] = params[0]
        elif s.startswith("INSERT INTO etl_sync_cursor"):
            self.conn.cursors[params[0]] = params[1]
        elif s.startswith("INSERT INTO etl_sync_run"):
            self.conn.runs[params[0]] = {"status": params[11], "params": params}
        elif s.startswith("UPDATE etl_sync_run"):
            # params: window_start, window_end, pages, fetched, inserted, duplicated, status, error, elapsed, finished, run_id
            run_id = params[-1]
            if run_id in self.conn.runs:
                self.conn.runs[run_id]["status"] = params[6]
                self.conn.runs[run_id]["params"] = params
        elif s.startswith("INSERT IGNORE INTO"):
            self.conn.inserts.append((s, params))

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def close(self):
        pass


class FakeConn:
    def __init__(self, meta, existing=None, cursors=None):
        self.meta = meta
        self.existing = existing or {}
        self.cursors = cursors or {}
        self.executed = []
        self.inserts = []
        self.runs = {}
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


META = {
    "ods_demo": [
        ("id", "bigint"),
        ("name", "text"),
        ("etl_time", "timestamp without time zone"),
        ("local_etl_time", "timestamp without time zone"),
    ]
}

API = {
    "key": "demo",
    "name": "演示接口",
    "path": "/demo",
    "table": "ods_demo",
    "body_style": "pageSize",
    "resp_style": "rows",
    "time_format": "datetime",
    "page_size": 2,
}


def make_cfg():
    return SimpleNamespace(
        schema="jac_paint_agent",
        overlap_minutes=5,
        initial_backfill_days=1,
        insert_chunk_size=200,
        max_error_len=900,
        token_for=lambda api: "tok",
    )


class FakeClient:
    def __init__(self, pages, error=None):
        self.pages = pages
        self.error = error
        self.calls = []

    def fetch_pages(self, api, token, start_str, end_str, on_page, *, max_pages=500):
        self.calls.append((token, start_str, end_str))
        if self.error:
            raise self.error
        total = 0
        for i, rows in enumerate(self.pages, start=1):
            on_page(i, rows)
            total += len(rows)
        return len(self.pages), total


def test_compute_window_datetime_first_run():
    now = datetime(2026, 12, 25, 12, 0, 0)
    w = compute_window("datetime", None, now, overlap_minutes=5, backfill_days=1)
    assert w["start_str"] == "2026-12-24 12:00:00"
    assert w["end_str"] == "2026-12-25 12:00:00"
    assert w["cursor_end"] == now


def test_compute_window_datetime_with_cursor_overlap():
    now = datetime(2026, 12, 25, 12, 20, 0)
    last_end = datetime(2026, 12, 25, 12, 0, 0)
    w = compute_window("datetime", last_end, now, overlap_minutes=5, backfill_days=1)
    assert w["start_str"] == "2026-12-25 11:55:00"
    assert w["end_str"] == "2026-12-25 12:20:00"


def test_compute_window_date_style_overlaps_one_day():
    now = datetime(2026, 12, 25, 9, 0, 0)
    w = compute_window("date", None, now, overlap_minutes=5, backfill_days=1)
    assert (w["start_str"], w["end_str"]) == ("2026-12-24", "2026-12-25")
    w2 = compute_window("date", datetime(2026, 12, 25, 23, 59, 59), now, overlap_minutes=5, backfill_days=1)
    assert (w2["start_str"], w2["end_str"]) == ("2026-12-24", "2026-12-25")


def test_sync_dedup_discards_existing_and_in_page_duplicates():
    conn = FakeConn(META, existing={"ods_demo": {1}})
    client = FakeClient([
        [
            {"id": 1, "name": "exists"},
            {"id": 2, "name": "new", "etl_time": "2026-12-01 00:00:00"},
            {"id": 2, "name": "dup_in_page"},
        ]
    ])
    now = datetime(2026, 12, 25, 12, 0, 0)
    res = sync_api(conn, make_cfg(), client, API, now, token="tok")

    assert res["status"] == "SUCCESS"
    assert (res["fetched"], res["inserted"], res["duplicated"]) == (3, 1, 2)
    assert res["window_start"] == "2026-12-24 12:00:00"
    assert res["window_end"] == "2026-12-25 12:00:00"

    assert len(conn.inserts) == 1
    sql, params = conn.inserts[0]
    assert "INSERT IGNORE INTO ods_demo" in sql
    # 4 列：id, name, etl_time, local_etl_time
    assert params == (2, "new", "2026-12-01 00:00:00", now)

    assert conn.cursors["demo"] == now
    run = conn.runs[res["run_id"]]
    assert run["status"] == "SUCCESS"


def test_sync_failure_does_not_advance_cursor():
    conn = FakeConn(META)
    now = datetime(2026, 12, 25, 12, 0, 0)
    client = FakeClient([], error=UpstreamHttpError("接口返回 code=500"))
    res = sync_api(conn, make_cfg(), client, API, now, token="tok")

    assert res["status"] == "FAILED"
    assert "code=500" in res["error"]
    assert conn.cursors == {}
    assert conn.runs[res["run_id"]]["status"] == "FAILED"
    assert conn.inserts == []


def test_sync_incremental_window_uses_cursor():
    last_end = datetime(2026, 12, 25, 11, 40, 0)
    conn = FakeConn(META, cursors={"demo": last_end})
    client = FakeClient([[]])
    now = datetime(2026, 12, 25, 12, 0, 0)
    res = sync_api(conn, make_cfg(), client, API, now, token="tok")
    assert res["status"] == "SUCCESS"
    token, start_str, end_str = client.calls[0]
    assert (token, start_str, end_str) == ("tok", "2026-12-25 11:35:00", "2026-12-25 12:00:00")
    assert conn.cursors["demo"] == now


def test_field_alignment_warns_on_mismatched_columns(caplog):
    import logging
    from src.sync import _log_field_alignment

    columns = ["id", "process_no", "name", "local_etl_time"]
    row = {"id": 1, "processNo": "P001", "name": "n", "extra_col": "x"}
    with caplog.at_level(logging.WARNING, logger="upstream_etl.sync"):
        _log_field_alignment("demo", "ods_demo", columns, row)
    text = caplog.text
    assert "接口多出" in text and "extra_col" in text
    assert "接口缺少" in text and "process_no" in text
    assert "疑似同名字段" in text and "processNo" in text and "process_no" in text


def test_sync_missing_table_fails_cleanly():
    conn = FakeConn({})
    client = FakeClient([[]])
    res = sync_api(conn, make_cfg(), client, API, datetime(2026, 12, 25, 12, 0, 0), token="tok")
    assert res["status"] == "FAILED"
    assert "目标表不存在" in res["error"]
    assert conn.cursors == {}
