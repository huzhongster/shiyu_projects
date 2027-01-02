# -*- coding: utf-8 -*-
"""软删表活跃唯一索引的工具链回归（纯离线，不连接任何数据库）。

覆盖 MySQL → GaussDB 迁移脚本与 GaussDB 初始化脚本：旧严格唯一索引和
MySQL 8 函数表达式唯一索引都必须被剔除，只输出/保留
``CREATE UNIQUE INDEX ... (业务键) WHERE is_deleted = 0``。
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _load(name: str, rel: str):
    if name in sys.modules:
        return sys.modules[name]
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
    except Exception:
        sys.modules.pop(name, None)
        raise
    return mod


def _compat():
    return _load("_test_soft_delete_compat", "tools/gaussdb_sql_compat.py")


def _mtg():
    return _load("_test_soft_delete_mtg", "tools/migrate_to_gaussdb.py")


def _features():
    return _load("_test_soft_delete_features", "tools/init_features_gaussdb.py")


def _fmea_tool():
    return _load("_test_soft_delete_fmea_tool", "tools/init_fmea_gaussdb.py")


def _legacy_conversation_mysql_ddl() -> str:
    return (
        "CREATE TABLE `jac_conversation` (\n"
        "  `id` bigint NOT NULL AUTO_INCREMENT,\n"
        "  `thread_id` varchar(64) NOT NULL,\n"
        "  `is_deleted` tinyint NOT NULL DEFAULT 0,\n"
        "  `updated_at` datetime(3) NOT NULL,\n"
        "  PRIMARY KEY (`id`),\n"
        "  UNIQUE KEY `jac_conversation_uk_thread_id` (`thread_id`),\n"
        "  UNIQUE KEY `jac_conversation_uk_thread_active` "
        "((CASE WHEN `is_deleted` = 0 THEN `thread_id` ELSE NULL END)),\n"
        "  KEY `jac_conversation_idx_updated_at` (`updated_at`)\n"
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    )


def _legacy_pfmea_mysql_ddl() -> str:
    return (
        "CREATE TABLE `jac_pfmea_record` (\n"
        "  `id` bigint NOT NULL AUTO_INCREMENT,\n"
        "  `fm_id` varchar(48) NOT NULL,\n"
        "  `is_deleted` tinyint NOT NULL DEFAULT 0,\n"
        "  PRIMARY KEY (`id`),\n"
        "  UNIQUE KEY `jac_pfmea_record_uk_fm_id` (`fm_id`),\n"
        "  UNIQUE KEY `jac_pfmea_record_uk_fm_active` "
        "((CASE WHEN `is_deleted` = 0 THEN `fm_id` ELSE NULL END)),\n"
        "  KEY `jac_pfmea_record_idx_deleted` (`is_deleted`)\n"
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    )


def test_compat_extract_and_strip_ignore_legacy_and_functional_indexes():
    compat = _compat()
    sql = _legacy_conversation_mysql_ddl()
    names = [name for _u, name, _cols in compat._extract_indexes(sql)]
    assert "jac_conversation_uk_thread_id" not in names
    assert "jac_conversation_uk_thread_active" not in names
    assert "jac_conversation_idx_updated_at" in names

    stripped = compat.strip_managed_unique_key_clauses(sql)
    assert "jac_conversation_uk_thread_id" not in stripped
    assert "CASE WHEN" not in stripped.upper()
    assert "jac_conversation_idx_updated_at" in stripped


def test_migrate_ddl_emits_only_active_partial_unique_for_soft_delete_tables():
    mtg = _mtg()
    compat = mtg.load_compat()
    for table, key_col, active_name, legacy_name, source in (
        (
            "jac_conversation", "thread_id",
            "jac_conversation_uk_thread_active",
            "jac_conversation_uk_thread_id",
            _legacy_conversation_mysql_ddl(),
        ),
        (
            "jac_pfmea_record", "fm_id",
            "jac_pfmea_record_uk_fm_active",
            "jac_pfmea_record_uk_fm_id",
            _legacy_pfmea_mysql_ddl(),
        ),
    ):
        table_ddl = mtg.build_table_ddl(compat, source, "jac_paint_agent")
        assert legacy_name not in table_ddl
        assert "CASE WHEN" not in table_ddl.upper()

        index_ddl = mtg.build_index_ddl(
            compat, source, "jac_paint_agent", table,
        )
        active = [s for s in index_ddl if active_name in s]
        assert len(active) == 1, index_ddl
        assert "WHERE is_deleted = 0" in active[0]
        assert key_col in active[0]
        # 旧严格唯一索引、MySQL 8 函数表达式唯一索引都不再输出
        assert not any(legacy_name in s for s in index_ddl)
        assert not any("CASE WHEN" in s.upper() for s in index_ddl)
        # 普通二级索引仍保留
        assert any("idx_" in s for s in index_ddl)


def test_compat_emit_portable_ddl_has_active_partial_once_per_soft_delete_table(
    tmp_path,
):
    compat = _compat()
    assert compat.emit_portable_ddl(str(tmp_path)) == 0
    pg_sql = (tmp_path / "portable_ddl_pg.sql").read_text(encoding="utf-8")
    for table, key_col, active_name, legacy_name in (
        (
            "jac_conversation", "thread_id",
            "jac_conversation_uk_thread_active",
            "jac_conversation_uk_thread_id",
        ),
        (
            "jac_pfmea_record", "fm_id",
            "jac_pfmea_record_uk_fm_active",
            "jac_pfmea_record_uk_fm_id",
        ),
    ):
        pattern = (
            rf'CREATE UNIQUE INDEX "{active_name}" ON '
            rf'"?jac_paint_agent"?\."?{table}"? \("?{key_col}"?\) '
            rf"WHERE is_deleted = 0;"
        )
        assert len(re.findall(pattern, pg_sql)) == 1, active_name
        assert f'"{legacy_name}"' not in pg_sql
    assert "CASE WHEN" not in pg_sql.upper()


def test_init_features_ddl_uses_active_generated_column_conversation_index():
    feat = _features()
    assert feat.LEGACY_UNIQUE_INDEX_REPLACEMENTS == {
        "jac_conversation_uk_thread_id": "jac_conversation_uk_thread_active",
    }
    ddl = feat.build_ddl()
    conv_table = next(s for s in ddl["tables"] if "CREATE TABLE IF NOT EXISTS jac_conversation " in s)
    assert "active_thread_id" in conv_table
    assert "GENERATED ALWAYS AS" in conv_table.upper()
    conv = [
        s for s in ddl["indexes"]
        if "jac_conversation_uk_thread_active" in s
    ]
    assert len(conv) == 1
    assert "UNIQUE INDEX jac_conversation_uk_thread_active" in conv[0]
    assert "ON jac_conversation (active_thread_id)" in conv[0]
    assert "WHERE is_deleted = 0" not in conv[0]
    assert "jac_conversation_uk_thread_id" not in "\n".join(ddl["indexes"])
    assert "jac_conversation_uk_thread_active" in ddl["expected_indexes"]
    assert "jac_conversation_uk_thread_id" not in ddl["expected_indexes"]
    assert feat.INDEX_DDL == ddl["indexes"]


def test_init_fmea_ddl_uses_active_generated_column_pfmea_index():
    tool = _fmea_tool()
    assert tool.PFMEA_ACTIVE_UK == "jac_pfmea_record_uk_fm_active"
    assert tool.PFMEA_LEGACY_UK == "jac_pfmea_record_uk_fm_id"
    joined = "\n".join(tool.FMEA_DDL)
    assert re.search(
        r"CREATE UNIQUE INDEX jac_pfmea_record_uk_fm_active\s+"
        r"ON jac_pfmea_record \(active_fm_id\)",
        joined,
    )
    assert "WHERE is_deleted = 0" not in joined
    assert "active_fm_id" in joined and "GENERATED ALWAYS AS" in joined.upper()
    assert "jac_pfmea_record_uk_fm_id" not in joined
    # 其它唯一索引（如图同步 outbox）保持不变
    assert "jac_fmea_graph_sync_uk_fm_id" in joined
