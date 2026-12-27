#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 ``docs/survey_out/survey_raw.json`` 离线生成 SQL Server 建库/建表脚本。

背景
----
现场 ToolsNet 的库结构由调研工具导出为 ``survey_raw.json``（265 张表 / 1430 列 /
281 个外键 / 6.13 亿行）。本脚本把它翻译成可直接在本地 SQL Server 容器里执行的
DDL，同时产出 ``manifest.json`` 供 ``tools/mssql_seed.py`` 灌数使用。

设计要点
--------
* **纯离线**：不连数据库，只读 JSON + 写文件，可先人工评审再执行。
* **以实测结构为准**：列名/类型/可空/identity/主键/外键全部照 ``survey_raw.json``，
  不使用官方文档（官方只描述 97 张表，现场是 265 张）。
* **行数口径**：``row_count > cap`` 的一律只灌 ``cap`` 行（默认 10 万，"最新"由
  灌数器按样本 ``__row_no`` 倒序取）；``row_count <= cap`` 全量；``0`` 只建表。
* **外键后置**：数据灌完再用 ``WITH CHECK`` 建外键（见 ``04_post_load.sql``），
  这样灌数顺序不受外键依赖约束。
* **只建主键**：调研未采集二级索引，故除主键外不建索引。

产出（默认 ``out/mssql_ddl/``）
-------------------------------
``00_create_database.sql``  删库+建库+兼容级别 150
``01_schemas.sql``          3 个业务 schema
``02_tables.sql``           265 张 CREATE TABLE（不含主键）
``03_primary_keys.sql``     265 个 ADD CONSTRAINT PK
``04_post_load.sql``        DBCC CHECKIDENT、WITH CHECK 建外键、统计信息
``05_verify.sql``           表/列/外键/行数核对
``manifest.json``           灌数器输入（列定义、键池、外键、目标行数）
``ddl_report.md``           人工评审报告（行数对照、边界情况、冲突清单）

用法
----
    python tools/mssql_ddl_gen.py                      # 生成到 out/mssql_ddl
    python tools/mssql_ddl_gen.py --out /tmp/ddl
    python tools/mssql_ddl_gen.py --cap 50000 --keep-existing
    python tools/mssql_ddl_gen.py --self-check         # 只做一致性断言
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SURVEY = PROJECT_ROOT / "docs" / "survey_out" / "survey_raw.json"
DEFAULT_SAMPLES = PROJECT_ROOT / "docs" / "survey_out" / "samples"
DEFAULT_OUT = PROJECT_ROOT / "out" / "mssql_ddl"

#: 单表最多灌多少行；超过此值的表只灌"最新"的 cap 行
DEFAULT_CAP = 100_000

#: 与现场对齐的库特性
DB_NAME = "AtlasCopco_ToolsNet_Database"
DB_COLLATION = "SQL_Latin1_General_CP1_CI_AS"
DB_COMPAT_LEVEL = 150  # 现场 SQL Server 2019

#: 无法参与索引键的类型（nchar/nvarchar(max)、image、text 等）
_NON_KEY_TYPES = ("nvarchar(max)", "varchar(max)", "varbinary(max)", "image", "text", "ntext", "xml")

#: 无法显式插入的类型
_NON_INSERT_TYPES = ("timestamp", "rowversion")

_INT_TYPES = ("bigint", "int", "smallint", "tinyint")
_CHAR_TYPES = ("nvarchar", "nchar", "varchar", "char")
_TIME_TYPES = ("datetime", "datetime2", "smalldatetime", "datetimeoffset", "time", "date")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(f"[ddl] {msg}", file=sys.stderr)


def q(name: str) -> str:
    """SQL Server 标识符引用（方括号转义）。"""
    return "[" + str(name).replace("]", "]]") + "]"


def qn(schema: str, table: str) -> str:
    return f"{q(schema)}.{q(table)}"


def target_rows(row_count: int, cap: int) -> int:
    """行数口径：0 -> 0；> cap -> cap；其余全量。"""
    if row_count <= 0:
        return 0
    return min(int(row_count), int(cap))


