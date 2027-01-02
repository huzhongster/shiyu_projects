# -*- coding: utf-8 -*-
"""启动建表顺序与历史冗余索引清理回归（不连数据库）。"""
from __future__ import annotations

import pytest

import db_schema
from core import db_driver


def test_init_all_tables_runs_ensure_columns_before_index_posts(monkeypatch, tmp_path):
    sql_file = tmp_path / "dummy.sql"
    sql_file.write_text("CREATE TABLE IF NOT EXISTS t_demo (id INT);\n", encoding="utf-8")
    events: list[tuple] = []

    class Cur:
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def execute(self, sql, params=None):
            events.append(("sql", " ".join(str(sql).split())))
        def fetchone(self):
            return {"n": 1}
        def fetchall(self):
            return []

    class Conn:
        def cursor(self, *a, **k):
            return Cur()
        def commit(self):
            events.append(("commit",))

    monkeypatch.setattr(db_schema, "list_sql_files", lambda: [sql_file])
    monkeypatch.setattr(db_schema, "ensure_schemas", lambda conn: [])
    monkeypatch.setattr(db_schema, "ensure_search_path", lambda conn: "jac_paint_agent")
    monkeypatch.setattr(db_schema, "_dialect_of", lambda conn: db_driver.GAUSS)
    monkeypatch.setattr(
        db_schema, "sanitize_ddl_for_gauss",
        lambda stmt: (stmt, ["CREATE INDEX jac_t_demo_idx_new ON t_demo (new_col)"]),
    )
    monkeypatch.setattr(db_schema, "_ddl_begin", lambda conn, gauss: "")
    monkeypatch.setattr(db_schema, "_ddl_ok", lambda *a: None)
    monkeypatch.setattr(db_schema, "_ddl_fail", lambda *a: None)

    def fake_ensure_columns(conn, namespace=None):
        events.append(("ensure_columns", namespace))
        return ["t_demo.new_col"]

    def fake_post(conn, stmt, *, gauss, sp):
        events.append(("post", stmt))
        return sp

    monkeypatch.setattr(db_schema, "ensure_columns", fake_ensure_columns)
    monkeypatch.setattr(db_schema, "_exec_post_statement", fake_post)

    active_summary = {
        "created": [], "dropped": [], "skipped": [], "failed": {},
    }

    def fake_active(conn, namespace=None):
        events.append(("active_unique", namespace))
        return active_summary

    monkeypatch.setattr(db_schema, "ensure_active_unique_indexes", fake_active)

    out = db_schema.init_all_tables(Conn())
    assert out["columns_added"] == ["t_demo.new_col"]
    assert out["active_unique_indexes"] is active_summary
    kinds = [e[0] for e in events]
    ensure_at = next(i for i, e in enumerate(events) if e[0] == "ensure_columns")
    post_at = next(i for i, e in enumerate(events) if e[0] == "post")
    active_at = next(i for i, e in enumerate(events) if e[0] == "active_unique")
    assert ensure_at < post_at, "ensure_columns 必须先于索引/注释 post 语句执行"
    assert post_at < active_at, "活跃唯一索引迁移必须在 post 语句之后执行"
    assert events[ensure_at][1] == "jac_paint_agent"
    assert events[active_at][1] == "jac_paint_agent"
    assert any("CREATE INDEX jac_t_demo_idx_new" in e[1] for e in events if e[0] == "post")


