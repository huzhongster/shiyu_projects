#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把近期预警工单/报警/巡检/拧紧根因相关表从 MySQL dump 后同步到 GaussDB。

适用范围
--------
只处理最近一次数据库变更涉及的业务表（默认清单见 ``DEFAULT_TABLES``），
不是整库迁移。流程分两段，也可以一条命令完成：

1. **dump**：从 MySQL 归档库读取指定表的 ``SHOW CREATE TABLE`` 与数据，
   生成与 ``tools/migrate_to_gaussdb.py`` 兼容的产物目录：
   ``manifest.json`` + ``SHA256SUMS`` + ``<schema>/<table>.jsonl.gz`` + ``_schema.sql``；
2. **load**：把产物导入 GaussDB(M 兼容)：
   - 目标表不存在时按翻译后的 DDL 建表、补索引/注释；
   - 目标表已存在时按源表结构补齐**新增列**、**新增索引**，已存在列类型不一致只告警不改表；
   - 默认使用 ``INSERT ... ON DUPLICATE KEY UPDATE`` 幂等 upsert，支持重复执行；
   - ``--truncate`` 可改为先清空选中表再普通 INSERT；
   - 写入后按真实自增列重置 ``AUTO_INCREMENT`` 计数器；
   - ``--verify`` 按 manifest 行数核对目标 ``COUNT(*)``。

用法
----
::

    # 只看 MySQL 行数和计划（不写文件、不连 GaussDB、不询问目标密码）
    python tools/sync_recent_changes_to_gaussdb.py --dump-only --dry-run

    # MySQL 侧先打包，之后可把 dump 目录拷到 GaussDB 侧再 load
    python tools/sync_recent_changes_to_gaussdb.py --dump-only --dump-dir db_dump/recent_changes
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes --dry-run
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes

    # 一条命令 dump + load（默认）
    python tools/sync_recent_changes_to_gaussdb.py \
        --host 10.120.35.2 --port 8000 --user root --db jac_paint_agent

    # 只迁移指定表；GaussDB 目标已存在旧表时自动补列/补索引
    python tools/sync_recent_changes_to_gaussdb.py --tables jac_warning_ticket,jac_warning_action

    # 精确镜像（会清空选中表，慎用）
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes --truncate

注意事项
--------
* **目标库名默认是 ``jac_paint_agent``**（优先取 ``JAC_GAUSS_DB_NAME``），而不是旧
  ``migrate_to_gaussdb.py`` 的 ``jac_paint``；需要旧库时显式传 ``--db jac_paint``。
* 源 MySQL 连接配置复用 ``migrate_to_gaussdb.source_config("archive_mysql", ...)``，
  默认读 ``config/db_config.json``，可用 ``--src-host/--src-port/--src-user/--src-password`` 覆盖。
* 数据写入默认是 upsert，**不会删除**目标表中源库没有的行；需要完全一致快照请加
  ``--truncate``。执行前建议停止源库写入或至少避开业务写入窗口。
