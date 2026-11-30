# -*- coding: utf-8 -*-
"""工步生命周期分析（`Pack_RouteProcessLifeCycle`）。

口径来源：``skills/fmg-mes-lifecycle/SKILL.md``

* 一条记录 = 一次工步执行；`ExecutionId` = 一次上线、`StationVisitId` = 一次进站；
* 节拍只取 `StepLevel = 0` 且用 `CycleSeconds`，不要用 `EndTime - StartTime` 重算；
* 重复进站判定：同 `ExecutionId+StationVisitId+StationCode+StepKey` 多于一条；
  `min(AttemptNo) == max(AttemptNo)` → 重复提交，`max > min` → 正常重试；
* 悬空：`Status = 1` 且开始时间早于「现在 - N 小时」。
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

_d = os.path.dirname(os.path.abspath(__file__))
while True:
    _p = os.path.join(_d, "skills", "_shared")
    if os.path.isdir(_p):
        sys.path.insert(0, _p)
        break
    _parent = os.path.dirname(_d)
    if _parent == _d:
        break
    _d = _parent

import skillkit as K  # noqa: E402

SKILL = "fmg-mes-lifecycle"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("重复过站", "`dupes` 命中同一包同一工步多条", "重要", "1) 保留业务时间最早一条，其余置 IsDeleted=1；2) 查是否为人工手动过站", "工艺", "24 小时内"),
    ("工步未闭环（只进不出）", "`dangling --hours 2` 命中", "重要", "现场确认在制品实际位置：在机未完成 → 等待；已流走 → 补离开记录", "生产", "24 小时内"),
    ("节拍为负", "`stats` 出现负数工时", "提示", "设备时钟不同步，配对 `fmg-mes-data-audit trace` 一起确认", "IT", "记入周报"),
    ("StepLevel 混用", "同一路线出现两种层级编码", "提示", "统一层级口径后重跑，历史数据不回改，只做映射", "数据管理员", "记入周报"),
    ("主档有、生命周期无", "`chain` 补不出完整链", "阻断", "该包不能出货，按追溯断链处理并逐工步补采", "质量 + 工艺", "立即"),
]

SQL_BASE = """
SELECT Id, ExecutionId, StationVisitId, StationCode, StepKey, StepLevel,
       ParentId, AttemptNo, PreviousLifeCycleId, ExecutionType, Status, Result,
       CycleSeconds, StartTime, EndTime, EquipmentCode, InvalidReason
FROM Pack_RouteProcessLifeCycle
WHERE IsDeleted = 0
  AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01';
