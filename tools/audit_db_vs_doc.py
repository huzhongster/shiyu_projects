#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""比对**线上 SQL Server 实际结构**与 ``docs/HSMES_FengMei_SH_MP表结构信息.html``
字典定义是否一致。

比对维度：

* 表：文档有 / 库里无，库里多出来的表；
* 字段：同表内多列、少列；
* 类型：``类型(长度)`` / ``类型(精度,小数位)``，含 ``MAX``；
* 允许空、主键、自增；
* 默认值、字段顺序（仅提示，不计入问题数）。

用法::

    python tools/audit_db_vs_doc.py              # 人读报告
    python tools/audit_db_vs_doc.py --json       # 机器可读
    python tools/audit_db_vs_doc.py --table Pack_GlueData
    python tools/audit_db_vs_doc.py --quiet      # 只打结论行

退出码：0 一致（无硬差异），1 存在差异，2 环境不可用。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HTML = ROOT / "docs" / "HSMES_FengMei_SH_MP表结构信息.html"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills" / "_shared"))

# 默认值表达式对只读登录不可见时用的占位符（表示“有默认约束”）
DEFAULT_PLACEHOLDER = "<default>"

STRING_TYPES = {"varchar", "nvarchar", "char", "nchar"}
BINARY_TYPES = {"binary", "varbinary"}
DECIMAL_TYPES = {"decimal", "numeric"}
PRECISION_TYPES = {"datetime2", "datetimeoffset", "time"}


# --------------------------------------------------------------------------- #
# 文档侧（复用建库时用的 HTML 解析器，保证口径同源）
# --------------------------------------------------------------------------- #
@dataclass
class DocColumn:
    ordinal: int
    name: str
    sql_type: str
    length: Optional[int]
    scale: Optional[int]
    nullable: bool
    primary_key: bool
    identity: bool
    default: str
    description: str

    @property
    def canonical(self) -> str:
        return canonical_type(
            self.sql_type, self.length, self.scale, for_doc=True
        )


@dataclass
class DbColumn:
    ordinal: int
    name: str
    sql_type: str
    char_len: Optional[int]
    precision: Optional[int]
    scale: Optional[int]
    dt_precision: Optional[int]
    nullable: bool
    primary_key: bool
    identity: bool
    default: str

    @property
    def canonical(self) -> str:
        if self.sql_type in STRING_TYPES or self.sql_type in BINARY_TYPES:
            length = self.char_len
        elif self.sql_type in DECIMAL_TYPES:
            length = self.precision
        elif self.sql_type in PRECISION_TYPES:
            length = self.dt_precision
        else:
            length = None
        return canonical_type(
            self.sql_type, length, self.scale, for_doc=False
        )


def canonical_type(
    sql_type: str,
    length: Optional[int],
    scale: Optional[int],
    *,
    for_doc: bool,
) -> str:
    """把两侧的类型写法归一到 ``type(...)`` 便于逐字比对。"""
    t = (sql_type or "").strip().lower()
    if t in STRING_TYPES or t in BINARY_TYPES:
        if length in (None, 0):
            return t
        return f"{t}({'MAX' if int(length) == -1 else int(length)})"
    if t in DECIMAL_TYPES:
        precision = int(length) if length else 18
        return f"{t}({precision},{int(scale or 0)})"
    if t in PRECISION_TYPES:
        precision = 7 if length is None else int(length)
        return f"{t}({precision})"
    if t == "float":
        # 文档里 float 的“长度”是字节宽度（4/8 / 53），不是类型的一部分
        return "float"
    return t


def load_doc(path: Path) -> dict[str, dict[str, DocColumn]]:
    return load_doc_meta(path)[0]