* DDL 翻译、值编码、主键分页、自增重置全部复用 ``migrate_to_gaussdb``，不重复维护规则。
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
for _p in (ROOT, TOOLS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from core import db_driver  # noqa: E402
import migrate_to_gaussdb as mtg  # noqa: E402
from db_schema import (  # noqa: E402
    SQL_DIR as SCHEMA_SQL_DIR,
    sanitize_ddl_for_gauss,
    split_sql as schema_split_sql,
)


SOURCE_KEY = "archive_mysql"
SOURCE_DB = "jac_paint_agent"
DEFAULT_TARGET_DB = "jac_paint_agent"
DEFAULT_TARGET_SCHEMA = "jac_paint_agent"
MANIFEST_FORMAT = mtg.DUMP_FORMAT

#: 近期变更涉及的归档表（按依赖顺序；写数据时按此顺序处理）。
DEFAULT_TABLES: tuple[str, ...] = (
    # 责任人/通知需要的用户信息
    "jac_user",
    # 巡检计划/批次/报警实例（涂装真实告警范围依赖 run_id 关联）
    "jac_inspect_task",
    "jac_inspect_run",
    "jac_alarm_event",
    # 派单目标与整改闭环校验依赖
    "jac_rectify_ticket",
    "jac_rectify_event",
    # 责任人规则与区域静默
    "jac_warning_owner_rule",
    "jac_area_silence",
    # PF-01 非生产窗口与生产日历手动覆盖
    "jac_equipment_nonprod_window",
    "jac_production_calendar_override",
    # 涂装预警工单/流水
    "jac_warning_ticket",
    "jac_warning_action",
    # 其他业务域预警工单/流水
    "jac_tightening_warning_ticket",
    "jac_tightening_warning_action",
    "jac_supplier_warning_ticket",
    "jac_supplier_warning_action",
    "jac_rectify_warning_ticket",
    "jac_rectify_warning_action",
    # 统一通知发件箱
    "jac_notify_outbox",
    # 拧紧异常/关联/根因分析缓存
    "jac_tightening_anomaly",
    "jac_tightening_correlation",
    "jac_tightening_rootcause_analysis",
)

_CREATE_COL_RE = re.compile(r"^`([^`]+)`\s+(.+)$")
_CREATE_INDEX_RE = re.compile(
    r"(?is)^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:`([^`]+)`|([A-Za-z0-9_]+))\s+ON\s+"
)


def _split_tables(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for token in str(raw or "").split(","):
        name = token.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def resolve_tables(raw: str = "") -> list[str]:
    """解析 ``--tables``；为空时使用默认清单（去重、保持顺序）。"""
    names = _split_tables(raw) if str(raw or "").strip() else list(DEFAULT_TABLES)
    if not names:
        raise SystemExit("--tables 不能为空")
    return names


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="近期预警/拧紧变更表 MySQL → GaussDB 同步（dump 后幂等导入）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("注意事项")[0],
    )
    m = p.add_argument_group("动作")
    m.add_argument("--dump-only", action="store_true", help="只从 MySQL 导出，不连 GaussDB")
    m.add_argument("--load-only", action="store_true", help="只把已有 dump 目录导入 GaussDB")
    m.add_argument("--dump-dir", default="", metavar="DIR",
                   help="dump 产物目录；未指定且执行 dump 时使用 db_dump/recent_changes_<时间戳>")
    m.add_argument("--dry-run", action="store_true",
                   help="只检查/打印计划，不写文件、不写 GaussDB、不询问目标密码")
    m.add_argument("--truncate", action="store_true",
                   help="写入前清空选中的目标表（目标表其他行会被删除）")
    m.add_argument("--verify", action="store_true",
                   help="写入后按 manifest 行数核对目标 COUNT(*)")

    g = p.add_argument_group("目标库（GaussDB）")
    g.add_argument("--host", default=mtg.DEFAULT_HOST)
    g.add_argument("--port", type=int, default=mtg.DEFAULT_PORT)
    g.add_argument("--user", default=mtg.DEFAULT_USER)
    g.add_argument("--password", default=os.environ.get("JAC_GAUSSDB_PASSWORD"))
    g.add_argument("--db", default="",
                   help="目标数据库名；默认 JAC_GAUSS_DB_NAME 或 jac_paint_agent")
    g.add_argument("--schema", default="",
                   help="归档表目标 schema；默认 JAC_ARCHIVE_DB_SCHEMA/JAC_DB_SCHEMA 或 jac_paint_agent")
    g.add_argument("--admin-db", default=mtg.DEFAULT_ADMIN_DB)
    g.add_argument("--timeout-ms", type=int,
                   default=int(os.environ.get("JAC_GAUSSDB_TIMEOUT_MS", "600000")))

    s = p.add_argument_group("源库（MySQL）")
    s.add_argument("--src-host", default="")
    s.add_argument("--src-port", type=int, default=0)
    s.add_argument("--src-user", default="")
    s.add_argument("--src-password", default=None)

    e = p.add_argument_group("执行选项")
    e.add_argument("--tables", default="",
                   help="逗号分隔表名；覆盖默认近期变更表清单")
    e.add_argument("--batch", type=int, default=1000, help="读写每批行数（默认 1000）")
    e.add_argument("--keep-going", action="store_true", help="单表失败继续处理其他表")
    e.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


# ===========================================================================
# 源表元数据与 dump
# ===========================================================================
def source_primary_keys(cols_meta: Sequence[dict[str, Any]]) -> list[str]:
    return [str(c["name"]) for c in cols_meta if str(c.get("col_key") or "") == "PRI"]


def source_single_int_pk(cols_meta: Sequence[dict[str, Any]]) -> list[str]:
    pks = [c for c in cols_meta if str(c.get("col_key") or "") == "PRI"]
    if len(pks) != 1:
        return []
    typ = str(pks[0].get("type") or "").lower()
    if not any(k in typ for k in ("int", "serial")):
        return []
    return [str(pks[0]["name"])]


def source_autoinc_columns(cur, dbname: str, table: str) -> list[str]:
    """真实自增列（MySQL ``EXTRA`` 里带 auto_increment 的列）。"""
    cur.execute(
        "SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND EXTRA LIKE %s "
        "ORDER BY ORDINAL_POSITION",
        (dbname, table, "%auto_increment%"),
    )
    return [str(r["name"]) for r in cur.fetchall() if r and r.get("name")]


def _iter_source_rows(cur, table: str, cols: Sequence[str], batch: int,
                      legacy_pk: list[str], primary_keys: Sequence[str]):
    """单整数主键用 keyset 分页，其他情况用主键列稳定排序的 LIMIT/OFFSET。"""
    if legacy_pk:
        yield from mtg.iter_source_rows(cur, SOURCE_DB, table, cols, batch, legacy_pk)
        return
    sel = ", ".join(f"`{c}`" for c in cols)
    order_cols = list(primary_keys) or list(cols[:1])
    order_sql = ", ".join(f"`{c}`" for c in order_cols)
    offset = 0
    while True:
        cur.execute(
            f"SELECT {sel} FROM `{table}` ORDER BY {order_sql} LIMIT %s OFFSET %s",
            (batch, offset),
        )
        rows = cur.fetchall()
        if not rows:
            return
        yield rows
        offset += len(rows)
        if len(rows) < batch:
            return


_STATIC_INDEX_RE = re.compile(
    r"(?is)^CREATE\s+(UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r"`?([A-Za-z0-9_]+)`?\s+ON\s+`?([A-Za-z0-9_]+)`?\s*\((.+)\)\s*$"
)
_STATIC_INDEX_CACHE: dict[str, list[tuple[str, bool, list[str]]]] = {}


def _static_table_indexes(table: str) -> list[tuple[str, bool, list[str]]]:
    """从 ``db_schema/sql/*.sql`` 取该表声明的最新索引。

    MySQL 旧库上已存在的表不会因为 ``CREATE TABLE IF NOT EXISTS`` 自动补新索引，
    ``ensure_columns`` 也只补列不补索引（例如 ``jac_notify_outbox`` 的
    ``idx_biz``/``idx_recipient``、``jac_rectify_ticket`` 的 ``idx_supplier``/
    ``idx_d8``）。这里把项目 DDL 真相源里的索引合并进 dump 清单，保证目标库补齐。
    """
    if table in _STATIC_INDEX_CACHE:
        return _STATIC_INDEX_CACHE[table]
    out: list[tuple[str, bool, list[str]]] = []
    seen: set[str] = set()
    try:
        for path in sorted(SCHEMA_SQL_DIR.glob("*.sql")):
            for stmt in schema_split_sql(path.read_text(encoding="utf-8")):
                m_tbl = re.search(
                    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_]+)`?",
                    stmt, re.I,
                )
                if not m_tbl or m_tbl.group(1) != table:
                    continue
                try:
                    _clean, extras = sanitize_ddl_for_gauss(stmt)
                except Exception:  # noqa: BLE001 - 静态 DDL 异常不影响主流程
                    continue
                for extra in extras:
                    m_idx = _STATIC_INDEX_RE.match(str(extra).strip())
                    if not m_idx:
                        continue
                    unique = bool(m_idx.group(1))
                    name = m_idx.group(2)
                    cols = [
                        c.strip().strip("`")
                        for c in m_idx.group(4).split(",")
                        if c.strip()
                    ]
                    if not name or not cols:
                        continue
                    key = name.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append((name, unique, cols))
    except Exception:  # noqa: BLE001
        out = []
    _STATIC_INDEX_CACHE[table] = out
    return out


