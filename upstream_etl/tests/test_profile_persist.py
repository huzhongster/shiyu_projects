import json
from datetime import date, datetime

import pytest

from profile.config import load_weights
from profile.persist import COLUMNS, TABLE, persist_profile
from profile.scoring import compute_scores


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        s = " ".join(str(sql).split())
        self.conn.executed.append((s, params))
        if "information_schema.tables" in s:
            self._row = (1,) if self.conn.has_table else None
        elif s.startswith("DELETE FROM"):
            self.rowcount = self.conn.delete_count
        else:
            self.rowcount = 0

    def executemany(self, sql, seq):
        self.conn.batch.append((" ".join(str(sql).split()), list(seq)))
        self.rowcount = len(seq)

    def fetchone(self):
        return self._row

    def close(self):
        pass


class FakeConn:
    def __init__(self, *, has_table=True, delete_count=1):
        self.has_table = has_table
        self.delete_count = delete_count
        self.executed = []
        self.batch = []
        self.committed = 0
        self.rolled_back = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1


def _result():
    weights = load_weights()
    scores = compute_scores({}, weights)
    supplier = {
        "supplier_code": "HW001",
        "supplier_name": "示例供应商",
        "total_score": scores["total_score"],
        "grade": scores["grade"],
        "grade_label": scores["grade_label"],
        "risk_level": scores["risk_level"],
        "missing_dims": scores["missing_dims"],
        "dims": scores["dims"],
        "metrics": {},
        "warnings": [{"code": "missing_dims", "message": "缺失维度"}],
    }
    unresolved = {
        **supplier,
        "supplier_code": "unresolved:未知",
        "supplier_name": "",
    }
    return {
        "report": {
            "snapshot_date": "2026-12-25",
            "window": {"start": "2026-11-28", "end": "2026-12-25", "days": 28},
            "weights_version": "1.0",
            "source_counts": {"inspections": 1},
            "suppliers": [supplier, unresolved],
        }
    }


def test_persist_replaces_snapshot_and_skips_unresolved():
    conn = FakeConn()
    summary = persist_profile(
        conn, _result(), schema="jac_paint_agent", snapshot=date(2026, 12, 25),
    )
    assert summary["persisted"] == 1
    assert summary["skipped"] == 1
    assert summary["replaced"] == "snapshot"
    assert conn.committed == 1 and conn.rolled_back == 0

    delete_calls = [(s, p) for s, p in conn.executed if s.startswith("DELETE FROM")]
    assert len(delete_calls) == 1
    assert delete_calls[0][0] == f"DELETE FROM jac_paint_agent.{TABLE} WHERE snapshot_date = %s"
    assert delete_calls[0][1] == (date(2026, 12, 25),)

    assert len(conn.batch) == 1
    sql, rows = conn.batch[0]
    assert sql.startswith(f"INSERT INTO jac_paint_agent.{TABLE}")
    assert len(rows) == 1
    row = dict(zip(COLUMNS, rows[0]))
    assert row["supplier_code"] == "HW001"
    assert row["snapshot_date"] == date(2026, 12, 25)
    assert row["change_claim_score"] == 80.0
    dims = json.loads(row["dims_json"])
    assert [d["code"] for d in dims] == [
        "incoming", "process", "delivery", "rectify", "change_claim",
    ]
    assert dims[-1]["weight"] == 20.0
    assert isinstance(row["computed_at"], datetime)


def test_persist_filter_replaces_only_selected_supplier():
    conn = FakeConn()
    summary = persist_profile(
        conn, _result(), schema="jac_paint_agent", snapshot=date(2026, 12, 25),
        supplier_filter=["hw001"],
    )
    assert summary["replaced"] == "suppliers"
    deletes = [(s, p) for s, p in conn.executed if s.startswith("DELETE FROM")]
    assert len(deletes) == 1
    assert "AND supplier_code = %s" in deletes[0][0]
    assert deletes[0][1] == (date(2026, 12, 25), "HW001")


def test_persist_missing_table_rolls_back():
    conn = FakeConn(has_table=False)
    with pytest.raises(RuntimeError, match="不存在"):
        persist_profile(
            conn, _result(), schema="jac_paint_agent", snapshot=date(2026, 12, 25),
        )
    assert conn.rolled_back == 1 and conn.committed == 0
    assert not conn.batch