class _IndexMigrateCursor:
    """活跃唯一索引迁移测试用的假游标：内存索引目录 + SQL 记录。"""

    def __init__(self, conn):
        self.conn = conn
        self._sql = ""
        self._rows: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        self._sql = text
        self.conn.log.append((text, params))
        low = text.lower()
        self._rows = []
        if "pg_catalog.pg_index" in low or "information_schema.statistics" in low:
            table = (params or ("", ""))[1]
            names = sorted(self.conn.indexes.get(table, set()))
            self._rows = [{"name": name} for name in names]
            return
        if low.startswith("create unique index"):
            name = text.split("INDEX", 1)[1].split()[0].strip('"`')
            if self.conn.create_error:
                raise self.conn.create_error
            if self.conn.create_effect:
                self.conn.add_index(name)
            return
        if low.startswith("drop index"):
            if low.startswith("drop index if exists "):
                raw = text[len("DROP INDEX IF EXISTS "):].split()[0]
                name = raw.rsplit(".", 1)[-1].strip('"`')
            else:
                name = text.split()[2].strip('"`')
            self.conn.indexes.get(self.conn.table_of(name), set()).discard(name)

    def fetchall(self):
        if "pg_catalog.pg_index" in self._sql.lower() or (
            "information_schema.statistics" in self._sql.lower()
        ):
            return list(self._rows)
        return []

    def fetchone(self):
        low = self._sql.lower()
        if "database() as ns" in low:
            return {"ns": self.conn.current_db}
        if "current_schema() as ns" in low:
            return {"ns": self.conn.namespace}
        if "pg_indexes" in low:
            return None
        return None


class _IndexMigrateConn:
    def __init__(
        self,
        dialect: str,
        indexes: dict[str, set[str]],
        *,
        current_db: str = "jac_test_archive",
        namespace: str = "jac_test_archive",
        create_effect: bool = True,
        create_error: Exception | None = None,
    ):
        self.dialect = dialect
        self.indexes = {k: set(v) for k, v in indexes.items()}
        self.current_db = current_db
        self.namespace = namespace
        self.create_effect = create_effect
        self.create_error = create_error
        self.log: list[tuple[str, object]] = []
        self._name_to_table = {
            active: table
            for table, _key, active, _legacy in db_schema.ACTIVE_UNIQUE_INDEXES
        }
        self._name_to_table.update({
            legacy: table
            for table, _key, _active, legacy in db_schema.ACTIVE_UNIQUE_INDEXES
        })

    def table_of(self, name: str) -> str:
        return self._name_to_table.get(name, "")

    def add_index(self, name: str) -> None:
        table = self.table_of(name)
        if table:
            self.indexes.setdefault(table, set()).add(name)

    def cursor(self, *a, **k):
        return _IndexMigrateCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass


def _legacy_indexes() -> dict[str, set[str]]:
    return {
        table: {legacy}
        for table, _key, _active, legacy in db_schema.ACTIVE_UNIQUE_INDEXES
    }


def _active_indexes() -> dict[str, set[str]]:
    return {
        table: {active}
        for table, _key, active, _legacy in db_schema.ACTIVE_UNIQUE_INDEXES
    }


def _executed(conn, prefix: str) -> list[str]:
    prefix = prefix.lower()
    return [sql for sql, _params in conn.log if sql.lower().startswith(prefix)]


def test_ensure_active_unique_indexes_gauss_creates_before_dropping_legacy(monkeypatch):
    conn = _IndexMigrateConn(db_driver.GAUSS, _legacy_indexes())
    monkeypatch.setattr(db_schema, "_dialect_of", lambda c: db_driver.GAUSS)

    out = db_schema.ensure_active_unique_indexes(conn, namespace="jac_test_archive")

    assert not out["failed"]
    for table, _key, active, legacy in db_schema.ACTIVE_UNIQUE_INDEXES:
        assert f"{table}.{active}" in out["created"]
        assert f"{table}.{legacy}" in out["dropped"]
        assert active in conn.indexes[table]
        assert legacy not in conn.indexes[table]
        create_at = next(
            i for i, (sql, _p) in enumerate(conn.log)
            if sql.startswith(f"CREATE UNIQUE INDEX {active}")
        )
        drop_at = next(
            i for i, (sql, _p) in enumerate(conn.log)
            if sql.startswith("DROP INDEX") and legacy in sql
        )
        assert create_at < drop_at, "必须先建新索引再删旧严格唯一索引"
        create_sql = conn.log[create_at][0]
        active_col = db_schema.active_key_column(table, _key)
        assert f"ON jac_test_archive.{table} ({active_col})" in create_sql
        assert "WHERE is_deleted" not in create_sql
    assert not _executed(conn, "DROP INDEX") or all(
        "jac_test_archive." in sql for sql in _executed(conn, "DROP INDEX")
    )