def _index_footprint(stmt: str) -> tuple[bool, tuple[str, ...]] | None:
    """索引去重指纹：(是否唯一, 列名序列)。索引名漂移时按列集合识别同一索引。"""
    unique = bool(re.search(r"CREATE\s+UNIQUE\s+INDEX\b", stmt, re.I))
    m = re.search(r"\((.+)\)\s*$", stmt.strip())
    if not m:
        return None
    cols: list[str] = []
    for part in m.group(1).split(","):
        col = part.strip().strip("`").strip().lower()
        if col:
            cols.append(col)
    return (unique, tuple(cols)) if cols else None


def _merge_static_indexes(
    ddl: list[str], table: str, schema: str, columns: Sequence[str] | None = None,
) -> list[str]:
    parsed = parse_translated_schema(ddl)
    existing = {n.lower() for n in parsed["indexes"]}
    existing_footprints = {
        fp for stmt in parsed["indexes"].values()
        if (fp := _index_footprint(stmt)) is not None
    }
    allowed_cols = {str(c).lower() for c in (columns or [])}
    out = list(ddl)
    for raw_name, unique, cols in _static_table_indexes(table):
        if allowed_cols and any(c.lower() not in allowed_cols for c in cols):
            continue
        name = mtg.portable_index_name(table, raw_name)
        if name.lower() in existing:
            continue
        footprint = (bool(unique), tuple(c.lower() for c in cols))
        if footprint in existing_footprints:
            continue
        kind = "UNIQUE INDEX" if unique else "INDEX"
        col_sql = ", ".join(f"`{c}`" for c in cols)
        out.append(
            f"CREATE {kind} `{name}` ON `{schema}`.`{table}` ({col_sql})"
        )
        existing.add(name.lower())
        existing_footprints.add(footprint)
    return out


def _validate_source_tables(cur, dbname: str, tables: Sequence[str]) -> None:
    existing = set(mtg.list_source_tables(cur, dbname))
    missing = [t for t in tables if t not in existing]
    if missing:
        raise SystemExit(
            f"MySQL 源库 {dbname} 缺少表：{', '.join(missing)}。"
            "请确认源库已执行最新 db_schema/DDL，或通过 --tables 指定存在的表。"
        )


def dump_dry_run(args: argparse.Namespace) -> int:
    """只读 MySQL 统计行数，不写任何文件、不连 GaussDB。"""
    tables = resolve_tables(args.tables)
    cfg = mtg.source_config(SOURCE_KEY, args)
    conn = db_driver.connect(cfg, autocommit=True)
    total = 0
    try:
        cur = conn.cursor()
        _validate_source_tables(cur, cfg["database"], tables)
        print(f"源库：MySQL {cfg['host']}:{cfg['port']}/{cfg['database']}")
        for table in tables:
            cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            row = cur.fetchone() or {}
            n = int(next(iter(row.values()), 0) or 0)
            total += n
            print(f"  · {table}: {n} 行")
    finally:
        conn.close()
    print(f"[dry-run] 将导出 {len(tables)} 张表、{total} 行；未写文件，未连接目标库")
    return 0


