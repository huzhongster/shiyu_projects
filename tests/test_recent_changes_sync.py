# -*- coding: utf-8 -*-
"""近期变更表 MySQL → GaussDB 同步脚本回归（不写任何数据库）。"""
from __future__ import annotations

import gzip
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "sync_recent_changes_to_gaussdb.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _module():
    name = "_sync_recent_changes_to_gaussdb_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


mod = _module()
mig = mod.mtg


class FakeCursor:
    def __init__(self, log: list | None = None):
        self.log = log if log is not None else []

    def execute(self, sql, params=None):
        self.log.append(("execute", sql, params))
        return 0

    def executemany(self, sql, seq):
        self.log.append(("executemany", sql, list(seq)))
        return len(seq)

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def _entry_notify() -> dict:
    return {
        "schema": "jac_paint_agent",
        "table": "jac_notify_outbox",
        "columns": ["id", "dedupe_key", "biz_type", "recipient_uid"],
        "primary_keys": ["id"],
        "autoinc": ["id"],
        "rows": 0,
        "file": "jac_paint_agent/jac_notify_outbox.jsonl.gz",
        "ddl": [
            "CREATE TABLE `jac_paint_agent`.`jac_notify_outbox` (\n"
            " `id` bigint NOT NULL AUTO_INCREMENT,\n"
            " `dedupe_key` varchar(191) NOT NULL ,\n"
            " `biz_type` varchar(32) NOT NULL DEFAULT '' ,\n"
            " `recipient_uid` varchar(64) NULL ,\n"
            " `status` varchar(16) NOT NULL,\n"
            " PRIMARY KEY (`id`)\n"
            ")",
            "CREATE UNIQUE INDEX `jac_notify_outbox_uk_dedupe` "
            "ON `jac_paint_agent`.`jac_notify_outbox` (`dedupe_key`)",
            "CREATE INDEX `jac_notify_outbox_idx_biz` "
            "ON `jac_paint_agent`.`jac_notify_outbox` (`biz_type`, `biz_id`)",
            "COMMENT ON TABLE `jac_paint_agent`.`jac_notify_outbox` IS '通知发件箱'",
            "COMMENT ON COLUMN `jac_paint_agent`.`jac_notify_outbox`.`biz_type` IS '业务类型'",
        ],
    }


def _write_dump(tmp_path: Path, *, schema: str = "jac_paint_agent") -> Path:
    dump = tmp_path / "dump"
    sdir = dump / schema
    sdir.mkdir(parents=True)
    rel = f"{schema}/t_demo.jsonl.gz"
    with gzip.open(dump / rel, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps([1, "待处理"], ensure_ascii=False) + "\n")
    manifest = {
        "format": mig.DUMP_FORMAT,
        "created_at": "2026-12-27T00:00:00",
        "source": {"host": "127.0.0.1", "port": 3306,
                   "databases": {"archive": "jac_paint_agent"}},
        "target": {"db": "jac_paint_agent", "schema": schema, "admin_db": "postgres"},
        "tables": [{
            "schema": schema,
            "table": "t_demo",
            "source_db": "jac_paint_agent",
            "columns": ["id", "status"],
            "types": ["bigint", "varchar(16)"],
            "pk": ["id"],
            "primary_keys": ["id"],
            "autoinc": ["id"],
            "rows": 1,
            "file": rel,
            "bytes": (dump / rel).stat().st_size,
            "ddl": [
                f"CREATE TABLE `{schema}`.`t_demo` (\n"
                " `id` bigint NOT NULL AUTO_INCREMENT,\n"
                " `status` varchar(16) NOT NULL,\n"
                " PRIMARY KEY (`id`)\n)",
                f"CREATE INDEX `t_demo_idx_status` ON `{schema}`.`t_demo` (`status`)",
            ],
        }],
    }
    (dump / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8",
    )
    mig.write_checksums(dump, manifest)
    return dump


