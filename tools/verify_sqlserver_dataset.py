#!/usr/bin/env python3
"""Verify the HSMES_FengMei_SH_MP dataset that ``tools/sqlserver_mirror.py`` loaded.

The script answers, in one pass:

* structural parity with the HTML data dictionary (tables, columns, PKs, descriptions);
* the planned row volume (dimension tables vs event tables);
* primary-key uniqueness (every PK is a single bigint column in this dictionary);
* that every populated datetime column stays inside the configured business window;
* that the analytics indexes exist and ``DBCC CHECKDB`` is clean;
* a few text2sql-style aggregate queries used as smoke tests.

Only the Python standard library and the running SQL Server container are required.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlserver_mirror import (  # noqa: E402
    DATABASE,
    DEFAULT_HTML,
    DATE_TYPES,
    _docker_sqlcmd,
    is_event_table,
    parse_dictionary,
    seed_row_counts,
)

PIPE = "-s '|'"


def run(sql: str, container: str) -> list[list[str]]:
    """Execute SQL and return the result rows split on the pipe separator."""

    result = _docker_sqlcmd(container, f"-h -1 -W {PIPE} -Q \"$1\"", sql_text=sql)
    if result.returncode != 0:
        raise SystemExit(f"query failed: {result.stderr.strip() or result.stdout.strip()}")
    rows = []
    for line in result.stdout.splitlines():
        line = line.rstrip()
        if not line or line.startswith("Changed database context"):
            continue
        rows.append([cell.strip() for cell in line.split("|")])
    return rows


def check(label: str, ok: bool, detail: str = "") -> bool:
    mark = "PASS" if ok else "FAIL"
    suffix = f" ({detail})" if detail else ""
    print(f"[{mark}] {label}{suffix}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, default=DEFAULT_HTML)
    parser.add_argument("--container", default="mssql-linux")
    parser.add_argument("--scale", type=int, default=200, help="row-count multiplier used for the load")
    parser.add_argument("--as-of", default=None, help="anchor timestamp (default: 2026-11-23T00:00:00Z, or now for business)")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--skip-checkdb", action="store_true", help="skip the expensive DBCC CHECKDB pass")
    parser.add_argument(
        "--profile",
        choices=("default", "business"),
        default="default",
        help="default = 均匀播种样本（精确行数）；business = tools.line_mock 生成的业务数据集",
    )
    args = parser.parse_args()

    business = args.profile == "business"
    if business:
        args.days = max(args.days, 90)
        if args.as_of is None:
            args.as_of = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif args.as_of is None:
        args.as_of = "2026-11-23T00:00:00Z"

    tables = parse_dictionary(args.html)
    dimension_rows = 5 * args.scale
    event_rows = 50 * args.scale
    expectations = {} if business else dict(seed_row_counts(tables, dimension_rows, event_rows))
    expected_total = sum(expectations.values())

    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")).astimezone(timezone.utc)
    window_start = as_of - timedelta(days=args.days)
    window_end = as_of + timedelta(days=1)  # one day of slack for rows stamped late on the last day

    failures = 0
    print(f"Verifying {DATABASE} (scale {args.scale}x, window {window_start:%Y-%m-%d} .. {as_of:%Y-%m-%d}Z)\n")

    # ---------------------------------------------------------------- structure
    rows = run(
        f"""SET NOCOUNT ON; USE [{DATABASE}];
SELECT
 (SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped=0),
 (SELECT COUNT(*) FROM sys.columns c JOIN sys.tables t ON t.object_id=c.object_id WHERE t.is_ms_shipped=0),
 (SELECT COUNT(*) FROM sys.key_constraints kc JOIN sys.tables t ON t.object_id=kc.parent_object_id
   WHERE t.is_ms_shipped=0 AND kc.type='PK'),
 (SELECT COUNT(*) FROM sys.extended_properties ep WHERE ep.name=N'MS_Description' AND ep.minor_id>0),
 (SELECT COUNT(*) FROM sys.indexes i JOIN sys.tables t ON t.object_id=i.object_id
   WHERE t.is_ms_shipped=0 AND i.type=2),
 (SELECT SUM(p.row_count) FROM sys.dm_db_partition_stats p JOIN sys.tables t ON t.object_id=p.object_id
   WHERE t.is_ms_shipped=0 AND p.index_id IN (0,1)),
 (SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped=0 AND name NOT LIKE N'MS%');