def dump_to_dir(args: argparse.Namespace, tables: Sequence[str], dump_dir: Path) -> dict[str, Any]:
    """从 MySQL 导出选中表到目录（manifest/JSONL.gz/SHA256SUMS/_schema.sql）。"""
    compat = mtg.load_compat()
    cfg = mtg.source_config(SOURCE_KEY, args)
    out_dir = Path(dump_dir).expanduser()
    schema = str(args.schema or "").strip() or DEFAULT_TARGET_SCHEMA
    manifest: dict[str, Any] = {
        "format": MANIFEST_FORMAT,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "generator": "sync_recent_changes_to_gaussdb.py",
        "source": {
            "host": cfg["host"],
            "port": cfg["port"],
            "databases": {"archive": cfg["database"]},
        },
        "target": {
            "db": args.db,
            "schema": schema,
            "admin_db": args.admin_db,
        },
        "tables": [],
    }
    conn = db_driver.connect(cfg, autocommit=True)
    total_rows = 0
    try:
        cur = conn.cursor()
        _validate_source_tables(cur, cfg["database"], tables)
        print(f"源库：MySQL {cfg['host']}:{cfg['port']}/{cfg['database']}")
        print(f"目标：GaussDB {args.host}:{args.port}/{args.db} · schema={schema}")
        sdir = out_dir / schema
        sdir.mkdir(parents=True, exist_ok=True)
        ddl_all: list[str] = [
            f"-- schema: {schema}（源库 {cfg['database']}）",
            f"CREATE SCHEMA IF NOT EXISTS `{schema}`;",
        ]

        for table in tables:
            cols_meta = mtg.source_columns(cur, cfg["database"], table)
            cols = [str(c["name"]) for c in cols_meta]
            if not cols:
                raise RuntimeError(f"源表 {cfg['database']}.{table} 没有列")
            create_sql = mtg.source_create_table(cur, cfg["database"], table)
            ddl = [mtg.build_table_ddl(compat, create_sql, schema)]
            ddl += mtg.build_index_ddl(compat, create_sql, schema, table)
            ddl += mtg.build_comment_ddl(
                schema, table, mtg.source_table_comment(cur, cfg["database"], table), cols_meta,
            )
            ddl = _merge_static_indexes(ddl, table, schema, cols)

            primary_keys = source_primary_keys(cols_meta)
            legacy_pk = source_single_int_pk(cols_meta)
            autoinc = source_autoinc_columns(cur, cfg["database"], table)
            rel = f"{schema}/{table}.jsonl.gz"
            path = out_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = 0
            with gzip.open(path, "wt", encoding="utf-8") as fh:
                for batch in _iter_source_rows(
                    cur, table, cols, args.batch, legacy_pk, primary_keys,
                ):
                    for r in batch:
                        fh.write(json.dumps(
                            [mtg._encode_value(r[c]) for c in cols],
                            ensure_ascii=False, separators=(",", ":"),
                        ))
                        fh.write("\n")
                    rows += len(batch)
                    if args.verbose:
                        print(f"    … {table} {rows}", flush=True)

            total_rows += rows
            manifest["tables"].append({
                "schema": schema,
                "table": table,
                "source_db": cfg["database"],
                "columns": cols,
                "types": [str(c.get("type") or "") for c in cols_meta],
                "pk": legacy_pk,
                "primary_keys": primary_keys,
                "autoinc": autoinc,
                "rows": rows,
                "file": rel,
                "bytes": path.stat().st_size,
                "ddl": ddl,
            })
            ddl_all += [s.rstrip(";") + ";" for s in ddl]
            print(f"  ✓ {schema}.{table}: {rows} 行 → {rel}")

        (sdir / "_schema.sql").write_text("\n\n".join(ddl_all) + "\n", encoding="utf-8")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / mtg.MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        mtg.write_checksums(out_dir, manifest)
    finally:
        conn.close()

    size = sum(int(t.get("bytes") or 0) for t in manifest["tables"])
    print(
        f"\n导出完成：{len(manifest['tables'])} 张表，{total_rows} 行，"
        f"压缩后 {size / 1048576:.2f} MB\n  目录：{out_dir.resolve()}"
    )
    return manifest


def load_manifest_dir(dump_dir: Path) -> dict[str, Any]:
    path = Path(dump_dir).expanduser() / mtg.MANIFEST_NAME
    if not path.is_file():
        raise SystemExit(f"{path} 不存在 —— 这不是 dump 产物目录")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if int(manifest.get("format") or 0) != MANIFEST_FORMAT:
        raise SystemExit(
            f"产物格式版本 {manifest.get('format')} 与本工具（{MANIFEST_FORMAT}）不一致，"
            "请用同一版工具重新导出"
        )
    mtg.verify_checksums(Path(dump_dir).expanduser())
    return manifest


def _select_manifest_tables(
    manifest: dict[str, Any], raw_tables: str = "",
) -> list[dict[str, Any]]:
    entries = list(manifest.get("tables") or [])
    by_name = {str(t.get("table")): t for t in entries}
    if str(raw_tables or "").strip():
        requested = _split_tables(raw_tables)
        missing = [t for t in requested if t not in by_name]
        if missing:
            raise SystemExit(
                f"--tables 中有不在 dump 清单里的表：{', '.join(missing)}"
            )
        return [by_name[t] for t in requested]
    return entries


