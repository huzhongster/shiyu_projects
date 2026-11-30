#!/usr/bin/env python3
"""Build a SQL Server schema and deterministic mock data from the HTML dictionary."""

from __future__ import annotations

import argparse
import io
import json
import random
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterator, Optional, TextIO


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HTML = ROOT / "docs" / "HSMES_FengMei_SH_MP表结构信息.html"
DATABASE = "HSMES_FengMei_SH_MP"
TABLE_ID_RE = re.compile(r"^dbo\.(.+)$")
INTEGER_TYPES = {"bigint", "int", "smallint", "tinyint"}
DECIMAL_TYPES = {"decimal", "numeric"}
FLOAT_TYPES = {"float", "real"}
STRING_TYPES = {"varchar", "nvarchar", "char", "nchar"}
BINARY_TYPES = {"binary", "varbinary", "image"}
DATE_TYPES = {"date", "datetime", "datetime2", "smalldatetime", "datetimeoffset"}
TIME_TYPES = {"time"}
SUPPORTED_TYPES = INTEGER_TYPES | DECIMAL_TYPES | FLOAT_TYPES | STRING_TYPES | BINARY_TYPES | DATE_TYPES | TIME_TYPES | {
    "bit", "uniqueidentifier", "xml", "text", "ntext", "timestamp", "rowversion", "money", "smallmoney",
}
EVENT_DESCRIPTION_RE = re.compile(r"日志|数据|记录|测试|检测|报工|推送|过站|上传|拉取|操作|生命周期|工步")


@dataclass
class Column:
    ordinal: int
    name: str
    sql_type: str
    length: Optional[int]
    scale: Optional[int]
    primary_key: bool
    identity: bool
    nullable: bool
    default: str
    description: str


@dataclass
class Table:
    name: str
    description: str
    columns: list[Column] = field(default_factory=list)


