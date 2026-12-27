# -*- coding: utf-8 -*-
"""tests/test_health_daily_etl.py —— 健康日快照 ETL（纯函数 + 假连接）。

不连真实 MES / TDengine：
* ``plan`` 注入设备、规则、日聚合；
* ``precheck`` / ``persist`` 注入假连接与假 TDengine 查询；
* 断言先 DELETE 后 INSERT、提交/回滚、跳过缺失设备等关键语义。
"""
from __future__ import annotations

from datetime import date

import pytest

from core import etl_config
from skills._shared import jac_ts_anomaly
from services import health_daily_etl as E


# ============================================================
# 配置
# ============================================================
def test_etl_config_env_overrides(monkeypatch):
    monkeypatch.setenv("JAC_ETL_DB_DIALECT", "mysql")
    monkeypatch.setenv("JAC_ETL_DB_HOST", "10.0.0.9")
    monkeypatch.setenv("JAC_ETL_DB_PORT", "3307")
    monkeypatch.setenv("JAC_ETL_DB_USER", "etl_user")
    monkeypatch.setenv("JAC_ETL_DB_PASSWORD", "etl_secret")
    monkeypatch.setenv("JAC_ETL_DB_NAME", "etl_db")
    cfg = etl_config.load()
    assert (cfg.host, cfg.port, cfg.user, cfg.database) == (
        "10.0.0.9", 3307, "etl_user", "etl_db",
    )
    assert "etl_secret" not in str(cfg.masked())


def test_etl_config_rejects_placeholder_password(monkeypatch):
    monkeypatch.setenv("JAC_ETL_DB_PASSWORD", "PROD_CHANGE_ME")
    with pytest.raises(etl_config.EtlConfigError, match="占位符"):
        etl_config.load()


def test_etl_enabled_switch(monkeypatch):
    monkeypatch.setenv("JAC_HEALTH_ETL_ENABLED", "0")
    assert etl_config.enabled() is False
    monkeypatch.setenv("JAC_HEALTH_ETL_ENABLED", "1")
    assert etl_config.enabled() is True


def test_assert_target_accepts_matching_gauss_schema():
    cfg = etl_config.EtlDbConfig(
        dialect="gaussdb", host="h", port=8000, user="u", password="p",
        database="jac_paint_agent", schema="jac_paint_mes",
    )
    info = etl_config.assert_target(
        FakeConn(database="jac_paint_agent", schema="jac_paint_mes"), cfg,
    )
    assert info == {"database": "jac_paint_agent", "schema": "jac_paint_mes"}


def test_assert_target_rejects_wrong_schema():
    cfg = etl_config.EtlDbConfig(
        dialect="gaussdb", host="h", port=8000, user="u", password="p",
        database="jac_paint_agent", schema="jac_paint_mes",
    )
    with pytest.raises(etl_config.EtlConfigError, match="schema"):
        etl_config.assert_target(
            FakeConn(database="jac_paint_agent", schema="public"), cfg,
        )


# ============================================================
# 假连接
# ============================================================
class FakeCursor:
    def __init__(self, conn: "FakeConn") -> None:
        self.conn = conn
        self.rowcount = 0
        self._one = None
        self._rows: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        self.conn.calls.append(("execute", text, params))
        low = text.lower()
        if low.startswith("select database()"):
            self._one = {"db": self.conn.database}
        elif "current_database()" in low:
            self._one = {"db": self.conn.database, "sch": self.conn.schema}
        elif "count(*) as n from mes_equipment_health" in low:
            self._one = {"n": self.conn.existing}
        elif "select equipment_id, health_score from mes_equipment_health" in low:
            self._rows = list(self.conn.previous_rows)
        elif low.startswith("delete from mes_equipment_health"):
            self.rowcount = self.conn.existing
        return self.rowcount

    def executemany(self, sql, rows):
        text = " ".join(str(sql).split())
        self.conn.calls.append(("executemany", text, list(rows)))
        if self.conn.fail_insert:
            raise RuntimeError("simulated insert failure")
        self.conn.inserted.extend(rows)
        self.rowcount = len(rows)
        return self.rowcount

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, *, database="jac_paint_mes", schema="jac_paint_mes",
                 existing=0, previous_rows=None, fail_insert=False):
        self.database = database
        self.schema = schema
        self.existing = existing
        self.previous_rows = previous_rows or []
        self.fail_insert = fail_insert
        self.calls: list[tuple] = []
        self.inserted: list[list] = []
        self.committed = 0
        self.rolled_back = 0
        self.closed = 0

    def cursor(self, *args, **kwargs):
        return FakeCursor(self)

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def close(self):
        self.closed += 1