# ===========================================================================
# GaussDB schema 补齐
# ===========================================================================
def parse_translated_schema(ddl: Sequence[str]) -> dict[str, Any]:
    """解析迁移工具的翻译后 DDL，得到列定义/索引/注释语句。"""
    create_sql = ""
    for raw in ddl:
        stmt = str(raw or "").strip()
        if re.match(r"(?is)^CREATE\s+TABLE\b", stmt):
            create_sql = stmt.rstrip(";").strip()
            break

    column_defs: dict[str, str] = {}
    if create_sql:
        start = create_sql.find("(")
        end = create_sql.rfind(")")
        body = create_sql[start + 1:end] if start >= 0 and end > start else ""
        for raw_line in body.splitlines():
            line = raw_line.strip().rstrip(",").strip()
            if not line:
                continue
            m = _CREATE_COL_RE.match(line)
            if m:
                column_defs[m.group(1)] = m.group(2).strip()

    indexes: dict[str, str] = {}
    comments: list[str] = []
    column_comments: dict[str, str] = {}
    table_comment: str | None = None
    for raw in ddl:
        stmt = str(raw or "").strip().rstrip(";").strip()
        if not stmt:
            continue
        upper = stmt.upper()
        if upper.startswith("CREATE TABLE"):
            continue
        m_idx = _CREATE_INDEX_RE.match(stmt)
        if m_idx:
            idx_name = m_idx.group(1) or m_idx.group(2)
            if idx_name:
                indexes[str(idx_name)] = stmt
            continue
        if upper.startswith("COMMENT ON TABLE"):
            table_comment = stmt
            comments.append(stmt)
            continue
        if upper.startswith("COMMENT ON COLUMN"):
            ids = re.findall(r"`([^`]+)`", stmt)
            if ids:
                column_comments[ids[-1]] = stmt
            comments.append(stmt)
            continue
        comments.append(stmt)
    return {
        "create_sql": create_sql,
        "column_defs": column_defs,
        "indexes": indexes,
        "comments": comments,
        "column_comments": column_comments,
        "table_comment": table_comment,
    }


def _decl_type_family(text: str) -> str:
    """把列定义/目标 column type 归一成类型族，用于保守的类型差异提示。"""
    t = re.sub(r"\([^)]*\)", " ", str(text or "").lower())
    t = " ".join(t.split())
    t = re.split(
        r"\b(?:not|null|default|auto_increment|primary|unique|comment|"
        r"character\s+set|collate|generated|on\s+update)\b",
        t,
        maxsplit=1,
    )[0].strip()
    aliases = {
        "character varying": "varchar",
        "varchar": "varchar",
        "nvarchar": "varchar",
        "char": "char",
        "character": "char",
        "integer": "integer",
        "int": "integer",
        "bigint": "bigint",
        "smallint": "smallint",
        "tinyint": "smallint",
        "numeric": "numeric",
        "decimal": "numeric",
        "double": "double precision",
        "double precision": "double precision",
        "real": "double precision",
        "float": "double precision",
        "datetime": "timestamp",
        "timestamp": "timestamp",
        "timestamp without time zone": "timestamp",
        "timestamp with time zone": "timestamptz",
        "text": "text",
        "mediumtext": "text",
        "longtext": "text",
        "tinytext": "text",
        "json": "json",
        "date": "date",
        "time": "time",
        "boolean": "boolean",
        "bit": "boolean",
    }
    return aliases.get(t, t)


def plan_schema_patch(
    entry: dict[str, Any],
    target_cols: dict[str, dict[str, Any]],
    target_indexes: set[str],
) -> dict[str, Any]:
    """计算已有目标表的补列/补索引/类型差异（纯函数，便于单测）。"""
    parsed = parse_translated_schema(entry.get("ddl") or [])
    source_cols = [str(c) for c in (entry.get("columns") or [])]
    missing_columns: list[dict[str, Any]] = []
    for col in source_cols:
        if col in target_cols:
            continue
        missing_columns.append({
            "name": col,
            "definition": parsed["column_defs"].get(col),
            "comment": parsed["column_comments"].get(col),
        })
    missing_indexes = [
        {"name": name, "sql": sql}
        for name, sql in parsed["indexes"].items()
        if name not in target_indexes
    ]
    type_warnings: list[dict[str, str]] = []
    for col in source_cols:
        row = target_cols.get(col)
        if not row:
            continue
        definition = parsed["column_defs"].get(col)
        if not definition:
            continue
        src_type = _decl_type_family(definition)
        tgt_type = _decl_type_family(str(row.get("type") or ""))
        if src_type and tgt_type and src_type != tgt_type:
            type_warnings.append({
                "name": col,
                "source": src_type,
                "target": tgt_type,
                "target_raw": str(row.get("type") or ""),
            })
    return {
        "parsed": parsed,
        "missing_columns": missing_columns,
        "missing_indexes": missing_indexes,
        "type_warnings": type_warnings,
    }


def _target_columns(cur, schema: str, table: str) -> dict[str, dict[str, Any]]:
    cur.execute(db_driver.sql_columns(db_driver.GAUSS), (schema, table))
    return {
        str(r.get("name")): dict(r)
        for r in cur.fetchall()
        if r and r.get("name")
    }


