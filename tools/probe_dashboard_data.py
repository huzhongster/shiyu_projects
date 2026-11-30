#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看板改造前的**数据探查**（只读，仅 SELECT）。

为什么要有这个脚本：`/api/v1/dashboard/overview` 的每一段 KPI 口径都依赖
几个无法从字典判断的事实 —— 库里到底有多少天数据、`BatteryPackCode` 唯不唯一、
`Pack_StationCrossInfo` 的进出站是「一行一对」还是「两行一进一出」、
`EquipmentStatus` 是自由文本还是稳定枚举。这些问题猜错一个，看板就会上一个
说不清的数字。所以先探查、把结论写进 `conf/dashboard_targets.json` 和
`services/dashboard_service.py` 的注释里，再写指标。

用法::

    python tools/probe_dashboard_data.py            # 全部探查
    python tools/probe_dashboard_data.py --only span,dedupe

输出是「分节 + 关键结论」，不是机器可读格式：这份结果要贴进方案文档与代码注释。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills" / "_shared"))

import dbkit  # noqa: E402  路径置入之后才能导入


def run(sql: str, *, max_rows: int = 200, label: str = "") -> list[dict[str, Any]]:
    """执行一条只读 SQL 并返回 dict 行；失败直接抛出（探查阶段不吞错）。"""
    check = dbkit.guard(sql)
    if not check.ok:
        raise SystemExit(f"[{label}] SQL 未过只读守卫：{check.errors}")
    result = dbkit.query(sql, max_rows=max_rows)
    if not result.ok:
        raise SystemExit(f"[{label}] 执行失败：{result.message}")
    return result.as_dicts()


def show(label: str, rows: list[dict[str, Any]], *, limit: int = 30) -> None:
    print(f"\n=== {label} ===")
    if not rows:
        print("  (无数据)")
        return
    headers = list(rows[0].keys())
    print("  " + " | ".join(headers))
    for row in rows[:limit]:
        print("  " + " | ".join("" if row[h] is None else str(row[h]) for h in headers))
    if len(rows) > limit:
        print(f"  … 共 {len(rows)} 行")


# ------------------------------------------------------------------ 探查项

def probe_version() -> None:
    show("0. SQL Server 版本", run("SELECT @@VERSION AS v", label="version"))


def probe_span() -> None:
    """库里有多少天真实下线数据 —— 决定「近 30 天」窗口是不是空的。"""
    rows = run(
        """
SELECT MIN(EndTime) AS FirstOut,
       MAX(EndTime) AS LastOut,
       COUNT(*) AS FinishedRows,
       COUNT(DISTINCT CAST(EndTime AS date)) AS DaysWithOutput
FROM [Pack_BatteryPackInfo]
WHERE [IsDeleted] = 0 AND [PackStatus] = 1 AND [EndTime] IS NOT NULL
""",
        label="span",
    )
    show("1. 下线数据时间跨度（PackStatus=1）", rows)


def probe_daily() -> None:
    """近 30 天每日下线量 —— 看数据密度与周末/停机造成的尖刺。"""
    rows = run(
        """
SELECT CAST([EndTime] AS date) AS D, COUNT(DISTINCT [BatteryPackCode]) AS Packs
FROM [Pack_BatteryPackInfo]
WHERE [IsDeleted] = 0 AND [PackStatus] = 1
  AND [EndTime] >= DATEADD(DAY, -30, CAST(GETDATE() AS date))
GROUP BY CAST([EndTime] AS date)
ORDER BY D DESC
""",
        label="daily",
    )
    show("2. 近 30 天每日下线包数", rows, limit=32)


def probe_dedupe() -> None:
    """BatteryPackCode 是否唯一 —— 不唯一则所有计数必须 DISTINCT。"""
    rows = run(
        """
SELECT COUNT(*) AS TotalRows,
       COUNT(DISTINCT [BatteryPackCode]) AS DistinctCodes,
       (SELECT COUNT(*) FROM (
           SELECT [BatteryPackCode] FROM [Pack_BatteryPackInfo]
           WHERE [IsDeleted] = 0
           GROUP BY [BatteryPackCode] HAVING COUNT(*) > 1
       ) d) AS DuplicatedCodes
FROM [Pack_BatteryPackInfo] WHERE [IsDeleted] = 0
""",
        label="dedupe",
    )
    show("3. Pack_BatteryPackInfo 条码唯一性", rows)


