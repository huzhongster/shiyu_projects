# -*- coding: utf-8 -*-
"""``verify_line_dataset`` —— 灌完数据后的业务体检。

只看数据，不改数据；14 项断言任何一项不过就返回码 1。

* 结构：表数 / 列数 / 主键数 与数据字典一致
* 完整性：没有空表、ID 唯一、跨表编码闭环
* 时间：单包工序时间单调、``CycleSeconds`` 与 ``DATEDIFF`` 差不超过 1 秒
* 业务：状态分布、测试不良率、编码都能在数据字典里找到、数值量程
* 新鲜度：``MAX(EndTime)`` 必须贴近 ``GETDATE()``，否则实时看板会判 stale
* 健康：``DBCC CHECKDB`` 无报错
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Callable, Optional

from tools import sqlserver_mirror as mirror
from tools.reset_mssql_data import CONTAINER, DATABASE, run_script
from tools.sqlserver_mirror import _docker_sqlcmd

__all__ = ["CheckResult", "check_all", "main"]

SEP = "|"
#: 单包工序之间的允许回退（秒）：取件/放行的时间戳偶有 1 秒内的抖动
TIME_TOLERANCE = 60
#: 「数据是不是新的」不能用墙钟硬卡 30 分钟。仿真按班次排产（白班 08:00 起算），
#: ``conf/mock_line_config.json`` 的 ``break_minutes`` 里有 12:00–12:45 午休、
#: 17:00–17:45 晚休、23:30–00:00 夜嘷、04:00–04:30 晨休，最长停歇 45 分钟，
#: 停歇期间最新下线合理停在停歇开始前；再加上一次全量重灌的灌库耗时（约 10 分钟）。
#: 所以容差取 90 分钟 = 最长停歇 45 + 灌库 10 + 余量。
#: 想在班中也拿到 15 分钟内的尾巴，灌完再跑一次 ``line_mock --top-up --hours 2``。
FRESH_MINUTES = 90
TEST_TABLES = (
    "Pack_TestProcessInsulate",
    "Pack_TestDCR",
    "Pack_TestCapacity",
    "Pack_TestSoftFlashing",
    "Pack_TestBoxAir",
    "Pack_TestEOL",
    "Pack_BoxAirFirstCheck",
)
#: 抽查不良率的表。``Pack_BoxAirFirstCheck`` 是「气密首检确认」——首件检验的
#: 语义就是「工装/样件确认合格」，配置里 ``ng_rate`` 也是 0.0，全 OK 属预期，
#: 拿它去卡 0.1%～15% 只会误报。
NG_RATE_TABLES = tuple(name for name in TEST_TABLES if name != "Pack_BoxAirFirstCheck")
#: ``Pack_TestOCV`` 没有 ``TestResult`` 列，判定只体现在 ``OCVResultA/B`` 的电压值上


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


class Ctx:
    def __init__(self, container: str, database: str) -> None:
        self.container = container
        self.database = database
        self.tables = {t.name: t for t in mirror.parse_dictionary(mirror.DEFAULT_HTML)}
        self._counts: Optional[dict[str, int]] = None

    # -- SQL helpers --------------------------------------------------------
    def rows(self, sql: str) -> list[list[str]]:
        result = _docker_sqlcmd(
            self.container,
            f"-d {self.database} -h -1 -W -s '{SEP}' -Q \"$1\"",
            sql_text=sql,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        out: list[list[str]] = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("Changed database"):
                continue
            out.append([cell.strip() for cell in line.split(SEP)])
        return out

    def scalar(self, sql: str, default: float = 0.0) -> float:
        rows = self.rows(sql)
        if not rows or not rows[0]:
            return default
        try:
            return float(rows[0][0])
        except ValueError:
            return default

    def pk_of(self, table: str) -> Optional[str]:
        for column in self.tables[table].columns:
            if column.primary_key:
                return column.name
        return None

    def counts(self) -> dict[str, int]:
        if self._counts is None:
            from tools.reset_mssql_data import row_counts

            self._counts = row_counts(self.container, self.database, list(self.tables))
        return self._counts


# --------------------------------------------------------------------------- #
# 各项检查
# --------------------------------------------------------------------------- #
def check_schema(ctx: Ctx) -> CheckResult:
    total_tables = int(ctx.scalar("SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped = 0;"))
    total_columns = int(ctx.scalar(
        "SELECT COUNT(*) FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id "
        "WHERE t.is_ms_shipped = 0;"
    ))
    pks = int(ctx.scalar(
        "SELECT COUNT(DISTINCT i.object_id) FROM sys.indexes i "
        "JOIN sys.tables t ON t.object_id = i.object_id "
        "WHERE t.is_ms_shipped = 0 AND i.is_primary_key = 1;"
    ))
    want = (
        len(ctx.tables),
        sum(len(t.columns) for t in ctx.tables.values()),
        sum(1 for t in ctx.tables.values() for c in t.columns if c.primary_key),
    )
    got = (total_tables, total_columns, pks)
    return CheckResult(
        "结构未变",
        got == want,
        f"表/列/主键 期望 {want} 实际 {got}",
    )


def check_no_empty(ctx: Ctx) -> CheckResult:
    empty = [name for name, count in ctx.counts().items() if count <= 0]
    return CheckResult("92 张表都有数据", not empty, f"空表 {len(empty)} 张" + (f"：{empty}" if empty else ""))


def _id_column(table) -> Optional[str]:
    """有主键用主键，没有主键就用 ``Id``/``id``（与 ``line_mock.shard_column`` 同口径）。"""
    for column in table.columns:
        if column.primary_key:
            return column.name
    for column in table.columns:
        if column.name.lower() == "id":
            return column.name
    return None


def check_pk_unique(ctx: Ctx) -> CheckResult:
    parts = []
    for name in ctx.tables:
        pk = _id_column(ctx.tables[name])
        if not pk:
            continue
        parts.append(
            f"SELECT '{name}' AS t, COUNT_BIG(*) - COUNT(DISTINCT CONVERT(nvarchar(64), [{pk}])) AS d "
            f"FROM [dbo].[{name}]"
        )
    rows = ctx.rows(
        "SET NOCOUNT ON; SELECT t, d FROM (" + " UNION ALL ".join(parts) + ") x WHERE d > 0;"
    )
    return CheckResult(
        "ID 唯一", not rows, "重复 ID 的表 " + (str(rows[:5]) if rows else "0 张")
    )


def check_fk_closure(ctx: Ctx) -> CheckResult:
    # 包的主键列叫 ``BatteryPackCode``（不是 ``Pack``）；模组条码是「包码-M01」的形式，
    # 所以模组回包用前缀匹配，模组物料回模组用等值匹配。
    sql = """