def type_base(col: dict) -> str:
    """列的基础类型名（小写，不含长度）。"""
    t = (col.get("type_name") or "").strip().lower()
    return t


def sql_type(col: dict) -> str:
    """把调研里的 ``data_type`` 归一化成 DDL 可用的类型串。"""
    raw = (col.get("data_type") or col.get("type_name") or "").strip()
    base = type_base(col)
    m = re.match(r"^(?P<name>[A-Za-z_][A-Za-z0-9_ ]*?)\s*(?:\(\s*(?P<arg>[^)]*)\s*\))?$", raw)
    if not m:
        raise ValueError(f"无法解析类型 {raw!r}（列 {col.get('column_name')}）")
    name = m.group("name").strip()
    arg = m.group("arg")
    if base in _CHAR_TYPES or base in ("binary", "varbinary"):
        if arg is None:
            # data_type 缺失长度时用 max_length 兜底
            ml = col.get("max_length")
            if base in ("nvarchar", "nchar"):
                arg = "MAX" if (ml is None or int(ml) < 0) else str(int(ml) // 2)
            else:
                arg = "MAX" if (ml is None or int(ml) < 0) else str(int(ml))
        arg = "MAX" if str(arg).strip().lower() == "max" else str(arg).strip()
        return f"{name}({arg})"
    if base in ("decimal", "numeric"):
        return f"{name}({col.get('precision') or 18},{col.get('scale') or 0})"
    if base in ("datetime2", "datetimeoffset", "time"):
        scale = col.get("scale")
        return f"{name}({int(scale) if scale is not None else 7})"
    return name


def max_chars(col: dict) -> int | None:
    """字符列的最大字符数；MAX 返回 None。"""
    base = type_base(col)
    if base not in _CHAR_TYPES:
        return None
    ml = col.get("max_length")
    if ml is None or int(ml) < 0:
        return None
    return int(ml) // 2 if base in ("nvarchar", "nchar") else int(ml)


def is_non_key(col: dict) -> bool:
    return sql_type(col).lower() in _NON_KEY_TYPES


def is_insertable(col: dict) -> bool:
    base = type_base(col)
    if col.get("is_computed"):
        return False
    return base not in _NON_INSERT_TYPES


def sample_path(samples_dir: Path, schema: str, table: str) -> Path:
    return samples_dir / f"{schema}.{table}.csv"


# --------------------------------------------------------------------------- #
# manifest 构建
# --------------------------------------------------------------------------- #
def build_manifest(db: dict, samples_dir: Path, cap: int) -> dict[str, Any]:
    tables = db["tables"]
    by_full = {t["full_name"]: t for t in tables}
    fks = db.get("foreign_keys") or []

    # 每个外键归组：同一个 fk_name 可能有多列
    fk_groups: dict[tuple[str, str], dict[str, Any]] = {}
    for f in fks:
        key = (f"{f['parent_schema']}.{f['parent_table']}", f["fk_name"])
        g = fk_groups.setdefault(
            key,
            {
                "name": f["fk_name"],
                "schema": f["parent_schema"],
                "table": f["parent_table"],
                "columns": [],
                "ref_schema": f["ref_schema"],
                "ref_table": f["ref_table"],
                "ref_columns": [],
                "on_delete": f.get("on_delete") or "NO_ACTION",
                "on_update": f.get("on_update") or "NO_ACTION",
            },
        )
        if f["parent_column"] not in g["columns"]:
            g["columns"].append(f["parent_column"])
        if f["ref_column"] not in g["ref_columns"]:
            g["ref_columns"].append(f["ref_column"])

    fks_by_parent: dict[str, list[dict]] = defaultdict(list)
    for g in fk_groups.values():
        fks_by_parent[f"{g['schema']}.{g['table']}"].append(g)

    # 列 -> 外键（父子列名映射）
    fk_col_map: dict[str, dict[str, dict]] = defaultdict(dict)
    for g in fk_groups.values():
        parent = f"{g['schema']}.{g['table']}"
        ref = f"{g['ref_schema']}.{g['ref_table']}"
        for pcol, rcol in zip(g["columns"], g["ref_columns"]):
            fk_col_map[parent][pcol] = {
                "fk": g["name"],
                "ref_table": ref,
                "ref_column": rcol,
            }

    out_tables: list[dict[str, Any]] = []
    anomalies: list[str] = []
    dropped_fks: list[dict[str, Any]] = []

    for t in sorted(tables, key=lambda x: x["full_name"]):
        full = t["full_name"]
        rc = int(t.get("row_count") or 0)
        n = target_rows(rc, cap)
        pk = list(t.get("primary_key") or [])
        colmap = {c["column_name"]: c for c in t["columns"]}

        cols_out = []
        for c in sorted(t["columns"], key=lambda x: x["column_id"]):
            cname = c["column_name"]
            cols_out.append(
                {
                    "name": cname,
                    "type": sql_type(c),
                    "type_name": type_base(c),
                    "nullable": bool(c.get("is_nullable")),
                    "identity": bool(c.get("is_identity")),
                    "insertable": is_insertable(c),
                    "max_chars": max_chars(c),
                    "pk": cname in pk,
                    "fk": fk_col_map.get(full, {}).get(cname),
                }
            )

        # 主键列不可索引的告警（本库实际不会触发）
        for p in pk:
            c = colmap[p]
            if is_non_key(c):
                anomalies.append(f"{full}: 主键列 {p} 类型 {sql_type(c)} 不能做索引键")
            if not is_insertable(c):
                anomalies.append(f"{full}: 主键列 {p} 类型 {sql_type(c)} 不可显式插入")

        cols_with_data = [c for c in cols_out if c["insertable"]]

        # 外键目标为 0 行、子列 NOT NULL -> 冲突
        for g in fks_by_parent.get(full, []):
            ref_t = by_full.get(f"{g['ref_schema']}.{g['ref_table']}")
            ref_n = target_rows(int(ref_t.get("row_count") or 0), cap) if ref_t else 0
            if n == 0 or ref_n > 0:
                continue
            bad = [c for c in g["columns"] if not colmap[c].get("is_nullable")]
            if bad:
                dropped_fks.append(
                    {
                        "fk": g["name"],
                        "parent": full,
                        "columns": bad,
                        "ref_table": f"{g['ref_schema']}.{g['ref_table']}",
                        "reason": "父表目标行数为 0 且子列 NOT NULL",
                    }
                )

        out_tables.append(
            {
                "full_name": full,
                "schema": t["schema"],
                "table": t["table"],
                "row_count": rc,
                "row_count_source": t.get("row_count_source"),
                "target_rows": n,
                "truncated": rc > n,
                "sample_csv": str(sample_path(samples_dir, t["schema"], t["table"])),
                "sample_modes": t.get("sample_mode"),
                "primary_key": pk,
                "columns": cols_out,
                "insert_columns": [c["name"] for c in cols_with_data],
                "foreign_keys": fks_by_parent.get(full, []),
            }
        )

    # 未建的外键（父表 0 行）
    dropped_names = {d["fk"] for d in dropped_fks}
    fk_all = [g for g in fk_groups.values() if g["name"] not in dropped_names]

    return {
        "database": DB_NAME,
        "collation": db.get("info", {}).get("collation") or DB_COLLATION,
        "compatibility_level": DB_COMPAT_LEVEL,
        "cap": cap,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": {
            "survey_tables": len(tables),
            "survey_rows": sum(int(t.get("row_count") or 0) for t in tables),
            "foreign_keys": len(fk_groups),
        },
        "stats": {
            "tables": len(out_tables),
            "tables_with_data": sum(1 for t in out_tables if t["target_rows"] > 0),
            "tables_empty": sum(1 for t in out_tables if t["target_rows"] == 0),
            "tables_truncated": sum(1 for t in out_tables if t["truncated"]),
            "target_rows": sum(t["target_rows"] for t in out_tables),
        },
        "tables": out_tables,
        "foreign_keys": fk_all,
        "dropped_foreign_keys": dropped_fks,
        "anomalies": anomalies,
    }


