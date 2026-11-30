# -*- coding: utf-8 -*-
"""``line_mock`` —— 按业务场景重建 92 张表的整库数据。

流程：``配置 → 排产仿真 → 行生成 → INSERT 脚本 → sqlcmd 灌库``。
全部是 INSERT，没有任何 DDL；清空是单独的 :mod:`tools.reset_mssql_data`。

常用姿势::

    python -m tools.line_mock --plan-only              # 只看仿真结果
    python -m tools.line_mock --emit-sql tmp/seed.sql  # 只生成脚本
    python -m tools.line_mock --reset --execute        # 清空 + 灌数
    python -m tools.line_mock --top-up --hours 6       # 补最近 6 小时
    python -m tools.line_mock --verify                 # 灌完体检
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Optional

from tools import sqlserver_mirror as mirror
from tools.line_model import day_serial, load_config
from tools.line_planner import build_plan
from tools.line_rows import ID_SPAN, build_rows, table_bases
from tools.reset_mssql_data import CONTAINER, DATABASE, reset_database, row_counts, run_script
from tools.sqlserver_mirror import _docker_sqlcmd

__all__ = [
    "DEFAULT_SCRIPT",
    "build_all",
    "emit_script",
    "execute_script",
    "main",
    "update_statistics",
]

DEFAULT_SCRIPT = Path("tmp/line_seed.sql")
#: 数据量大的表才值得重建索引
HEAVY_TABLES = (
    "Pack_RouteProcessLifeCycle",
    "Pack_StationCrossInfo",
    "Pack_BatteryPackInfo",
    "Module_CellOcvTestData",
    "Module_CellIncomingData",
    "Pack_TestCapacity",
    "Pack_TestEOL",
    "Pack_GlueData",
    "Pack_Welding",
    "Pack_BatteryScrew",
)


# --------------------------------------------------------------------------- #
# SQL 字面量
# --------------------------------------------------------------------------- #
def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):  # NaN / inf
            return "NULL"
        return f"{value:.6f}".rstrip("0").rstrip(".") or "0"
    if isinstance(value, dt.datetime):
        return "'" + value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}" + "'"
    if isinstance(value, dt.date):
        return "'" + value.strftime("%Y-%m-%d") + "'"
    if isinstance(value, (bytes, bytearray)):
        # varbinary 列（标签图片）只能走 0x 十六进制字面量。
        return "0x" + bytes(value).hex() if len(value) else "NULL"
    text = str(value).replace("'", "''")
    return f"N'{text}'"


def _insert_statement(table: str, columns: list[str], rows: list[dict]) -> str:
    head = f"INSERT INTO [dbo].[{table}] (" + ",".join(f"[{c}]" for c in columns) + ") VALUES\n"
    body = ",\n".join(
        "(" + ",".join(_literal(row.get(column)) for column in columns) + ")"
        for row in rows
    )
    return head + body + ";\n"


#: 这些列由数据库自己填，不能出现在 INSERT 列表里
_SERVER_SIDE_TYPES = ("timestamp", "rowversion")


def _columns_of(tables: dict[str, Any], name: str) -> list[str]:
    return [
        c.name
        for c in tables[name].columns
        if not c.identity and not c.sql_type.lower().startswith(_SERVER_SIDE_TYPES)
    ]


# --------------------------------------------------------------------------- #
# 生成
# --------------------------------------------------------------------------- #
#: 上一次 :func:`build_all` 的报告（``unknown_columns`` 等）
_BUILD_REPORT: dict[str, Any] = {}


def _print_unknown() -> None:
    """列出「代码里传了、但字典里没有」的列 —— 这类列会被静默丢弃。"""
    unknown = _BUILD_REPORT.get("unknown_columns") or {}
    if not unknown:
        print("列名检查：全部命中数据字典 ✅")
        return
    total = sum(len(keys) for keys in unknown.values())
    print(f"\n⚠ 有 {total} 个列名不在数据字典里，已丢弃：")
    for table, keys in sorted(unknown.items()):
        print(f"  {table}: {', '.join(keys)}")


def build_all(
    *,
    days: Optional[int] = None,
    as_of: Optional[dt.datetime] = None,
    seed: Optional[int] = None,
    cell_scale: float = 1.0,
) -> tuple[dict[str, Any], Any, dict[str, list[dict]]]:
    """``(表结构, 排产计划, 行)``。"""
    cfg = load_config()
    if days is not None:
        cfg = dataclasses.replace(cfg, days=days)
    tables = {t.name: t for t in mirror.parse_dictionary(mirror.DEFAULT_HTML)}
    plan = build_plan(cfg, as_of=as_of, seed=seed) if seed is not None else build_plan(cfg, as_of=as_of)
    rows = build_rows(plan, tables, cell_scale=cell_scale, report=_BUILD_REPORT)
    return tables, plan, rows


def emit_script(
    path: Path,
    tables: dict[str, Any],
    rows: dict[str, list[dict]],
    *,
    batch_rows: int = 500,
) -> dict[str, int]:
    """把行流式写成 INSERT 脚本，返回每张表的行数。"""
    batch_rows = max(1, min(batch_rows, 900))
    counts: dict[str, int] = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"USE [{DATABASE}];\nGO\n")
        handle.write("SET NOCOUNT ON;\n")
        handle.write("SET XACT_ABORT ON;\nGO\n")
        for name, bucket in rows.items():
            columns = _columns_of(tables, name)
            if not bucket or not columns:
                counts[name] = 0
                continue
            # 宽表减少每次 VALUES 的行数，避免单条语句过长
            size = max(50, min(batch_rows, 4000 // max(1, len(columns))))
            handle.write(f"PRINT '>> {name} {len(bucket)} rows';\nGO\n")
            for start in range(0, len(bucket), size):
                handle.write(_insert_statement(name, columns, bucket[start:start + size]))
                handle.write("GO\n")
            counts[name] = len(bucket)
            bucket.clear()
    return counts


# --------------------------------------------------------------------------- #
# 灌库
# --------------------------------------------------------------------------- #
def _set_recovery(container: str, database: str, model: str) -> None:
    run_script(container, database, f"ALTER DATABASE [{database}] SET RECOVERY {model};\n")


def _recovery_model(container: str, database: str) -> str:
    sql = f"SET NOCOUNT ON; SELECT recovery_model_desc FROM sys.databases WHERE name = N'{database}';"
    result = _docker_sqlcmd(container, f"-h -1 -W -Q \"$1\"", sql_text=sql)
    return (result.stdout.strip().splitlines() or ["SIMPLE"])[-1].strip() or "SIMPLE"


def execute_script(
    path: Path,
    *,
    container: str = CONTAINER,
    database: str = DATABASE,
    keep_recovery: bool = False,
) -> None:
    """``docker cp`` + ``sqlcmd -i`` 灌库；期间切 SIMPLE 模式控制日志增长。"""
    size_mb = path.stat().st_size / 1024 / 1024
    original = _recovery_model(container, database)
    if not keep_recovery and original.upper() != "SIMPLE":
        _set_recovery(container, database, "SIMPLE")
    try:
        remote = f"/tmp/{path.stem}.sql"
        subprocess.run(
            ["docker", "cp", str(path), f"{container}:{remote}"],
            check=True, capture_output=True, text=True,
        )
        print(f"  脚本 {size_mb:,.1f} MB 已送入容器，开始执行 …", flush=True)
        result = _docker_sqlcmd(container, f"-d {database} -i {remote} -b -r1")
        if result.returncode != 0:
            tail = (result.stderr or result.stdout).strip().splitlines()[-15:]
            raise RuntimeError("灌库失败：\n" + "\n".join(tail))
        subprocess.run(
            ["docker", "exec", container, "rm", "-f", remote], check=False, capture_output=True
        )
    finally:
        if not keep_recovery and original.upper() != "SIMPLE":
            _set_recovery(container, database, original)


def update_statistics(
    tables: Iterable[str],
    *,
    container: str = CONTAINER,
    database: str = DATABASE,
    fullscan: bool = True,
    rebuild_indexes: bool = False,
) -> None:
    names = list(tables)
    if not names:
        return
    option = "FULLSCAN" if fullscan else "SAMPLE 50 PERCENT"
    lines = ["SET NOCOUNT ON;"]
    for name in names:
        lines.append(f"UPDATE STATISTICS [dbo].[{name}] WITH {option};")
        if rebuild_indexes and name in HEAVY_TABLES:
            lines.append(f"ALTER INDEX ALL ON [dbo].[{name}] REBUILD WITH (ONLINE = OFF);")
    run_script(container, database, "\n".join(lines) + "\n")


def db_now(container: str = CONTAINER, database: str = DATABASE) -> Optional[dt.datetime]:
    """读数据库所在容器的当前时间（容器是 UTC，宿主机是 CST，相差 8 小时）。"""
    sql = "SET NOCOUNT ON; SELECT CONVERT(varchar(23), GETDATE(), 121);"
    try:
        result = _docker_sqlcmd(container, f"-d {database} -h -1 -W -Q \"$1\"", sql_text=sql)
    except Exception:  # pragma: no cover - 数据库不可用
        return None
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        line = line.strip()
        if len(line) >= 19 and line[:4].isdigit():
            try:
                return dt.datetime.fromisoformat(line)
            except ValueError:  # pragma: no cover - 防御性
                continue
    return None


def resolve_as_of(value: Optional[str], container: str = CONTAINER) -> dt.datetime:
    """``--as-of``：默认 ``db``（跟 ``GETDATE()`` 对齐），也接受 ``host`` / ISO 时间。"""
    if value and value.lower() not in ("db", "database"):
        if value.lower() in ("now", "host"):
            return dt.datetime.now()
        return dt.datetime.fromisoformat(value)
    moment = db_now(container)
    return moment or dt.datetime.now()


def _print_clock(as_of: dt.datetime) -> None:
    print(f"  仿真锚点 as_of   {as_of:%Y-%m-%d %H:%M:%S}（数据库时钟）")
    host = dt.datetime.now()
    offset = (host - as_of).total_seconds() / 3600
    if abs(offset) >= 0.25:
        print(f"  注意：宿主机 {host:%Y-%m-%d %H:%M:%S} 与库内时钟相差 {offset:+.1f} 小时，已按库内时钟对齐")


def shard_column(tables: dict[str, Any], name: str) -> Optional[str]:
    """这张表按哪一列做「天 × 表」分片。

    有声明主键就用主键；没有主键的 27 张表（``Print_*``、``Module_*``、
    ``Factory_*``…）用它们的 ``Id``/``id`` 列 —— ``RowBuilder.row()`` 对这两类表
    用的是同一个 ``IdAllocator``，所以分片区间完全对得上。

    既没主键也没 ``id`` 列的（目前只有静态表 ``Print_MigrationHistory``）返回
    ``None``：``--top-up`` 既不会删它、也不会重插它，保持库里原样。

    ``keep_days()`` 和 ``purge_days()`` 必须用同一个函数，否则就会出现
    「删了一半、插了全部」——2026-11-25 那次 top-up 行数从 140 万涨到 225 万
    就是这么来的。
    """
    table = tables[name]
    for column in table.columns:
        if column.primary_key:
            return column.name
    for column in table.columns:
        if column.name.lower() == "id":
            return column.name
    return None


def _top_up_days(plan, hours: int) -> list[dt.date]:
    """最近 ``hours`` 小时覆盖到的生产日（含当天）。"""
    cutoff = (plan.as_of - dt.timedelta(hours=hours)).date()
    return [day for day in plan.days if day >= cutoff]


def keep_days(rows: dict[str, list[dict]], tables: dict[str, Any],
              days: Iterable[dt.date]) -> dict[str, int]:
    """只保留这些天的行：按 ID 里的 ``day_serial`` 判断，全程不用时间戳。"""
    wanted = {day_serial(day) for day in days}
    kept: dict[str, int] = {}
    for name, bucket in rows.items():
        column = shard_column(tables, name)
        if column is None:
            # 静态主数据不参与 top-up：库里已有的行保持不动
            bucket.clear()
            kept[name] = 0
            continue
        if not bucket:
            kept[name] = 0
            continue
        bucket[:] = [row for row in bucket if row.get(column, 0) // 10_000_000 in wanted]
        kept[name] = len(bucket)
    return kept


def purge_days(tables: dict[str, Any], days: Iterable[dt.date],
               *, container: str = CONTAINER, database: str = DATABASE) -> list[str]:
    """按 ID 分区删掉这些天的行（``--top-up`` 的前置动作）。"""
    bases = table_bases(tables)
    targets = list(days)
    if not targets:
        return []
    lines = ["SET NOCOUNT ON;"]
    touched: list[str] = []
    for name, base in bases.items():
        column = shard_column(tables, name)
        if column is None:
            continue
        for day in targets:
            lo = day_serial(day) * 10_000_000 + base
            hi = lo + ID_SPAN - 1
            lines.append(f"DELETE FROM [dbo].[{name}] WHERE [{column}] BETWEEN {lo} AND {hi};")
        touched.append(name)
    run_script(container, database, "\n".join(lines) + "\n")
    return touched


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print_plan(plan) -> None:
    stats = plan.stats()
    print("排产仿真：")
    for key in ("days", "packs", "per_day", "work_minutes", "top_steps", "stop_count",
                "downtime_minutes", "scrap_rate", "avg_lead_minutes", "calls"):
        print(f"  {key:20s} {stats.get(key)}")
    print(f"  {'pack_status':20s} {stats.get('pack_status')}")


def _print_counts(counts: dict[str, int], top: int = 15) -> None:
    total = sum(counts.values())
    print(f"\n行数合计 {total:,}（{len(counts)} 张表）")
    for name, count in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:top]:
        print(f"  {name:34s} {count:>10,}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="按业务场景重建整库 mock 数据")
    parser.add_argument("--container", default=CONTAINER)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--days", type=int, default=None, help="覆盖配置窗口天数")
    parser.add_argument("--as-of", default="db",
                        help="仿真截止时间：db（默认，用 GETDATE()）/ host / ISO 时间")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--cell-scale", type=float, default=1.0, help="电芯明细抽样比例")
    parser.add_argument("--batch-rows", type=int, default=500)
    parser.add_argument("--script", default=str(DEFAULT_SCRIPT), help="生成的 SQL 文件")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--emit-sql", action="store_true")
    parser.add_argument("--reset", action="store_true", help="灌数前清空整库")
    parser.add_argument("--execute", action="store_true", help="真的灌进数据库")
    parser.add_argument("--top-up", action="store_true", help="只重灌最近 N 小时")
    parser.add_argument("--hours", type=int, default=6)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--rebuild-indexes", action="store_true")
    args = parser.parse_args(argv)

    as_of = resolve_as_of(args.as_of, args.container)

    if args.verify:
        counts = row_counts(args.container, args.database)
        _print_counts(counts, top=20)
        empty = [name for name, count in counts.items() if not count]
        print(f"\n空表 {len(empty)} 张" + (f"：{empty}" if empty else " ✅"))
        return 0

    print(f"加载配置 + 排产仿真（as_of={as_of:%Y-%m-%d %H:%M:%S}）…", flush=True)
    _print_clock(as_of)
    tables, plan, rows = build_all(
        days=args.days, as_of=as_of, seed=args.seed, cell_scale=args.cell_scale
    )
    _print_plan(plan)
    _print_unknown()

    days = plan.days
    if args.top_up:
        days = _top_up_days(plan, args.hours)
        print(f"\n--top-up：只重灌 {len(days)} 天（{days[0]} → {days[-1]}）")
        kept = keep_days(rows, tables, days)
        _print_counts(kept)

    if args.plan_only:
        _print_counts({name: len(bucket) for name, bucket in rows.items()})
        return 0

    script = Path(args.script)
    print(f"\n生成 INSERT 脚本 → {script}")
    counts = emit_script(script, tables, rows, batch_rows=args.batch_rows)
    _print_counts(counts)
    print(f"脚本大小 {script.stat().st_size / 1024 / 1024:,.1f} MB")

    if not (args.emit_sql or args.execute or args.reset):
        print("\n[dry-run] 加 --execute 才会灌库")
        return 0

    if args.reset:
        print("\n清空整库 …")
        before, after = reset_database(args.container, args.database, confirm=True)
        print(f"  清空 {sum(before.values()):,} 行 → 剩余 {sum(after.values()):,} 行")
    elif args.top_up:
        print("\n按 Id 分区删除待重灌的天 …")
        touched = purge_days(tables, days, container=args.container, database=args.database)
        print(f"  已清理 {len(touched)} 张表")

    if args.execute:
        print("\n开始灌库 …", flush=True)
        started = dt.datetime.now()
        execute_script(script, container=args.container, database=args.database)
        print(f"  完成，用时 {(dt.datetime.now() - started).total_seconds():.0f}s")
        update_statistics(
            list(HEAVY_TABLES),
            container=args.container,
            database=args.database,
            rebuild_indexes=args.rebuild_indexes,
        )
        counts = row_counts(args.container, args.database)
        _print_counts(counts, top=12)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