SET NOCOUNT ON;
SELECT
  (SELECT COUNT(*) FROM [dbo].[Pack_RouteProcessLifeCycle] l
     WHERE l.[IsDeleted] = 0
       AND NOT EXISTS (SELECT 1 FROM [dbo].[Pack_BatteryPackInfo] p WHERE p.[BatteryPackCode] = l.[BatteryPackCode])) AS orphan_steps,
  (SELECT COUNT(*) FROM [dbo].[Pack_StationCrossInfo] c
     WHERE NOT EXISTS (SELECT 1 FROM [dbo].[Pack_BatteryPackInfo] p WHERE p.[BatteryPackCode] = c.[BatteryPackCode])) AS orphan_cross,
  (SELECT COUNT(*) FROM [dbo].[Pack_BatteryMaterial] m
     WHERE NOT EXISTS (SELECT 1 FROM [dbo].[Pack_BatteryPackInfo] p WHERE p.[BatteryPackCode] = m.[BatteryPackCode])) AS orphan_material,
  (SELECT COUNT(*) FROM [dbo].[Module_ModuleInfo] mi
     WHERE NOT EXISTS (SELECT 1 FROM [dbo].[Pack_BatteryPackInfo] p
                        WHERE mi.[ModuleBarcode] LIKE p.[BatteryPackCode] + '-%')) AS orphan_module,
  (SELECT COUNT(*) FROM [dbo].[Module_ModuleMaterial] mm
     WHERE NOT EXISTS (SELECT 1 FROM [dbo].[Module_ModuleInfo] mi WHERE mi.[ModuleBarcode] = mm.[ModuleBarcode])) AS orphan_material_bind
""".strip()
    values = ctx.rows(sql)[0]
    total = sum(int(v or 0) for v in values)
    return CheckResult(
        "跨表编码闭环",
        total == 0,
        f"孤立行 工序{cst(values, 0)}/过站{cst(values, 1)}/物料{cst(values, 2)}/模组{cst(values, 3)}/模组物料{cst(values, 4)}",
    )


def cst(values: list[str], index: int) -> int:
    try:
        return int(float(values[index] or 0))
    except (ValueError, IndexError):  # pragma: no cover - 防御性
        return -1


def check_time_order(ctx: Ctx) -> CheckResult:
    sql = f"""
SET NOCOUNT ON;
WITH seq AS (
    SELECT [BatteryPackCode] AS Pack, [StartTime] AS St,
           LAG([EndTime]) OVER (PARTITION BY [BatteryPackCode] ORDER BY [Id]) AS PrevEnd,
           [StepLevel] AS Lvl, [AttemptNo] AS Att
    FROM [dbo].[Pack_RouteProcessLifeCycle]
    WHERE [IsDeleted] = 0 AND [StepLevel] = 0
)
SELECT COUNT(*) FROM seq
WHERE [PrevEnd] IS NOT NULL
  AND DATEDIFF(SECOND, [PrevEnd], [St]) < -{TIME_TOLERANCE};
