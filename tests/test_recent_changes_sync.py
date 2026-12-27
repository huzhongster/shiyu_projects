# -*- coding: utf-8 -*-
"""近期变更表 MySQL → GaussDB 同步脚本回归（不写任何数据库）。"""
from __future__ import annotations

import gzip
import importlib.util
import json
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
        "jac_tightening_anomaly", "jac_tightening_correlation",
        "jac_tightening_rootcause_analysis",
    }
    assert required <= set(mod.DEFAULT_TABLES)
    assert "jac_tightening_result_snapshot" not in mod.DEFAULT_TABLES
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