# ═══════════════════════════════════════════════════════════════════════════
# 1. 表清单与 DDL 解析/结构补齐
# ═══════════════════════════════════════════════════════════════════════════
def test_default_tables_cover_recent_changes_in_dependency_order():
    required = {
        "jac_user", "jac_inspect_task", "jac_inspect_run", "jac_alarm_event",
        "jac_rectify_ticket", "jac_rectify_event",
        "jac_warning_owner_rule", "jac_area_silence",
        "jac_equipment_nonprod_window", "jac_production_calendar_override",
        "jac_warning_ticket", "jac_warning_action",
        "jac_tightening_warning_ticket", "jac_tightening_warning_action",
        "jac_supplier_warning_ticket", "jac_supplier_warning_action",
        "jac_rectify_warning_ticket", "jac_rectify_warning_action",
        "jac_notify_outbox",
        "jac_supplier_profile_snapshot",
        "jac_tightening_identity_snapshot", "jac_tightening_sync_state",
        "jac_tightening_result_snapshot", "jac_tightening_program_limit_snapshot",
        "jac_tightening_query_audit", "jac_toolsnet_budget",
        "jac_tightening_anomaly", "jac_tightening_correlation",
        "jac_tightening_rootcause_analysis",
    }
    assert required <= set(mod.DEFAULT_TABLES)
    assert "jac_supplier_profile_snapshot" in mod.DEFAULT_TABLES
    assert "jac_tightening_result_snapshot" in mod.DEFAULT_TABLES
    order = {name: i for i, name in enumerate(mod.DEFAULT_TABLES)}
    assert order["jac_user"] < order["jac_warning_owner_rule"]
    assert order["jac_alarm_event"] < order["jac_warning_ticket"]
    assert order["jac_warning_ticket"] < order["jac_warning_action"]
    assert order["jac_tightening_anomaly"] < order["jac_tightening_correlation"]
    assert mod.resolve_tables("") == list(mod.DEFAULT_TABLES)
    assert mod.resolve_tables("jac_warning_ticket, jac_warning_action,jac_warning_ticket") == [
        "jac_warning_ticket", "jac_warning_action",
    ]


def test_parse_translated_schema_extracts_columns_indexes_comments():
    parsed = mod.parse_translated_schema(_entry_notify()["ddl"])
    assert parsed["column_defs"]["id"].startswith("bigint NOT NULL AUTO_INCREMENT")
    assert parsed["column_defs"]["biz_type"] == "varchar(32) NOT NULL DEFAULT ''"
    assert "jac_notify_outbox_idx_biz" in parsed["indexes"]
    assert "jac_notify_outbox_uk_dedupe" in parsed["indexes"]
    assert parsed["table_comment"].startswith("COMMENT ON TABLE")
    assert parsed["column_comments"]["biz_type"].startswith("COMMENT ON COLUMN")
    assert "PRIMARY KEY" not in parsed["column_defs"]


def test_schema_patch_plan_detects_missing_columns_indexes_and_type_diff():
    entry = _entry_notify()
    target_cols = {
        "id": {"name": "id", "type": "bigint"},
        "dedupe_key": {"name": "dedupe_key", "type": "character varying(191)"},
        "recipient_uid": {"name": "recipient_uid", "type": "character varying(64)"},
        "status": {"name": "status", "type": "character varying(16)"},
    }
    plan = mod.plan_schema_patch(
        entry, target_cols, {"jac_notify_outbox_uk_dedupe"},
    )
    missing_cols = {x["name"]: x for x in plan["missing_columns"]}
    assert set(missing_cols) == {"biz_type"}
    assert missing_cols["biz_type"]["definition"] == "varchar(32) NOT NULL DEFAULT ''"
    assert missing_cols["biz_type"]["comment"].startswith("COMMENT ON COLUMN")
    assert [x["name"] for x in plan["missing_indexes"]] == ["jac_notify_outbox_idx_biz"]

    # 类型族不一致仅告警
    bad = dict(target_cols)
    bad["id"] = {"name": "id", "type": "integer"}
    plan2 = mod.plan_schema_patch(entry, bad, {"jac_notify_outbox_uk_dedupe"})
    assert any(w["name"] == "id" and w["source"] == "bigint" for w in plan2["type_warnings"])


def test_apply_schema_patch_on_existing_table_adds_column_and_index(monkeypatch):
    cur = FakeCursor()
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: True)
    monkeypatch.setattr(
        mod, "_target_columns",
        lambda *a, **k: {
            "id": {"name": "id", "type": "bigint"},
            "dedupe_key": {"name": "dedupe_key", "type": "character varying(191)"},
            "recipient_uid": {"name": "recipient_uid", "type": "character varying(64)"},
            "status": {"name": "status", "type": "character varying(16)"},
        },
    )
    monkeypatch.setattr(
        mod.mtg, "target_index_names",
        lambda *a, **k: {"jac_notify_outbox_uk_dedupe"},
    )
    result = mod.apply_schema_patch(cur, "jac_paint_agent", "jac_notify_outbox", _entry_notify())
    sqls = [row[1] for row in cur.log]
    assert result["created"] is False
    assert result["added_columns"] == ["biz_type"]
    assert result["added_indexes"] == ["jac_notify_outbox_idx_biz"]
    assert any(
        s.startswith("ALTER TABLE `jac_paint_agent`.`jac_notify_outbox` "
                     "ADD COLUMN `biz_type` varchar(32) NOT NULL DEFAULT ''")
        for s in sqls
    )
    assert any(
        s.startswith("CREATE INDEX `jac_notify_outbox_idx_biz`") for s in sqls
    )
    assert any(
        s.startswith("COMMENT ON COLUMN `jac_paint_agent`.`jac_notify_outbox`.`biz_type`")
        for s in sqls
    )
    alter_at = next(i for i, sql in enumerate(sqls) if sql.startswith("ALTER TABLE"))
    index_at = next(i for i, sql in enumerate(sqls)
                    if sql.startswith("CREATE INDEX `jac_notify_outbox_idx_biz`"))
    assert alter_at < index_at, "必须先补列再创建依赖新列的索引"