def _is_already_exists(exc: Exception) -> bool:
    msg = str(exc).lower()
    if "already exists" in msg or "duplicate" in msg:
        return True
    try:
        return bool(db_driver.is_duplicate_key(exc))
    except Exception:  # noqa: BLE001
        return False


def apply_schema_patch(
    cur, schema: str, table: str, entry: dict[str, Any], *,
    verbose: bool = False,
) -> dict[str, Any]:
    """让目标表结构跟上源表：缺表建表，旧表补缺列/缺索引/注释。"""
    parsed = parse_translated_schema(entry.get("ddl") or [])
    exists = mtg.target_table_exists(cur, schema, table)
    result: dict[str, Any] = {
        "created": False,
        "added_columns": [],
        "added_indexes": [],
        "type_warnings": [],
        "warnings": [],
    }
    if not exists:
        create_sql = parsed["create_sql"]
        if not create_sql:
            raise RuntimeError(f"{schema}.{table} 缺少翻译后的 CREATE TABLE DDL")
        cur.execute(create_sql)
        result["created"] = True
        for raw in (entry.get("ddl") or []):
            stmt = str(raw or "").strip()
            if not stmt or re.match(r"(?is)^CREATE\s+TABLE\b", stmt):
                continue
            try:
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001 - 索引/注释失败只告警
                if _is_already_exists(exc):
                    continue
                result["warnings"].append(f"{stmt}: {exc}")
                print(f"    ! 目标对象创建告警 {schema}.{table}: {exc}")
        print(f"  + 建表 {schema}.{table}")
        return result

    target_cols = _target_columns(cur, schema, table)
    target_indexes = mtg.target_index_names(cur, schema, table)
    plan = plan_schema_patch(entry, target_cols, target_indexes)
    result["type_warnings"] = plan["type_warnings"]
    for warn in plan["type_warnings"]:
        print(
            f"    ! 已存在列类型差异（不自动改列）{schema}.{table}.{warn['name']}: "
            f"源={warn['source']} 目标={warn['target_raw']}"
        )

    for item in plan["missing_columns"]:
        col = item["name"]
        definition = item.get("definition")
        if not definition:
            result["warnings"].append(f"缺少列定义，跳过 {schema}.{table}.{col}")
            print(f"    ! 无法从 DDL 解析列定义，跳过补列 {schema}.{table}.{col}")
            continue
        try:
            cur.execute(
                f"ALTER TABLE `{schema}`.`{table}` "
                f"ADD COLUMN `{col}` {definition}"
            )
            comment = item.get("comment")
            if comment:
                try:
                    cur.execute(comment)
                except Exception as exc:  # noqa: BLE001 - 注释失败不影响列
                    result["warnings"].append(f"{comment}: {exc}")
            result["added_columns"].append(col)
            print(f"    + 补列 {schema}.{table}.{col}")
        except Exception as exc:  # noqa: BLE001
            if _is_already_exists(exc):
                continue
            result["warnings"].append(f"补列失败 {col}: {exc}")
            print(f"    ! 补列失败 {schema}.{table}.{col}: {exc}")

    for item in plan["missing_indexes"]:
        try:
            cur.execute(item["sql"])
            result["added_indexes"].append(item["name"])
            print(f"    + 补索引 {schema}.{table}.{item['name']}")
        except Exception as exc:  # noqa: BLE001
            if _is_already_exists(exc):
                continue
            result["warnings"].append(f"补索引失败 {item['name']}: {exc}")
            print(f"    ! 补索引失败 {schema}.{table}.{item['name']}: {exc}")

    # 注释语句幂等：更新已有表/新列的表注释与列注释
    for stmt in parsed["comments"]:
        try:
            cur.execute(stmt)
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"    ! 注释更新跳过 {schema}.{table}: {exc}")
    return result


# ===========================================================================
# 数据写入与校验
# ===========================================================================
def build_upsert_sql(
    schema: str, table: str, columns: Sequence[str], key_columns: Sequence[str],
) -> str:
    ph = db_driver.PLACEHOLDER
    col_sql = ", ".join(f"`{c}`" for c in columns)
    values_sql = ", ".join([ph] * len(columns))
    base = f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES ({values_sql})"
    key_set = {str(c).lower() for c in key_columns}
    updates = [c for c in columns if str(c).lower() not in key_set]
    if not updates:
        return base
    update_sql = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in updates)
    return f"{base} ON DUPLICATE KEY UPDATE {update_sql}"