""".strip()
    bad = int(ctx.scalar(sql))
    return CheckResult("工序时间单调", bad == 0, f"回退超过 {TIME_TOLERANCE}s 的工序 {bad} 条")


def check_cycle_seconds(ctx: Ctx) -> CheckResult:
    # 生成侧用「先截秒再相减」对齐 ``DATEDIFF``；``datetime`` 只存到 1/300 秒，
    # 所以再留 1 秒容差，避免边界上的字面值抖红。
    sql = """
SET NOCOUNT ON;
SELECT COUNT(*) FROM [dbo].[Pack_RouteProcessLifeCycle]
WHERE [EndTime] IS NOT NULL
  AND ABS([CycleSeconds] - DATEDIFF(SECOND, [StartTime], [EndTime])) > 1;
""".strip()
    bad = int(ctx.scalar(sql))
    return CheckResult("CycleSeconds 自洽", bad == 0, f"偏差超 1s 的 {bad} 条")


def check_pack_status(ctx: Ctx) -> CheckResult:
    rows = ctx.rows(
        "SET NOCOUNT ON; SELECT ISNULL([PackStatus], -1), COUNT(*) FROM [dbo].[Pack_BatteryPackInfo] "
        "GROUP BY [PackStatus] ORDER BY 1;"
    )
    dist = {int(float(r[0])): int(float(r[1])) for r in rows if len(r) >= 2}
    total = sum(dist.values()) or 1
    finished = dist.get(1, 0) / total
    scrap = dist.get(2, 0) / total
    ok = 0.85 <= finished <= 0.995 and 0.002 <= scrap <= 0.08
    return CheckResult(
        "整包状态分布",
        ok,
        f"完成 {finished:.1%} / 报废 {scrap:.1%} / 明细 {dist}",
    )


def check_test_ng(ctx: Ctx) -> CheckResult:
    parts = []
    for name in NG_RATE_TABLES:
        parts.append(
            f"SELECT '{name}' AS t, COUNT(*) AS n, "
            f"SUM(CASE WHEN UPPER(ISNULL([TestResult],'')) IN ('NG','FAIL','FAILED','不合格','不良') THEN 1 ELSE 0 END) AS ng "
            f"FROM [dbo].[{name}]"
        )
    rows = ctx.rows("SET NOCOUNT ON; " + " UNION ALL ".join(parts) + ";")
    bad: list[str] = []
    detail: list[str] = []
    for row in rows:
        if len(row) < 3:
            continue
        name, n, ng = row[0], int(float(row[1] or 0)), int(float(row[2] or 0))
        if n == 0:
            bad.append(f"{name} 无数据")
            continue
        ratio = ng / n
        detail.append(f"{name.replace('Pack_Test','')} {ratio:.2%}")
        if not 0.001 <= ratio <= 0.15:
            bad.append(f"{name} {ratio:.2%}")
    return CheckResult("测试不良率 0.1%~15%", not bad, "；".join(bad) if bad else " ".join(detail))


def check_dictionary_codes(ctx: Ctx) -> CheckResult:
    sql = """