def load_doc_meta(
    path: Path,
) -> tuple[dict[str, dict[str, DocColumn]], dict[str, str]]:
    """返回 ``(表名 -> 列, 表名 -> 表注释)``。"""
    from tools.sqlserver_mirror import parse_dictionary

    tables: dict[str, dict[str, DocColumn]] = {}
    comments: dict[str, str] = {}
    for table in parse_dictionary(path):
        columns: dict[str, DocColumn] = {}
        for column in table.columns:
            columns[column.name.casefold()] = DocColumn(
                ordinal=column.ordinal,
                name=column.name,
                sql_type=column.sql_type,
                length=column.length,
                scale=column.scale,
                nullable=column.nullable,
                primary_key=column.primary_key,
                identity=column.identity,
                default=column.default,
                description=column.description,
            )
        tables[table.name] = columns
        comments[table.name] = table.description
    return tables, comments


# --------------------------------------------------------------------------- #
# 数据库侧
# --------------------------------------------------------------------------- #
COLUMN_SQL = """
SELECT c.TABLE_NAME,
       c.COLUMN_NAME,
       c.ORDINAL_POSITION,
       c.DATA_TYPE,
       c.CHARACTER_MAXIMUM_LENGTH,
       c.NUMERIC_PRECISION,
       c.NUMERIC_SCALE,
       c.DATETIME_PRECISION,
       c.IS_NULLABLE,
       c.COLUMN_DEFAULT,
       sc.is_identity
  FROM INFORMATION_SCHEMA.COLUMNS c
  JOIN sys.tables t
    ON t.name = c.TABLE_NAME
   AND t.schema_id = SCHEMA_ID(c.TABLE_SCHEMA)
  JOIN sys.columns sc
    ON sc.object_id = t.object_id
   AND sc.name = c.COLUMN_NAME
 WHERE c.TABLE_SCHEMA = 'dbo'
 ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION
"""

PRIMARY_KEY_SQL = """
SELECT kcu.TABLE_NAME, kcu.COLUMN_NAME
  FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
  JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
    ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
   AND kcu.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA
 WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
   AND tc.TABLE_SCHEMA = 'dbo'
"""

TABLE_SQL = """
SELECT TABLE_NAME
  FROM INFORMATION_SCHEMA.TABLES
 WHERE TABLE_TYPE = 'BASE TABLE' AND TABLE_SCHEMA = 'dbo'
 ORDER BY TABLE_NAME
"""

# ``definition`` 对没有 VIEW DEFINITION 的只读登录返回 NULL，
# 但约束是否存在仍然可见 —— 所以只比对“有没有默认值”。
DEFAULT_SQL = """
SELECT OBJECT_NAME(dc.parent_object_id) AS TABLE_NAME,
       COL_NAME(dc.parent_object_id, dc.parent_column_id) AS COLUMN_NAME,
       dc.definition
  FROM sys.default_constraints dc
"""

# 表 / 字段注释（扩展属性）。minor_id = 0 表示表级。
DESCRIPTION_SQL = """
SELECT OBJECT_NAME(ep.major_id) AS TABLE_NAME,
       ISNULL(COL_NAME(ep.major_id, ep.minor_id), N'') AS COLUMN_NAME,
       ep.minor_id,
       ep.value
  FROM sys.extended_properties ep
  JOIN sys.tables t ON t.object_id = ep.major_id
 WHERE ep.name = 'MS_Description'
   AND ep.class = 1
"""


def _fetch_all(cursor, sql: str) -> list[tuple[Any, ...]]:
    cursor.execute(sql)
    return list(cursor.fetchall())