def write_manifest_rows(
    t_cur,
    dump_dir: Path,
    entry: dict[str, Any],
    batch: int,
    *,
    upsert: bool = True,
    verbose: bool = False,
) -> int:
    """把单表 gzip JSONL 写入目标表；默认执行 M 兼容 upsert。"""
    schema = str(entry["schema"])
    table = str(entry["table"])
    cols = [str(c) for c in entry["columns"]]
    key_cols = entry.get("primary_keys") or entry.get("pk") or []
    if upsert:
        sql = build_upsert_sql(schema, table, cols, key_cols)
    else:
        ph = db_driver.PLACEHOLDER
        col_sql = ", ".join(f"`{c}`" for c in cols)
        values_sql = ", ".join([ph] * len(cols))
        sql = f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES ({values_sql})"

    path = Path(dump_dir).expanduser() / str(entry["file"])
    written = 0
    buf: list[tuple[Any, ...]] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if len(row) != len(cols):
                raise RuntimeError(
                    f"{path.name} 第 {line_no} 行列数 {len(row)} 与清单列数 {len(cols)} 不一致"
                )
            buf.append(tuple(mtg._decode_value(v) for v in row))
            if len(buf) >= batch:
                t_cur.executemany(sql, buf)
                written += len(buf)
                buf.clear()
                if verbose:
                    print(f"    … {table} {written}", flush=True)
    if buf:
        t_cur.executemany(sql, buf)
        written += len(buf)
    expected = int(entry.get("rows") or 0)
    if written != expected:
        raise RuntimeError(
            f"{schema}.{table} 实际读取 {written} 行，与清单 rows={expected} 不一致"
        )
    return written


def _target_connect_tx(args: argparse.Namespace, schema: str):
    """目标写连接：关 autocommit，便于按表提交/回滚。"""
    cfg = mtg.target_config(args, args.db)
    cfg["schema"] = schema
    cfg["search_path"] = f"{schema},public"
    return db_driver.connect(cfg, autocommit=False)


def _ensure_target_schema(args: argparse.Namespace, schemas: Sequence[str]) -> None:
    admin = mtg.connect_target(args, database=args.admin_db)
    try:
        mtg.ensure_database(admin, args.db, args)
    finally:
        admin.close()
    conn = mtg.connect_target(args, database=args.db)
    try:
        cur = conn.cursor()
        for schema in schemas:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS `{schema}`")
            print(f"  schema 就绪：{schema}")
    finally:
        conn.close()


def _reset_autoinc(cur, schema: str, table: str, autoinc: Sequence[str]) -> int:
    ok_count = 0
    for col in autoinc:
        cur.execute(f"SELECT COALESCE(MAX(`{col}`), 0) AS m FROM `{schema}`.`{table}`")
        row = cur.fetchone() or {}
        nxt = int(next(iter(row.values()), 0) or 0) + 1
        ok, detail = mtg.reset_autoinc_column(cur, schema, table, col, nxt)
        if ok:
            ok_count += 1
            print(f"    · 自增 {schema}.{table}.{col} → {nxt}（{detail}）")
        else:
            print(f"    ! 自增重置失败 {schema}.{table}.{col}: {detail}")
    return ok_count


def _verify_counts(cur, tables: Sequence[dict[str, Any]]) -> list[str]:
    mismatches: list[str] = []
    for entry in tables:
        schema = str(entry["schema"])
        table = str(entry["table"])
        cur.execute(f"SELECT COUNT(*) AS n FROM `{schema}`.`{table}`")
        row = cur.fetchone() or {}
        actual = int(next(iter(row.values()), 0) or 0)
        expected = int(entry.get("rows") or 0)
        if actual != expected:
            mismatches.append(f"{schema}.{table}: 期望 {expected} / 实际 {actual}")
            print(f"  ✗ 行数不一致 {schema}.{table}: 清单 {expected}，目标 {actual}")
        else:
            print(f"  ✓ 行数一致 {schema}.{table}: {actual}")
    return mismatches


def load_dump_to_target(
    args: argparse.Namespace,
    manifest: dict[str, Any],
    dump_dir: Path,
    tables: Sequence[dict[str, Any]],
) -> int:
    """补齐目标 schema/列/索引后写入数据、重置自增、可选核验。"""
    if not tables:
        print("没有可导入的表")
        return 0
    by_schema: dict[str, list[dict[str, Any]]] = {}
    for entry in tables:
        by_schema.setdefault(str(entry["schema"]), []).append(entry)

    _ensure_target_schema(args, sorted(by_schema))
    failed: list[str] = []
    created = added_cols = added_idx = written_total = 0

    for schema in sorted(by_schema):
        entries = by_schema[schema]
        print(f"\n=== import schema: {schema} ===")

        # 1) schema/列/索引补齐：autocommit 连接，单条 DDL 失败不影响后续对象
        schema_conn = mtg.connect_target(args, schema=schema)
        try:
            cur = schema_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                try:
                    info = apply_schema_patch(
                        cur, schema, table, entry, verbose=args.verbose,
                    )
                    created += 1 if info.get("created") else 0
                    added_cols += len(info.get("added_columns") or [])
                    added_idx += len(info.get("added_indexes") or [])
                except Exception as exc:  # noqa: BLE001
                    info = db_driver.error_info(exc)
                    failed.append(f"{schema}.{table}:schema")
                    print(
                        f"  ✗ 结构补齐失败 {schema}.{table}: "
                        f"{info.get('code')} {info.get('message')}"
                    )
                    if not args.keep_going:
                        return 1
        finally:
            schema_conn.close()

        # 2) 数据写入：每张表独立事务，失败回滚该表
        data_conn = _target_connect_tx(args, schema)
        table_failed: set[str] = set()
        try:
            cur = data_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                if f"{schema}.{table}:schema" in failed:
                    table_failed.add(table)
                    continue
                try:
                    if args.truncate:
                        cur.execute(f"TRUNCATE TABLE `{schema}`.`{table}`")
                    n = write_manifest_rows(
                        cur, dump_dir, entry, args.batch,
                        upsert=not args.truncate, verbose=args.verbose,
                    )
                    data_conn.commit()
                    written_total += n
                    print(f"  ✓ {schema}.{table}: {n} 行"
                          + ("（truncate + insert）" if args.truncate else "（upsert）"))
                except Exception as exc:  # noqa: BLE001
                    data_conn.rollback()
                    table_failed.add(table)
                    failed.append(f"{schema}.{table}:data")
                    info = db_driver.error_info(exc)
                    print(
                        f"  ✗ 写入失败 {schema}.{table}: "
                        f"{info.get('code')} {info.get('message')}"
                    )
                    if not args.keep_going:
                        return 1
        finally:
            data_conn.close()

        # 3) 自增重置：必须在 autocommit 连接上做（旧版策略会尝试失败的兜底语句）
        reset_conn = mtg.connect_target(args, schema=schema)
        try:
            cur = reset_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                if table in table_failed:
                    continue
                autoinc = entry.get("autoinc") or []
                if autoinc:
                    _reset_autoinc(cur, schema, table, autoinc)
            if args.verify:
                verify_conn = cur
                mismatches = _verify_counts(
                    verify_conn, [e for e in entries if str(e["table"]) not in table_failed],
                )
                if mismatches:
                    failed.extend(mismatches)
        finally:
            reset_conn.close()

    print(
        f"\n同步完成：新建 {created} 张，补列 {added_cols} 个，补索引 {added_idx} 个，"
        f"写入 {written_total} 行"
    )
    if failed:
        print("失败/不一致项：" + ", ".join(failed))
        return 1
    if args.verify:
        print("行数核对全部通过")
    return 0