def test_apply_schema_patch_on_missing_table_creates_table_and_objects(monkeypatch):
    cur = FakeCursor()
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: False)
    result = mod.apply_schema_patch(cur, "jac_paint_agent", "jac_notify_outbox", _entry_notify())
    sqls = [row[1] for row in cur.log]
    assert result["created"] is True
    assert any(s.startswith("CREATE TABLE `jac_paint_agent`.`jac_notify_outbox`") for s in sqls)
    assert any(s.startswith("CREATE UNIQUE INDEX `jac_notify_outbox_uk_dedupe`") for s in sqls)
    assert any(s.startswith("CREATE INDEX `jac_notify_outbox_idx_biz`") for s in sqls)
    assert any(s.startswith("COMMENT ON TABLE") for s in sqls)


def _entry_conversation() -> dict:
    return {
        "schema": "jac_paint_agent",
        "table": "jac_conversation",
        "columns": ["thread_id", "is_deleted"],
        "primary_keys": ["id"],
        "rows": 0,
        "file": "jac_paint_agent/jac_conversation.jsonl.gz",
        "ddl": [
            "CREATE TABLE `jac_paint_agent`.`jac_conversation` (\n"
            " `thread_id` varchar(64) NOT NULL,\n"
            " `is_deleted` smallint NOT NULL DEFAULT 0\n)",
            "CREATE UNIQUE INDEX `jac_conversation_uk_thread_id` "
            "ON `jac_paint_agent`.`jac_conversation` (`thread_id`)",
            "CREATE UNIQUE INDEX `jac_conversation_uk_thread_active` "
            "ON `jac_paint_agent`.`jac_conversation` "
            "((CASE WHEN `is_deleted` = 0 THEN `thread_id` ELSE NULL END))",
        ],
    }


def test_static_table_indexes_exposes_active_partial_unique_for_soft_delete():
    mod._STATIC_INDEX_CACHE.pop("jac_conversation", None)
    mod._STATIC_INDEX_CACHE.pop("jac_pfmea_record", None)
    conv = mod._static_table_indexes("jac_conversation")
    assert (
        "jac_conversation_uk_thread_active", True, ["thread_id"], "is_deleted = 0"
    ) in conv
    assert all(row[0] != "jac_conversation_uk_thread_id" for row in conv)
    fmea = mod._static_table_indexes("jac_pfmea_record")
    assert (
        "jac_pfmea_record_uk_fm_active", True, ["fm_id"], "is_deleted = 0"
    ) in fmea
    assert all(row[0] != "jac_pfmea_record_uk_fm_id" for row in fmea)


def test_merge_static_indexes_strips_legacy_and_functional_active_index():
    ddl = _entry_conversation()["ddl"]
    merged = mod._merge_static_indexes(
        ddl, "jac_conversation", "jac_paint_agent",
        ["thread_id", "is_deleted"],
    )
    joined = "\n".join(merged)
    assert "jac_conversation_uk_thread_id" not in joined
    assert "CASE WHEN" not in joined.upper()
    active = (
        "CREATE UNIQUE INDEX `jac_conversation_uk_thread_active` "
        "ON `jac_paint_agent`.`jac_conversation` (`thread_id`) WHERE is_deleted = 0"
    )
    assert active in merged
    assert sum("jac_conversation_uk_thread_active" in s for s in merged) == 1


def test_plan_schema_patch_replaces_legacy_strict_index_with_active_partial():
    entry = _entry_conversation()
    target_cols = {
        "thread_id": {"name": "thread_id", "type": "character varying(64)"},
        "is_deleted": {"name": "is_deleted", "type": "smallint"},
    }
    plan = mod.plan_schema_patch(
        entry, target_cols, {"jac_conversation_uk_thread_id"},
    )
    assert plan["stale_legacy_indexes"] == ["jac_conversation_uk_thread_id"]
    names = [x["name"] for x in plan["missing_indexes"]]
    assert names == ["jac_conversation_uk_thread_active"]
    sql = plan["missing_indexes"][0]["sql"]
    assert "WHERE is_deleted = 0" in sql and "CASE WHEN" not in sql.upper()

    plan_done = mod.plan_schema_patch(
        entry, target_cols,
        {"jac_conversation_uk_thread_id", "jac_conversation_uk_thread_active"},
    )
    assert plan_done["missing_indexes"] == []
    assert plan_done["stale_legacy_indexes"] == ["jac_conversation_uk_thread_id"]