def load_db() -> dict[str, dict[str, DbColumn]]:
    import dbkit

    if not dbkit.has_db():
        raise RuntimeError("数据库未配置：" + (dbkit.reason_unavailable() or "未知"))

    with dbkit.connect() as (conn, _driver):
        cursor = conn.cursor()
        rows = _fetch_all(cursor, COLUMN_SQL)
        keys = {(str(r[0]), str(r[1]).casefold()) for r in _fetch_all(cursor, PRIMARY_KEY_SQL)}
        existing = {str(r[0]) for r in _fetch_all(cursor, TABLE_SQL)}
        defaults = {
            (str(r[0]), str(r[1]).casefold()): ("" if r[2] is None else str(r[2]))
            for r in _fetch_all(cursor, DEFAULT_SQL)
        }

    tables: dict[str, dict[str, DbColumn]] = {name: {} for name in existing}
    for row in rows:
        (
            table,
            column,
            ordinal,
            data_type,
            char_len,
            precision_,
            scale,
            dt_precision,
            is_nullable,
            column_default,
            is_identity,
        ) = row
        table = str(table)
        key = (table, str(column).casefold())
        default_text = "" if column_default is None else str(column_default)
        if not default_text and key in defaults:
            # 只读登录看不到表达式，用占位符表示“存在默认约束”
            default_text = DEFAULT_PLACEHOLDER
        tables.setdefault(table, {})[str(column).casefold()] = DbColumn(
            ordinal=int(ordinal),
            name=str(column),
            sql_type=str(data_type).lower(),
            char_len=None if char_len is None else int(char_len),
            precision=None if precision_ is None else int(precision_),
            scale=None if scale is None else int(scale),
            dt_precision=None if dt_precision is None else int(dt_precision),
            nullable=str(is_nullable).upper() == "YES",
            primary_key=key in keys,
            identity=bool(is_identity) if is_identity is not None else False,
            default=default_text,
        )
    return tables


def _as_text(value: Any) -> str:
    """``sys.extended_properties.value`` 可能是 str 或 UTF-8 字节。"""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        for encoding in ("utf-8", "utf-16-le"):
            try:
                return bytes(value).decode(encoding)
            except UnicodeDecodeError:
                continue
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def load_db_descriptions() -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """返回 ``(表注释, 列注释)``，列注释按 ``表 -> {列小写: 文本}`` 组织。"""
    import dbkit

    with dbkit.connect() as (conn, _driver):
        rows = _fetch_all(conn.cursor(), DESCRIPTION_SQL)

    table_desc: dict[str, str] = {}
    column_desc: dict[str, dict[str, str]] = {}
    for table, column, minor_id, value in rows:
        table = str(table)
        text = _as_text(value)
        if int(minor_id or 0) == 0:
            table_desc[table] = text
        else:
            column_desc.setdefault(table, {})[str(column).casefold()] = text
    return table_desc, column_desc


# --------------------------------------------------------------------------- #
# 比对
# --------------------------------------------------------------------------- #
def normalize_default(text: str) -> str:
    """``((getdate()))`` / ``(N'')`` → 可比对的裸表达式。"""
    value = (text or "").strip()
    while len(value) > 1 and value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    value = re.sub(r"^N'", "'", value, flags=re.IGNORECASE)
    return value.casefold()


@dataclass
class TableDiff:
    table: str
    missing_columns: list[str] = field(default_factory=list)  # 文档有、库里无
    extra_columns: list[str] = field(default_factory=list)  # 库里有、文档无
    type_mismatch: list[tuple[str, str, str]] = field(default_factory=list)
    nullable_mismatch: list[tuple[str, bool, bool]] = field(default_factory=list)
    pk_mismatch: list[tuple[str, bool, bool]] = field(default_factory=list)
    identity_mismatch: list[tuple[str, bool, bool]] = field(default_factory=list)
    default_hint: list[tuple[str, str, str]] = field(default_factory=list)
    default_presence: list[tuple[str, bool, bool]] = field(default_factory=list)
    order_hint: list[str] = field(default_factory=list)

    @property
    def problems(self) -> int:
        return (
            len(self.missing_columns)
            + len(self.extra_columns)
            + len(self.type_mismatch)
            + len(self.nullable_mismatch)
            + len(self.pk_mismatch)
            + len(self.identity_mismatch)
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "missing_columns": self.missing_columns,
            "extra_columns": self.extra_columns,
            "type_mismatch": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.type_mismatch
            ],
            "nullable_mismatch": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.nullable_mismatch
            ],
            "pk_mismatch": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.pk_mismatch
            ],
            "identity_mismatch": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.identity_mismatch
            ],
            "default_hint": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.default_hint
            ],
            "default_presence": [
                {"column": c, "doc": d, "db": b} for c, d, b in self.default_presence
            ],
            "order_hint": self.order_hint,
            "problems": self.problems,
        }


