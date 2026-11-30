# -*- coding: utf-8 -*-
"""数据质量审计：重复、空值、孤儿、时间倒挂。

口径来源：``skills/fmg-mes-data-audit/SKILL.md``

* 孤儿检查时**主档侧不要加** `IsDeleted = 0`，否则已软删的主档会把明细判成孤儿（误报）；
* 日志类表（`LOG_*`）没有 `IsDeleted` 列，加条件直接报错；
* 时间倒挂包括 `EndTime < StartTime`、`FinishTime` 在未来、`BindTime > ExpiredDate`。
"""
import argparse
import os
import statistics
import sys
from datetime import datetime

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

SKILL = "fmg-mes-data-audit"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("孤儿码（明细有主档无）",
     "`orphan` / `audit` 命中 >0；主档侧**不能**加 IsDeleted=0，否则误报",
     "阻断",
     "1) 按包码清单冻结发货；2) 回补主档或把明细标记作废；"
     "3) 查接口「先写明细后写主档」的事务顺序",
     "数据管理员 + IT", "立即"),
    ("业务键重复（同码多条）",
     "`dup --keys BatteryPackCode` 查出 COUNT(*)>1",
     "阻断",
     "1) 重复码的包全部隔离，不并入统计；2) 保留业务时间最早一条，其余置 IsDeleted=1 并留证据；"
     "3) 给上游接口加幂等键（包码+工步）",
     "数据管理员 + IT", "24 小时内"),
    ("主从状态不一致（主档完工、明细缺工步）",
     "`audit` 的 no_steps / 状态回写比对不为 0",
     "重要",
     "1) 用 `sql` 子命令导出差异清单；2) 找工步缺失的站点补采；"
     "3) 核对状态回写服务日志，确认是否回滚",
     "工艺工程师 + IT", "24 小时内"),
    ("时序倒挂（EndTime < StartTime / 未来时间）",
     "`trace --csv life.csv` 命中负数时长或未来时间",
     "重要",
     "1) 这些包的节拍与工时统计一律剔除；2) 核对设备与时序服务时钟偏差（NTP）；"
     "3) 修完时钟后重跑确认倒挂归零",
     "设备 + 数据管理员", "24 小时内"),
    ("空值密度超标（伪必填列）",
     "`nulls --csv` 某列空值率超过 5%",
     "重要",
     "1) 先判断是「接口没传」还是「前端没采集」；2) 该列不得参与任何统计口径；"
     "3) 补采集后重跑，连续三天为空才允许停用该列",
     "工艺工程师 + IT", "24 小时内"),
    ("逻辑删除残留（已作废数据仍被引用）",
     "明细引用的主档 IsDeleted=1",
     "提示",
     "1) 复位/返修流程补级联作废；2) 报表加主档 IsDeleted=0 关联；"
     "3) 记入周报观察，不单独追责",
     "数据管理员", "记入周报"),
    ("追溯断链（工步/物料/测试不全）",
     "`orphan` + BOM 绑定 + 测试记录三处任一为空",
     "阻断",
     "1) 该批次不出货，客户审核前必须闭环；2) 按包码逐项补录；"
     "3) 出口前在 `fmg-mes-trace` 再过一遍 `gaps`",
     "质量 + 工艺 + IT", "立即"),
    ("查询报错「无效的列名 IsDeleted」",
     "`LOG_*` 等日志表本身没有 IsDeleted 列",
     "提示",
     "删掉该表的 IsDeleted 条件后重跑——这是脚本口径问题，不是数据问题",
     "数据管理员", "当场处理"),
]

SQL_AUDIT = """
-- 1) 明细找不到主档（主档侧不筛 IsDeleted）
SELECT 'orphan_pack' AS Kind, COUNT(*) AS Cnt
FROM Pack_StationCrossInfo i
LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = i.BatteryPackCode
WHERE p.Id IS NULL;

-- 2) 主档无任何工步
SELECT 'no_steps' AS Kind, COUNT(*) AS Cnt
FROM Pack_BatteryPackInfo p
LEFT JOIN Pack_RouteProcessLifeCycle l
       ON l.BatteryPackCode = p.BatteryPackCode AND l.IsDeleted = 0
WHERE p.IsDeleted = 0 AND l.Id IS NULL;

-- 3) 时间倒挂
SELECT TOP 20 BatteryPackCode, StationCode, StartTime, EndTime
FROM Pack_RouteProcessLifeCycle
WHERE IsDeleted = 0 AND EndTime < StartTime;
"""