# --------------------------------------------------------------------------- #
# SQL 生成
# --------------------------------------------------------------------------- #
def emit_create_database(man: dict, keep_existing: bool) -> str:
    dbn = q(man["database"])
    lines = [
        "/* 00_create_database.sql —— 建库（含删除重建）",
        f"   源库：{man['database']}   collation={man['collation']}   compat={man['compatibility_level']}",
        f"   生成时间：{man['generated_at']}",
        "   注意：默认会 DROP 掉同名库，请确认目标实例不是生产环境。",
        "*/",
        "SET NOCOUNT ON;",
        "GO",
    ]
    if not keep_existing:
        lines += [
            f"IF DB_ID(N'{man['database']}') IS NOT NULL",
            "BEGIN",
            f"    ALTER DATABASE {dbn} SET SINGLE_USER WITH ROLLBACK IMMEDIATE;",
            f"    DROP DATABASE {dbn};",
            "END",
            "GO",
        ]
    lines += [
        f"IF DB_ID(N'{man['database']}') IS NULL",
        f"    CREATE DATABASE {dbn};",
        "GO",
        f"ALTER DATABASE {dbn} SET COMPATIBILITY_LEVEL = {man['compatibility_level']};",
        f"ALTER DATABASE {dbn} SET RECOVERY SIMPLE;",
        f"ALTER DATABASE {dbn} SET AUTO_CREATE_STATISTICS ON;",
        "GO",
        f"ALTER DATABASE {dbn} COLLATE {man['collation']};",
        "GO",
        f"USE {dbn};",
        "GO",
    ]
    return "\n".join(lines) + "\n"