def _cfg() -> etl_config.EtlDbConfig:
    return etl_config.EtlDbConfig(
        dialect="mysql", host="127.0.0.1", port=3306,
        user="jac_etl", password="secret", database="jac_paint_mes",
    )


def _device(**over):
    item = {
        "physical_key": "AREA|SYS|DEV1",
        "subtable_name": "d_dev1",
        "system_kind": "EXHAUST",
        "columns": ["vib_mm_s", "bearing_temp_c"],
        "device_code": "DEV1",
        "device_name": "测试设备",
        "area_name": "测试区域",
    }
    item.update(over)
    return item


def _rules() -> dict:
    return {
        "metric_columns": {"VIB": "vib_mm_s", "BRG": "bearing_temp_c", "TMP": "temp_c"},
        "defaults": {
            "VIB": {"unit": "mm/s", "limit": {"mode": "absolute", "high": 4.5}},
            "BRG": {"unit": "℃", "limit": {"mode": "absolute", "high": 70}},
            "TMP": {"unit": "℃", "limit": {"mode": "absolute", "high": 75}},
        },
        "system_kind_overrides": {},
        "device_overrides": {},
    }


def _aggregates(values: dict[str, dict[str, float]]) -> dict:
    """``{sub: {date: value}}`` → ``{metric: {date: {sub: {value,n}}}}``。"""
    by_day: dict[str, dict] = {}
    for sub, days in values.items():
        for day, value in days.items():
            by_day.setdefault(day, {})[sub] = {"value": value, "n": 960}
    return {"VIB": by_day}


# ============================================================
# 目标日与设备/指标
# ============================================================
def test_target_date_defaults_to_previous_day():
    assert E.target_date({}, today=date(2026, 11, 12)) == date(2026, 11, 11)
    assert E.target_date({"target_date": "2026-08-12"}, today=date(2026, 11, 12)) == date(2026, 8, 12)


def test_metric_candidates_prefers_configured_then_fallback():
    dev = E._devices([_device(columns=["bearing_temp_c"])])[0]
    got = E._metric_candidates(dev, {"device_metric_overrides": {"AREA/SYS/DEV1": "VIB"}}, _rules())
    assert got[0] == ("BRG", "bearing_temp_c"), "VIB 列不存在时应回退 BRG"
    assert all(metric != "VIB" for metric, _ in got)


def test_plan_scores_device_and_marks_active_window():
    days = {f"2026-08-{d:02d}": 4.0 for d in range(6, 13)}
    days["2026-08-12"] = 5.0
    out = E.plan(
        {"target_date": "2026-08-12", "trend_days": 7},
        devices=[_device()],
        rules=_rules(),
        aggregates=_aggregates({"d_dev1": days}),
    )
    assert out["scanned"] == 1
    assert len(out["rows"]) == 1
    row = out["rows"][0]
    assert row["equipment_id"] == "AREA/SYS/DEV1"
    assert row["degrade_metric"] == "振动 mm/s"
    assert row["current_value"] == 5.0
    assert row["threshold_value"] == 4.5
    assert row["failure_window"] == "2026-08-12 ~ 2026-08-12"
    assert row["score_version"] == "health-v1"
    assert row["score_margin"] == 49.2  # 5/4.5=1.111 -> 余量分
    assert 0 <= row["health_score"] <= 100