def test_ensure_active_unique_indexes_mysql_uses_current_database_and_function(monkeypatch):
    conn = _IndexMigrateConn(
        db_driver.MYSQL, _legacy_indexes(), current_db="jac_custom_archive",
    )
    monkeypatch.setattr(db_schema, "_dialect_of", lambda c: db_driver.MYSQL)

    out = db_schema.ensure_active_unique_indexes(conn)

    assert not out["failed"]
    assert any(sql == "SELECT DATABASE() AS ns" for sql, _p in conn.log)
    catalog_params = [
        params for sql, params in conn.log
        if "information_schema.STATISTICS" in sql
    ]
    assert catalog_params
    assert all(params[0] == "jac_custom_archive" for params in catalog_params)
    creates = _executed(conn, "CREATE UNIQUE INDEX")
    assert len(creates) == len(db_schema.ACTIVE_UNIQUE_INDEXES)
    for sql in creates:
        assert "((CASE WHEN is_deleted = 0 THEN " in sql
        assert " ELSE NULL END))" in sql
    drops = _executed(conn, "DROP INDEX")
    assert len(drops) == len(db_schema.ACTIVE_UNIQUE_INDEXES)
    for sql in drops:
        assert " ON " in sql


def test_ensure_active_unique_indexes_is_idempotent(monkeypatch):
    conn = _IndexMigrateConn(db_driver.MYSQL, _active_indexes())
    monkeypatch.setattr(db_schema, "_dialect_of", lambda c: db_driver.MYSQL)

    out = db_schema.ensure_active_unique_indexes(conn)

    assert not out["created"] and not out["dropped"] and not out["failed"]
    assert len(out["skipped"]) == len(db_schema.ACTIVE_UNIQUE_INDEXES)
    assert not _executed(conn, "CREATE UNIQUE INDEX")
    assert not _executed(conn, "DROP INDEX")


def test_ensure_active_unique_indexes_keeps_legacy_when_verify_fails(monkeypatch):
    conn = _IndexMigrateConn(
        db_driver.GAUSS, _legacy_indexes(), create_effect=False,
    )
    monkeypatch.setattr(db_schema, "_dialect_of", lambda c: db_driver.GAUSS)

    out = db_schema.ensure_active_unique_indexes(conn, namespace="jac_test_archive")

    assert out["failed"]
    assert not out["dropped"]
    assert not _executed(conn, "DROP INDEX"), "新索引未确认存在时绝不能删旧索引"
    for table, _key, _active, legacy in db_schema.ACTIVE_UNIQUE_INDEXES:
        assert legacy in conn.indexes[table]


def test_ensure_active_unique_indexes_keeps_legacy_on_duplicate_active_rows(monkeypatch):
    err = Exception(
        "could not create unique index jac_conversation_uk_thread_active: "
        "Key (thread_id)=(dup) is duplicated."
    )
    conn = _IndexMigrateConn(db_driver.GAUSS, _legacy_indexes(), create_error=err)
    monkeypatch.setattr(db_schema, "_dialect_of", lambda c: db_driver.GAUSS)

    out = db_schema.ensure_active_unique_indexes(conn, namespace="jac_test_archive")

    assert out["failed"]
    assert not out["created"] and not out["dropped"]
    assert not _executed(conn, "DROP INDEX")
    for table, _key, _active, legacy in db_schema.ACTIVE_UNIQUE_INDEXES:
        assert legacy in conn.indexes[table]