def diff_table(
    name: str,
    doc: dict[str, DocColumn],
    db: dict[str, DbColumn],
) -> TableDiff:
    result = TableDiff(table=name)
    doc_names = list(doc)
    db_names = list(db)
    result.missing_columns = [doc[k].name for k in doc_names if k not in db]
    result.extra_columns = [db[k].name for k in db_names if k not in doc]

    for key in doc_names:
        if key not in db:
            continue
        d, b = doc[key], db[key]
        if d.canonical != b.canonical:
            result.type_mismatch.append((d.name, d.canonical, b.canonical))
        if d.nullable != b.nullable:
            result.nullable_mismatch.append((d.name, d.nullable, b.nullable))
        if d.primary_key != b.primary_key:
            result.pk_mismatch.append((d.name, d.primary_key, b.primary_key))
        if d.identity != b.identity:
            result.identity_mismatch.append((d.name, d.identity, b.identity))

        has_doc_default = bool(d.default.strip())
        has_db_default = bool(b.default.strip())
        if has_doc_default != has_db_default:
            result.default_presence.append(
                (d.name, has_doc_default, has_db_default)
            )
        elif (
            has_doc_default
            and has_db_default
            and b.default != DEFAULT_PLACEHOLDER
            and normalize_default(d.default) != normalize_default(b.default)
        ):
            result.default_hint.append(
                (d.name, d.default or "（空）", b.default or "（空）")
            )

    common_doc = [doc[k].name.casefold() for k in doc_names if k in db]
    common_db = [db[k].name.casefold() for k in db_names if k in doc]
    if common_doc != common_db:
        for index, (left, right) in enumerate(zip(common_doc, common_db)):
            if left != right:
                result.order_hint = [f"第 {index + 1} 列：文档 {left} / 库 {right}"]
                break
        if not result.order_hint:
            result.order_hint = ["共有字段数量相同但顺序不同"]
    return result


def compare(
    doc: dict[str, dict[str, DocColumn]],
    db: dict[str, dict[str, DbColumn]],
    only: str = "",
) -> dict[str, Any]:
    doc_keys = {k.casefold(): k for k in doc}
    db_keys = {k.casefold(): k for k in db}
    only_key = only.casefold()

    doc_only_tables = [
        doc_keys[key]
        for key in sorted(doc_keys)
        if key not in db_keys and (not only_key or key == only_key)
    ]
    db_only_tables = [
        name
        for key, name in sorted(db_keys.items())
        if key not in doc_keys and (not only_key or key == only_key)
    ]

    diffs: list[TableDiff] = []
    for key in sorted(doc_keys):
        if key not in db_keys:
            continue
        if only_key and key != only_key:
            continue
        name = doc_keys[key]
        diffs.append(diff_table(name, doc[name], db[db_keys[key]]))

    return {
        "doc_tables": len(doc),
        "doc_columns": sum(len(columns) for columns in doc.values()),
        "db_tables": len(db),
        "db_columns": sum(len(columns) for columns in db.values()),
        "doc_only_tables": list(doc_only_tables),
        "db_only_tables": db_only_tables,
        "table_diffs": [item for item in diffs],
        "problem_count": sum(item.problems for item in diffs) + len(doc_only_tables) + len(db_only_tables),
    }


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def _squash(text: str) -> str:
    return " ".join((text or "").split())


