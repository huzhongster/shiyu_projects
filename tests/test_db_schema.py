"""
db_schema 模块化测试
====================
覆盖 db_schema 包的四层能力：
  1. InfluxDB loader API（bucket/别名/measurement/字段语义）
  2. MySQL loader API（域/表/列/DDL 取用）
  3. DDL 回环校验（get_table_ddl ↔ 各 models 文件常量）
  4. 生成器幂等性 + validate_schema 零错误

运行：pytest tests/test_db_schema.py -v
（conftest.py 已全局 mock pymysql/redis，auth 模块导入不会触发真实连接）
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHARED_DIR = PROJECT_ROOT / "skills" / "_shared"
DB_SCHEMA_DIR = PROJECT_ROOT / "db_schema"   # P1-5: db_schema 已迁至顶层
for _p in (str(PROJECT_ROOT), str(DB_SCHEMA_DIR), str(SHARED_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from db_schema import (  # noqa: E402
    clear_cache,
    default_bucket,
    get_field_semantics,
    get_line_bucket,
    get_measurement_fields,
    get_table,
    get_table_column,
    get_table_columns,
    get_table_ddl,
    get_table_domain,
    list_domains,
    list_lines,
    list_measurements,
    list_tables,
    load_all_influx_schemas,
    load_influx_schema,
    load_mysql_schema,
    resolve_bucket,
)

# gen_references / validate_schema 是包内脚本，需把包目录也加入 sys.path
_DB_SCHEMA_DIR = DB_SCHEMA_DIR
if str(_DB_SCHEMA_DIR) not in sys.path:
    sys.path.insert(0, str(_DB_SCHEMA_DIR))

INFLUX_LINES = ("seat_line", "seat_rail", "foam_line", "scm_events")
LINE_BUCKETS = {
    "seat_line": "seat_line_data",
    "seat_rail": "seat_rail_line_data",
    "foam_line": "foam_line_data",
    "scm_events": "scm_events",
}


# ════════════════════════════════════════════════════════════
# 1. InfluxDB loader
# ════════════════════════════════════════════════════════════

class TestInfluxLoader:
    def test_all_lines_present(self):
        assert set(list_lines()) == set(INFLUX_LINES)

    def test_load_all_returns_every_line(self):
        schemas = load_all_influx_schemas()
        assert set(schemas) == set(INFLUX_LINES)
        for name, s in schemas.items():
            assert s["line"] == name
            assert s["bucket"], f"{name} 缺 bucket"
            assert isinstance(s["measurements"], dict)

    @pytest.mark.parametrize("line,bucket", sorted(LINE_BUCKETS.items()))
    def test_line_bucket(self, line, bucket):
        assert get_line_bucket(line) == bucket

    def test_load_by_alias(self):
        for alias in ("seatrail", "滑轨线", "骨架线"):
            assert load_influx_schema(alias)["line"] == "seat_rail"

    def test_load_unknown_line_raises(self):
        with pytest.raises(KeyError):
            load_influx_schema("nonexistent_line")

    def test_resolve_bucket_roundtrip(self):
        for line, bucket in LINE_BUCKETS.items():
            assert resolve_bucket(bucket) == bucket
            assert resolve_bucket(line) == bucket

    def test_default_bucket_value(self):
        assert default_bucket() == "seat_line_data"

    def test_measurements_content(self):
        seat = list_measurements("seat_line")
        assert set(seat) == {f"FS{i:02d}" for i in range(1, 12)} | {"A01", "A02", "A03"}
        rail = list_measurements("seat_rail")
        assert "ST10" in rail and "RA01" in rail
        foam = list_measurements("foam_line")
        assert set(foam) == {"HK1", "HK2", "LOOP"}

    def test_measurement_fields_with_type(self):
        fields = get_measurement_fields("seat_line", "FS11")
        assert isinstance(fields, list) and fields
        names = [f["name"] for f in fields]
        assert "station_id" in names  # 公共 tag

    def test_field_semantics_lookup(self):
        sem = get_field_semantics("seat_line", "output_count")
        assert sem and sem["semantics"] == "cumulative"
        assert sem["aggregation"] == "last"

    def test_unknown_measurement_raises(self):
        with pytest.raises(KeyError):
            get_measurement_fields("seat_line", "NO_SUCH")


# ════════════════════════════════════════════════════════════
# 2. MySQL loader
# ════════════════════════════════════════════════════════════

class TestMySQLLoader:
    def test_domains_present(self):
        domains = set(list_domains())
        expected = {
            "auth", "usage", "conversation", "device_alarm",
            "quality_control", "production_scm", "ontology",
            "misc", "device_docs",
        }
        assert expected <= domains

    def test_load_mysql_schema_shape(self):
        s = load_mysql_schema("auth")
        assert s["domain"] == "auth"
        assert "users" in s["tables"]

    def test_get_table(self):
        tdef = get_table("users")
        assert get_table_domain("users") == "auth"
        assert tdef["columns"], "users 列为空"
        col_names = [c["name"] for c in tdef["columns"]]
        assert "username" in col_names and "id" in col_names

    def test_get_table_columns(self):
        cols = get_table_columns("prod_order")
        assert cols and all("name" in c and "type" in c for c in cols)

    def test_get_table_column(self):
        col = get_table_column("users", "username")
        assert col is not None
        assert col["type"].upper().startswith("VARCHAR")

    def test_get_table_unknown_raises(self):
        with pytest.raises(KeyError):
            get_table("no_such_table_xyz")
        with pytest.raises(KeyError):
            get_table_column("users", "no_such_col")

    def test_get_table_ddl_shape(self):
        for table in ("users", "prod_order", "device_metric_thresholds",
                      "spc_control_limits", "conversation_archive"):
            ddl = get_table_ddl(table)
            assert ddl and ddl.lstrip().upper().startswith("CREATE TABLE"), table

    def test_no_cross_domain_duplicate_tables(self):
        seen: dict[str, str] = {}
        for domain in list_domains():
            for t in list_tables(domain):
                assert t not in seen, f"表 {t} 同时出现在 {seen[t]} 和 {domain}"
                seen[t] = domain


# ════════════════════════════════════════════════════════════
# 3. DDL 回环：get_table_ddl ↔ models 文件常量（迁移零漂移）
# ════════════════════════════════════════════════════════════

DDL_CONSTANT_MAP = {
    "auth.models": {
        "CREATE_USERS_TABLE": "users",
        "CREATE_SMS_LOGS_TABLE": "sms_logs",
    },
    "auth.menu_models": {
        "CREATE_MENUS_TABLE": "menus",
        "CREATE_LANGUAGES_TABLE": "languages",
        "CREATE_ROLE_MENUS_TABLE": "role_menus",
    },
    "auth.permission_models": {
        "CREATE_ROLES_TABLE": "roles",
        "CREATE_USER_ROLES_TABLE": "user_roles",
        "CREATE_ASSETS_TABLE": "assets",
        "CREATE_ROLE_ASSET_PERMISSIONS_TABLE": "role_asset_permissions",
        "CREATE_ACCESS_AUDIT_LOG_TABLE": "access_audit_log",
    },
    "core.usage_store": {
        "CREATE_LLM_USAGE_LOG_TABLE": "llm_usage_log",
        "CREATE_LLM_USAGE_DAILY_TABLE": "llm_usage_daily",
    },
    "db_archive": {
        "CREATE_CONVERSATION_ARCHIVE_TABLE": "conversation_archive",
    },
    "device_alarm.threshold_models": {
        "CREATE_THRESHOLDS_TABLE": "device_metric_thresholds",
        "CREATE_STATE_TABLE": "device_metric_threshold_state",
        "CREATE_EVENTS_TABLE": "device_metric_alarm_events",
    },
    "ontology_control.ontology_models": {
        "CREATE_ENTITIES_TABLE": "ontology_entities",
        "CREATE_RULES_TABLE": "ontology_rules",
        "CREATE_RELATIONSHIPS_TABLE": "ontology_relationships",
        "CREATE_DOCUMENTS_TABLE": "ontology_documents",
        "CREATE_JOBS_TABLE": "ontology_jobs",
    },
    "production_scm.models": {
        "CREATE_PROD_ORDER_TABLE": "prod_order",
        "CREATE_PROD_SCHEDULE_TABLE": "prod_schedule",
        "CREATE_EMPLOYEE_TABLE": "employee",
        "CREATE_SHIFT_ROSTER_TABLE": "shift_roster",
        "CREATE_EQUIP_MAINTAIN_TABLE": "equip_maintain",
        "CREATE_ECN_CHANGE_TABLE": "ecn_change",
        "CREATE_ECN_IMPACT_TABLE": "ecn_impact",
        "CREATE_PURCHASE_ORDER_TABLE": "purchase_order",
        "CREATE_SUPPLIER_TABLE": "supplier",
        "CREATE_SUPPLIER_SCORE_TABLE": "supplier_score",
        "CREATE_FORECAST_RESULT_TABLE": "forecast_result",
        "CREATE_DELIVERY_RISK_TABLE": "delivery_risk",
        "CREATE_SCM_EVENT_LOG_TABLE": "scm_event_log",
    },
    "quality_control.quality_models": {
        "CREATE_SPECIFICATIONS_TABLE": "quality_specifications",
        "CREATE_SPC_LIMITS_TABLE": "spc_control_limits",
        "CREATE_SPC_XBAR_R_TABLE": "spc_xbar_r",
        "CREATE_CAPABILITY_TABLE": "capability_results",
        "CREATE_SPC_ALARMS_TABLE": "spc_alarms",
        "CREATE_STATUS_LOG_TABLE": "spc_status_log",
        "CREATE_CALC_LOG_TABLE": "spc_calc_log",
    },
}


class TestDDLRoundTrip:
    @pytest.mark.parametrize("mod_name", sorted(DDL_CONSTANT_MAP))
    def test_module_constants_match_schema(self, mod_name):
        mod = importlib.import_module(mod_name)
        for const in DDL_CONSTANT_MAP[mod_name]:
            literal = getattr(mod, const)
            m = re.search(
                r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?",
                literal, re.I,
            )
            assert m, f"{mod_name}.{const} 非 CREATE TABLE 常量"
            table = m.group(1)
            canonical = get_table_ddl(table)
            assert literal.strip().rstrip(";") == canonical.strip().rstrip(";"), (
                f"{mod_name}.{const}（表 {table}）与 schema JSON 不一致"
            )

    def test_thresholds_ddl_default_bucket_kept(self):
        """DDL 字节稳定性契约：bucket DEFAULT 字面量保留在 DDL 内。"""
        ddl = get_table_ddl("device_metric_thresholds")
        assert "DEFAULT 'seat_line_data'" in ddl


# ════════════════════════════════════════════════════════════
# 4. InfluxDB 解耦回环：关键消费方取值来自 schema
# ════════════════════════════════════════════════════════════

class TestInfluxDecoupling:
    def test_seat_lines_config_delegates_to_schema(self):
        from seat_lines_config import DEFAULT_BUCKET, LINE_CONFIG
        # 动态注册：核心三线必须在册；新产线（onboard_line 接入）自动扩展；
        # 事件流域 scm_events 永不进 LINE_CONFIG
        assert {"seat_line", "seat_rail", "foam_line"} <= set(LINE_CONFIG)
        assert "scm_events" not in LINE_CONFIG
        for line, cfg in LINE_CONFIG.items():
            assert cfg["bucket"] == get_line_bucket(line)
        assert DEFAULT_BUCKET == default_bucket()

    def test_seed_specs_buckets_from_schema(self):
        from quality_control import seed_specs
        assert seed_specs.BL_SEAT == "seat_line_data"
        assert seed_specs.BL_RAIL == "seat_rail_line_data"
        buckets = {s["bucket"] for s in seed_specs.SEED_SPECS}
        assert buckets == {"seat_line_data", "seat_rail_line_data"}

    def test_foam_devices_from_schema(self):
        assert tuple(sorted(list_measurements("foam_line"))) == ("HK1", "HK2", "LOOP")


# ════════════════════════════════════════════════════════════
# 5. 生成器幂等 + 校验器零错误
# ════════════════════════════════════════════════════════════

class TestGeneratorAndValidator:
    def test_gen_references_idempotent(self, tmp_path):
        """连续两次生成，md/sql 输出逐字节一致（时间戳侧车除外）。"""
        import gen_references as gr
        out_dir = tmp_path / "out"
        # monkeypatch 三个输出根到 tmp，避免污染真实 reference 目录
        orig = (gr.INFLUX_REF_DIR, gr.MYSQL_REF_DIR, gr.MYSQL_DDL_DIR)
        try:
            gr.INFLUX_REF_DIR = out_dir / "influx"
            gr.MYSQL_REF_DIR = out_dir / "mysql"
            gr.MYSQL_DDL_DIR = out_dir / "sql"
            gr.main()
            snap1 = {
                p.relative_to(out_dir).as_posix(): p.read_bytes()
                for p in out_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".sql")
            }
            assert len(snap1) >= 20, f"生成文件过少: {len(snap1)}"
            gr.main()
            snap2 = {
                p.relative_to(out_dir).as_posix(): p.read_bytes()
                for p in out_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".sql")
            }
            assert snap1 == snap2, "生成器不幂等"
        finally:
            (gr.INFLUX_REF_DIR, gr.MYSQL_REF_DIR, gr.MYSQL_DDL_DIR) = orig

    def test_validate_schema_zero_errors(self, capsys):
        """validate_schema 必须通过（返回 0；允许既有 warning）。"""
        import validate_schema as vs
        clear_cache()
        rc = vs.main()
        out = capsys.readouterr().out
        assert rc == 0, f"validate_schema 失败:\n{out}"
        assert "通过" in out