def emit_schemas(man: dict) -> str:
    schemas = sorted({t["schema"] for t in man["tables"]})
    lines = [
        "/* 01_schemas.sql —— 业务 schema */",
        f"USE {q(man['database'])};",
        "GO",
    ]
    for s in schemas:
        lines += [
            f"IF SCHEMA_ID(N'{s}') IS NULL EXEC(N'CREATE SCHEMA {q(s)} AUTHORIZATION [dbo]');",
            "GO",
        ]
    return "\n".join(lines) + "\n"


def emit_tables(man: dict) -> str:
    lines = [
        "/* 02_tables.sql —— 265 张表（不含主键，主键见 03） */",
        f"USE {q(man['database'])};",
        "GO",
    ]
    for t in man["tables"]:
        lines.append(f"-- {t['full_name']}  现场 {t['row_count']:,} 行，本次灌 {t['target_rows']:,} 行")
        lines.append(f"CREATE TABLE {qn(t['schema'], t['table'])} (")
        defs = []
        for c in t["columns"]:
            d = f"    {q(c['name'])} {c['type']}"
            if c["identity"]:
                d += " IDENTITY(1,1)"
            d += " NULL" if c["nullable"] else " NOT NULL"
            defs.append(d)
        lines.append(",\n".join(defs))
        lines.append(");")
        lines.append("GO")
    return "\n".join(lines) + "\n"


def emit_primary_keys(man: dict) -> str:
    lines = [
        "/* 03_primary_keys.sql —— 主键 */",
        "/* uniqueidentifier 主键用 NONCLUSTERED（避免随机 GUID 造成页分裂），其余 CLUSTERED */",
        f"USE {q(man['database'])};",
        "GO",
    ]
    for t in man["tables"]:
        pk = t["primary_key"]
        if not pk:
            lines.append(f"-- {t['full_name']} 无主键（现场即如此）")
            continue
        cmap = {c["name"]: c for c in t["columns"]}
        clustered = not any(cmap[p]["type_name"] == "uniqueidentifier" for p in pk)
        cols = ", ".join(f"{q(p)} ASC" for p in pk)
        lines.append(
            f"ALTER TABLE {qn(t['schema'], t['table'])} ADD CONSTRAINT {q('PK_' + t['table'])} "
            f"PRIMARY KEY {'CLUSTERED' if clustered else 'NONCLUSTERED'} ({cols});"
        )
        lines.append("GO")
    return "\n".join(lines) + "\n"