def test_prune_redundant_indexes_only_drops_when_replacement_exists(monkeypatch):
    monkeypatch.setattr(db_schema, "_dialect_of", lambda conn: db_driver.GAUSS)
    monkeypatch.setattr(db_schema, "_env_flag", lambda *a, **k: "")

    # 第一张表：新旧索引同时存在 -> 删除旧名；第二张表：只有旧名 -> 跳过
    names_by_table = {
        "jac_tightening_correlation": {
            "jac_tightening_corr_uk_pair", "jac_tightening_correlation_uk_pair",
            "jac_tightening_corr_idx_case", "jac_tightening_correlation_idx_case",
            "jac_tightening_corr_idx_anomaly", "jac_tightening_correlation_idx_anomaly",
        },
        "jac_tightening_rootcause_analysis": {
            "jac_tightening_rca_idx_status",
        },
    }
    dropped: list[str] = []

    class Cur:
        def __init__(self):
            self._rows = []
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def execute(self, sql, params=None):
            low = str(sql).strip().lower()
            if "pg_catalog.pg_index" in low:
                table = params[1] if params and len(params) > 1 else ""
                self._rows = [{"name": n} for n in sorted(names_by_table.get(table, set()))]
            elif low.startswith("drop index"):
                dropped.append(str(sql))
        def fetchall(self):
            return list(self._rows)

    class Conn:
        def cursor(self, *a, **k):
            return Cur()
        def commit(self):
            pass

    pruned = db_schema.prune_redundant_indexes(Conn(), namespace="jac_paint_agent")
    assert sorted(pruned) == [
        "jac_tightening_correlation.jac_tightening_corr_idx_anomaly",
        "jac_tightening_correlation.jac_tightening_corr_idx_case",
        "jac_tightening_correlation.jac_tightening_corr_uk_pair",
    ]
    joined = "\n".join(dropped)
    assert "jac_tightening_corr_idx_case" in joined
    assert "jac_tightening_rca_idx_status" not in joined, "替代索引不存在时不得删除旧索引"


def test_recent_tables_and_columns_registered_for_gauss():
    from dao import base as dao_base
    from db_schema import (
        _COLUMN_MIGRATIONS, expected_tables, sanitize_column_ddl_for_gauss,
    )

    recent_tables = {
        "jac_equipment_nonprod_window", "jac_production_calendar_override",
        "jac_warning_ticket", "jac_warning_action", "jac_warning_owner_rule",
        "jac_area_silence",
        "jac_tightening_warning_ticket", "jac_tightening_warning_action",
        "jac_supplier_warning_ticket", "jac_supplier_warning_action",
        "jac_rectify_warning_ticket", "jac_rectify_warning_action",
        "jac_tightening_identity_snapshot", "jac_tightening_sync_state",
        "jac_tightening_result_snapshot", "jac_tightening_program_limit_snapshot",
        "jac_tightening_query_audit", "jac_toolsnet_budget",
        "jac_tightening_anomaly", "jac_tightening_correlation",
        "jac_tightening_rootcause_analysis", "jac_notify_outbox",
        "jac_supplier_profile_snapshot",
    }
    assert recent_tables <= set(expected_tables())
    assert recent_tables <= dao_base.ALLOWED_TABLES

    migrations = {(t, c): ddl for t, c, ddl in _COLUMN_MIGRATIONS}
    for key in (
        ("jac_warning_ticket", "assignee_dept"),
        ("jac_warning_ticket", "assign_source"),
        ("jac_warning_ticket", "owner_rule_id"),
        ("jac_warning_ticket", "backup_assignee_uid"),
        ("jac_warning_ticket", "backup_assignee_name"),
        ("jac_area_silence", "domain"),
        ("jac_user", "feishu_open_id"),
        ("jac_user", "dept_name"),
        ("jac_notify_outbox", "biz_type"),
        ("jac_notify_outbox", "cancelled_at"),
    ):
        assert key in migrations, f"缺少列迁移 {key}"

    for key, ddl in migrations.items():
        clean = sanitize_column_ddl_for_gauss(ddl)
        assert "DATETIME(" not in clean.upper() and "TINYINT" not in clean.upper(), (
            f"{key} 补列 DDL 含 GaussDB 不兼容类型：{clean}"
        )