def cmd_audit(args):
    rows = K.read_rows(args.csv)
    table = []
    table.append(["行数", str(len(rows))])
    if not rows:
        print("# 数据审计\n\nCSV 为空。")
        return 0
    columns = list(rows[0].keys())
    table.append(["列数", str(len(columns))])
    # 空值密度
    nulls = []
    for column in columns:
        blank = sum(1 for row in rows if str(row.get(column, "")).strip() in {"", "NULL", "None"})
        if blank:
            nulls.append([column, str(blank), K.pct(blank, len(rows))])
    nulls.sort(key=lambda r: -int(r[1]))
    print(f"# 数据审计 · {args.table}")
    print()
    print(K.md(table, ["指标", "值"]))
    print()
    print("## 空值密度（TOP 15）")
    print()
    print(K.md(nulls[:15], ["字段", "空值数", "空值率"]) if nulls else "所有字段无空值。")
    print()
    if nulls and int(nulls[0][1]) == len(rows):
        print(f"**警告**：字段 `{nulls[0][0]}` 全列为空，可能是取数 SQL 写错列名。")
        print()
    # 候选主键重复
    try:
        id_col = K.column(rows, "Id")
        counter = {}
        for row in rows:
            key = str(K.field(row, id_col, default="")).strip()
            counter[key] = counter.get(key, 0) + 1
        dupes = sum(1 for count in counter.values() if count > 1)
        print(f"## 主键重复：`Id` 重复值 {dupes} 个")
        print()
    except SystemExit:
        pass
    return 0


def cmd_dup(args):
    rows = K.read_rows(args.csv)
    keys = [k.strip() for k in (args.keys or "").split(",") if k.strip()]
    if not keys:
        K.fail("请给 `--keys col1,col2`")
    cols = [K.column(rows, key) for key in keys]
    counter = {}
    for row in rows:
        composite = " / ".join(str(K.field(row, col, default="")).strip() for col in cols)
        counter[composite] = counter.get(composite, 0) + 1
    dupes = sorted([[key, str(count)] for key, count in counter.items() if count > 1],
                   key=lambda r: -int(r[1]))
    print(f"# 业务键重复检查 · 键 = {', '.join(keys)}（{len(rows)} 行）")
    print()
    print(K.md(dupes[:30], ["键值", "出现次数"]) if dupes else "没有重复业务键。")
    print()
    print(f"* 唯一键数量：{len(counter)}，重复组：{len(dupes)}")
    print()
    print("> 重复组里通常保留最早一条，其余按业务规则软删；不要直接物理删除。")
    return 0


def cmd_nulls(args):
    rows = K.read_rows(args.csv)
    grouped = None
    if args.by:
        col = K.column(rows, args.by)
        grouped = {}
        for row in rows:
            grouped.setdefault(str(K.field(row, col, default="(空)")).strip(), []).append(row)
    print(f"# 空值分布（{len(rows)} 行）")
    print()
    if not grouped:
        columns = list(rows[0].keys())
        table = []
        for column in columns:
            blank = sum(1 for row in rows if str(row.get(column, "")).strip() in {"", "NULL", "None"})
            table.append([column, str(blank), K.pct(blank, len(rows))])
        table.sort(key=lambda r: -int(r[1]))
        print(K.md(table, ["字段", "空值数", "空值率"]))
        return 0
    columns = list(rows[0].keys())
    table = []
    for group, items in grouped.items():
        total_blank = sum(1 for row in items for column in columns
                          if str(row.get(column, "")).strip() in {"", "NULL", "None"})
        table.append([group, str(len(items)), str(total_blank),
                      K.pct(total_blank, len(items) * max(1, len(columns)))])
    table.sort(key=lambda r: -int(r[2]))
    print(K.md(table[:25], [args.by, "行数", "空值数", "空值率"]))
    print()
    print("> 某个分组空值率显著偏高，通常是该工站采集脚本没有上报这些字段。")
    return 0


def cmd_orphan(args):
    if not args.child_csv or not args.parent_csv:
        K.fail("请给 `--child-csv` 与 `--parent-csv`")
    child = K.read_rows(args.child_csv)
    parent = K.read_rows(args.parent_csv)
    child_col = K.column(child, args.child_key)
    parent_col = K.column(parent, args.parent_key)
    parents = {str(K.field(row, parent_col, default="")).strip() for row in parent}
    orphans = []
    for row in child:
        key = str(K.field(row, child_col, default="")).strip()
        if key and key not in parents:
            orphans.append([key, str(K.field(row, "Id", "StationCode", "MaterialCode", default="-"))])
    uniq = {}
    for key, extra in orphans:
        uniq.setdefault(key, extra)
    print(f"# 孤儿检查 · {args.child_key} → {args.parent_key}")
    print()
    print(K.md([
        ["子表行数", str(len(child))],
        ["主档数", str(len(parents))],
        ["孤儿键数", str(len(uniq))],
        ["孤儿占比", K.pct(len(uniq), max(1, len(child)))],
    ], ["指标", "值"]))
    print()
    if uniq:
        print(K.md([[k, v] for k, v in list(uniq.items())[:25]], ["孤儿键", "参考"]))
        print()
        print("> 主档侧**不要**加 `IsDeleted = 0`，否则软删主档会把正常明细判成孤儿。")
    return 0