def non_pk_fk_targets(man: dict) -> list[tuple[str, str, list[str]]]:
    """外键引用了父表**非主键**列时，父表上必须有对应的 UNIQUE 约束。

    返回 ``[(schema, table, [cols]), ...]``，按 cols 去重、顺序稳定。
    """
    tmap = {t["full_name"]: t for t in man["tables"]}
    out: list[tuple[str, str, list[str]]] = []
    seen: set[str] = set()
    for g in man["foreign_keys"]:
        parent = tmap.get(f"{g['ref_schema']}.{g['ref_table']}")
        if parent is None:
            continue
        if list(g["ref_columns"]) == list(parent["primary_key"]):
            continue
        key = f"{parent['full_name']}({','.join(g['ref_columns'])})"
        if key in seen:
            continue
        seen.add(key)
        out.append((parent["schema"], parent["table"], list(g["ref_columns"])))
    return out


def emit_post_load(man: dict) -> str:
    lines = [
        "/* 04_post_load.sql —— 灌数之后执行：重置自增种子 + 补唯一键 + WITH CHECK 建外键 */",
        f"USE {q(man['database'])};",
        "SET NOCOUNT ON;",
        "GO",
    ]
    lines.append("-- 1) 自增列种子对齐到实际最大值")
    for t in man["tables"]:
        ident = [c["name"] for c in t["columns"] if c["identity"]]
        if not ident or t["target_rows"] == 0:
            continue
        lines.append(
            f"DBCC CHECKIDENT (N'{qn(t['schema'], t['table'])}', RESEED) WITH NO_INFOMSGS;"
        )
    lines.append("GO")

    uniq = non_pk_fk_targets(man)
    if uniq:
        lines.append(
            "-- 2) 被外键引用的非主键列：先去重，再补 UNIQUE 约束"
            "（源库上这几列本就有唯一约束，样本抽样后可能出现重复）"
        )
        for schema, table, cols in uniq:
            part = ", ".join(q(c) for c in cols)
            lines.append(
                f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_{table}_{'_'.join(cols)}'"
                f" AND object_id = OBJECT_ID(N'{qn(schema, table)}'))\n"
                f"BEGIN\n"
                f"    WITH d AS (SELECT ROW_NUMBER() OVER (PARTITION BY {part} ORDER BY (SELECT NULL)) AS __rn\n"
                f"               FROM {qn(schema, table)})\n"
                f"    DELETE FROM d WHERE __rn > 1;\n"
                f"END;"
            )
            lines.append(
                f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_{table}_{'_'.join(cols)}'"
                f" AND object_id = OBJECT_ID(N'{qn(schema, table)}'))\n"
                f"    ALTER TABLE {qn(schema, table)} ADD CONSTRAINT "
                f"{q('UQ_' + table + '_' + '_'.join(cols))} UNIQUE ({part});"
            )
        lines.append("GO")

    lines.append("-- 3) 外键：数据已在库中一致，WITH CHECK 建约束并置为可信（幂等）")
    for g in man["foreign_keys"]:
        cols = ", ".join(q(c) for c in g["columns"])
        refs = ", ".join(q(c) for c in g["ref_columns"])
        on_delete = "" if g["on_delete"] in ("NO_ACTION", "NO ACTION") else f" ON DELETE {g['on_delete'].replace('_', ' ')}"
        on_update = "" if g["on_update"] in ("NO_ACTION", "NO ACTION") else f" ON UPDATE {g['on_update'].replace('_', ' ')}"
        lines.append(
            f"IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'{g['name']}'"
            f" AND OBJECT_SCHEMA_NAME(parent_object_id) = N'{g['schema']}')\n"
            f"    ALTER TABLE {qn(g['schema'], g['table'])} WITH CHECK ADD CONSTRAINT {q(g['name'])} "
            f"FOREIGN KEY ({cols}) REFERENCES {qn(g['ref_schema'], g['ref_table'])} ({refs})"
            f"{on_delete}{on_update};"
        )
    lines.append("GO")

    lines.append("-- 4) 统计信息（灌数后一次性更新，避免全表查询走错计划）")
    lines.append(f"EXEC sp_updatestats;")
    lines.append("GO")
    return "\n".join(lines) + "\n"