GO""",
        args.container,
    )
    db_tables, db_columns, db_pks, db_desc, db_indexes, db_rows = (int(value) for value in rows[0][:6])
    failures += not check("tables", db_tables == len(tables), f"{db_tables} vs dictionary {len(tables)}")
    failures += not check("columns", db_columns == sum(len(table.columns) for table in tables), str(db_columns))
    failures += not check("primary keys", db_pks == len(pk_tables(tables)), str(db_pks))
    failures += not check("column descriptions", db_desc > 0, str(db_desc))
    failures += not check(
        "analytics indexes",
        db_indexes >= sum(1 for table in tables if is_event_table(table)),
        f"{db_indexes} nonclustered, {sum(1 for table in tables if is_event_table(table))} event tables",
    )
    if business:
        failures += not check("total rows", db_rows > 100_000, f"{db_rows} rows in business dataset")
    else:
        failures += not check("total rows", db_rows == expected_total, f"{db_rows} vs planned {expected_total}")

    # ------------------------------------------------------------ per-table rows
    union = "\nUNION ALL ".join(
        f"SELECT N'{table.name}', COUNT(*) FROM [dbo].{quote(table.name)}" for table in tables
    )
    counts = {name: int(count) for name, count in run(f"SET NOCOUNT ON; USE [{DATABASE}]; {union};\nGO", args.container)}
    mismatched = [
        f"{name}: {counts.get(name, 0)} != {expected}"
        for name, expected in expectations.items()
        if counts.get(name, 0) != expected
    ]
    if business:
        empty = [name for name, count in counts.items() if not count]
        failures += not check("no empty table", not empty, "all populated" if not empty else str(empty[:5]))
    else:
        failures += not check(
            "row counts per table",
            not mismatched,
            "all match" if not mismatched else "; ".join(mismatched[:5]),
        )

    # --------------------------------------------------------- primary key uniq
    pk_union = "\nUNION ALL ".join(
        f"SELECT N'{table.name}', COUNT(*) - COUNT(DISTINCT {quote(column.name)}) "
        f"FROM [dbo].{quote(table.name)}"
        for table, column in pk_tables(tables)
    )
    duplicates = {
        name: int(dupes)
        for name, dupes in run(f"SET NOCOUNT ON; USE [{DATABASE}]; {pk_union};\nGO", args.container)
    }
    bad = [f"{name}={dupes}" for name, dupes in duplicates.items() if dupes]
    failures += not check(
        f"primary key uniqueness ({len(duplicates)} tables)", not bad, "no duplicates" if not bad else ", ".join(bad[:5])
    )

    # ------------------------------------------------------- business-time window
    probes = []
    for table in tables:
        column = next((c for c in table.columns if c.sql_type in DATE_TYPES and not c.primary_key), None)
        if column is not None:
            probes.append((table, column))
    window_sql = "\nUNION ALL ".join(
        f"SELECT N'{table.name}.{column.name}', "
        f"CONVERT(varchar(30), MIN({quote(column.name)}), 126), "
        f"CONVERT(varchar(30), MAX({quote(column.name)}), 126), COUNT(*) "
        f"FROM [dbo].{quote(table.name)} WHERE {quote(column.name)} IS NOT NULL"
        for table, column in probes
    )
    outside = []
    populated = 0
    for name, low, high, count in run(f"SET NOCOUNT ON; USE [{DATABASE}]; {window_sql};\nGO", args.container):
        if not low:
            continue
        populated += 1
        low_at = datetime.fromisoformat(low.replace(" ", "T"))
        high_at = datetime.fromisoformat(high.replace(" ", "T"))
        if low_at.tzinfo is None:
            low_at, high_at = low_at.replace(tzinfo=timezone.utc), high_at.replace(tzinfo=timezone.utc)
        if low_at < window_start or high_at > window_end:
            outside.append(f"{name} [{low} .. {high}]")
    failures += not check(
        f"datetime values inside the window ({populated} columns)",
        not outside,
        "all inside" if not outside else "; ".join(outside[:5]),
    )

    # -------------------------------------------------------------- text2sql smoke
    for label, sql in smoke_queries().items():
        try:
            rows = run(f"SET NOCOUNT ON; USE [{DATABASE}];\n{sql}\nGO", args.container)
        except SystemExit as error:  # pragma: no cover - surfaces as a failed check
            failures += not check(f"text2sql: {label}", False, str(error))
            continue
        failures += not check(f"text2sql: {label}", bool(rows), f"{len(rows)} result rows")
        for row in rows[:3]:
            print("        " + " | ".join(row))

    # ------------------------------------------------------------- DBCC CHECKDB
    if not args.skip_checkdb:
        result = _docker_sqlcmd(
            args.container,
            "-h -1 -W -Q \"$1\"",
            sql_text=f"SET NOCOUNT ON; DBCC CHECKDB(N'{DATABASE}') WITH NO_INFOMSGS;\nGO",
        )
        detail = (result.stderr.strip() or result.stdout.strip() or "no errors reported")
        failures += not check("DBCC CHECKDB", result.returncode == 0, detail[:200])

    print("\nRESULT:", "OK" if failures == 0 else f"{failures} check(s) failed")
    return 0 if failures == 0 else 1


def pk_tables(tables) -> list[tuple]:
    """Every table that declares a primary key, paired with its (single) key column."""

    pairs = []
    for table in tables:
        column = next((column for column in table.columns if column.primary_key), None)
        if column is not None:
            pairs.append((table, column))
    return pairs


def quote(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def smoke_queries() -> dict[str, str]:
    """Text2sql-shaped aggregates over the seeded tables (validated against the real columns)."""

    return {
        "daily output and NG events": """