def test_plan_skips_missing_device_and_missing_threshold():
    devices = [
        _device(),
        _device(physical_key="AREA|SYS|DEV2", subtable_name="d_dev2", device_code="DEV2"),
    ]
    days = {f"2026-08-{d:02d}": 3.0 for d in range(6, 13)}
    out = E.plan(
        {"target_date": "2026-08-12"},
        devices=devices,
        rules=_rules(),
        aggregates=_aggregates({"d_dev1": days}),
    )
    assert [r["equipment_id"] for r in out["rows"]] == ["AREA/SYS/DEV1"]
    assert len(out["skipped"]) == 1
    assert out["skipped"][0]["equipment"] == "AREA/SYS/DEV2"
    assert "无运行数据" in out["skipped"][0]["reason"]

    no_threshold = _rules()
    no_threshold["defaults"]["VIB"]["limit"]["high"] = None
    out2 = E.plan(
        {"target_date": "2026-08-12"},
        devices=[_device()],
        rules=no_threshold,
        aggregates=_aggregates({"d_dev1": days}),
    )
    assert out2["rows"] == []
    assert out2["skipped"][0]["reason"] == "无可用阈值"


def test_plan_falls_back_to_bearing_temp():
    days = {f"2026-08-{d:02d}": 68.0 for d in range(6, 13)}
    devices = [_device(columns=["bearing_temp_c"])]
    out = E.plan(
        {"target_date": "2026-08-12"},
        devices=devices,
        rules=_rules(),
        aggregates={
            "BRG": {
                day: {"d_dev1": {"value": value, "n": 960}}
                for day, value in days.items()
            }
        },
    )
    assert out["rows"][0]["degrade_metric"] == "轴承温度 ℃"
    assert out["rows"][0]["threshold_value"] == 70.0
    assert out["metricCounts"] == {"BRG": 1}


def test_plan_threshold_override_wins():
    days = {f"2026-08-{d:02d}": 68.0 for d in range(6, 13)}
    out = E.plan(
        {"target_date": "2026-08-12",
         "threshold_overrides": {"AREA/SYS/DEV1": {"BRG": 75}}},
        devices=[_device(columns=["bearing_temp_c"])],
        rules=_rules(),
        aggregates={
            "BRG": {day: {"d_dev1": {"value": value, "n": 960}}
                    for day, value in days.items()}
        },
    )
    assert out["rows"][0]["threshold_value"] == 75.0


def test_plan_reports_coverage_and_skip_reasons():
    days = {f"2026-08-{d:02d}": 3.0 for d in range(6, 13)}
    devices = [
        _device(),
        _device(physical_key="AREA|SYS|DEV2", subtable_name="d_dev2", device_code="DEV2"),
    ]
    out = E.plan(
        {"target_date": "2026-08-12"},
        devices=devices,
        rules=_rules(),
        aggregates=_aggregates({"d_dev1": days}),
    )
    assert out["coverage"] == {"scored": 1, "expected": 2, "ratio": 0.5, "idle": 0}
    assert out["skipReasonCounts"] == {"目标日无运行数据": 1}
    assert out["idleDevices"] == []


def test_plan_uses_idle_fallback_and_caps_confidence():
    days = {
        day: {"d_dev1": {"value": 40.0, "n": 960, "state": 0}}
        for day in (f"2026-08-{d:02d}" for d in range(6, 13))
    }
    out = E.plan(
        {"target_date": "2026-08-12", "idle_metrics": ["TMP"]},
        devices=[_device(columns=["temp_c"])],
        rules=_rules(),
        aggregates={"TMP": days},
    )
    rows = out["rows"]
    assert len(rows) == 1
    assert rows[0]["degrade_metric"] == "温度 ℃"
    # 960 样本本应 0.9，停机回退压到 idle_confidence_max=0.6
    assert rows[0]["confidence"] == 0.6
    assert out["idleDevices"] == ["AREA/SYS/DEV1"]
    assert out["coverage"]["idle"] == 1