def emit_verify(man: dict) -> str:
    lines = [
        "/* 05_verify.sql —— 建库结果核对 */",
        f"USE {q(man['database'])};",
        "SET NOCOUNT ON;",
        "GO",
        "PRINT '== 1. 业务表数量（期望 265）==';",
        "SELECT COUNT(*) AS business_tables FROM sys.tables WHERE is_ms_shipped = 0;",
        "",
        "PRINT '== 2. schema ==';",
        "SELECT name FROM sys.schemas WHERE name IN (N'ACDC', N'ToolsNet', N'TNDC_Legacy');",
        "",
        "PRINT '== 3. 外键数量与是否可信（期望 "
        f"{len(man.get('foreign_keys') or [])} / 0 个不可信）==';",
        "SELECT COUNT(*) AS fk_total, SUM(CASE WHEN is_not_trusted = 1 THEN 1 ELSE 0 END) AS fk_untrusted",
        "FROM sys.foreign_keys;",
        "",
        "PRINT '== 4. 行数 Top 25 ==';",
        "SELECT s.name AS schema_name, t.name AS table_name, SUM(p.rows) AS row_cnt",
        "FROM sys.tables t",
        "JOIN sys.schemas s ON s.schema_id = t.schema_id",
        "JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)",
        "WHERE t.is_ms_shipped = 0",
        "GROUP BY s.name, t.name",
        "ORDER BY row_cnt DESC;",
        "GO",
        "",
        "PRINT '== 5. 空表数量（期望 152）==';",
        "SELECT COUNT(*) AS empty_tables FROM (",
        "    SELECT t.object_id, SUM(p.rows) AS row_cnt",
        "    FROM sys.tables t",
        "    JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)",
        "    WHERE t.is_ms_shipped = 0",
        "    GROUP BY t.object_id",
        ") x WHERE x.row_cnt = 0;",
        "GO",
    ]
    return "\n".join(lines) + "\n"