def test_apply_schema_patch_creates_active_index_before_dropping_legacy(monkeypatch):
    cur = FakeCursor()
    target_cols = {
        "thread_id": {"name": "thread_id", "type": "character varying(64)"},
        "is_deleted": {"name": "is_deleted", "type": "smallint"},
    }
    index_sets = iter([
        {"jac_conversation_uk_thread_id"},
        {"jac_conversation_uk_thread_id", "jac_conversation_uk_thread_active"},
    ])
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: True)
    monkeypatch.setattr(mod, "_target_columns", lambda *a, **k: target_cols)
    monkeypatch.setattr(mod.mtg, "target_index_names", lambda *a, **k: next(index_sets))

    result = mod.apply_schema_patch(
        cur, "jac_paint_agent", "jac_conversation", _entry_conversation(),
    )
    sqls = [row[1] for row in cur.log]
    assert result["added_indexes"] == ["jac_conversation_uk_thread_active"]
    assert result["dropped_indexes"] == ["jac_conversation_uk_thread_id"]
    create_at = next(
        i for i, s in enumerate(sqls)
        if s.startswith("CREATE UNIQUE INDEX `jac_conversation_uk_thread_active`")
    )
    drop_at = next(
        i for i, s in enumerate(sqls) if s.startswith("DROP INDEX")
    )
    assert create_at < drop_at, "必须先建活跃唯一索引再删旧严格唯一索引"
    assert "WHERE is_deleted = 0" in sqls[create_at]
    assert "jac_conversation_uk_thread_id" in sqls[drop_at]


def test_apply_schema_patch_preserves_legacy_when_active_cannot_be_confirmed(monkeypatch):
    class FailCur(FakeCursor):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            if "jac_conversation_uk_thread_active" in str(sql):
                raise RuntimeError("permission denied for schema jac_paint_agent")

    cur = FailCur()
    target_cols = {
        "thread_id": {"name": "thread_id", "type": "character varying(64)"},
        "is_deleted": {"name": "is_deleted", "type": "smallint"},
    }
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: True)
    monkeypatch.setattr(mod, "_target_columns", lambda *a, **k: target_cols)
    monkeypatch.setattr(
        mod.mtg, "target_index_names",
        lambda *a, **k: {"jac_conversation_uk_thread_id"},
    )

    result = mod.apply_schema_patch(
        cur, "jac_paint_agent", "jac_conversation", _entry_conversation(),
    )
    sqls = [row[1] for row in cur.log]
    assert result["dropped_indexes"] == []
    assert not any(s.startswith("DROP INDEX") for s in sqls)
    assert any("尚未确认存在" in w for w in result["warnings"])


def test_apply_schema_patch_reports_duplicate_data_error_on_active_index(monkeypatch):
    class DuplicateDataCur(FakeCursor):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            if "jac_conversation_uk_thread_active" in str(sql):
                raise RuntimeError(
                    'duplicate key value violates unique constraint '
                    '"jac_conversation_uk_thread_active"'
                )

    cur = DuplicateDataCur()
    target_cols = {
        "thread_id": {"name": "thread_id", "type": "character varying(64)"},
        "is_deleted": {"name": "is_deleted", "type": "smallint"},
    }
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: True)
    monkeypatch.setattr(mod, "_target_columns", lambda *a, **k: target_cols)
    monkeypatch.setattr(
        mod.mtg, "target_index_names",
        lambda *a, **k: {"jac_conversation_uk_thread_id"},
    )

    result = mod.apply_schema_patch(
        cur, "jac_paint_agent", "jac_conversation", _entry_conversation(),
    )
    sqls = [row[1] for row in cur.log]
    assert result["dropped_indexes"] == []
    assert not any(s.startswith("DROP INDEX") for s in sqls)
    assert any(
        "补索引失败 jac_conversation_uk_thread_active" in w
        for w in result["warnings"]
    )
    assert any("尚未确认存在" in w for w in result["warnings"])


def test_apply_schema_patch_missing_table_skips_legacy_and_functional_indexes(monkeypatch):
    cur = FakeCursor()
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: False)

    result = mod.apply_schema_patch(
        cur, "jac_paint_agent", "jac_conversation", _entry_conversation(),
    )
    sqls = [row[1] for row in cur.log]
    assert result["created"] is True
    assert result["added_indexes"] == ["jac_conversation_uk_thread_active"]
    assert not any("jac_conversation_uk_thread_id" in s for s in sqls)
    assert not any("CASE WHEN" in s.upper() for s in sqls)
    active = [s for s in sqls if "jac_conversation_uk_thread_active" in s]
    assert len(active) == 1 and "WHERE is_deleted = 0" in active[0]


def test_merge_static_indexes_covers_new_notify_outbox_indexes():
    ddl = [
        "CREATE TABLE `s`.`jac_notify_outbox` (\n `id` bigint NOT NULL\n)",
        "CREATE UNIQUE INDEX `jac_notify_outbox_uk_dedupe` "
        "ON `s`.`jac_notify_outbox` (`dedupe_key`)",
    ]
    merged = mod._merge_static_indexes(
        ddl, "jac_notify_outbox", "s",
        ["id", "dedupe_key", "biz_type", "biz_id", "recipient_uid", "status"],
    )
    joined = "\n".join(merged)
    assert "jac_notify_outbox_idx_biz" in joined
    assert "jac_notify_outbox_idx_recipient" in joined
    # 已有唯一索引不重复
    assert sum("jac_notify_outbox_uk_dedupe" in x for x in merged) == 1