def compare_descriptions(
    doc_columns: dict[str, dict[str, DocColumn]],
    doc_table_comments: dict[str, str],
    db_table_comments: dict[str, str],
    db_column_comments: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """比对表注释 / 字段注释（扩展属性 ``MS_Description``）。"""
    table_total = table_matched = 0
    table_missing: list[str] = []
    table_text: list[tuple[str, str, str]] = []

    column_total = column_matched = 0
    column_missing: list[tuple[str, str]] = []
    column_text: list[tuple[str, str, str, str]] = []

    for table, columns in doc_columns.items():
        if table not in db_table_comments and not db_column_comments.get(table):
            continue
        table_total += 1
        doc_comment = _squash(doc_table_comments.get(table, ""))
        db_comment = _squash(db_table_comments.get(table, ""))
        if doc_comment == db_comment:
            table_matched += 1
        elif not db_comment:
            table_missing.append(table)
        else:
            table_text.append((table, doc_comment, db_comment))

        db_table_columns = db_column_comments.get(table, {})
        for key, column in columns.items():
            column_total += 1
            doc_text = _squash(column.description)
            db_text = _squash(db_table_columns.get(key, ""))
            if doc_text == db_text:
                column_matched += 1
            elif not db_text:
                column_missing.append((table, column.name))
            else:
                column_text.append((table, column.name, doc_text, db_text))

    mismatch = (
        len(table_missing) + len(table_text) + len(column_missing) + len(column_text)
    )
    return {
        "table_total": table_total,
        "table_matched": table_matched,
        "column_total": column_total,
        "column_matched": column_matched,
        "table_missing": table_missing,
        "column_missing": column_missing,
        "table_text": table_text,
        "column_text": column_text,
        "mismatch": mismatch,
    }


def render(report: dict[str, Any], *, show_hints: bool = True) -> str:
    out: list[str] = []
    out.append("=" * 78)
    out.append("SQL Server 实际结构  vs  文档字典")
    out.append("=" * 78)
    out.append(
        f"文档：{report['doc_tables']} 表 / {report['doc_columns']} 列    "
        f"数据库：{report['db_tables']} 表 / {report['db_columns']} 列"
    )
    out.append("")

    if report["doc_only_tables"]:
        out.append(f"[表] 文档有、库里没有（{len(report['doc_only_tables'])}）:")
        out.extend(f"  - {name}" for name in report["doc_only_tables"])
        out.append("")
    if report["db_only_tables"]:
        out.append(f"[表] 库里有、文档没有（{len(report['db_only_tables'])}）:")
        out.extend(f"  + {name}" for name in report["db_only_tables"])
        out.append("")

    hard = [item for item in report["table_diffs"] if item.problems]
    if not hard:
        out.append("[字段] 共有表的字段名 / 类型 / 可空 / 主键 / 自增：全部一致")
    else:
        out.append(f"[字段] 存在差异的表（{len(hard)}）:")
        for item in hard:
            out.append(f"  {item.table}")
            if item.missing_columns:
                out.append(f"    缺列（文档有）: {', '.join(item.missing_columns)}")
            if item.extra_columns:
                out.append(f"    多列（库里多）: {', '.join(item.extra_columns)}")
            for column, doc_type, db_type in item.type_mismatch:
                out.append(f"    类型  {column}: 文档 {doc_type} / 库 {db_type}")
            for column, doc_null, db_null in item.nullable_mismatch:
                out.append(
                    f"    可空  {column}: 文档 {'√' if doc_null else '×'} / 库 {'√' if db_null else '×'}"
                )
            for column, doc_pk, db_pk in item.pk_mismatch:
                out.append(f"    主键  {column}: 文档 {doc_pk} / 库 {db_pk}")
            for column, doc_id, db_id in item.identity_mismatch:
                out.append(f"    自增  {column}: 文档 {doc_id} / 库 {db_id}")
    out.append("")

    descriptions = report.get("descriptions")
    if descriptions:
        if not descriptions["mismatch"]:
            out.append(
                "[注释] MS_Description 全部一致："
                f"表注释 {descriptions['table_matched']}/{descriptions['table_total']}，"
                f"字段注释 {descriptions['column_matched']}/{descriptions['column_total']}"
            )
        else:
            out.append(
                "[注释] 存在差异："
                f"表注释 {descriptions['table_matched']}/{descriptions['table_total']}，"
                f"字段注释 {descriptions['column_matched']}/{descriptions['column_total']}"
            )
            for table in descriptions["table_missing"][:5]:
                out.append(f"  表注释缺失  {table}")
            for table, column in descriptions["column_missing"][:5]:
                out.append(f"  字段注释缺失  {table}.{column}")
            for table, doc_text, db_text in descriptions["table_text"][:5]:
                out.append(f"  表注释不同  {table}: 文档 {doc_text!r} / 库 {db_text!r}")
            for table, column, doc_text, db_text in descriptions["column_text"][:5]:
                out.append(
                    f"  字段注释不同  {table}.{column}: 文档 {doc_text!r} / 库 {db_text!r}"
                )
        out.append("")

    if show_hints:
        hinted = [
            item
            for item in report["table_diffs"]
            if item.default_hint or item.default_presence or item.order_hint
        ]
        if hinted:
            out.append(f"[提示] 默认值 / 列顺序差异（不计入问题数，{len(hinted)} 表）:")
            for item in hinted:
                detail = []
                if item.default_presence:
                    detail.append(
                        "默认值有无 "
                        + "；".join(
                            f"{c}: 文档 {'有' if d else '无'} / 库 {'有' if b else '无'}"
                            for c, d, b in item.default_presence[:4]
                        )
                        + ("…" if len(item.default_presence) > 4 else "")
                    )
                if item.default_hint:
                    detail.append(
                        "默认值表达式 "
                        + "；".join(
                            f"{c}: 文档 {d} / 库 {b}" for c, d, b in item.default_hint[:4]
                        )
                        + ("…" if len(item.default_hint) > 4 else "")
                    )
                if item.order_hint:
                    detail.append("顺序 " + "；".join(item.order_hint))
                out.append(f"  {item.table}: " + " | ".join(detail))
            out.append("")

    out.append("-" * 78)
    if report["problem_count"] == 0:
        tail = ""
        if descriptions and descriptions["mismatch"]:
            tail = f"（注释文字另有 {descriptions['mismatch']} 处不同）"
        out.append(
            "结论：一致 —— 表名、字段名、字段类型（含长度/精度）完全对齐。" + tail
        )
    else:
        out.append(f"结论：不一致 —— 共 {report['problem_count']} 处硬差异。")
    out.append("-" * 78)
    return "\n".join(out)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", default=str(DEFAULT_HTML))
    parser.add_argument("--table", default="", help="只看某张表")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quiet", action="store_true", help="只输出结论")
    parser.add_argument("--no-hints", action="store_true")
    parser.add_argument("--no-comments", action="store_true", help="跳过注释比对")
    args = parser.parse_args(argv)

    doc, doc_comments = load_doc_meta(Path(args.html))
    try:
        db = load_db()
    except Exception as exc:  # noqa: BLE001 - 环境问题要原样告知
        print(f"数据库不可用：{exc}", file=sys.stderr)
        return 2

    report = compare(doc, db, only=args.table)

    if not args.no_comments:
        try:
            db_table_comments, db_column_comments = load_db_descriptions()
        except Exception as exc:  # noqa: BLE001 - 注释只是加分项
            print(f"注释比对跳过：{exc}", file=sys.stderr)
        else:
            only_key = args.table.casefold()
            scoped_doc = {
                table: columns
                for table, columns in doc.items()
                if not only_key or table.casefold() == only_key
            }
            report["descriptions"] = compare_descriptions(
                scoped_doc, doc_comments, db_table_comments, db_column_comments
            )

    if args.json:
        print(
            json.dumps(
                {
                    **{k: v for k, v in report.items() if k != "table_diffs"},
                    "table_diffs": [item.as_dict() for item in report["table_diffs"]],
                },
                ensure_ascii=False,
                indent=2,
                default=list,
            )
        )
    elif args.quiet:
        print(
            "一致"
            if report["problem_count"] == 0
            else f"不一致：{report['problem_count']} 处"
        )
    else:
        print(render(report, show_hints=not args.no_hints))
    return 0 if report["problem_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
