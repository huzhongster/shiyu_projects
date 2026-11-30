# -*- coding: utf-8 -*-
"""``tools.line_mock`` / ``tools.reset_mssql_data`` 的纯函数测试（不连数据库）。"""
from __future__ import annotations

import datetime as dt

import pytest

from tools import line_mock
from tools import sqlserver_mirror as mirror
from tools.reset_mssql_data import ALLOWED_DATABASES, _check_database


TABLES = {t.name: t for t in mirror.parse_dictionary(mirror.DEFAULT_HTML)}


# --------------------------------------------------------------------------- #
# SQL 字面量
# --------------------------------------------------------------------------- #
def test_literal_escapes_quotes():
    assert line_mock._literal("O'Brien") == "N'O''Brien'"


def test_literal_handles_datetime_and_date():
    moment = dt.datetime(2026, 11, 25, 11, 7, 3, 250000)
    assert line_mock._literal(moment) == "'2026-11-25T11:07:03.250'"
    assert line_mock._literal(dt.date(2026, 11, 25)) == "'2026-11-25'"


def test_literal_handles_numbers_and_null():
    assert line_mock._literal(None) == "NULL"
    assert line_mock._literal(42) == "42"
    assert line_mock._literal(0.5) == "0.5"
    assert line_mock._literal(float("nan")) == "NULL"
    assert line_mock._literal(True) == "1"
    assert line_mock._literal(False) == "0"


def test_literal_trims_float_noise():
    assert line_mock._literal(1.500000) == "1.5"
    assert line_mock._literal(0.0) == "0"


# --------------------------------------------------------------------------- #
# 列清单：rowversion / identity 必须排除
# --------------------------------------------------------------------------- #
def test_columns_exclude_rowversion():
    columns = line_mock._columns_of(TABLES, "SYS_ApplicationRelease")
    assert "RowVersion" not in columns
    assert columns, "其它列必须保留"


def test_insert_statement_lists_columns_explicitly():
    columns = ["Id", "Name"]
    sql = line_mock._insert_statement("Demo", columns, [{"Id": 1, "Name": "a"}, {"Id": 2, "Name": "b"}])
    assert sql.startswith("INSERT INTO [dbo].[Demo] ([Id],[Name]) VALUES")
    assert sql.count("(") == 3  # 列清单 1 个 + 2 组值
    assert sql.rstrip().endswith(";")


# --------------------------------------------------------------------------- #
# 库名白名单
# --------------------------------------------------------------------------- #
def test_database_whitelist_accepts_target():
    assert _check_database("HSMES_FengMei_SH_MP") in ALLOWED_DATABASES


@pytest.mark.parametrize("name", ["master", "msdb", "HSMES_FengMei_SH_MP_old", ""])
def test_database_whitelist_rejects_others(name):
    with pytest.raises(SystemExit):
        _check_database(name)


# --------------------------------------------------------------------------- #
# 清库脚本只含 TRUNCATE / DELETE
# --------------------------------------------------------------------------- #
def test_truncate_script_stays_within_whitelist_of_statements():
    from tools.reset_mssql_data import _delete_script, _truncate_script

    body = (_truncate_script(["A", "B"]) + _delete_script(["A"])).upper()
    for forbidden in ("DROP", "ALTER", "CREATE"):
        assert forbidden not in body, f"清库脚本里出现了 {forbidden}"
    assert body.count("TRUNCATE TABLE [DBO].[A]") == 1
    assert body.count("DELETE FROM [DBO].[A]") == 2


# --------------------------------------------------------------------------- #
# 按天保留
# --------------------------------------------------------------------------- #
def test_keep_days_filters_by_id_partition():
    day = dt.date(2026, 11, 25)
    other = dt.date(2026, 11, 24)
    from tools.line_model import day_serial

    base = line_mock.table_bases({"Pack_BatteryPackInfo": TABLES["Pack_BatteryPackInfo"]})
    offset = base["Pack_BatteryPackInfo"]
    rows = {
        "Pack_BatteryPackInfo": [
            {"Id": day_serial(day) * 10_000_000 + offset + 1},
            {"Id": day_serial(other) * 10_000_000 + offset + 1},
        ]
    }
    kept = line_mock.keep_days(rows, {"Pack_BatteryPackInfo": TABLES["Pack_BatteryPackInfo"]}, [day])
    assert kept["Pack_BatteryPackInfo"] == 1
    assert rows["Pack_BatteryPackInfo"][0]["Id"] % 10_000_000 == offset + 1


def test_shard_column_falls_back_to_id_column():
    """没有主键但有 ``id`` 列的表也要能按天分片。

    这是 2026-11-25 那次 top-up 把行数从 140 万灌到 225 万的原因：``keep_days``
    和 ``purge_days`` 当时只看主键，27 张 pk-less 表「一行没删、整窗重插」。
    """
    assert line_mock.shard_column(TABLES, "Pack_BatteryPackInfo") == "Id"  # 有主键
    for name in ("Module_CellIncomingData", "Module_ModuleInfo", "LOG_StationCrossPushLog"):
        column = line_mock.shard_column(TABLES, name)
        assert column is not None, name
        assert column.lower() == "id"
        assert not any(c.primary_key for c in TABLES[name].columns), name


def test_shard_column_ignores_static_tables():
    column = line_mock.shard_column(TABLES, "Print_MigrationHistory")
    assert column is None


def test_keep_and_purge_cover_the_same_tables():
    """两张表的名单必须一致，否则删一半插全部。"""
    sharded = {name for name in TABLES if line_mock.shard_column(TABLES, name)}
    assert len(sharded) == 91
    assert set(TABLES) - sharded == {"Print_MigrationHistory"}


def test_keep_days_filters_pkless_tables_by_id_column():
    day = dt.date(2026, 11, 25)
    other = dt.date(2026, 11, 24)
    from tools.line_model import day_serial

    offset = line_mock.table_bases(TABLES)["Module_CellIncomingData"]
    rows = {
        "Module_CellIncomingData": [
            {"id": day_serial(day) * 10_000_000 + offset + 1},
            {"id": day_serial(other) * 10_000_000 + offset + 1},
        ]
    }
    kept = line_mock.keep_days(rows, TABLES, [day])
    assert kept["Module_CellIncomingData"] == 1
    assert len(rows["Module_CellIncomingData"]) == 1


def test_keep_days_drops_static_tables():
    rows = {"Print_MigrationHistory": [{"name": "001_init"}]}
    kept = line_mock.keep_days(rows, TABLES, [dt.date(2026, 11, 25)])
    assert kept["Print_MigrationHistory"] == 0
    assert rows["Print_MigrationHistory"] == []