def probe_status() -> None:
    rows = run(
        """
SELECT [PackStatus], COUNT(*) AS Rows
FROM [Pack_BatteryPackInfo]
WHERE [IsDeleted] = 0
GROUP BY [PackStatus] ORDER BY Rows DESC
""",
        label="packstatus",
    )
    show("4. PackStatus 分布（0生产中/1完成/2NG/3返修上线）", rows)


def probe_cross() -> None:
    """进出站是一条行还是两行 —— 决定停留时长用同行 DATEDIFF 还是配对事件。"""
    rows = run(
        """
SELECT [Type], COUNT(*) AS Rows,
       SUM(CASE WHEN [OutBoundTime] IS NULL THEN 1 ELSE 0 END) AS MissingOut,
       SUM(CASE WHEN [InBoundTime] IS NULL THEN 1 ELSE 0 END) AS MissingIn,
       COUNT(DISTINCT [BatteryPackCode]) AS Packs
FROM [Pack_StationCrossInfo]
WHERE [IsDeleted] = 0
  AND [InBoundTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
GROUP BY [Type] ORDER BY Rows DESC
""",
        label="cross",
    )
    show("5. Pack_StationCrossInfo 近 7 天 Type 与空值分布", rows)

    show(
        "5b. 同一包的连续进出站样例（判断配对模型）",
        run(
            """
SELECT TOP 12 [BatteryPackCode], [StationCode], [Type], [InBoundTime], [OutBoundTime]
FROM [Pack_StationCrossInfo]
WHERE [IsDeleted] = 0 AND [BatteryPackCode] = (
    SELECT TOP 1 [BatteryPackCode] FROM [Pack_StationCrossInfo]
    WHERE [IsDeleted] = 0 AND [OutBoundTime] IS NOT NULL
    ORDER BY [Id] DESC
)
ORDER BY [InBoundTime], [Type]
""",
            label="cross-sample",
        ),
    )

    show(
        "5c. 有出站时间的行占「入站行」比例（判断停留时长可算率）",
        run(
            """
SELECT COUNT(*) AS InRows,
       SUM(CASE WHEN [OutBoundTime] IS NOT NULL THEN 1 ELSE 0 END) AS WithOut,
       CAST(100.0 * SUM(CASE WHEN [OutBoundTime] IS NOT NULL THEN 1 ELSE 0 END)
            / NULLIF(COUNT(*), 0) AS decimal(5,2)) AS PctWithOut
FROM [Pack_StationCrossInfo]
WHERE [IsDeleted] = 0 AND [Type] = 1
  AND [InBoundTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
""",
            label="cross-dwell",
        ),
    )


def probe_equipment_status() -> None:
    """EquipmentStatus 是自由文本还是枚举 —— 决定可用率代理能不能做。"""
    rows = run(
        """
SELECT TOP 40 [EquipmentStatus], COUNT(*) AS Rows,
       COUNT(DISTINCT [EquipmentCode]) AS Equipments
FROM [Pack_EquipmentStatus]
WHERE [IsDeleted] = 0
  AND [CreateTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
GROUP BY [EquipmentStatus] ORDER BY Rows DESC
""",
        label="equipment-status",
    )
    show("6. Pack_EquipmentStatus 近 7 天状态值域", rows)

    show(
        "6b. 设备状态表近 7 天规模（判断是快照还是变更流）",
        run(
            """
SELECT COUNT(*) AS Rows,
       COUNT(DISTINCT [EquipmentCode]) AS Equipments,
       COUNT(DISTINCT CAST([CreateTime] AS date)) AS Days,
       MIN([CreateTime]) AS FirstRow,
       MAX([CreateTime]) AS LastRow
FROM [Pack_EquipmentStatus]
WHERE [IsDeleted] = 0
  AND [CreateTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
""",
            label="equipment-size",
        ),
    )