def emit_report(man: dict, keep_existing: bool) -> str:
    st = man["stats"]
    rows = [
        "# MSSQL 建库方案评审报告",
        "",
        f"- 生成时间：{man['generated_at']}",
        f"- 目标库：`{man['database']}`  collation `{man['collation']}`  compat `{man['compatibility_level']}`",
        f"- 建库模式：{'保留已有库' if keep_existing else '已存在则 DROP 重建'}",
        f"- 单表上限（cap）：{man['cap']:,} 行",
        "",
        "## 1 规模对照",
        "",
        "| 指标 | 现场 | 本次 |",
        "|---|---:|---:|",
        f"| 表数 | {man['source']['survey_tables']} | {st['tables']} |",
        f"| 总行数 | {man['source']['survey_rows']:,} | {st['target_rows']:,} |",
        f"| 有数据表 | — | {st['tables_with_data']} |",
        f"| 空表 | — | {st['tables_empty']} |",
        f"| 截断表（>cap） | — | {st['tables_truncated']} |",
        f"| 外键 | {man['source']['foreign_keys']} | {len(man['foreign_keys'])} |",
        "",
        "## 2 行数分布",
        "",
        "| 档位 | 表数 |",
        "|---|---:|",
    ]
    dist = Counter()
    for t in man["tables"]:
        rc = t["row_count"]
        if rc == 0:
            dist["0 行"] += 1
        elif rc > 10_000_000:
            dist["> 1000 万"] += 1
        elif rc > 1_000_000:
            dist["100 万 – 1000 万"] += 1
        elif rc > 100_000:
            dist["10 万 – 100 万"] += 1
        else:
            dist["≤ 10 万"] += 1
    for k in ("0 行", "> 1000 万", "100 万 – 1000 万", "10 万 – 100 万", "≤ 10 万"):
        if dist[k]:
            rows.append(f"| {k} | {dist[k]} |")

    trunc = [t for t in man["tables"] if t["truncated"]]
    rows += ["", f"## 3 被截断的表（{len(trunc)} 张，各灌 {man['cap']:,} 行）", "", "| 表 | 现场行数 | 本次 |", "|---|---:|---:|"]
    for t in sorted(trunc, key=lambda x: -x["row_count"]):
        rows.append(f"| `{t['full_name']}` | {t['row_count']:,} | {t['target_rows']:,} |")

    if man["dropped_foreign_keys"]:
        rows += ["", "## 4 未创建的外键", "", "| 外键 | 子表 | 列 | 引用表 | 原因 |", "|---|---|---|---|---|"]
        for d in man["dropped_foreign_keys"]:
            rows.append(
                f"| `{d['fk']}` | `{d['parent']}` | {', '.join(d['columns'])} | `{d['ref_table']}` | {d['reason']} |"
            )
    else:
        rows += [
            "",
            "## 4 未创建的外键",
            "",
            f"无。全部 {len(man['foreign_keys'])} 个外键都会在灌数后以 `WITH CHECK` 创建。",
        ]

    if man["anomalies"]:
        rows += ["", "## 5 结构异常", ""] + [f"- {a}" for a in man["anomalies"]]
    else:
        rows += ["", "## 5 结构异常", "", "无。"]

    rows += [
        "",
        "## 6 已知缺项",
        "",
        "- 调研未采集**二级索引/唯一约束**，故除主键外不建索引；`Lookup` 表上被外键引用的非主键唯一列"
        "（`ResultValueIntegerLookup` 等 3 处）在源库上是唯一约束，这里只保证数据一致、不重建该约束。",
        "- 调研未采集**默认值/计算列**，现场 `default_def` 全为空、`is_computed` 全为 false，故不影响。",
        "- 归档库（`TighteningResult_Archive` 等 8 张表）在现场是独立库且未被调研，本次不建。",
        "",
        "## 7 执行顺序",
        "",
        "```bash",
        "sqlcmd -i 00_create_database.sql -i 01_schemas.sql -i 02_tables.sql -i 03_primary_keys.sql",
        "# 灌数（见 tools/mssql_seed.py）",
        "sqlcmd -i 04_post_load.sql -i 05_verify.sql",
        "```",
        "",
    ]
    return "\n".join(rows) + "\n"