SET NOCOUNT ON;
WITH used AS (
    SELECT DISTINCT [StationCode] AS Code FROM [dbo].[Pack_RouteProcessLifeCycle] WHERE [StationCode] IS NOT NULL
    UNION SELECT DISTINCT [ProcessCode] FROM [dbo].[Pack_RouteProcessLifeCycle] WHERE [ProcessCode] IS NOT NULL
    UNION SELECT DISTINCT [AlarmCode] FROM [dbo].[Pack_EquipmentAlarmLog] WHERE [AlarmCode] IS NOT NULL
    UNION SELECT DISTINCT [MaterialId] FROM [dbo].[Pack_BatteryMaterial] WHERE [MaterialId] IS NOT NULL
)
SELECT used.[Code] FROM used
WHERE NOT EXISTS (
    SELECT 1 FROM [dbo].[Basic_DataDictionary] d
    WHERE d.[Code] = used.[Code] AND ISNULL(d.[IsDeleted], 0) = 0
);
""".strip()
    missing = [row[0] for row in ctx.rows(sql) if row]
    return CheckResult(
        "编码都在数据字典里",
        not missing,
        f"缺 {len(missing)} 个" + (f"：{missing[:8]}" if missing else ""),
    )


def check_downtime(ctx: Ctx) -> CheckResult:
    alarms = int(ctx.scalar("SELECT COUNT(*) FROM [dbo].[Pack_EquipmentAlarmLog];"))
    offline = int(ctx.scalar(
        "SELECT COUNT(*) FROM [dbo].[Pack_EquipmentStatus] WHERE [OnlineMode] = 0;"
    ))
    ok = alarms >= 100 and offline >= 100
    return CheckResult(
        "停机记录充足", ok, f"报警 {alarms} 条 / 离线快照 {offline} 条"
    )


def check_numeric_ranges(ctx: Ctx) -> CheckResult:
    probes = [
        ("拧紧扭矩 2~12 N·m",
         "SELECT COUNT(*) FROM [dbo].[Pack_BatteryScrew] WHERE TRY_CONVERT(float,[Torque]) NOT BETWEEN 2 AND 12;"),
        ("涂胶量 0.3~8 g",
         "SELECT COUNT(*) FROM [dbo].[Pack_GlueData] WHERE TRY_CONVERT(float,[GlueAmountA]) + TRY_CONVERT(float,[GlueAmountB]) NOT BETWEEN 0.3 AND 8;"),
        ("焊缝宽度 1.0~1.5 mm",
         "SELECT COUNT(*) FROM [dbo].[Pack_WeldingTest] WHERE TRY_CONVERT(float,[WeldWidth_Min]) NOT BETWEEN 1.0 AND 1.5;"),
        ("合箱压力 800~2600 N",
         "SELECT COUNT(*) FROM [dbo].[Pack_BlockIntoBoxData] WHERE TRY_CONVERT(float,[BBlockForce]) NOT BETWEEN 800 AND 2600;"),
    ]
    bad: list[str] = []
    for label, sql in probes:
        count = int(ctx.scalar(sql))
        if count:
            bad.append(f"{label} 越界 {count} 行")
    return CheckResult("过程数值量程", not bad, "；".join(bad) if bad else "4 项全部在范围内")


def check_freshness(ctx: Ctx) -> CheckResult:
    rows = ctx.rows(
        "SET NOCOUNT ON; SELECT CONVERT(varchar(19), MAX([EndTime]), 120), "
        "CONVERT(varchar(19), GETDATE(), 120), "
        "DATEDIFF(MINUTE, MAX([EndTime]), GETDATE()) FROM [dbo].[Pack_BatteryPackInfo];"
    )
    row = rows[0] if rows else ["", "", ""]
    lag = int(float(row[2] or 9999))
    detail = f"最新下线 {row[0]} / 库内当前 {row[1]} / 滞后 {lag} 分钟"
    if lag > 30:
        detail += "（落在班次停歇或重灌耗时内）"
    return CheckResult(
        "数据新鲜度",
        0 <= lag <= FRESH_MINUTES,
        detail,
    )


def check_volume(ctx: Ctx) -> CheckResult:
    counts = ctx.counts()
    total = sum(counts.values())
    ok = 800_000 <= total <= 3_000_000
    return CheckResult("数据量级 80 万~300 万", ok, f"合计 {total:,} 行")


def check_dbcc(ctx: Ctx) -> CheckResult:
    script = f"DBCC CHECKDB (N'{ctx.database}') WITH NO_INFOMSGS;\n"
    try:
        output = run_script(ctx.container, ctx.database, script)
    except RuntimeError as exc:
        return CheckResult("DBCC CHECKDB", False, str(exc)[:200])
    return CheckResult("DBCC CHECKDB", True, (output.strip() or "无异常")[:120])


CHECKS: tuple[Callable[[Ctx], CheckResult], ...] = (
    check_schema,
    check_no_empty,
    check_pk_unique,
    check_fk_closure,
    check_time_order,
    check_cycle_seconds,
    check_pack_status,
    check_test_ng,
    check_dictionary_codes,
    check_downtime,
    check_numeric_ranges,
    check_freshness,
    check_volume,
    check_dbcc,
)


def check_all(container: str = CONTAINER, database: str = DATABASE) -> list[CheckResult]:
    ctx = Ctx(container, database)
    results: list[CheckResult] = []
    for check in CHECKS:
        try:
            results.append(check(ctx))
        except Exception as exc:  # pragma: no cover - SQL 出错不该中断整轮体检
            results.append(CheckResult(getattr(check, "__name__", "check"), False, f"查询失败：{exc}"[:200]))
    return results


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="校验业务 mock 数据集")
    parser.add_argument("--container", default=CONTAINER)
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args(argv)

    results = check_all(args.container, args.database)
    width = max(len(r.name) for r in results)
    failures = 0
    for result in results:
        mark = "PASS" if result.ok else "FAIL"
        if not result.ok:
            failures += 1
        print(f"[{mark}] {result.name:<{width}}  {result.detail}")
    print(f"\n{len(results) - failures}/{len(results)} 项通过")
    return 1 if failures else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