def test_plan_never_scores_idle_vibration():
    days = {
        day: {"d_dev1": {"value": 0.15, "n": 960, "state": 0}}
        for day in (f"2026-08-{d:02d}" for d in range(6, 13))
    }
    out = E.plan(
        {"target_date": "2026-08-12", "idle_metrics": ["TMP", "BRG"]},
        devices=[_device(columns=["vib_mm_s"])],
        rules=_rules(),
        aggregates={"VIB": days},
    )
    assert out["rows"] == []
    assert out["skipped"][0]["reason"].startswith("仅有停机数据")


def test_load_aggregates_falls_back_to_idle_samples():
    sqls: list[str] = []

    def fake(sql: str):
        sqls.append(sql)
        if "tbname IN" in sql:
            return [{"tbname": "d_idle", "v": 40.0, "n": 10}]
        return [{"tbname": "d_run", "v": 3.0, "n": 10}]

    out, notes = E._load_aggregates(
        ["TMP"], [date(2026, 8, 12)], {"idle_metrics": ["TMP"]},
        td_query=fake, subtables=["d_run", "d_idle"],
    )
    cells = out["TMP"]["2026-08-12"]
    assert cells["d_run"]["state"] == 1
    assert cells["d_idle"] == {"value": 40.0, "n": 10, "state": 0}
    assert any("tbname IN ('d_idle')" in sql for sql in sqls)
    assert any("停机样本回退" in note for note in notes)


def test_load_aggregates_skips_fallback_when_metric_not_allowed():
    sqls: list[str] = []

    def fake(sql: str):
        sqls.append(sql)
        return [{"tbname": "d_run", "v": 3.0, "n": 10}]

    out, _notes = E._load_aggregates(
        ["VIB"], [date(2026, 8, 12)], {"idle_metrics": ["TMP", "BRG"]},
        td_query=fake, subtables=["d_run", "d_idle"],
    )
    assert all("tbname IN" not in sql for sql in sqls)
    assert out["VIB"]["2026-08-12"]["d_run"]["state"] == 1


# ============================================================
# 预检
# ============================================================
def _td_ready(_sql: str):
    return [{"last_ts": "2026-08-12T14:29:00.000Z"}]


def test_precheck_always_ready_and_reports_existing():
    conn = FakeConn(existing=0)
    out = E.precheck(
        {"target_date": "2026-08-12"}, conn=conn, cfg=_cfg(), td_query=_td_ready,
        enabled_flag=True,
    )
    assert out["status"] == "ready", out
    assert out["targetDate"] == "2026-08-12"
    assert out["existing"] == 0
    assert out["dataInfo"]["ready"] is True

    # 已有 100 行也要重新算：例行覆盖，不再出现 already_done
    again = E.precheck(
        {"target_date": "2026-08-12"}, conn=FakeConn(existing=100),
        cfg=_cfg(), td_query=_td_ready, enabled_flag=True,
    )
    assert again["status"] == "ready", again
    assert again["existing"] == 100


def test_precheck_incomplete_data_is_diagnostic_only():
    out = E.precheck(
        {"target_date": "2026-08-12"}, conn=FakeConn(),
        cfg=_cfg(), td_query=lambda _sql: [{"last_ts": None}],
        enabled_flag=True,
    )
    assert out["status"] == "ready", out
    assert out["dataInfo"]["ready"] is False

    disabled = E.precheck(
        {"target_date": "2026-08-12"}, conn=FakeConn(), cfg=_cfg(),
        enabled_flag=False,
    )
    assert disabled["status"] == "disabled"


def test_precheck_config_missing(monkeypatch):
    def boom():
        raise etl_config.EtlConfigError("not configured")

    monkeypatch.setattr(etl_config, "load", boom)
    out = E.precheck({"target_date": "2026-08-12"}, enabled_flag=True)
    assert out["status"] == "config_missing"


def test_precheck_legacy_params_ignored():
    """``force`` / ``min_rows`` / ``require_ready`` 已废弃：忽略但不应报错。"""
    out = E.precheck(
        {"target_date": "2026-08-12", "force": False, "min_rows": 50,
         "require_ready": False},
        conn=FakeConn(existing=100), cfg=_cfg(), td_query=_td_ready,
        enabled_flag=True,
    )
    assert out["status"] == "ready", out