# ═══════════════════════════════════════════════════════════════════════════
# 2. 写入 SQL / 行数据 / 自增
# ═══════════════════════════════════════════════════════════════════════════
def test_build_upsert_sql_excludes_key_columns():
    sql = mod.build_upsert_sql(
        "jac_paint_agent", "jac_warning_ticket",
        ["id", "ticket_no", "status"], ["id"],
    )
    assert sql.startswith(
        "INSERT INTO `jac_paint_agent`.`jac_warning_ticket` (`id`, `ticket_no`, `status`)"
    )
    assert "ON DUPLICATE KEY UPDATE" in sql
    assert "`ticket_no`=VALUES(`ticket_no`)" in sql
    assert "`status`=VALUES(`status`)" in sql
    assert "`id`=VALUES(`id`)" not in sql
    only_key = mod.build_upsert_sql("s", "t", ["id"], ["id"])
    assert "ON DUPLICATE KEY UPDATE" not in only_key


def test_write_manifest_rows_upsert_and_plain_insert(tmp_path):
    dump = tmp_path / "d"
    (dump / "s").mkdir(parents=True)
    path = dump / "s" / "t.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps([1, "待处理"], ensure_ascii=False) + "\n")
        fh.write(json.dumps([2, "已闭环"], ensure_ascii=False) + "\n")
    entry = {
        "schema": "s", "table": "t",
        "columns": ["id", "status"], "primary_keys": ["id"],
        "rows": 2, "file": "s/t.jsonl.gz",
    }
    cur = FakeCursor()
    n = mod.write_manifest_rows(cur, dump, entry, batch=1, upsert=True)
    assert n == 2
    calls = [c for c in cur.log if c[0] == "executemany"]
    assert len(calls) == 2
    assert "ON DUPLICATE KEY UPDATE" in calls[0][1]
    assert "`status`=VALUES(`status`)" in calls[0][1]
    assert calls[0][2] == [(1, "待处理")]

    cur2 = FakeCursor()
    assert mod.write_manifest_rows(cur2, dump, entry, batch=10, upsert=False) == 2
    sql, payload = cur2.log[0][1], cur2.log[0][2]
    assert "ON DUPLICATE KEY UPDATE" not in sql
    assert payload == [(1, "待处理"), (2, "已闭环")]

    # 清单行数不匹配必须报错
    bad = dict(entry, rows=3)
    with pytest.raises(RuntimeError, match="与清单 rows=3 不一致"):
        mod.write_manifest_rows(FakeCursor(), dump, bad, batch=10)


def test_reset_autoinc_uses_max_plus_one(monkeypatch):
    calls = []

    class Cur:
        def execute(self, sql, params=None):
            calls.append(("execute", sql, params))

        def fetchone(self):
            return {"m": 41}

    monkeypatch.setattr(
        mod.mtg, "reset_autoinc_column",
        lambda cur, schema, table, col, nxt: (calls.append(("reset", schema, table, col, nxt)) or (True, "ok")),
    )
    assert mod._reset_autoinc(Cur(), "jac_paint_agent", "jac_warning_ticket", ["id"]) == 1
    assert ("reset", "jac_paint_agent", "jac_warning_ticket", "id", 42) in calls


# ═══════════════════════════════════════════════════════════════════════════
# 3. CLI 边界
# ═══════════════════════════════════════════════════════════════════════════
def _run(*argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        cwd=str(ROOT), timeout=120,
    )


