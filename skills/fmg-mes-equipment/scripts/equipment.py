# -*- coding: utf-8 -*-
"""设备在线率、呼叫热度与程序发布检查。

口径来源：``skills/fmg-mes-equipment/SKILL.md``

* 在线率 = 非 `IsOutLine` 的设备数 / 总数（同一时刻快照）；
* 自动采集占比 = `IsAuto = 1` / 总数，比在线率更能反映「有没有人补录」；
* 呼叫热度按「工站 × 按钮 × 天」聚合，单键呼叫量突增通常是参数没下发；
* 程序发布取「按 `ApplicationCode` 分组、`PublishedAt` 最新」的一条，`Sha256` 必须是 64 位十六进制。

注意：`Pack_EquipmentAlarmConfig` / `Pack_EquipmentAlarmLog` 在现行结构中**已废弃**，
不要再基于它们做告警统计。
"""
import argparse
import os
import re
import statistics
import sys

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

SKILL = "fmg-mes-equipment"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("离线状态却有数据", "`status` 显示 offline 但之后仍有数据落库", "重要", "1) 核对状态表与日志时间；2) 多为状态回写失败，按数据为准并修回写", "IT", "24 小时内"),
    ("上位机版本不一致", "同型号设备出现两个软件版本", "重要", "统一版本，否则同一参数口径不同，统计结论不可比", "设备", "24 小时内"),
    ("心跳长时间中断", "`status` 心跳时间超过 10 分钟", "重要", "1) 现场确认设备是否在运行；2) 排查网络与网关；3) 中断期数据按缺失处理", "设备 + IT", "24 小时内"),
    ("呼叫无人响应", "`calls --days` 平均响应超过约定 SLA", "重要", "调整排班或叫料机制，并把超时呼叫纳入班组考核", "生产", "24 小时内"),
    ("已弃用报警表仍有写入", "`status` 命中弃用表名", "提示", "确认切流是否完成，未完成则补齐切换", "IT", "记入周报"),
]

SQL_EQ = """
SELECT Id, EquipmentCode, EquipmentModel, StationCode, IsOutLine, IsAuto, IsDeleted, ModifyTime
FROM Pack_EquipmentStatus
WHERE IsDeleted = 0;
"""