class DictionaryParser(HTMLParser):
    """Read the generated dictionary's page-content table sections."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.div_depth = 0
        self.section_depth: Optional[int] = None
        self.current: Optional[Table] = None
        self.current_rows: list[list[str]] = []
        self.in_row = False
        self.in_cell = False
        self.cell: list[str] = []
        self.row: list[str] = []
        self.before_table: list[str] = []
        self.seen_table = False
        self.tables: list[Table] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = dict(attrs)
        if tag == "div":
            self.div_depth += 1
            section_id = attrs_dict.get("id", "")
            if self.current is None and TABLE_ID_RE.match(section_id):
                self.current = Table(name=section_id.split(".", 1)[1], description="")
                self.section_depth = self.div_depth
                self.current_rows = []
                self.before_table = []
                self.seen_table = False
        elif self.current is not None and tag == "table":
            self.seen_table = True
        elif self.current is not None and tag == "tr":
            self.in_row = True
            self.row = []
        elif self.current is not None and self.in_row and tag in {"td", "th"}:
            self.in_cell = True
            self.cell = []
        elif self.current is not None and self.in_cell and tag == "br":
            self.cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.current is not None and self.in_cell and tag in {"td", "th"}:
            self.row.append(" ".join("".join(self.cell).split()))
            self.in_cell = False
            self.cell = []
        elif self.current is not None and self.in_row and tag == "tr":
            if self.row:
                self.current_rows.append(self.row)
            self.in_row = False
            self.row = []
        elif tag == "div":
            if self.current is not None and self.section_depth == self.div_depth:
                comment_match = re.search(r"表注释\s*：\s*(.+)", " ".join(self.before_table))
                if comment_match:
                    self.current.description = comment_match.group(1).strip()
                self._finish_table()
            self.div_depth = max(0, self.div_depth - 1)

    def handle_data(self, data: str) -> None:
        if self.current is None:
            return
        if self.in_cell:
            self.cell.append(data)
        elif not self.seen_table:
            self.before_table.append(data)

    def _finish_table(self) -> None:
        assert self.current is not None
        if len(self.current_rows) < 2:
            raise ValueError(f"dbo.{self.current.name}: missing field header or columns")
        header = [re.sub(r"\s+", "", value) for value in self.current_rows[0]]
        expected = ["序号", "列名", "数据类型", "长度", "小数位数", "主键", "自增", "允许空", "默认值", "列说明"]
        if header != expected:
            raise ValueError(f"dbo.{self.current.name}: unexpected header {header!r}")
        for values in self.current_rows[1:]:
            if len(values) != len(expected):
                raise ValueError(f"dbo.{self.current.name}: expected 10 cells, found {len(values)}")
            ordinal = int(values[0])
            length = int(values[3]) if values[3] else None
            scale = int(values[4]) if values[4] else None
            sql_type = values[2].strip().lower()
            if sql_type not in SUPPORTED_TYPES:
                raise ValueError(f"dbo.{self.current.name}.{values[1]}: unsupported SQL type {sql_type!r}")
            if length == -1 and sql_type not in STRING_TYPES | BINARY_TYPES:
                raise ValueError(f"dbo.{self.current.name}.{values[1]}: invalid MAX length for {sql_type}")
            self.current.columns.append(
                Column(
                    ordinal=ordinal,
                    name=values[1].strip(),
                    sql_type=sql_type,
                    length=length,
                    scale=scale,
                    primary_key=values[5] == "√",
                    identity=values[6] == "√",
                    nullable=values[7] == "√",
                    default=values[8].strip(),
                    description=values[9].strip(),
                )
            )
        if not self.current.columns:
            raise ValueError(f"dbo.{self.current.name}: no columns found")
        ordinals = [column.ordinal for column in self.current.columns]
        if ordinals != sorted(set(ordinals)):
            raise ValueError(f"dbo.{self.current.name}: duplicate or out-of-order field ordinals")
        self.current.columns.sort(key=lambda column: column.ordinal)
        self.tables.append(self.current)
        self.current = None
        self.section_depth = None


def parse_dictionary(path: Path) -> list[Table]:
    parser = DictionaryParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    tables = parser.tables
    names = [table.name.casefold() for table in tables]
    if len(tables) != 92:
        raise ValueError(f"expected 92 table definitions, found {len(tables)}")
    if len(set(names)) != len(names):
        raise ValueError("duplicate table names found")
    return tables


def quote_identifier(value: str) -> str:
    if not value or len(value) > 128:
        raise ValueError(f"invalid SQL Server identifier length: {value!r}")
    return "[" + value.replace("]", "]]" ) + "]"


def sql_string(value: str) -> str:
    return "N'" + value.replace("'", "''") + "'"


def default_expression(value: str, table: str, column: str) -> Optional[str]:
    if not value:
        return None
    normalized = value.strip()
    while normalized.startswith("(") and normalized.endswith(")"):
        normalized = normalized[1:-1].strip()
    if re.fullmatch(r"(?i)getdate", normalized):
        return "GETDATE()"
    if re.fullmatch(r"(?i)sysdatetime", normalized):
        return "SYSDATETIME()"
    if re.fullmatch(r"(?i)newid", normalized):
        return "NEWID()"
    if re.fullmatch(r"(?i)newsequentialid", normalized):
        return "NEWSEQUENTIALID()"
    if re.fullmatch(r"(?i)null", normalized):
        return "NULL"
    if re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", normalized):
        return normalized
    if re.fullmatch(r"(?is)N?'(?:''|[^'])*'", normalized):
        return normalized
    raise ValueError(f"dbo.{table}.{column}: unsupported default expression {value!r}")


def sql_type_definition(column: Column, table: str) -> str:
    sql_type = column.sql_type
    if sql_type in (STRING_TYPES | BINARY_TYPES) - {"image"}:
        if column.length == -1:
            return f"{sql_type}(MAX)"
        if column.length is None or column.length < 1:
            raise ValueError(f"dbo.{table}.{column.name}: missing or invalid length for {sql_type}")
        return f"{sql_type}({column.length})"
    if sql_type in DECIMAL_TYPES:
        precision = column.length or 18
        scale = column.scale or 0
        if not 1 <= precision <= 38 or not 0 <= scale <= precision:
            raise ValueError(f"dbo.{table}.{column.name}: invalid precision/scale {precision},{scale}")
        return f"{sql_type}({precision},{scale})"
    if sql_type in {"datetime2", "datetimeoffset", "time"}:
        scale = 7 if column.scale is None else column.scale
        if not 0 <= scale <= 7:
            raise ValueError(f"dbo.{table}.{column.name}: invalid temporal scale {scale}")
        return f"{sql_type}({scale})"
    if sql_type in SUPPORTED_TYPES:
        return sql_type
    raise ValueError(f"dbo.{table}.{column.name}: unsupported SQL type {sql_type!r}")


def render_schema(tables: list[Table], resume_existing: bool = False) -> str:
    statements = [":ON ERROR EXIT", "SET NOCOUNT ON;"]
    if resume_existing:
        statements.extend(
            [
                f"IF DB_ID({sql_string(DATABASE)}) IS NULL EXEC(N'CREATE DATABASE {quote_identifier(DATABASE)}');",
                "GO",
            ]
        )
    else:
        statements.extend(
            [
                f"IF DB_ID({sql_string(DATABASE)}) IS NOT NULL THROW 51000, 'Target database already exists; refusing to alter or overwrite it.', 1;",
                "GO",
                f"CREATE DATABASE {quote_identifier(DATABASE)};",
                "GO",
            ]
        )
    statements.extend([f"USE {quote_identifier(DATABASE)};", "GO", "SET XACT_ABORT ON;", "BEGIN TRANSACTION;"])
    for table in tables:
        definitions = []
        primary_keys = [column for column in table.columns if column.primary_key]
        for column in table.columns:
            definition = f"    {quote_identifier(column.name)} {sql_type_definition(column, table.name)}"
            if column.identity:
                definition += " IDENTITY(1,1)"
            definition += " NOT NULL" if not column.nullable or column.primary_key else " NULL"
            default = default_expression(column.default, table.name, column.name)
            if default is not None:
                default_name = "DF_" + table.name + "_" + column.name
                definition += f" CONSTRAINT {quote_identifier(default_name[:128])} DEFAULT {default}"
            definitions.append(definition)
        if primary_keys:
            pk_name = ("PK_" + table.name)[:128]
            definitions.append(
                f"    CONSTRAINT {quote_identifier(pk_name)} PRIMARY KEY ({', '.join(quote_identifier(column.name) for column in primary_keys)})"
            )
        create_table_sql = f"CREATE TABLE [dbo].{quote_identifier(table.name)} (\n" + ",\n".join(definitions) + "\n);"
        if resume_existing:
            statements.append(
                f"IF OBJECT_ID({sql_string('dbo.' + table.name)}, N'U') IS NULL\nBEGIN\n"
                + create_table_sql
                + "\nEND;\nGO"
            )
        else:
            statements.append(create_table_sql + "\nGO")
        if table.description:
            statements.append(
                "IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE name=N'MS_Description' AND major_id=OBJECT_ID("
                + sql_string("dbo." + table.name)
                + ") AND minor_id=0) EXEC sys.sp_addextendedproperty @name=N'MS_Description', @value="
                + sql_string(table.description)
                + ", @level0type=N'SCHEMA', @level0name=N'dbo', @level1type=N'TABLE', @level1name="
                + sql_string(table.name)
                + ";\nGO"
            )
        for column in table.columns:
            if column.description:
                statements.append(
                    "IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE name=N'MS_Description' AND major_id=OBJECT_ID("
                    + sql_string("dbo." + table.name)
                    + ") AND minor_id=COLUMNPROPERTY(OBJECT_ID("
                    + sql_string("dbo." + table.name)
                    + "), "
                    + sql_string(column.name)
                    + ", 'ColumnId')) EXEC sys.sp_addextendedproperty @name=N'MS_Description', @value="
                    + sql_string(column.description)
                    + ", @level0type=N'SCHEMA', @level0name=N'dbo', @level1type=N'TABLE', @level1name="
                    + sql_string(table.name)
                    + ", @level2type=N'COLUMN', @level2name="
                    + sql_string(column.name)
                    + ";\nGO"
                )
    statements.extend(["COMMIT TRANSACTION;", "GO"])
    return "\n".join(statements)


def is_event_table(table: Table) -> bool:
    return table.name.startswith("LOG_") or bool(EVENT_DESCRIPTION_RE.search(table.description))


INTEGER_MAX = {"tinyint": 255, "smallint": 32767, "int": 2147483647, "bigint": 9223372036854775807}
# 24-hour arrival shape: a heavy 08:00-20:00 day shift plus a thinner night shift.
SHIFT_HOUR_WEIGHTS = (1, 1, 1, 1, 1, 2, 4, 9, 14, 15, 14, 10, 4, 9, 15, 15, 14, 12, 9, 6, 4, 3, 2, 1)
ENUM_RE = re.compile(r"(\d+)\s*(?:[=:：]|[^\x00-\x7f])")
ENUM_WEIGHTS = (3, 6, 6, 3, 2, 1, 1, 1, 1, 1, 1, 1)
ENUM_NAME_TOKENS = ("status", "state", "result", "type", "level", "grade", "priority", "sex")
OPERATOR_NAMES = (
    "ZHANG WEI", "LI NA", "WANG FANG", "LIU YANG", "CHEN JIE", "YANG LEI", "ZHAO MIN", "HUANG QIANG",
    "ZHOU TAO", "WU JING", "XU PENG", "SUN YAN", "MA CHAO", "ZHU LIN", "HU BIN", "GUO HUI",
    "HE JUN", "GAO XIN", "LIN FENG", "LUO QIAO",
)
MEASURE_RANGES = {
    "voltage": (3.0, 4.25), "volt": (3.0, 4.25), "current": (-4.5, 4.5), "resistance": (0.05, 60.0),
    "insulation": (0.5, 200.0), "temperature": (15.0, 45.0), "temp": (15.0, 45.0), "pressure": (0.2, 0.9),
    "weight": (1.2, 3.6), "weigh": (1.2, 3.6), "glue": (0.3, 6.0), "torque": (2.0, 12.0),
    "capacity": (40.0, 320.0), "yield": (85.0, 99.9), "humidity": (30.0, 70.0), "thickness": (0.1, 5.0),
}
ENUM_DESCRIPTION_RE = re.compile(r"(\d+)\s*(?:[=:：]|[^\x00-\x7f])")
INTEGER_DOMAIN_RANGES = (
    ("sort", (1, 30)), ("order", (1, 30)), ("index", (0, 20)), ("seq", (1, 100)),
    ("position", (1, 24)), ("location", (1, 10)), ("times", (1, 5)), ("copies", (1, 3)),
    ("dpi", (200, 600)), ("width", (50, 4000)), ("height", (50, 4000)), ("px", (10, 2000)),
    ("port", (8000, 9000)), ("age", (18, 60)), ("year", (2020, 2026)), ("month", (1, 12)),
    ("day", (1, 28)), ("level", (0, 5)), ("max", (1, 50)), ("min", (1, 50)),
    ("serial", (1, 1000)), ("num", (1, 20)),
)
INDEX_DATE_TOKENS = ("time", "date")
INDEX_KEY_TOKENS = ("workorder", "work_order", "barcode", "batterypackcode", "stationcode", "equipmentcode")


@dataclass(frozen=True)
class KeyPool:
    """Shared identifier pool so event rows can be joined back to dimension rows."""

    work_orders: tuple[str, ...]
    battery_codes: tuple[str, ...]
    stations: tuple[str, ...]
    equipment: tuple[str, ...]
    operators: tuple[str, ...]
    materials: tuple[str, ...]
    routes: tuple[str, ...]
    processes: tuple[str, ...]
    agv: tuple[str, ...]
    trolleys: tuple[str, ...]


@dataclass(frozen=True)
class RowPlan:
    """Per-row facts shared by every column of that row (times, keys, outcome)."""

    start: datetime
    end: datetime
    outcome: str
    battery: str
    work_order: str
    station: str
    equipment: str
    operator: str
    material: str
    route: str
    process: str
    agv: str
    trolley: str
    attempt: int
    ng_count: int
    id_bound: int
    step_key: str
    required_qty: int


def build_key_pool(dimension_rows: int, event_rows: int) -> KeyPool:
    def series(prefix: str, count: int, width: int) -> tuple[str, ...]:
        return tuple(f"{prefix}{index:0{width}d}" for index in range(1, count + 1))

    work_orders = max(10, min(200, dimension_rows))
    batteries = max(20, event_rows // 8)
    return KeyPool(
        work_orders=series("WO-", work_orders, 6),
        battery_codes=series("PKG-", batteries, 8),
        stations=series("ST", 12, 3),
        equipment=series("EQ", 24, 3),
        operators=tuple(f"{OPERATOR_NAMES[index % len(OPERATOR_NAMES)]}-{index:02d}" for index in range(30)),
        materials=series("MAT-", 60, 5),
        routes=series("RT-", 8, 2),
        processes=series("PR-", 20, 3),
        agv=series("AGV-", 6, 2),
        trolleys=series("TRL-", 40, 3),
    )


def business_moment(as_of: datetime, span_days: int, rng: random.Random) -> datetime:
    """A shift-weighted moment inside the closed window [as_of - span_days, as_of]."""

    day_offset = rng.randrange(max(1, span_days))
    day_start = (as_of - timedelta(days=day_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
    hour = rng.choices(range(24), weights=SHIFT_HOUR_WEIGHTS, k=1)[0]
    moment = day_start + timedelta(hours=hour, minutes=rng.randrange(60), seconds=rng.randrange(60))
    if moment > as_of:
        # as_of is commonly midnight, so a same-day afternoon sample would otherwise pile up on the boundary.
        moment -= timedelta(days=1)
    lower = as_of - timedelta(days=span_days)
    if moment < lower:
        moment = lower
    return moment.replace(microsecond=0)


def plan_row(
    table: Table,
    row_index: int,
    as_of: datetime,
    span_days: int,
    pool: KeyPool,
    rng: random.Random,
    id_bound: int,
) -> RowPlan:
    start = business_moment(as_of, span_days, rng)
    duration = timedelta(seconds=rng.randint(3, 900))
    if start + duration > as_of:
        start = max(as_of - duration, as_of - timedelta(days=span_days))
    end = min(start + duration, as_of)
    event = is_event_table(table)
    battery = rng.choice(pool.battery_codes) if event else pool.battery_codes[row_index % len(pool.battery_codes)]
    outcome = rng.choices(("ok", "ng", "retry"), weights=(80, 15, 5), k=1)[0]
    return RowPlan(
        start=start,
        end=end,
        outcome=outcome,
        battery=battery,
        work_order=rng.choice(pool.work_orders),
        station=rng.choice(pool.stations),
        equipment=rng.choice(pool.equipment),
        operator=rng.choice(pool.operators),
        material=rng.choice(pool.materials),
        route=rng.choice(pool.routes),
        process=rng.choice(pool.processes),
        agv=rng.choice(pool.agv),
        trolley=rng.choice(pool.trolleys),
        attempt=1 if outcome != "retry" else rng.randint(2, 3),
        ng_count=0 if outcome == "ok" else rng.randint(1, 3),
        id_bound=max(1, id_bound),
        step_key=rng.choice(("PROCESS", "CHECK", "TIGHTEN", "POSITION_01", "POSITION_02")),
        required_qty=rng.randint(200, 5000),
    )


def enum_values(column: Column) -> Optional[list[int]]:
    """Read ``0:未开始 1:生产中`` style enumerations out of the column description."""

    name = column.name.casefold()
    if not any(token in name for token in ENUM_NAME_TOKENS):
        return None
    values = [int(match) for match in ENUM_DESCRIPTION_RE.findall(column.description)]
    values = [value for value in values if 0 <= value <= 99]
    unique = list(dict.fromkeys(values))
    if not 2 <= len(unique) <= 12:
        return None
    return unique


def pick_enum(values: list[int], plan: RowPlan, rng: random.Random) -> Optional[int]:
    if plan.outcome == "ng" and len(values) > 1:
        return values[1]
    weights = [ENUM_WEIGHTS[index] if index < len(ENUM_WEIGHTS) else 1 for index in range(len(values))]
    return rng.choices(values, weights=weights, k=1)[0]


def is_key_column(name: str) -> bool:
    return name == "id" or name.endswith("id") or any(
        token in name
        for token in ("code", "barcode", "workorder", "work_order", "station", "equipment", "time", "date")
    )


def serial_value(prefix: str, number: int, limit: Optional[int], width: int = 6) -> str:
    """Build ``prefix + zero-padded number`` for a fixed-width column.

    Truncating the tail would collapse every row to the same string (a 8-char code column turned
    ``MOCK-Factory_Co-000123`` into ``MOCK-Fac``), so the numeric suffix is what survives.
    """

    suffix = f"{number:0{width}d}"
    if limit and limit > 0:
        if limit <= len(suffix):
            return suffix[-limit:]
        prefix = prefix[: limit - len(suffix)]
    return prefix + suffix


def integer_domain_value(name: str, rng: random.Random) -> Optional[int]:
    """Plausible small integers for columns whose name reveals the domain (sort keys, positions, flags...)."""

    if name.startswith("is") and len(name) > 2:
        return rng.choice((0, 1))
    if "respons" in name and "code" in name:
        return rng.choices((200, 201, 400, 404, 500), weights=(70, 8, 10, 7, 5), k=1)[0]
    for token, (low, high) in INTEGER_DOMAIN_RANGES:
        if token in name:
            return rng.randint(low, high)
    return None


def mock_value(
    table: Table,
    column: Column,
    row_index: int,
    table_index: int,
    as_of: datetime,
    rng: random.Random,
    plan: RowPlan,
    row_count: int,
) -> Optional[str]:
    name = column.name.casefold()
    sql_type = column.sql_type
    value_index = row_index + 1

    if sql_type in {"timestamp", "rowversion"}:
        return None
    if (
        column.nullable
        and not column.primary_key
        and not is_key_column(name)
        and "cycle" not in name
        and rng.random() < 0.04
    ):
        return None
    if sql_type in DATE_TYPES:
        moment = plan.end if any(
            token in name for token in ("end", "finish", "complete", "invalid", "modify", "update")
        ) else plan.start
        if sql_type == "date":
            return sql_string(moment.date().isoformat())
        if sql_type == "datetimeoffset":
            return sql_string(moment.replace(tzinfo=timezone.utc).isoformat(timespec="seconds"))
        return sql_string(moment.strftime("%Y-%m-%dT%H:%M:%S"))
    if sql_type in TIME_TYPES:
        return sql_string(plan.start.strftime("%H:%M:%S"))
    if sql_type == "uniqueidentifier":
        return f"'{table_index + 1:08d}-0000-4000-8000-{value_index:012d}'"
    if sql_type == "bit":
        if any(token in name for token in ("delet", "invalid", "unbind")):
            return "1" if rng.random() < 0.05 else "0"
        if any(token in name for token in ("enable", "last")):
            return "1" if rng.random() < 0.8 else "0"
        return "1" if rng.random() < 0.2 else "0"

    enum = enum_values(column)
    if sql_type in STRING_TYPES and enum is not None:
        picked = pick_enum(enum, plan, rng)
        return sql_string(str(picked if picked is not None else enum[0]))
    if sql_type in INTEGER_TYPES:
        if "ngcount" in name or ("ng" in name and "count" in name):
            return str(plan.ng_count)
        if "attempt" in name:
            return str(plan.attempt)
        if "produced" in name:
            return str(rng.randint(0, plan.required_qty))
        if "required" in name or "planqty" in name:
            return str(plan.required_qty)
        if "cycle" in name:
            seconds = int((plan.end - plan.start).total_seconds())
            return str(max(0, min(seconds, INTEGER_MAX.get(sql_type, 2147483647))))
        if enum is not None:
            picked = pick_enum(enum, plan, rng)
            if picked is None:
                return None if column.nullable else str(enum[0])
            return str(picked)
        if any(token in name for token in ("type", "level", "flag", "grade", "kind", "priority", "category")):
            # Categorical integers without a documented enum: a handful of codes keeps GROUP BY meaningful.
            return str(rng.randint(0, 5))
        domain = integer_domain_value(name, rng)
        if domain is not None:
            return str(domain)
        if any(token in name for token in ("qty", "quantity", "count", "total", "amount")):
            return str(rng.randint(1, 5000))
        if name == "id":
            return str(value_index)
        if name.endswith("id"):
            return str(rng.randint(1, plan.id_bound))
        return str(rng.randint(0, 9))

    if sql_type in DECIMAL_TYPES | FLOAT_TYPES | {"money", "smallmoney"}:
        duration = int((plan.end - plan.start).total_seconds())
        if "cycle" in name:
            return f"{float(duration):.{(column.scale or 2)}f}"
        scale = column.scale or 0
        low, high = 0.0, 1000.0
        for token, bounds in MEASURE_RANGES.items():
            if token in name:
                low, high = bounds
                break
        value = rng.uniform(low, high)
        if sql_type in FLOAT_TYPES or sql_type in {"money", "smallmoney"}:
            return f"{value:.4f}"
        precision = column.length or 18
        text = f"{value:.{scale}f}" if scale else str(int(round(value)))
        integer_part, _, fraction = text.partition(".")
        max_integer_digits = max(1, precision - scale)
        if len(integer_part) > max_integer_digits:
            integer_part = integer_part[:max_integer_digits]
        return f"{integer_part}.{fraction}" if scale and fraction else integer_part

    if sql_type in BINARY_TYPES:
        return "0x" if sql_type == "image" else "0x4D4F434B"
    if sql_type == "xml":
        return sql_string("<mock><outcome>OK</outcome></mock>")

    if "json" in name:
        value = json.dumps({"mock": True, "sequence": value_index, "outcome": plan.outcome}, separators=(",", ":"))
    elif "email" in name:
        value = f"mock{value_index:05d}@example.invalid"
    elif any(token in name for token in ("phone", "mobile", "tel")):
        value = f"138{value_index:08d}"
    elif "execution" in name:
        value = serial_value("EXE-", value_index, column.length)
    elif "stationvisit" in name or "visitid" in name:
        value = serial_value("VIS-", value_index, column.length)
    elif "workorder" in name or "work_order" in name:
        value = plan.work_order
    elif "ordercode" in name or ("order" in name and "code" in name):
        value = plan.work_order.replace("WO-", "ORD-")
    elif any(token in name for token in ("battery", "packcode", "barcode", "dmccode", "datamatrix", "printcodesn", "serialno")):
        value = plan.battery
    elif "station" in name:
        value = plan.station
    elif "equipment" in name or "device" in name:
        value = plan.equipment
    elif "agv" in name:
        value = plan.agv
    elif "trolley" in name:
        value = plan.trolley
    elif "operator" in name:
        value = plan.operator
    elif "routename" in name:
        value = f"PACK ROUTE {plan.route[-2:]}"
    elif "processname" in name:
        value = f"ASSY PROCESS {plan.process[-3:]}"
    elif "route" in name:
        value = plan.route
    elif "process" in name or "step" in name:
        value = plan.step_key if "key" in name else plan.process
    elif "material" in name or "bomcode" in name or "partno" in name:
        value = plan.material
    elif name.startswith("ffmdl") or name in {"fid", "fentryid"}:
        value = serial_value("ERP-", value_index, column.length, 5)
    elif any(token in name for token in ("client", "customer", "supplier")):
        value = serial_value("CUST-", row_index % 25 + 1, column.length, 2)
    elif "planner" in name:
        value = plan.operator
    elif any(token in name for token in ("creatername", "modifiername", "empname", "operatorname", "username")):
        value = plan.operator
    elif "location" in name:
        value = f"LOC-{row_index % 40:03d}"
    elif "segment" in name:
        value = f"SEG-{row_index % 5 + 1:02d}"
    elif "title" in name:
        value = f"{row_index % 5 + 1}.{row_index % 4}"
    elif any(token in name for token in ("password", "passwd", "secret", "token", "credential")):
        value = "MOCK-NOT-A-CREDENTIAL"
    elif "version" in name:
        value = f"V1.{row_index % 10}"
    elif any(token in name for token in ("status", "state", "result")):
        value = plan.outcome.upper()
    elif "address" in name:
        value = f"SHANGHAI DEMO ROAD {value_index % 900 + 1}"
    elif any(token in name for token in ("remark", "message", "reason", "error")):
        value = "OK" if plan.outcome == "ok" else f"{plan.outcome.upper()}: SYNTHETIC DIAGNOSTIC"
    elif "name" in name:
        family = table.name.split("_")[-1].upper()[:8]
        value = serial_value(f"{family} ", value_index, column.length, 4)
    else:
        value = serial_value(f"MOCK-{table.name[:6]}-", value_index, column.length)

    if column.length and 0 < column.length < len(value):
        # Keep the numeric tail for codes (truncating from the left would collapse every row onto
        # the same string); prose keeps its head so it stays readable.
        looks_like_code = " " not in value and any(character.isdigit() for character in value)
        value = value[-column.length:] if looks_like_code else value[: column.length]
    return sql_string(value)


def seed_row_counts(tables: list[Table], dimension_rows: int, event_rows: int) -> list[tuple[str, int]]:
    return [(table.name, event_rows if is_event_table(table) else dimension_rows) for table in tables]


def write_seed_sql(
    handle: TextIO,
    tables: list[Table],
    seed: int,
    as_of: datetime,
    dimension_rows: int,
    event_rows: int,
    span_days: int = 30,
    batch_rows: int = 500,
) -> int:
    """Stream batched INSERT statements so 200x volumes never need one giant string."""

    if not 1 <= batch_rows <= 1000:
        raise ValueError("batch rows must be between 1 and 1000")
    if span_days < 1:
        raise ValueError("span days must be positive")
    rng = random.Random(seed)
    pool = build_key_pool(dimension_rows, event_rows)
    total_rows = 0

    def emit(line: str = "") -> None:
        handle.write(line)
        handle.write("\n")

    emit(f"USE {quote_identifier(DATABASE)};")
    emit("GO")
    emit("SET NOCOUNT ON;")
    emit("SET XACT_ABORT ON;")
    for table_index, table in enumerate(tables):
        row_count = event_rows if is_event_table(table) else dimension_rows
        insert_columns = [
            column
            for column in table.columns
            if not column.identity and column.sql_type not in {"timestamp", "rowversion"}
        ]
        target = f"[dbo].{quote_identifier(table.name)}"
        emit(f"PRINT 'seeding dbo.{table.name}: {row_count} rows';")
        emit("BEGIN TRANSACTION;")
        if not insert_columns:
            for _ in range(row_count):
                emit(f"INSERT INTO {target} DEFAULT VALUES;")
        else:
            column_sql = ", ".join(quote_identifier(column.name) for column in insert_columns)
            batch: list[str] = []
            for row_index in range(row_count):
                plan = plan_row(table, row_index, as_of, span_days, pool, rng, dimension_rows)
                values = [
                    mock_value(table, column, row_index, table_index, as_of, rng, plan, row_count)
                    for column in insert_columns
                ]
                for column, value in zip(insert_columns, values):
                    if value is None and not column.nullable and not column.primary_key:
                        raise ValueError(f"dbo.{table.name}.{column.name}: generated NULL for a NOT NULL column")
                batch.append("(" + ", ".join("NULL" if value is None else value for value in values) + ")")
                if len(batch) >= batch_rows:
                    emit(f"INSERT INTO {target} ({column_sql}) VALUES")
                    emit(",\n".join(batch) + ";")
                    batch = []
            if batch:
                emit(f"INSERT INTO {target} ({column_sql}) VALUES")
                emit(",\n".join(batch) + ";")
        emit("COMMIT TRANSACTION;")
        emit("GO")
        total_rows += row_count
    return total_rows


def render_seed(
    tables: list[Table],
    seed: int,
    as_of: datetime,
    dimension_rows: int,
    event_rows: int,
    span_days: int = 30,
    batch_rows: int = 500,
) -> str:
    buffer = io.StringIO()
    write_seed_sql(buffer, tables, seed, as_of, dimension_rows, event_rows, span_days, batch_rows)
    return buffer.getvalue()


def iter_index_sql(tables: list[Table]) -> Iterator[str]:
    """Optional analytics indexes; the HTML dictionary defines none, so these are additive."""

    yield "SET NOCOUNT ON;"
    yield "GO"
    for table in tables:
        candidates: list[tuple[str, Column]] = []
        date_columns = [column for column in table.columns if column.sql_type in DATE_TYPES]
        key_columns = [
            column
            for column in table.columns
            if column.sql_type in STRING_TYPES
            and any(token in column.name.casefold() for token in INDEX_KEY_TOKENS)
        ]
        if date_columns:
            candidates.append(("Date", date_columns[0]))
        if key_columns:
            candidates.append(("Key", key_columns[0]))
        for suffix, column in candidates:
            index_name = ("IX_" + table.name + "_" + suffix)[:128]
            target = f"[dbo].{quote_identifier(table.name)}"
            yield (
                f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name={sql_string(index_name)} "
                f"AND object_id=OBJECT_ID({sql_string('dbo.' + table.name)}))\n"
                f"    CREATE NONCLUSTERED INDEX {quote_identifier(index_name)} ON {target} "
                f"({quote_identifier(column.name)});"
            )
            yield "GO"
        yield f"UPDATE STATISTICS [dbo].{quote_identifier(table.name)};"
        yield "GO"


def write_build_sql(
    handle: TextIO,
    tables: list[Table],
    seed: int,
    as_of: datetime,
    dimension_rows: int,
    event_rows: int,
    resume_existing: bool = False,
    span_days: int = 30,
    batch_rows: int = 500,
    analytics_indexes: bool = False,
) -> int:
    handle.write(render_schema(tables, resume_existing) + "\nGO\n")
    total_rows = write_seed_sql(handle, tables, seed, as_of, dimension_rows, event_rows, span_days, batch_rows)
    if analytics_indexes:
        for statement in iter_index_sql(tables):
            handle.write(statement + "\n")
    return total_rows


def build_sql(
    tables: list[Table],
    seed: int,
    as_of: datetime,
    dimension_rows: int,
    event_rows: int,
    resume_existing: bool = False,
    span_days: int = 30,
    batch_rows: int = 500,
    analytics_indexes: bool = False,
) -> str:
    buffer = io.StringIO()
    write_build_sql(
        buffer,
        tables,
        seed,
        as_of,
        dimension_rows,
        event_rows,
        resume_existing,
        span_days,
        batch_rows,
        analytics_indexes,
    )
    return buffer.getvalue()


def _docker_sqlcmd(container: str, extra: str, sql_text: Optional[str] = None, sql_path: Optional[Path] = None) -> subprocess.CompletedProcess:
    command = [
        "docker", "exec", "-i", container, "sh", "-lc",
        "if [ -z \"$MSSQL_SA_PASSWORD\" ]; then echo MISSING_PASSWORD_ENV >&2; exit 2; fi; "
        "export SQLCMDPASSWORD=\"$MSSQL_SA_PASSWORD\"; "
        f"exec /opt/mssql-tools18/bin/sqlcmd -S localhost -U sa -C -b {extra}",
    ]
    if sql_path is not None:
        with sql_path.open("rb") as stream:
            return subprocess.run(command, stdin=stream, capture_output=True, text=True, check=False)
    if "$1" in extra:
        # sh -lc SCRIPT name arg -> the extra argv becomes $1 inside SCRIPT.
        return subprocess.run(command + ["sh", sql_text or ""], capture_output=True, text=True, check=False)
    return subprocess.run(command, input=sql_text, capture_output=True, text=True, check=False)


def _database_files(container: str, database: str) -> list[tuple[str, str]]:
    """Return (logical name, physical path) for every file of the database, in file_id order."""

    sql = (
        "SET NOCOUNT ON; "
        "SELECT mf.name + N'|' + mf.physical_name FROM sys.master_files mf "
        f"WHERE mf.database_id = DB_ID(N'{database}') ORDER BY mf.type, mf.file_id;"
    )
    result = _docker_sqlcmd(container, "-h -1 -W -Q \"$1\"", sql_text=sql)
    if result.returncode != 0:
        raise ValueError(f"reading database files failed: {result.stderr.strip() or result.stdout.strip()}")
    files: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or "|" not in line or line.startswith("Changed database context"):
            continue
        logical, physical = line.split("|", 1)
        files.append((logical, physical))
    return files


def rename_database_files(container: str, database: str) -> list[str]:
    """Move every physical file to a name derived from the database name so a fresh build can reuse the old ones.

    The database is taken offline for the duration of the move; logical file names are preserved.
    """

    files = _database_files(container, database)
    if not files:
        raise ValueError(f"no files registered for database {database!r}")
    moves: list[tuple[str, str]] = []
    used: set[str] = set()
    for index, (logical, physical) in enumerate(files):
        source = Path(physical)
        suffix = "".join(source.suffixes) or ".dat"
        stem = database if index == 0 else f"{database}_{index}"
        candidate = str(source.with_name(stem + suffix))
        while candidate in used:
            index += 1
            stem = f"{database}_{index}"
            candidate = str(source.with_name(stem + suffix))
        if candidate == physical:
            continue
        used.add(candidate)
        moves.append((physical, candidate))

    statements = [f"ALTER DATABASE {quote_identifier(database)} SET OFFLINE WITH ROLLBACK IMMEDIATE;", "GO"]
    result = _docker_sqlcmd(container, "-Q \"$1\"", sql_text="\n".join(statements))
    if result.returncode != 0:
        raise ValueError(f"taking {database!r} offline failed: {result.stderr.strip() or result.stdout.strip()}")

    moved: list[str] = []
    for source, target in moves:
        outcome = subprocess.run(
            ["docker", "exec", container, "mv", source, target],
            capture_output=True,
            text=True,
            check=False,
        )
        if outcome.returncode != 0:
            raise ValueError(f"moving {source} to {target} failed: {outcome.stderr.strip() or outcome.stdout.strip()}")
        moved.append(target)

    statements = []
    for logical, physical in files:
        target = physical
        for source, candidate in moves:
            if source == physical:
                target = candidate
                break
        statements.append(
            f"ALTER DATABASE {quote_identifier(database)} MODIFY FILE "
            f"(NAME = N'{logical}', FILENAME = N'{target}');"
        )
    statements.append(f"ALTER DATABASE {quote_identifier(database)} SET ONLINE;")
    result = _docker_sqlcmd(container, "-Q \"$1\"", sql_text="\n".join(statements) + "\nGO\n")
    if result.returncode != 0:
        outcome = result.stderr.strip() or result.stdout.strip()
        raise ValueError(f"relinking files for {database!r} failed: {outcome}")
    return moved


def archive_database(container: str) -> str:
    """Rename the populated database aside so a fresh build can proceed; never drops data."""

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archived = f"{DATABASE}_archived_{stamp}"[:128]
    statements = [
        f"ALTER DATABASE {quote_identifier(DATABASE)} SET SINGLE_USER WITH ROLLBACK IMMEDIATE;",
        "GO",
        f"ALTER DATABASE {quote_identifier(DATABASE)} MODIFY NAME = {quote_identifier(archived)};",
        "GO",
        f"ALTER DATABASE {quote_identifier(archived)} SET MULTI_USER;",
        "GO",
    ]
    result = _docker_sqlcmd(container, "-Q \"$1\"", sql_text="\n".join(statements))
    if result.returncode != 0:
        raise ValueError(f"archiving the existing database failed: {result.stderr.strip() or result.stdout.strip()}")
    rename_database_files(container, archived)
    return archived


def execute_in_container(
    container: str,
    sql_path: Path,
    tables: list[Table],
    resume_empty: bool = False,
    archive_existing: bool = False,
) -> None:
    inspect = subprocess.run(
        ["docker", "inspect", "--format", "{{.State.Running}}|{{.Config.Image}}", container],
        capture_output=True,
        text=True,
        check=False,
    )
    if inspect.returncode != 0:
        raise ValueError(f"Docker container {container!r} is unavailable: {inspect.stderr.strip()}")
    state, image = inspect.stdout.strip().split("|", 1)
    if state.lower() != "true" or not image.startswith("mcr.microsoft.com/mssql/server:2022"):
        raise ValueError(f"container {container!r} must be running the SQL Server 2022 image")

    preflight = (
        "SET NOCOUNT ON; IF DB_ID(N'HSMES_FengMei_SH_MP') IS NULL SELECT N'ABSENT'; ELSE BEGIN "
        "USE [HSMES_FengMei_SH_MP]; "
        "SELECT N'PRESENT|' + CONVERT(nvarchar(20), (SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped=0)) "
        "+ N'|' + CONVERT(nvarchar(20), COALESCE((SELECT SUM(p.row_count) FROM sys.dm_db_partition_stats p "
        "JOIN sys.tables t ON t.object_id=p.object_id WHERE t.is_ms_shipped=0 AND p.index_id IN (0,1)),0)); "
        "SELECT name FROM sys.tables WHERE is_ms_shipped=0; END;"
    )
    result = _docker_sqlcmd(container, "-h -1 -W -Q \"$1\"", sql_text=preflight)
    if result.returncode != 0:
        raise ValueError(f"SQL Server preflight failed: {result.stderr.strip() or result.stdout.strip()}")
    output_lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    status_lines = [line for line in output_lines if line == "ABSENT" or line.startswith("PRESENT|")]
    if status_lines == ["ABSENT"]:
        pass
    elif len(status_lines) == 1 and status_lines[0].startswith("PRESENT|") and resume_empty:
        _, table_count_text, row_count_text = status_lines[0].split("|", 2)
        existing_names = {line for line in output_lines if line not in status_lines and not line.startswith("Changed database context")}
        expected_names = {table.name for table in tables}
        if int(row_count_text) != 0:
            raise ValueError("resume refused: target database contains rows")
        if not existing_names.issubset(expected_names) or len(existing_names) != int(table_count_text):
            raise ValueError("resume refused: target database contains objects outside the expected dictionary tables")
    elif len(status_lines) == 1 and status_lines[0].startswith("PRESENT|") and archive_existing:
        archived = archive_database(container)
        print(f"Archived existing database as {archived}")
    else:
        raise ValueError(
            "target database already exists; use --resume-empty for an empty partial build or "
            "--archive-existing to rename it aside before a fresh build"
        )

    result = _docker_sqlcmd(container, "-i /dev/stdin", sql_path=sql_path)
    if result.returncode != 0:
        output = result.stderr.strip() or result.stdout.strip()
        raise ValueError(f"SQL execution failed (database may have been created empty): {output}")
    if result.stdout.strip():
        print(result.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, default=DEFAULT_HTML)
    parser.add_argument("--check", action="store_true", help="validate and summarize the HTML dictionary")
    parser.add_argument("--emit-sql", action="store_true", help="write database DDL and mock inserts to stdout")
    parser.add_argument("--emit-sql-file", type=Path, help="write the full script to a file instead of stdout")
    parser.add_argument("--execute", action="store_true", help="create the database and insert mocks in a SQL Server 2022 container")
    parser.add_argument("--resume-empty", action="store_true", help="resume only an empty partial database; never inserts into a database with rows")
    parser.add_argument("--archive-existing", action="store_true", help="rename an existing database aside before a fresh build; never drops data")
    parser.add_argument("--analytics-indexes", action="store_true", help="add nonclustered analytics indexes and refresh statistics (not in the dictionary)")
    parser.add_argument("--container", default="mssql-linux", help="Docker container name (default: mssql-linux)")
    parser.add_argument("--seed", type=int, default=20261123)
    parser.add_argument("--as-of", help="UTC ISO-8601 timestamp; defaults to current UTC time")
    parser.add_argument("--scale", type=int, help="multiply the 5/50 default row counts (200 => 1000 dimension / 10000 event rows)")
    parser.add_argument("--dimension-rows", type=int, help="rows per configuration/dimension table (default 5)")
    parser.add_argument("--event-rows", type=int, help="rows per event/log table (default 50)")
    parser.add_argument("--days", type=int, default=30, help="business-time window in days (default 30)")
    parser.add_argument("--batch-rows", type=int, default=500, help="rows per multi-row INSERT statement (max 1000)")
    args = parser.parse_args()

    temp_path: Optional[Path] = None
    try:
        if args.scale is not None:
            if args.dimension_rows is not None or args.event_rows is not None:
                raise ValueError("--scale cannot be combined with --dimension-rows/--event-rows")
            if args.scale < 1:
                raise ValueError("--scale must be positive")
            dimension_rows = 5 * args.scale
            event_rows = 50 * args.scale
        else:
            dimension_rows = 5 if args.dimension_rows is None else args.dimension_rows
            event_rows = 50 if args.event_rows is None else args.event_rows
        if dimension_rows < 1 or event_rows < 1:
            raise ValueError("row counts must be positive")
        if args.days < 1:
            raise ValueError("--days must be positive")
        if not 1 <= args.batch_rows <= 1000:
            raise ValueError("--batch-rows must be between 1 and 1000")
        tables = parse_dictionary(args.html)
        as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else datetime.now(timezone.utc)
        if as_of.tzinfo is None:
            raise ValueError("--as-of must include an explicit timezone")
        as_of = as_of.astimezone(timezone.utc)
        rows = sum(row for _, row in seed_row_counts(tables, dimension_rows, event_rows))

        if args.execute:
            with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as handle:
                temp_path = Path(handle.name)
                written = write_build_sql(
                    handle,
                    tables,
                    args.seed,
                    as_of,
                    dimension_rows,
                    event_rows,
                    args.resume_empty,
                    args.days,
                    args.batch_rows,
                    args.analytics_indexes,
                )
            execute_in_container(args.container, temp_path, tables, args.resume_empty, args.archive_existing)
            print(f"Created {DATABASE}: {len(tables)} tables, {sum(len(table.columns) for table in tables)} columns, {written} rows.")
        elif args.emit_sql_file:
            with args.emit_sql_file.open("w", encoding="utf-8") as handle:
                written = write_build_sql(
                    handle,
                    tables,
                    args.seed,
                    as_of,
                    dimension_rows,
                    event_rows,
                    False,
                    args.days,
                    args.batch_rows,
                    args.analytics_indexes,
                )
            print(f"Wrote {args.emit_sql_file} with {written} mock rows.")
        elif args.emit_sql:
            print(
                build_sql(
                    tables,
                    args.seed,
                    as_of,
                    dimension_rows,
                    event_rows,
                    False,
                    args.days,
                    args.batch_rows,
                    args.analytics_indexes,
                )
            )
        else:
            total_columns = sum(len(table.columns) for table in tables)
            events = sum(is_event_table(table) for table in tables)
            print(f"Validated {len(tables)} tables, {total_columns} columns; event-like tables: {events}.")
            print(f"Seed rows: {rows} (dimension {dimension_rows}, event {event_rows}, window {args.days}d); UTC as-of: {as_of.isoformat()}.")
            if not args.check:
                print("Use --emit-sql to generate DDL and inserts.")
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())