def test_load_only_dry_run_does_not_connect_target_or_ask_password(tmp_path):
    dump = _write_dump(tmp_path)
    proc = _run("--load-only", "--dump-dir", str(dump), "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "未连接目标 GaussDB" in proc.stdout
    assert "将导入 1 张表" in proc.stdout and "t_demo: 1 行" in proc.stdout
    assert "口令" not in (proc.stdout + proc.stderr)


def test_load_dump_to_target_orchestrates_schema_upsert_truncate_and_autoinc(
    tmp_path, monkeypatch,
):
    class FakeConn:
        def __init__(self, log):
            self.log = log

        def cursor(self):
            return FakeCursor(self.log)

        def commit(self):
            self.log.append(("commit",))

        def rollback(self):
            self.log.append(("rollback",))

        def close(self):
            self.log.append(("close",))

    entry = {
        "schema": "jac_paint_agent",
        "table": "jac_warning_ticket",
        "columns": ["id", "status"],
        "primary_keys": ["id"],
        "autoinc": ["id"],
        "rows": 1,
        "file": "jac_paint_agent/jac_warning_ticket.jsonl.gz",
        "ddl": [],
    }
    for truncate in (False, True):
        calls = []
        monkeypatch.setattr(
            mod, "_ensure_target_schema",
            lambda args, schemas, _c=calls: _c.append(("ensure", list(schemas))),
        )
        monkeypatch.setattr(
            mod.mtg, "connect_target",
            lambda args, **kw: (calls.append(("connect", kw)) or FakeConn(calls)),
        )
        monkeypatch.setattr(
            mod, "_target_connect_tx",
            lambda args, schema: FakeConn(calls),
        )
        monkeypatch.setattr(
            mod, "apply_schema_patch",
            lambda cur, schema, table, entry, verbose=False: {
                "created": False, "added_columns": [], "added_indexes": [],
                "warnings": [], "type_warnings": [],
            },
        )
        monkeypatch.setattr(
            mod, "write_manifest_rows",
            lambda cur, dump_dir, entry, batch, upsert=True, verbose=False: (
                calls.append(("write", upsert, entry["table"])) or 1
            ),
        )
        monkeypatch.setattr(
            mod, "_reset_autoinc",
            lambda cur, schema, table, autoinc: (
                calls.append(("reset", schema, table, tuple(autoinc))) or 1
            ),
        )
        monkeypatch.setattr(mod, "_verify_counts", lambda cur, tables: [])

        argv = ["--load-only", "--dump-dir", str(tmp_path)]
        if truncate:
            argv.append("--truncate")
        args = mod.parse_args(argv)
        args.db = "jac_paint_agent"
        rc = mod.load_dump_to_target(
            args, {"tables": [entry]}, tmp_path, [entry],
        )
        assert rc == 0
        assert ("ensure", ["jac_paint_agent"]) in calls
        assert ("write", not truncate, "jac_warning_ticket") in calls
        assert ("reset", "jac_paint_agent", "jac_warning_ticket", ("id",)) in calls
        has_truncate = any(
            c[0] == "execute" and str(c[1]).startswith("TRUNCATE TABLE")
            for c in calls
        )
        assert has_truncate is truncate


def test_cli_mutual_exclusion_and_unknown_tables(tmp_path):
    dump = _write_dump(tmp_path)

    proc = _run("--dump-only", "--load-only", "--dump-dir", str(dump))
    assert proc.returncode == 2
    assert "只能二选一" in proc.stdout

    proc = _run("--load-only")
    assert proc.returncode == 2
    assert "必须指定 --dump-dir" in proc.stdout

    proc = _run("--load-only", "--dump-dir", str(dump), "--tables", "not_exists")
    assert proc.returncode != 0
    assert "不在 dump 清单" in (proc.stdout + proc.stderr)


def test_load_only_rejects_explicit_schema_mismatch(tmp_path):
    dump = _write_dump(tmp_path, schema="jac_paint_agent")
    proc = _run(
        "--load-only", "--dump-dir", str(dump), "--schema", "other_schema",
        "--dry-run",
    )
    assert proc.returncode != 0
    assert "schema" in (proc.stdout + proc.stderr)


def test_merge_static_indexes_dedupes_old_short_name_by_footprint():
    """旧短名索引已覆盖同列时，不再重复创建表名前缀新名。"""
    ddl = [
        "CREATE TABLE `s`.`jac_tightening_correlation` (\n `corr_id` bigint NOT NULL\n)",
        "CREATE INDEX `jac_tightening_corr_idx_case` "
        "ON `s`.`jac_tightening_correlation` (`case_id`)",
    ]
    merged = mod._merge_static_indexes(
        ddl, "jac_tightening_correlation", "s", ["corr_id", "case_id"],
    )
    joined = "\n".join(merged)
    assert "jac_tightening_corr_idx_case" in joined
    assert "jac_tightening_correlation_idx_case" not in joined


def test_check_target_schema_readonly_reports_gaps_and_success(monkeypatch):
    entry = _entry_notify()
    # _entry_notify has 4 columns but only uses 2 indexes; ensure target columns complete
    target_cols = {
        "id": {"name": "id", "type": "bigint"},
        "dedupe_key": {"name": "dedupe_key", "type": "character varying(191)"},
        "biz_type": {"name": "biz_type", "type": "character varying(32)"},
        "recipient_uid": {"name": "recipient_uid", "type": "character varying(64)"},
    }
    tables = [entry]
    manifest = {"tables": tables}
    args = type("Args", (), {"schema": "jac_paint_agent"})()

    class Conn:
        def __init__(self): self.closed = False; self.log = []
        def cursor(self): return self
        def close(self): self.closed = True
        def execute(self, *a, **k): self.log.append((a, k))

    conns = []

    def fake_connect(*a, **k):
        c = Conn(); conns.append(c); return c

    monkeypatch.setattr(mod.mtg, "connect_target", fake_connect)
    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: True)
    monkeypatch.setattr(mod, "_target_columns", lambda *a, **k: target_cols)
    monkeypatch.setattr(mod.mtg, "target_index_names",
                        lambda *a, **k: {"jac_notify_outbox_uk_dedupe"})

    rc = mod.check_target_schema(args, manifest, Path("/tmp"), tables)
    assert rc == 1
    assert conns and all(c.closed for c in conns)
    assert all(not c.log for c in conns), "check-schema 不得执行任何 SQL/写入"

    monkeypatch.setattr(
        mod.mtg, "target_index_names",
        lambda *a, **k: {"jac_notify_outbox_uk_dedupe", "jac_notify_outbox_idx_biz"},
    )
    rc2 = mod.check_target_schema(args, manifest, Path("/tmp"), tables)
    assert rc2 == 0

    monkeypatch.setattr(mod.mtg, "target_table_exists", lambda *a, **k: False)
    assert mod.check_target_schema(args, manifest, Path("/tmp"), tables) == 1