def cmd_trace(args):
    rows = K.read_rows(args.csv)
    start_col = None
    end_col = None
    for name in ("StartTime",):
        try:
            start_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    for name in ("EndTime", "FinishTime"):
        try:
            end_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not start_col or not end_col:
        K.fail("CSV 需要 StartTime 与 EndTime/FinishTime 列")
    now = datetime.now()
    inversions = []
    future = []
    durations = []
    for row in rows:
        start = K.parse_dt(K.field(row, start_col))
        end = K.parse_dt(K.field(row, end_col))
        if not start or not end:
            continue
        label = str(K.field(row, "Id", "BatteryPackCode", default="-"))
        if end < start:
            inversions.append([label, start.strftime("%Y-%m-%d %H:%M"),
                               end.strftime("%Y-%m-%d %H:%M"), "End < Start"])
        if end > now:
            future.append([label, end.strftime("%Y-%m-%d %H:%M")])
        durations.append((end - start).total_seconds())
    print("# 时间一致性检查")
    print()
    print(K.md([
        ["可比对记录", str(len(durations))],
        ["时间倒挂", str(len(inversions))],
        ["结束时间在未来", str(len(future))],
        ["时长中位数(s)", K.fmt(statistics.median(durations), 1) if durations else "-"],
    ], ["指标", "值"]))
    print()
    if inversions:
        print(K.md(inversions[:20], ["记录", "开始", "结束", "问题"]))
    if future:
        print()
        print("## 结束时间落在未来")
        print()
        print(K.md(future[:20], ["记录", "结束时间"]))
        print()
        print("> 多为时区错配（服务器 UTC vs 本地 +8）或客户端时钟未同步。")
    return 0


def cmd_sql(args):
    K.sql_block("数据质量审计", SQL_AUDIT, ["主档侧不筛 `IsDeleted` 是孤儿检查的关键。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="data-audit", description="数据质量审计")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("audit", help="总览（行数/空值/主键重复）")
    p.add_argument("--csv", required=True)
    p.add_argument("--table", default="unknown")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("dup", help="业务键重复")
    p.add_argument("--csv", required=True)
    p.add_argument("--keys", default=None, help="逗号分隔的业务键列")
    p.set_defaults(func=cmd_dup)

    p = sub.add_parser("nulls", help="空值分布")
    p.add_argument("--csv", required=True)
    p.add_argument("--by", default=None, help="按某列分组")
    p.set_defaults(func=cmd_nulls)

    p = sub.add_parser("orphan", help="孤儿明细")
    p.add_argument("--child-csv", dest="child_csv", default=None)
    p.add_argument("--parent-csv", dest="parent_csv", default=None)
    p.add_argument("--child-key", dest="child_key", default="BatteryPackCode")
    p.add_argument("--parent-key", dest="parent_key", default="BatteryPackCode")
    p.set_defaults(func=cmd_orphan)

    p = sub.add_parser("trace", help="时间倒挂/未来时间")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("sql", help="打印审计 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "对任意导出的 CSV 做数据质量体检：空值密度、业务键重复、孤儿明细、时间倒挂与未来时间。",
            [
                ("audit --csv table.csv --table Pack_TestEOL", "总览", "离线"),
                ("dup --csv table.csv --keys BatteryPackCode,StationCode", "业务键重复", "离线"),
                ("nulls --csv table.csv --by StationCode", "分组空值率", "离线"),
                ("orphan --child-csv detail.csv --parent-csv pack.csv", "孤儿明细", "离线"),
                ("trace --csv life.csv", "时间倒挂", "离线"),
                ("sql", "打印审计 SQL", "需取数"),
            ],
            tables=["Pack_BatteryPackInfo", "Pack_StationCrossInfo", "Pack_RouteProcessLifeCycle",
                    "LOG_StationCrossPushLog"],
            notes=["`LOG_*` 表没有 `IsDeleted` 列；主档表是 `Pack_BatteryPackInfo`（不存在 `Pack_BatteryPack`）。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