# ============================================================
# 持久化
# ============================================================
def test_persist_deletes_then_inserts_in_one_transaction():
    conn = FakeConn(existing=1, previous_rows=[{"equipment_id": "AREA/SYS/DEV1",
                                                "health_score": 72.0}])
    rows = [{
        "equipment_id": "AREA/SYS/DEV1",
        "health_score": 80.0,
        "score_margin": 90.0,
        "score_trend": 80.0,
        "score_window": 100.0,
        "score_legacy": None,
        "score_version": "health-v1",
        "degrade_metric": "振动 mm/s",
        "current_value": 4.0,
        "threshold_value": 4.5,
        "failure_window": "暂不预警",
        "maintain_window": "计划保养",
        "root_cause_cat": "设备磨损",
        "confidence": 0.9,
    }]
    out = E.persist(rows, target_date="2026-08-12", run_id="RUN-T", conn=conn, cfg=_cfg())
    assert out["written"] == 1
    assert out["deleted"] == 1
    assert conn.committed == 1
    assert conn.rolled_back == 0
    assert len(conn.inserted) == 1
    assert conn.inserted[0][0] == "AREA/SYS/DEV1"
    assert conn.inserted[0][5] == 72.0, "score_legacy 应取前一天"
    ops = [
        (kind, sql.split()[0].lower())
        for kind, sql, _params in conn.calls
    ]
    delete_at = next(i for i, (_kind, verb) in enumerate(ops) if verb == "delete")
    insert_at = next(i for i, (kind, _verb) in enumerate(ops) if kind == "executemany")
    assert delete_at < insert_at, "必须在 INSERT 前 DELETE"
    assert conn.calls[-1][0] == "executemany"


def test_persist_rolls_back_on_insert_failure():
    conn = FakeConn(existing=1, fail_insert=True)
    rows = [{"equipment_id": "AREA/SYS/DEV1", "health_score": 80.0,
             "score_version": "health-v1", "snapshot_date": "2026-08-12"}]
    with pytest.raises(RuntimeError, match="simulated"):
        E.persist(rows, target_date="2026-08-12", conn=conn, cfg=_cfg())
    assert conn.rolled_back == 1
    assert conn.committed == 0


def test_persist_empty_rows_does_not_connect():
    out = E.persist([], target_date="2026-08-12")
    assert out["skipped"] is True
    assert out["reason"] == "no_rows"
    assert out["written"] == 0


def test_persist_refuses_coverage_regression():
    """已有 100 行、本轮只能写 25 行 → 不删不写，保留上一轮结果。"""
    conn = FakeConn(existing=100)
    rows = [{"equipment_id": f"D{i}", "health_score": 80.0,
             "score_version": "health-v1"} for i in range(25)]
    out = E.persist(rows, target_date="2026-08-12", conn=conn, cfg=_cfg(),
                    params={"preserve_ratio": 0.8})
    assert out["skipped"] is True
    assert out["reason"] == "coverage_regressed"
    assert out["existing"] == 100
    assert out["incoming"] == 25
    assert not any(sql.lower().startswith("delete")
                   for _kind, sql, _params in conn.calls), "降级时不得 DELETE"
    assert conn.inserted == []
    assert conn.committed == 0


def test_persist_overwrites_when_coverage_grows():
    """已有 25 行、本轮 100 行 → 正常覆盖。"""
    conn = FakeConn(existing=25)
    rows = [{"equipment_id": f"D{i}", "health_score": 80.0,
             "score_version": "health-v1"} for i in range(100)]
    out = E.persist(rows, target_date="2026-08-12", conn=conn, cfg=_cfg(),
                    params={"preserve_ratio": 0.8})
    assert out["written"] == 100
    assert out["deleted"] == 25
    assert len(conn.inserted) == 100
    assert conn.committed == 1