# --------------------------------------------------------------------------- #
# 自检
# --------------------------------------------------------------------------- #
def self_check(man: dict, samples_dir: Path) -> int:
    errs: list[str] = []
    tmap = {t["full_name"]: t for t in man["tables"]}

    if len(man["tables"]) != man["source"]["survey_tables"]:
        errs.append(f"表数不一致：{len(man['tables'])} vs {man['source']['survey_tables']}")

    for t in man["tables"]:
        if not Path(t["sample_csv"]).exists():
            errs.append(f"{t['full_name']}: 缺少样本文件 {t['sample_csv']}")
        for p in t["primary_key"]:
            if p not in {c["name"] for c in t["columns"]}:
                errs.append(f"{t['full_name']}: 主键列 {p} 不在列清单中")
        if t["truncated"] and t["target_rows"] != man["cap"]:
            errs.append(f"{t['full_name']}: 截断表目标行数 {t['target_rows']} != cap")

    for g in man["foreign_keys"]:
        parent = tmap.get(f"{g['schema']}.{g['table']}")
        ref = tmap.get(f"{g['ref_schema']}.{g['ref_table']}")
        if not parent:
            errs.append(f"{g['name']}: 子表不存在")
            continue
        if not ref:
            errs.append(f"{g['name']}: 引用表不存在")
            continue
        pcols = {c["name"] for c in parent["columns"]}
        rcols = {c["name"] for c in ref["columns"]}
        for c in g["columns"]:
            if c not in pcols:
                errs.append(f"{g['name']}: 子列 {c} 不存在")
        for c in g["ref_columns"]:
            if c not in rcols:
                errs.append(f"{g['name']}: 引用列 {c} 不存在")
        if len(g["columns"]) != len(g["ref_columns"]):
            errs.append(f"{g['name']}: 子列与引用列数量不一致")
        if ref["target_rows"] == 0:
            notnull = [c for c in g["columns"] if not next(x for x in parent["columns"] if x["name"] == c)["nullable"]]
            if notnull and parent["target_rows"] > 0:
                errs.append(f"{g['name']}: 父表 0 行但子列 {notnull} 非空，会违反外键")

    if errs:
        print("\n".join(f"[self-check] ERROR {e}" for e in errs), file=sys.stderr)
        return 1
    log(
        f"自检通过：{len(man['tables'])} 张表 / {len(man['foreign_keys'])} 个外键 / "
        f"目标行数 {man['stats']['target_rows']:,}"
    )
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mssql_ddl_gen.py",
        description="从 survey_raw.json 离线生成 SQL Server 建库/建表脚本与灌数 manifest",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python tools/mssql_ddl_gen.py\n"
            "  python tools/mssql_ddl_gen.py --out out/mssql_ddl --cap 100000\n"
            "  python tools/mssql_ddl_gen.py --self-check\n"
        ),
    )
    p.add_argument("--survey", default=str(DEFAULT_SURVEY), help=f"调研 JSON（默认 {DEFAULT_SURVEY}）")
    p.add_argument("--samples", default=str(DEFAULT_SAMPLES), help="样本 CSV 目录（默认 docs/survey_out/samples）")
    p.add_argument("--out", default=str(DEFAULT_OUT), help=f"输出目录（默认 {DEFAULT_OUT}）")
    p.add_argument("--cap", type=int, default=DEFAULT_CAP, help=f"单表最大灌入行数（默认 {DEFAULT_CAP}）")
    p.add_argument("--keep-existing", action="store_true", help="目标库已存在时不删库（默认 DROP 重建）")
    p.add_argument("--self-check", action="store_true", help="只做一致性断言，不写文件")
    p.add_argument("--database", default=None, help=f"覆盖库名（默认 {DB_NAME}）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    survey = Path(args.survey)
    if not survey.exists():
        log(f"调研 JSON 不存在：{survey}")
        return 2
    samples_dir = Path(args.samples)
    if not samples_dir.is_dir():
        log(f"样本目录不存在：{samples_dir}")
        return 2

    doc = json.loads(survey.read_text(encoding="utf-8"))
    dbs = doc.get("databases") or []
    if not dbs:
        log("调研 JSON 中没有 databases 段")
        return 2
    db = dbs[0]
    if args.database:
        db = dict(db)
        db["name"] = args.database

    man = build_manifest(db, samples_dir, args.cap)
    if args.database:
        man["database"] = args.database

    rc = self_check(man, samples_dir)
    if rc or args.self_check:
        return rc

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "00_create_database.sql": emit_create_database(man, args.keep_existing),
        "01_schemas.sql": emit_schemas(man),
        "02_tables.sql": emit_tables(man),
        "03_primary_keys.sql": emit_primary_keys(man),
        "04_post_load.sql": emit_post_load(man),
        "05_verify.sql": emit_verify(man),
        "ddl_report.md": emit_report(man, args.keep_existing),
    }
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")

    man["samples_dir"] = str(samples_dir)
    man["ddl_files"] = sorted(files)
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")

    st = man["stats"]
    log(f"输出目录：{out}")
    log(
        f"表 {st['tables']}（有数据 {st['tables_with_data']} / 空 {st['tables_empty']} / 截断 {st['tables_truncated']}） "
        f"外键 {len(man['foreign_keys'])} 目标行数 {st['target_rows']:,}"
    )
    for name in files:
        log(f"  - {name}  {(out / name).stat().st_size/1024:.1f} KB")
    log(f"  - manifest.json  {(out / 'manifest.json').stat().st_size/1024:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