def probe_test_results() -> None:
    """六张测试表的 TestResult 取值域 —— UPPER() 归一化前先看真实写法。"""
    tables = (
        "Pack_TestEOL",
        "Pack_TestBoxAir",
        "Pack_TestDCR",
        "Pack_TestCapacity",
        "Pack_TestProcessInsulate",
        "Pack_TestSoftFlashing",
    )
    parts = []
    for table in tables:
        parts.append(
            f"""SELECT '{table}' AS T, [TestResult] AS R, COUNT(*) AS N
FROM [{table}]
WHERE [IsDeleted] = 0 AND [StartTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
GROUP BY [TestResult]"""
        )
    show(
        "7. 六张测试表 TestResult 值域（近 7 天）",
        run("\nUNION ALL\n".join(parts) + "\nORDER BY T, N DESC", label="testresult"),
        limit=60,
    )


def probe_lifecycle() -> None:
    show(
        "8. 生命周期表近 7 天结构（StepLevel / Status / Result / 返修信号）",
        run(
            """
SELECT [StepLevel], [Status], [Result], COUNT(*) AS Rows,
       COUNT(DISTINCT [BatteryPackCode]) AS Packs,
       SUM(CASE WHEN [AttemptNo] > 1 THEN 1 ELSE 0 END) AS Retried,
       SUM(CASE WHEN [ReworkId] IS NOT NULL THEN 1 ELSE 0 END) AS ReworkRows
FROM [Pack_RouteProcessLifeCycle]
WHERE [IsDeleted] = 0
  AND [StartTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
GROUP BY [StepLevel], [Status], [Result]
ORDER BY Rows DESC
""",
            label="lifecycle",
        ),
    )

    show(
        "8b. CycleSeconds 可用率（StepLevel=0 且 Status=2）",
        run(
            """
SELECT COUNT(*) AS Rows,
       SUM(CASE WHEN [CycleSeconds] IS NOT NULL THEN 1 ELSE 0 END) AS WithCycle,
       AVG(TRY_CONVERT(float, [CycleSeconds])) AS AvgCycle
FROM [Pack_RouteProcessLifeCycle]
WHERE [IsDeleted] = 0 AND [StepLevel] = 0 AND [Status] = 2
  AND [StartTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
""",
            label="cycle",
        ),
    )


def probe_station_dim() -> None:
    """工站/设备编码命名在两套表里不同（WorkstationCode vs StationCode），先确认规模。"""
    show(
        "9. 工站维度与节拍候选（近 7 天 StepLevel=0）",
        run(
            """
SELECT TOP 15 [StationCode], [ProcessName],
       COUNT(*) AS Steps,
       CAST(AVG(TRY_CONVERT(float, [CycleSeconds])) AS decimal(10,1)) AS AvgCycleS
FROM [Pack_RouteProcessLifeCycle]
WHERE [IsDeleted] = 0 AND [StepLevel] = 0 AND [Status] = 2
  AND [CycleSeconds] IS NOT NULL
  AND [StartTime] >= DATEADD(DAY, -7, CAST(GETDATE() AS date))
GROUP BY [StationCode], [ProcessName]
ORDER BY Steps DESC
""",
            label="station-dim",
        ),
    )


PROBES: dict[str, Callable[[], None]] = {
    "version": probe_version,
    "span": probe_span,
    "daily": probe_daily,
    "dedupe": probe_dedupe,
    "status": probe_status,
    "cross": probe_cross,
    "equipment": probe_equipment_status,
    "test": probe_test_results,
    "lifecycle": probe_lifecycle,
    "station": probe_station_dim,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="看板改造前的只读数据探查")
    parser.add_argument(
        "--only",
        default="",
        help=f"逗号分隔，可选：{', '.join(PROBES)}；默认全部",
    )
    args = parser.parse_args(argv)

    selected = [s.strip() for s in args.only.split(",") if s.strip()] or list(PROBES)
    unknown = [s for s in selected if s not in PROBES]
    if unknown:
        raise SystemExit(f"未知探查项：{', '.join(unknown)}")

    if not dbkit.has_db():
        raise SystemExit(f"未配置数据库口令：{dbkit.reason_unavailable()}")
    print(f"驱动：{', '.join(dbkit.drivers()) or '无'}")

    for name in selected:
        PROBES[name]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
