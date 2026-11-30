# -*- coding: utf-8 -*-
"""``reset_mssql_data`` —— 只清数据、不动结构的清库工具。

安全约束（都是硬编码的，防止手滑）：

* 库名必须在白名单 ``ALLOWED_DATABASES`` 里，且必须显式 ``--confirm``；
* 只发 ``TRUNCATE TABLE`` / ``DELETE FROM``，绝不发 ``DROP`` / ``ALTER`` / ``CREATE``；
* 先数一遍行数，清完再数一遍，两次都打印出来；
* 最后跑 ``DBCC CHECKDB WITH NO_INFOMSGS`` 确认库还是健康的。

用法::

    python -m tools.reset_mssql_data --check          # 只看行数
    python -m tools.reset_mssql_data --confirm        # 真的清空
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable, Optional

from tools.sqlserver_mirror import DATABASE, _docker_sqlcmd

__all__ = [
    "ALLOWED_DATABASES",
    "list_tables",
    "row_counts",
    "reset_database",
    "run_script",
]

CONTAINER = "mssql-linux"
ALLOWED_DATABASES = frozenset({DATABASE})

#: 这些表不参与清空（目前没有，占位以便将来加维表）
PROTECTED_TABLES: frozenset[str] = frozenset()


def _check_database(database: str) -> str:
    if database not in ALLOWED_DATABASES:
        raise SystemExit(
            f"拒绝操作数据库 {database!r}；只允许 {sorted(ALLOWED_DATABASES)}"
        )
    return database


def run_script(container: str, database: str, script: str) -> str:
    """把一段 T-SQL 送进容器里的 sqlcmd 执行，返回 stdout。"""
    _check_database(database)
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "script.sql"
        local.write_text(script, encoding="utf-8")
        remote = f"/tmp/{Path(tmp).name}.sql"
        subprocess.run(
            ["docker", "cp", str(local), f"{container}:{remote}"],
            check=True, capture_output=True, text=True,
        )
        result = _docker_sqlcmd(container, f"-d {database} -i {remote} -h -1 -W")
        if result.returncode != 0:
            raise RuntimeError(
                f"sqlcmd 执行失败: {result.stderr.strip() or result.stdout.strip()}"
            )
        return result.stdout


def list_tables(container: str, database: str) -> list[str]:
    """按名称排序列出库里的用户表。"""
    sql = (
        "SET NOCOUNT ON; "
        "SELECT name FROM sys.tables WHERE is_ms_shipped = 0 ORDER BY name;"
    )
    result = _docker_sqlcmd(
        container, f"-d {database} -h -1 -W -Q \"$1\"", sql_text=sql
    )
    if result.returncode != 0:
        raise RuntimeError(f"读取表清单失败: {result.stderr.strip()}")
    tables: list[str] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("Changed database context"):
            continue
        tables.append(line)
    return tables


def row_counts(container: str, database: str, tables: Optional[Iterable[str]] = None) -> dict[str, int]:
    """逐表统计行数（``sys.dm_db_partition_stats``，比 COUNT(*) 快得多）。"""
    names = list(tables) if tables is not None else list_tables(container, database)
    if not names:
        return {}
    union = " UNION ALL ".join(
        f"SELECT N'{name}' AS t, SUM(p.rows) AS c FROM sys.partitions p "
        f"JOIN sys.tables tb ON tb.object_id = p.object_id "
        f"WHERE tb.name = N'{name}' AND p.index_id IN (0, 1)"
        for name in names
    )
    sql = f"SET NOCOUNT ON; SELECT t, ISNULL(c, 0) FROM ({union}) x ORDER BY t;"
    result = _docker_sqlcmd(
        container, f"-d {database} -h -1 -W -s '|' -Q \"$1\"", sql_text=sql
    )
    if result.returncode != 0:
        raise RuntimeError(f"统计行数失败: {result.stderr.strip()}")
    out: dict[str, int] = {}
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or "|" not in line or line.startswith("Changed database context"):
            continue
        name, count = line.split("|", 1)
        try:
            out[name.strip()] = int(count.strip())
        except ValueError:  # pragma: no cover - 防御性
            continue
    return out


def _truncate_script(tables: list[str]) -> str:
    """逐表 TRUNCATE，失败（外键等）就退回 DELETE，不影响其它表。"""
    lines = ["SET NOCOUNT ON;", "SET XACT_ABORT OFF;"]
    for name in tables:
        lines.append(
            "BEGIN TRY TRUNCATE TABLE [dbo].[{0}]; END TRY "
            "BEGIN CATCH DELETE FROM [dbo].[{0}]; END CATCH;".format(name)
        )
    return "\n".join(lines) + "\n"


def _delete_script(tables: list[str]) -> str:
    lines = ["SET NOCOUNT ON;"]
    lines.extend(f"DELETE FROM [dbo].[{name}];" for name in tables)
    return "\n".join(lines) + "\n"


def reset_database(
    container: str = CONTAINER,
    database: str = DATABASE,
    *,
    confirm: bool = False,
    keep: Iterable[str] = (),
) -> tuple[dict[str, int], dict[str, int]]:
    """清空 ``database`` 里所有表的数据，返回 ``(清空前, 清空后)`` 行数。"""
    _check_database(database)
    kept = set(PROTECTED_TABLES) | set(keep)
    tables = [name for name in list_tables(container, database) if name not in kept]
    if not tables:
        raise SystemExit("没有可清空的表")

    before = row_counts(container, database, tables)
    if not confirm:
        return before, before

    run_script(container, database, _truncate_script(tables))
    after = row_counts(container, database, tables)
    leftover = {name: count for name, count in after.items() if count}
    if leftover:
        run_script(container, database, _delete_script(list(leftover)))
        after = row_counts(container, database, tables)
    return before, after


def _print_counts(title: str, counts: dict[str, int], limit: Optional[int] = None) -> None:
    total = sum(counts.values())
    print(f"\n{title}：{len(counts)} 张表，共 {total:,} 行")
    items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    for name, count in items[: limit or len(items)]:
        print(f"  {name:34s} {count:>10,}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="清空 SQL Server 库里的全部数据")
    parser.add_argument("--container", default=CONTAINER)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--confirm", action="store_true", help="真的执行清空")
    parser.add_argument("--check", action="store_true", help="只统计行数")
    parser.add_argument("--keep", nargs="*", default=[], help="保留数据的表名")
    parser.add_argument("--top", type=int, default=0, help="只打印前 N 张表")
    args = parser.parse_args(argv)

    _check_database(args.database)
    before, after = reset_database(
        args.container, args.database, confirm=args.confirm, keep=args.keep
    )
    _print_counts("清空前", before, args.top or None)
    if not args.confirm:
        print("\n[dry-run] 加 --confirm 才会真的清空")
        return 0
    _print_counts("清空后", after, args.top or None)
    left = sum(after.values())
    if left:
        print(f"\n警告：仍有 {left:,} 行残留")
        return 1
    print("\nDBCC CHECKDB …")
    try:
        run_script(
            args.container,
            args.database,
            f"DBCC CHECKDB (N'{args.database}') WITH NO_INFOMSGS;\n",
        )
        print("DBCC CHECKDB 通过")
    except RuntimeError as exc:  # pragma: no cover - 需要真实数据库
        print(f"DBCC CHECKDB 失败: {exc}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