def test_parse_args_supports_check_schema():
    args = mod.parse_args(["--load-only", "--check-schema", "--dump-dir", "db_dump/x"])
    assert args.check_schema is True
    assert args.load_only is True


def test_main_check_schema_dispatches_without_load(monkeypatch, tmp_path):
    dump = _write_dump(tmp_path)
    calls = []
    monkeypatch.setattr(mod, "check_target_schema",
                        lambda args, manifest, path, tables: calls.append(tables) or 0)
    rc = mod.main(["--load-only", "--check-schema", "--dump-dir", str(dump)])
    assert rc == 0 and calls and calls[0][0]["table"] == "t_demo"


def test_write_manifest_rows_merge_matches_unique_key_and_preserves_target_pk(tmp_path):
    """GaussDB 非主键唯一键冲突回退：按唯一键匹配目标行后 UPDATE，不覆盖目标主键。"""
    dump = tmp_path / "d"
    (dump / "s").mkdir(parents=True)
    path = dump / "s" / "t_user.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps([7, "admin_demo", "Demo"], ensure_ascii=False) + "\n")
        fh.write(json.dumps([8, "new_user", "New"], ensure_ascii=False) + "\n")
    entry = {
        "schema": "s",
        "table": "t_user",
        "columns": ["id", "username_norm", "display_name"],
        "primary_keys": ["id"],
        "rows": 2,
        "file": "s/t_user.jsonl.gz",
        "ddl": [
            "CREATE TABLE `s`.`t_user` (\n"
            " `id` bigint NOT NULL AUTO_INCREMENT,\n"
            " `username_norm` varchar(64) NOT NULL,\n"
            " `display_name` varchar(64) NOT NULL,\n"
            " PRIMARY KEY (`id`)\n)",
            "CREATE UNIQUE INDEX `t_user_uk_username_norm` "
            "ON `s`.`t_user` (`username_norm`)",
        ],
    }

    class MergeCursor:
        def __init__(self):
            self.log = []
            # 目标库同时存在 id=1 的 admin_demo 与 id=7 的另一个用户：
            # 源行 id=7/admin_demo 首次 upsert 会因 username_norm 撞 id=1 报 23505。
            self.rows = {
                1: {"id": 1, "username_norm": "admin_demo",
                    "display_name": "Old"},
                7: {"id": 7, "username_norm": "other_user",
                    "display_name": "Other"},
            }

        def execute(self, sql, params=None):
            self.log.append((sql, params))
            if sql.startswith("SELECT "):
                if "`username_norm` = %s" in sql:
                    row = next(
                        (v for v in self.rows.values()
                         if v["username_norm"] == params[0]),
                        None,
                    )
                elif "`id` = %s" in sql:
                    row = self.rows.get(params[0])
                else:
                    raise AssertionError(sql)
                self._result = dict(row) if row else None
                return 0
            if sql.startswith("UPDATE `s`.`t_user`"):
                self._result = None
                set_part = sql.split(" SET ", 1)[1].split(" WHERE ", 1)[0]
                set_cols = re.findall(r"`([^`]+)` = %s", set_part)
                values = params[:len(set_cols)]
                pk_val = params[-1]
                row = self.rows[pk_val]
                for key, val in zip(set_cols, values):
                    row[key] = val
                return 1
            if sql.startswith("INSERT INTO `s`.`t_user`"):
                self._result = None
                self.rows[params[0]] = {
                    "id": params[0],
                    "username_norm": params[1],
                    "display_name": params[2],
                }
                return 1
            raise AssertionError(sql)

        def fetchone(self):
            return self._result

    cur = MergeCursor()
    assert mod._entry_unique_specs(entry) == [(["username_norm"], "")]
    n = mod.write_manifest_rows_merge(cur, dump, entry)
    assert n == 2
    updates = [x for x in cur.log if x[0].startswith("UPDATE")]
    inserts = [x for x in cur.log if x[0].startswith("INSERT")]
    assert len(updates) == 1 and len(inserts) == 1
    # 优先命中唯一键 admin_demo 的现有行 id=1，只更新变化列（不再改 username_norm）
    assert updates[0][1] == ("Demo", 1)
    assert inserts[0][1] == (8, "new_user", "New")
    assert cur.rows[1]["id"] == 1 and cur.rows[1]["display_name"] == "Demo"
    assert cur.rows[1]["username_norm"] == "admin_demo"
    # 目标库原本占用 id=7 的其他用户行未被误改
    assert cur.rows[7]["username_norm"] == "other_user"


