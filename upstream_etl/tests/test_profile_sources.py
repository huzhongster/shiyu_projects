from profile.sources import load_sources


class FakeCursor:
    def __init__(self, data=None, fail=None):
        self.data = data or {}
        self.fail = fail or set()
        self.executed = []
        self._rows = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self.executed.append((s, params))
        for key in self.fail:
            if key in s:
                raise RuntimeError(f"relation {key} does not exist")
        self._rows = []
        for table, rows in self.data.items():
            if f".{table} " in s + " ":
                self._rows = list(rows)
                break

    def fetchall(self):
        return list(self._rows)


def test_load_sources_basic_and_missing_tables_warn():
    cur = FakeCursor(
        data={
            "ods_qms_incoming_inspection": [{"id": 1, "form_no": "F1"}],
            "ods_srm_process_param": [{"id": 10}],
            "ods_srm_process_param_detail": [{"id": 100, "process_param_id": 10}],
            "mes_supplier_delivery": [{"supplier_code": "HW001", "delay_days": 0, "order_qty": 1, "shortage_qty": 0}],
        },
        fail={"ods_qms_reject_disposition"},
    )
    out = load_sources(cur, schema="jac_paint_agent", start="2026-11-28", end="2026-12-25")
    assert len(out["inspections"]) == 1
    assert len(out["process_details"]) == 1
    assert out["delivery_available"] is True
    assert out["reject_dispositions"] == []
    codes = {w.code for w in out["warnings"]}
    assert "reject_dispositions_query_failed" in codes
    # 检查窗口参数与 DATE 转换
    sql, params = cur.executed[0]
    assert "CAST(COALESCE(inspector_date, created_time) AS DATE) BETWEEN %s AND %s" in sql
    assert params == ["2026-11-28", "2026-12-25"]


def test_load_sources_delivery_unavailable_is_warning_only():
    cur = FakeCursor(data={}, fail={"mes_supplier_delivery"})
    out = load_sources(cur, schema="jac_paint_agent", start="2026-12-01", end="2026-12-25",
                       delivery_table="mes_supplier_delivery")
    assert out["delivery_available"] is False
    assert out["delivery_error"]
    assert any(w.code == "delivery_unavailable" for w in out["warnings"])


class TupleCursor:
    """模拟 psycopg2 默认游标：description + tuple 行。"""

    def __init__(self, data=None):
        self.data = data or {}
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self._rows = []
        self.description = None
        for table, rows in self.data.items():
            if f".{table} " in s + " ":
                self._rows = [tuple(r.values()) for r in rows]
                if rows:
                    self.description = [(k, None, None, None, None, None, None)
                                        for k in rows[0].keys()]
                break

    def fetchall(self):
        return list(self._rows)


def test_load_sources_accepts_psycopg2_tuple_rows_and_mes_schema():
    cur = TupleCursor(
        data={
            "ods_qms_incoming_inspection": [{"id": 1, "form_no": "F1"}],
            "ods_qms_incoming_badness": [{"id": 2, "fb_id": 1}],
            "ods_srm_process_param": [{"id": 10}],
            "ods_srm_process_param_detail": [{"id": 100, "process_param_id": 10}],
            "ods_srm_quality_issue": [{"id": 20}],
            "ods_qms_reject_disposition": [{"id": 30}],
            "mes_supplier_delivery": [{
                "supplier_code": "HW001", "delay_days": 0,
                "order_qty": 1, "shortage_qty": 0,
            }],
        },
    )
    out = load_sources(
        cur, schema="jac_paint_agent", start="2026-11-28", end="2026-12-25",
        delivery_schema="jac_paint_mes",
    )
    assert out["inspections"] == [{"id": 1, "form_no": "F1"}]
    assert out["badness"][0]["fb_id"] == 1
    assert out["process_details"][0]["process_param_id"] == 10
    assert out["quality_issues"][0]["id"] == 20
    assert out["reject_dispositions"][0]["id"] == 30
    assert out["delivery_available"] is True
    assert out["delivery"][0]["supplier_code"] == "HW001"
    assert out["warnings"] == []


def test_config_mes_schema_defaults_and_env_override(monkeypatch):
    from src.config import Config

    monkeypatch.delenv("JAC_ETL_DB_MES_SCHEMA", raising=False)
    monkeypatch.delenv("JAC_ETL_MES_SCHEMA", raising=False)
    cfg = Config({"schema": "jac_paint_agent", "apis": []})
    assert cfg.schema == "jac_paint_agent"
    assert cfg.mes_schema == "jac_paint_mes"

    monkeypatch.setenv("JAC_ETL_DB_MES_SCHEMA", "custom_mes")
    cfg2 = Config({"schema": "jac_paint_agent", "apis": []})
    assert cfg2.mes_schema == "custom_mes"