"""

SQL_CHAIN = """
-- 返修链：沿 PreviousLifeCycleId 向上回溯
WITH Chain AS (
  SELECT Id, BatteryPackCode, StationCode, StepKey, AttemptNo, Result,
         PreviousLifeCycleId, 1 AS Depth
  FROM Pack_RouteProcessLifeCycle
  WHERE Id = {id}
  UNION ALL
  SELECT p.Id, p.BatteryPackCode, p.StationCode, p.StepKey, p.AttemptNo, p.Result,
         p.PreviousLifeCycleId, c.Depth + 1
  FROM Pack_RouteProcessLifeCycle p
  JOIN Chain c ON p.Id = c.PreviousLifeCycleId
  WHERE c.Depth < 20
)
SELECT * FROM Chain ORDER BY Depth;
"""


def cmd_stats(args):
    rows = K.read_rows(args.csv)
    station_col = K.column(rows, "StationCode")
    cycle_col = K.column(rows, "CycleSeconds")
    if "StepLevel" in {str(key).strip() for key in rows[0].keys()}:
        rows = [r for r in rows if str(K.field(r, "StepLevel", default="0")).strip() in {"0", "0.0", ""}]
    try:
        result_col = K.column(rows, "Result")
    except SystemExit:
        result_col = None
    try:
        attempt_col = K.column(rows, "AttemptNo")
    except SystemExit:
        attempt_col = None
    groups = {}
    for row in rows:
        value = K.as_float(K.field(row, cycle_col))
        if value is None or value <= 0:
            continue
        groups.setdefault(str(K.field(row, station_col, default="(空)")).strip(), []).append(row)
    table = []
    for station, items in groups.items():
        values = [v for v in (K.as_float(K.field(r, cycle_col)) for r in items) if v]
        if len(values) < args.min_n:
            continue
        stats = K.meslib().ct_stats(values)
        ng = sum(1 for r in items if str(K.field(r, result_col, default="")).strip() == "2") if result_col else 0
        retry = sum(1 for r in items if (K.as_int(K.field(r, attempt_col)) or 0) > 1) if attempt_col else 0
        table.append([station, str(stats["n"]), K.fmt(stats["mean"], 1), K.fmt(stats["median"], 1),
                      K.fmt(stats["p95"], 1), str(ng), str(retry)])
    table.sort(key=lambda r: -float(r[4]))
    print("# 工步节拍统计（按 P95 降序）")
    print()
    print(K.md(table, ["工站", "n", "均值(s)", "中位(s)", "P95(s)", "NG", "重试"]) if table
          else f"没有工站样本量达到 {args.min_n}。")
    print()
    print("> 节拍一律取 `CycleSeconds`（StepLevel = 0），不要用时间差重算。")
    return 0


def cmd_dupes(args):
    rows = K.read_rows(args.csv)
    key_cols = []
    for name in ("ExecutionId", "StationVisitId", "StationCode", "StepKey"):
        try:
            key_cols.append(K.column(rows, name))
        except SystemExit:
            continue
    if not key_cols:
        K.fail("CSV 缺少 ExecutionId/StationVisitId/StationCode/StepKey，无法判定重复进站")
    attempt_col = None
    try:
        attempt_col = K.column(rows, "AttemptNo")
    except SystemExit:
        attempt_col = None
    groups = {}
    for row in rows:
        key = " / ".join(str(K.field(row, name, default="")) for name in key_cols)
        groups.setdefault(key, []).append(row)
    table = []
    for key, items in groups.items():
        if len(items) <= 1:
            continue
        if attempt_col:
            attempts = [K.as_int(K.field(r, attempt_col)) or 0 for r in items]
            kind = "重复提交（AttemptNo 相同）" if min(attempts) == max(attempts) else "正常重试（AttemptNo 递增）"
        else:
            kind = "疑似重复（无 AttemptNo 列）"
        table.append([key, str(len(items)), kind])
    print("# 重复进站检查")
    print()
    print(K.md(table[:50], ["执行/进站/工站/工步", "记录数", "判定"]) if table
          else "未发现重复进站。")
    if len(table) > 50:
        print(f"\n> 仅显示前 50 组（共 {len(table)} 组）。")
    return 0


def cmd_dangling(args):
    rows = K.read_rows(args.csv)
    status_col = K.column(rows, "Status")
    start_col = K.column(rows, "StartTime")
    station_col = None
    try:
        station_col = K.column(rows, "StationCode")
    except SystemExit:
        station_col = None
    now = K.parse_dt(args.now) if args.now else datetime.now()
    cutoff = now - timedelta(hours=args.hours)
    table = []
    for row in rows:
        if str(K.field(row, status_col, default="")).strip() not in {"1", "1.0"}:
            continue
        start = K.parse_dt(K.field(row, start_col))
        if not start or start > cutoff:
            continue
        table.append([
            str(K.field(row, "Id", "ExecutionId", default="-")),
            str(K.field(row, station_col, default="-")) if station_col else "-",
            start.strftime("%Y-%m-%d %H:%M:%S"),
            K.fmt((now - start).total_seconds() / 3600, 1),
        ])
    table.sort(key=lambda r: -float(r[3]))
    print(f"# 悬空工步（Status=1 且已超过 {args.hours} 小时，基准 {now:%Y-%m-%d %H:%M}）")
    print()
    print(K.md(table[:30], ["工步 Id", "工站", "开始时间", "已持续(h)"]) if table
          else "没有超过阈值的进行中工步。")
    return 0


def cmd_chain(args):
    print("# 返修链回溯")
    print()
    if not args.id:
        print("未提供 `--id`，下面是可直接执行的递归 CTE：")
        print()
        print("```sql")
        print(SQL_CHAIN.format(id="<工步Id>").strip())
        print("```")
        return 0
    print("返修链需要逐级查询，离线 CSV 无法完成。请执行：")
    print()
    K.sql_block("返修链递归查询", SQL_CHAIN.format(id=args.id),
                ["沿 `PreviousLifeCycleId` 向上追溯，深度上限 20 防环。"])
    return 0


def cmd_sql(args):
    K.sql_block("工步生命周期取数", SQL_BASE, ["必须带 `IsDeleted = 0`。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lifecycle", description="工步生命周期分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("stats", help="工站节拍/NG/重试统计")
    p.add_argument("--csv", required=True)
    p.add_argument("--min-n", dest="min_n", type=int, default=10)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("dupes", help="重复进站（重复提交 vs 正常重试）")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_dupes)

    p = sub.add_parser("dangling", help="悬空进行中工步")
    p.add_argument("--csv", required=True)
    p.add_argument("--hours", type=float, default=4)
    p.add_argument("--now", default=None, help="基准时间，默认当前时间")
    p.set_defaults(func=cmd_dangling)

    p = sub.add_parser("chain", help="返修链递归查询")
    p.add_argument("--id", default=None, help="起始工步 Id")
    p.set_defaults(func=cmd_chain)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "以 `Pack_RouteProcessLifeCycle` 为唯一工步级事实表，统计节拍/重试、"
            "识别重复进站与悬空执行、沿 `PreviousLifeCycleId` 回溯返修链；"
            "该表 Result=2 表示完成，NG 看 NGCount 或业务质量表。",
            [
                ("stats --csv lifecycle.csv", "工站节拍/NG/重试统计", "离线"),
                ("dupes --csv lifecycle.csv", "重复进站判定", "离线"),
                ("dangling --csv lifecycle.csv --hours 4", "悬空进行中工步", "离线"),
                ("chain --id 12345", "返修链递归查询", "需取数"),
                ("sql", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_RouteProcessLifeCycle", "Pack_StationCrossInfo", "LOG_StationCrossPushLog"],
            notes=["统计单位用 `StationVisitId`，不要用 `StationCode` 数件数。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