SELECT TOP (5) CONVERT(varchar(10), StartTime, 120) AS day, COUNT(*) AS rows_produced,
       SUM(CASE WHEN NGCount > 0 THEN 1 ELSE 0 END) AS ng_rows,
       CAST(AVG(CycleSeconds) AS decimal(10,2)) AS avg_cycle_seconds
FROM [dbo].[Pack_RouteProcessLifeCycle]
WHERE StartTime >= DATEADD(day, -30, '2026-11-23T00:00:00')
GROUP BY CONVERT(varchar(10), StartTime, 120)
ORDER BY day DESC;""",
        "equipment throughput": """
SELECT TOP (5) EquipmentCode, COUNT(*) AS visits, SUM(NGCount) AS ng_events
FROM [dbo].[Pack_RouteProcessLifeCycle]
GROUP BY EquipmentCode
ORDER BY visits DESC;""",
        "work order completion": """
SELECT TOP (5) WorkOrderNo, COUNT(*) AS routing_steps, MAX(StepLevel) AS deepest_step
FROM [dbo].[Pack_RouteProcessLifeCycle]
GROUP BY WorkOrderNo
ORDER BY routing_steps DESC;""",
        "dimension join per work order": """
SELECT TOP (5) w.WorkOrderCode, COUNT(*) AS steps, SUM(l.NGCount) AS ng_events,
       CAST(AVG(l.CycleSeconds) AS decimal(10,2)) AS avg_cycle
FROM [dbo].[Pack_RouteProcessLifeCycle] AS l
JOIN [dbo].[Factory_WorkOrder] AS w ON w.WorkOrderCode = l.WorkOrderNo
GROUP BY w.WorkOrderCode
ORDER BY steps DESC;""",
    }


if __name__ == "__main__":
    raise SystemExit(main())