def test_load_dump_falls_back_to_row_merge_on_duplicate_key(monkeypatch, tmp_path):
    entry = {
        "schema": "jac_paint_agent",
        "table": "jac_user",
        "columns": ["id", "username_norm"],
        "primary_keys": ["id"],
        "autoinc": ["id"],
        "rows": 1,
        "file": "jac_paint_agent/jac_user.jsonl.gz",
        "ddl": [],
    }
    calls = []

    class DupError(RuntimeError):
        pgcode = "23505"

    class FakeConn:
        def cursor(self):
            return FakeCursor(calls)

        def commit(self):
            calls.append(("commit",))

        def rollback(self):
            calls.append(("rollback",))

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(mod, "_ensure_target_schema", lambda args, schemas: None)
    monkeypatch.setattr(mod.mtg, "connect_target",
                        lambda args, **kw: FakeConn())
    monkeypatch.setattr(mod, "_target_connect_tx",
                        lambda args, schema: FakeConn())
    monkeypatch.setattr(
        mod, "apply_schema_patch",
        lambda *a, **k: {"created": False, "added_columns": [],
                         "added_indexes": [], "warnings": [], "type_warnings": []},
    )
    monkeypatch.setattr(
        mod, "write_manifest_rows",
        lambda *a, **k: (_ for _ in ()).throw(DupError(
            'duplicate key value violates unique constraint "uk"')),
    )
    monkeypatch.setattr(
        mod, "write_manifest_rows_merge",
        lambda *a, **k: (calls.append(("merge",)) or 1),
    )
    monkeypatch.setattr(mod, "_reset_autoinc", lambda *a, **k: 1)
    args = mod.parse_args(["--load-only", "--dump-dir", str(tmp_path)])
    args.db = "jac_paint_agent"
    rc = mod.load_dump_to_target(
        args, {"tables": [entry]}, tmp_path, [entry],
    )
    assert rc == 0
    assert ("rollback",) in calls and ("merge",) in calls and ("commit",) in calls


def test_mock_profile_filter_skips_mock_and_contaminated_snapshot_dates():
    dates = {"2026-12-28"}
    assert mod._is_mock_profile_row(
        {"supplier_code": "MOCK-SUP-017", "snapshot_date": "2026-12-27"}, dates,
    )
    assert mod._is_mock_profile_row(
        {"supplier_code": "SUP-T1-001", "snapshot_date": "2026-12-27"}, dates,
    )
    assert mod._is_mock_profile_row(
        {"supplier_code": "HW0005", "supplier_name": "某公司（模拟）", "snapshot_date": "2026-12-27"},
        dates,
    )
    # 同一快照日内非 MOCK 前缀的本地 mock 行（如 HW0005）也整日过滤
    assert mod._is_mock_profile_row(
        {"supplier_code": "HW0005", "supplier_name": "上海保隆汽车科技（安徽）有限公司",
         "snapshot_date": "2026-12-28"},
        dates,
    )
    # 其它快照日的真实供应商保留
    assert not mod._is_mock_profile_row(
        {"supplier_code": "HW0005", "supplier_name": "上海保隆汽车科技（安徽）有限公司",
         "snapshot_date": "2026-12-27"},
        dates,
    )


def test_snapshot_manifest_write_filters_local_mock_rows(tmp_path):
    dump = tmp_path / "d"
    (dump / "jac_paint_agent").mkdir(parents=True)
    path = dump / "jac_paint_agent" / "jac_supplier_profile_snapshot.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps([1, "2026-12-28", "MOCK-SUP-017", "绍兴柯桥精密机械有限公司"], ensure_ascii=False) + "\n")
        fh.write(json.dumps([2, "2026-12-28", "HW0005", "上海保隆汽车科技（安徽）有限公司"], ensure_ascii=False) + "\n")
        fh.write(json.dumps([3, "2026-12-27", "HW0005", "真实供应商"], ensure_ascii=False) + "\n")
    entry = {
        "schema": "jac_paint_agent",
        "table": "jac_supplier_profile_snapshot",
        "columns": ["id", "snapshot_date", "supplier_code", "supplier_name"],
        "primary_keys": ["id"],
        "rows": 3,
        "file": "jac_paint_agent/jac_supplier_profile_snapshot.jsonl.gz",
    }
    assert mod._effective_manifest_rows(dump, entry) == 1
    cur = FakeCursor()
    n = mod.write_manifest_rows(cur, dump, entry, batch=10, upsert=True)
    assert n == 1
    payload = [row for kind, _sql, rows in cur.log if kind == "executemany" for row in rows]
    assert payload == [(3, "2026-12-27", "HW0005", "真实供应商")]