SQL_CALL = """
SELECT Id, ButtonType AS ButtonCode, CallType, ButtonTimes, StationCode, ButtonId,
       CreateTime AS CallTime
FROM Pack_ButtonCallRecord
WHERE IsDeleted = 0
  AND CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""

SQL_RELEASE = """
WITH Ranked AS (
  SELECT *, ROW_NUMBER() OVER (
      PARTITION BY ApplicationCode ORDER BY PublishedAt DESC) AS rn
  FROM SYS_ApplicationRelease
  WHERE IsDeleted = 0
)
SELECT ApplicationCode, VersionNo AS Version, MinSupportedVersion, Sha256, PublishedAt, IsMandatory
FROM Ranked WHERE rn = 1;
"""


def _truthy(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "是", "y"}


def cmd_status(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, "EquipmentCode")
    total = len(rows)
    offline = sum(1 for row in rows if _truthy(K.field(row, "IsOutLine", "OutLine", default="0")))
    auto = sum(1 for row in rows if _truthy(K.field(row, "IsAuto", "Auto", default="0")))
    print("# 设备在线状况")
    print()
    print(K.md([
        ["设备总数", str(total)],
        ["离线", str(offline)],
        ["在线率", K.pct(total - offline, total)],
        ["自动采集", f"{auto}（{K.pct(auto, total)}）"],
        ["人工补录占比", K.pct(total - auto, total)],
    ], ["指标", "值"]))
    print()
    station_col = None
    try:
        station_col = K.column(rows, "StationCode", "Station")
    except SystemExit:
        station_col = None
    if station_col:
        groups = {}
        for row in rows:
            key = str(K.field(row, station_col, default="(空)")).strip()
            entry = groups.setdefault(key, {"total": 0, "offline": 0, "auto": 0})
            entry["total"] += 1
            if _truthy(K.field(row, "IsOutLine", "OutLine", default="0")):
                entry["offline"] += 1
            if _truthy(K.field(row, "IsAuto", "Auto", default="0")):
                entry["auto"] += 1
        table = [[key, str(e["total"]), str(e["offline"]), K.pct(e["total"] - e["offline"], e["total"]),
                  K.pct(e["auto"], e["total"])] for key, e in groups.items()]
        table.sort(key=lambda r: float(str(r[3]).rstrip("%") or 0))
        print("## 按工站")
        print()
        print(K.md(table, ["工站", "设备数", "离线", "在线率", "自动率"]))
    print()
    print("> `IsAuto = 0` 占比高的工站，数据质量依赖人工，优先排查采集配置。")
    return 0


def cmd_calls(args):
    rows = K.read_rows(args.csv)
    code_col = None
    for name in ("EquipmentCode", "Equipment"):
        try:
            code_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    time_col = K.column(rows, "CallTime", "CreateTime")
    button_col = None
    for name in ("ButtonCode", "Button", "CallType"):
        try:
            button_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    station_col = None
    for name in ("StationCode", "Station"):
        try:
            station_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    days = {}
    heat = {}
    buttons = {}
    for row in rows:
        stamp = K.parse_dt(K.field(row, time_col))
        day = stamp.strftime("%Y-%m-%d") if stamp else "(未知)"
        days[day] = days.get(day, 0) + 1
        station = str(K.field(row, station_col, default="(空)")).strip() if station_col else "(空)"
        button = str(K.field(row, button_col, default="(空)")).strip() if button_col else "(全部)"
        heat[(station, button)] = heat.get((station, button), 0) + 1
        buttons[button] = buttons.get(button, 0) + 1
    print(f"# 设备呼叫分析（{len(rows)} 次呼叫，{len({str(K.field(r, code_col, default='')) for r in rows}) if code_col else '-'} 台设备）")
    print()
    print("## 按天")
    print()
    day_table = [[day, str(count)] for day, count in sorted(days.items())]
    print(K.md(day_table, ["日期", "呼叫次数"]))
    print()
    if buttons:
        print("## 按按钮")
        print()
        btn_table = sorted([[b, str(c), K.pct(c, len(rows))] for b, c in buttons.items()],
                           key=lambda r: -int(r[1]))
        print(K.md(btn_table, ["按钮", "次数", "占比"]))
        print()
    print("## 工站 × 按钮 热度 TOP 15")
    print()
    heat_table = sorted([[s, b, str(c)] for (s, b), c in heat.items()], key=lambda r: -int(r[2]))
    print(K.md(heat_table[:15], ["工站", "按钮", "次数"]))
    print()
    print("> 单一热度长期偏高 = 该动作缺少自动化；单日突增 = 参数/网络异常。")
    return 0


def cmd_release(args):
    rows = K.read_rows(args.csv)
    app_col = K.column(rows, "ApplicationCode", "AppCode")
    version_col = K.column(rows, "Version")
    time_col = None
    for name in ("PublishedAt", "PublishTime", "CreateTime"):
        try:
            time_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    latest = {}
    for row in rows:
        app = str(K.field(row, app_col, default="")).strip()
        stamp = K.parse_dt(K.field(row, time_col)) if time_col else None
        current = latest.get(app)
        if current is None or (stamp and (current[0] is None or stamp > current[0])):
            latest[app] = (stamp, row)
    issues = []
    table = []
    for app, (stamp, row) in sorted(latest.items()):
        sha = str(K.field(row, "Sha256", "SHA256", default="")).strip()
        mandatory = _truthy(K.field(row, "IsMandatory", default="0"))
        min_version = str(K.field(row, "MinSupportedVersion", default="")).strip()
        version = str(K.field(row, version_col, default="-"))
        if sha and not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
            issues.append([app, "Sha256 非 64 位十六进制", sha[:16] + "..."])
        if not sha:
            issues.append([app, "Sha256 为空", "-"])
        if min_version and min_version != version:
            try:
                if _semver_tuple(min_version) > _semver_tuple(version):
                    issues.append([app, "MinSupportedVersion 高于当前版本",
                                   f"{min_version} > {version}"])
            except ValueError:
                issues.append([app, "版本号非 semver", f"{min_version} / {version}"])
        table.append([app, version, min_version or "-",
                      "是" if mandatory else "否",
                      stamp.strftime("%Y-%m-%d %H:%M") if stamp else "-"])
    print(f"# 程序发布检查（{len(latest)} 个应用）")
    print()
    print(K.md(table, ["应用", "版本", "最低支持版本", "强制", "发布时间"]) if table else "（无发布记录）")
    print()
    if issues:
        print(f"## 问题（{len(issues)} 条）")
        print()
        print(K.md(issues, ["应用", "问题", "详情"]))
    else:
        print("所有应用的最新发布校验通过。")
    print()
    print("> 只应比较每个应用**最新**的发布记录，历史记录不代表线上状态。")
    return 0


def _semver_tuple(text):
    parts = str(text).strip().split(".")
    if not all(p.isdigit() for p in parts) or not parts:
        raise ValueError(text)
    while len(parts) < 3:
        parts.append("0")
    return tuple(int(p) for p in parts[:3])


def cmd_sql(args):
    if args.pack in ("all", "eq"):
        K.sql_block("设备台账取数", SQL_EQ)
    if args.pack in ("all", "call"):
        K.sql_block("呼叫日志取数", SQL_CALL)
    if args.pack in ("all", "release"):
        K.sql_block("最新发布取数", SQL_RELEASE, ["`ROW_NUMBER()` 取每个应用最新一条。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="equipment", description="设备在线/呼叫/发布")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("status", help="在线率与自动采集占比")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("calls", help="呼叫热度")
    p.add_argument("--csv", required=True)
    p.add_argument("--days", type=int, default=7, help="仅用于提示时间窗，实际按 CSV 内容")
    p.set_defaults(func=cmd_calls)

    p = sub.add_parser("release", help="程序发布校验")
    p.add_argument("--csv", required=True)
    p.add_argument("--current", default=None, help="当前线上版本（可选，仅提示）")
    p.set_defaults(func=cmd_release)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "统计设备在线率与自动采集占比、呼叫热度（工站 × 按钮 × 天），"
            "并校验每个应用最新发布记录的版本与 `Sha256`。",
            [
                ("status --csv equipment.csv", "在线率/自动率", "离线"),
                ("calls --csv calllog.csv", "呼叫热度", "离线"),
                ("release --csv release.csv", "发布校验", "离线"),
                ("sql [--pack eq|call|release]", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_EquipmentStatus", "Pack_ButtonCallRecord", "SYS_ApplicationRelease"],
            notes=["`Pack_EquipmentAlarmConfig` / `Pack_EquipmentAlarmLog` 已废弃，不要用；"
                   "`Pack_EquipmentInfo` / `Pack_EquipmentCallLog` / `Pack_EquipmentProgramRelease` 在现网不存在，已分别改用 `Pack_EquipmentStatus` / `Pack_ButtonCallRecord` / `SYS_ApplicationRelease`。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