# ===========================================================================
# CLI 入口
# ===========================================================================
def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.dump_only and args.load_only:
        print("--dump-only 和 --load-only 只能二选一")
        return 2
    if int(args.batch) <= 0:
        print("--batch 必须大于 0")
        return 2

    do_dump = bool(args.dump_only) or not args.load_only
    do_load = bool(args.load_only) or not args.dump_only

    args.db_explicit = bool(args.db)
    args.db = (
        args.db
        or os.environ.get("JAC_GAUSS_DB_NAME")
        or DEFAULT_TARGET_DB
    )
    env_schema = (
        os.environ.get("JAC_ARCHIVE_DB_SCHEMA")
        or os.environ.get("JAC_DB_SCHEMA")
        or ""
    )
    args.schema_explicit = bool(args.schema or env_schema)
    args.schema = str(args.schema or env_schema or DEFAULT_TARGET_SCHEMA).strip()
    if not args.schema:
        args.schema = DEFAULT_TARGET_SCHEMA

    if not args.dump_dir:
        if args.load_only:
            print("--load-only 必须指定 --dump-dir")
            return 2
        args.dump_dir = str(
            ROOT / "db_dump" / f"recent_changes_{datetime.now():%Y%m%d_%H%M%S}"
        )
    dump_dir = Path(args.dump_dir).expanduser()

    if args.dry_run:
        if do_dump:
            rc = dump_dry_run(args)
            if rc != 0:
                return rc
        if do_load:
            if args.load_only:
                manifest = load_manifest_dir(dump_dir)
                tables = _select_manifest_tables(manifest, args.tables)
                schemas = {str(t["schema"]) for t in tables}
                if args.schema_explicit and schemas != {args.schema}:
                    raise SystemExit(
                        f"manifest schema={sorted(schemas)} 与 --schema={args.schema} 不一致"
                    )
                print(
                    f"\n[dry-run] 将导入 {len(tables)} 张表、"
                    f"{sum(int(t.get('rows') or 0) for t in tables)} 行；"
                    f"目标 {args.db} schema={','.join(sorted(schemas))}"
                )
                for entry in tables:
                    exists = (dump_dir / str(entry["file"])).is_file()
                    print(
                        f"  {'✓' if exists else '✗'} {entry['schema']}.{entry['table']}: "
                        f"{entry.get('rows', 0)} 行"
                    )
            print("[dry-run] 未连接目标 GaussDB，未写入任何数据")
        return 0

    manifest: dict[str, Any] | None = None
    if do_dump:
        tables = resolve_tables(args.tables)
        manifest = dump_to_dir(args, tables, dump_dir)

    if do_load:
        if manifest is None:
            manifest = load_manifest_dir(dump_dir)
        tables = _select_manifest_tables(manifest, args.tables)
        if not tables:
            print("dump 清单里没有表可导入")
            return 1
        schemas = {str(t["schema"]) for t in tables}
        # 若是本次新 dump，schema 已按 args.schema 写入；load-only 时校验显式冲突
        if args.load_only and len(schemas) == 1 and args.schema_explicit:
            only_schema = next(iter(schemas))
            if only_schema != args.schema:
                raise SystemExit(
                    f"dump 清单 schema={only_schema} 与目标 --schema={args.schema} 不一致"
                )
        return load_dump_to_target(args, manifest, dump_dir, tables)

    return 0


if __name__ == "__main__":
    sys.exit(main())