def test_persist_empty_rows_allow_empty_clear_deletes_existing():
    """显式重算确认为空时，才允许清空目标日旧快照。"""
    conn = FakeConn(existing=3)
    out = E.persist([], target_date="2026-08-12", conn=conn, cfg=_cfg(),
                    allow_empty_clear=True)
    assert out["written"] == 0
    assert out["deleted"] == 3
    assert out["skipped"] is False
    assert any(sql.lower().startswith("delete")
               for _kind, sql, _params in conn.calls)
    assert conn.inserted == []
    assert conn.committed == 1


def test_persist_allow_shrink_only_for_explicit_recalc():
    conn = FakeConn(existing=100)
    rows = [{"equipment_id": f"D{i}", "health_score": 80.0,
             "score_version": "health-v1"} for i in range(25)]
    out = E.persist(rows, target_date="2026-08-12", conn=conn, cfg=_cfg(),
                    params={"preserve_ratio": 0.8}, allow_shrink=True)
    assert out["written"] == 25
    assert out["deleted"] == 100
    assert len(conn.inserted) == 25
    assert conn.committed == 1


# ============================================================
# scanner 包装
# ============================================================
def test_scanner_wraps_plan_without_side_effects(monkeypatch):
    from services import inspect_scanners as S

    monkeypatch.setattr(E, "plan", lambda params: {
        "targetDate": "2026-08-12", "rows": [{"equipment_id": "D"}],
        "scanned": 1, "skipped": [], "metricCounts": {"VIB": 1},
        "note": "ok", "notes": [],
    })
    out = S.scan_health_daily_etl({"target_date": "2026-08-12"})
    assert out["healthRows"] == [{"equipment_id": "D"}]
    assert out["targetDate"] == "2026-08-12"
    assert out["scanned"] == 1
    assert out["findings"] == []


def test_run_task_etl_persists_then_archives(monkeypatch):
    from services import inspect as I
    from services import inspect_scanners as S

    calls = {}

    def fake_scanner(params):
        return {
            "findings": [], "violations": [], "scanned": 1,
            "watermark": "2026-08-12", "note": "fake",
            "healthRows": [{"equipment_id": "D1"}], "targetDate": "2026-08-12",
        }

    monkeypatch.setitem(S.SCANNERS, "health_daily_etl", fake_scanner)
    monkeypatch.setattr(E, "precheck", lambda params: {
        "status": "ready", "targetDate": "2026-08-12",
    })
    monkeypatch.setattr(I, "_open_run", lambda *a, **k: {
        "runId": "RUN-T", "slot": "2026-08-12 00:00:00.000",
    })
    monkeypatch.setattr(I, "_close_run", lambda *a, **k: None)
    monkeypatch.setattr(I, "_touch_task", lambda *a, **k: None)
    monkeypatch.setattr(I, "_invalidate", lambda kind: calls.setdefault("invalidate", kind))
    monkeypatch.setattr(I, "apply_findings", lambda **k: {
        "hits": 0, "newHits": 0, "resolved": 0, "pushed": 0,
    })

    def fake_persist(rows, **kw):
        calls["persist"] = (rows, kw)
        return {"written": 1, "deleted": 0, "targetDate": "2026-08-12"}

    def fake_archive(target, **kw):
        calls["archive"] = (target, kw)
        return {"written": 1}

    monkeypatch.setattr(E, "persist", fake_persist)
    monkeypatch.setattr(E, "archive", fake_archive)
    task = {
        "task_id": "INS-HEALTH-DAILY", "kind": "health_daily_etl",
        "name": "健康日快照", "cron": "*/10 * * * *", "enabled": 1,
        "params": {"target_date": "2026-08-12"},
    }
    out = I.run_task(task, trigger_mode="manual")
    assert out["status"] == "ok"
    assert out["runId"] == "RUN-T"
    assert calls["persist"][0] == [{"equipment_id": "D1"}]
    assert calls["persist"][1]["target_date"] == "2026-08-12"
    assert calls["archive"][0] == "2026-08-12"
    assert calls["invalidate"] == "health_daily_etl"
