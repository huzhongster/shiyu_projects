# -*- coding: utf-8 -*-
"""MES ↔ 上位机/中台集成健康度。

口径来源：``skills/fmg-mes-integration/SKILL.md``

* 成功率 = 成功条数 / 总条数（按最终状态，不是按最后一次重试）；
* 积压 = `DATEDIFF(MINUTE, RequestTime, GETDATE())`；
* 「重试线程失效」特征：同一 `BatteryPackCode` + `StationCode` 反复出现且 `RequestTime` 不动；
* 三段漏斗：收到 → 处理成功 → 回写成功，任一阶段掉量大就是瓶颈所在。

注意：`LOG_StationCrossPushLog` **没有** `RetryCount` / `InterfaceCode` / `ElapsedMs` 列，
耗时需用 `DATEDIFF_BIG(MILLISECOND, RequestTime, CreateTime)` 现算（用 `DATEDIFF`
会因跨度太大报溢出），取数 SQL 已处理好。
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

SKILL = "fmg-mes-integration"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("接口成功率跌破阈值", "`health` 低于 99%（关键接口 99.9%）", "阻断", "1) 先看错误码分布；2) 系统性失败就暂停推送并通知对端；3) 恢复后补推并核对条数", "IT", "立即"),
    ("错误码高度集中", "`errors --top` 单一错误码占比超过 50%", "重要", "定点修对端接口，不要全局重试（会放大故障）", "IT", "24 小时内"),
    ("积压与重试风暴", "`latency` 与失败条数同时陡增", "重要", "限流并暂停自动重试，通知对端后再开", "IT", "24 小时内"),
    ("接口成功但数据不一致", "`diagnose` 对账条数不符", "重要", "以落库为准做对账，差异包码逐条补推", "IT + 数据管理员", "24 小时内"),
    ("拉取耗时超 SLA", "`latency` P95 超过约定值", "提示", "对端加索引或分页拉取，记录到接口台账", "IT", "记入周报"),
]

SQL_PUSH = """
SELECT Id, Direction, BatteryPackCode, StationCode, EquipmentCode,
       PushStatus,
       ErrorMessage AS ErrorMsg,
       CASE WHEN CAST(PushStatus AS NVARCHAR(32)) IN ('1', 'SUCCESS', 'OK') THEN ''
            ELSE CAST(PushStatus AS NVARCHAR(32)) END AS ErrorCode,
       RequestTime,
       RequestTime AS FirstPushTime,
       RequestTime AS LastPushTime,
       DATEDIFF_BIG(MILLISECOND, RequestTime, CreateTime) AS ElapsedMs
FROM LOG_StationCrossPushLog
WHERE RequestTime >= '2026-10-01' AND RequestTime < '2026-12-01';
"""

ERROR_CODES = {
    "E1001": ("连接超时", "检查上位机地址/端口与网络白名单"),
    "E1002": ("认证失败", "Token 过期或密钥不一致"),
    "E2001": ("报文格式错误", "字段缺失或类型不符，对比接口 schema"),
    "E2002": ("业务校验失败", "工站/条码在对方系统不存在"),
    "E3001": ("数据库死锁", "降低并发或加重试退避"),
    "E9001": ("未知异常", "看对方日志，先保留原始报文"),
}


def cmd_health(args):
    rows = K.read_rows(args.csv)
    status_col = K.column(rows, args.status_col)
    ok_values = {s.strip() for s in (args.ok or "1,SUCCESS,OK").split(",") if s.strip()}
    ok_values_upper = {v.upper() for v in ok_values}
    total = len(rows)
    ok = sum(1 for row in rows if str(K.field(row, status_col, default="")).strip().upper() in ok_values_upper)
    iface_col = None
    for name in ("InterfaceCode", "Interface", "ApiCode"):
        try:
            iface_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    print("# 集成健康度")
    print()
    print(K.md([
        ["总记录", str(total)],
        ["成功", f"{ok}（{K.pct(ok, total)}）"],
        ["失败", f"{total - ok}（{K.pct(total - ok, total)}）"],
    ], ["指标", "值"]))
    print()
    if iface_col:
        groups = {}
        for row in rows:
            key = str(K.field(row, iface_col, default="(空)")).strip()
            entry = groups.setdefault(key, {"total": 0, "ok": 0})
            entry["total"] += 1
            if str(K.field(row, status_col, default="")).strip().upper() in ok_values_upper:
                entry["ok"] += 1
        table = [[key, str(e["total"]), str(e["total"] - e["ok"]),
                  K.pct(e["ok"], e["total"])] for key, e in groups.items()]
        table.sort(key=lambda r: float(str(r[3]).rstrip("%") or 0))
        print("## 按接口")
        print()
        print(K.md(table, ["接口", "总条数", "失败", "成功率"]))
        print()
    print("> 成功率低于 99% 的接口要单独跟进；单个接口 100% 但总量为 0 说明根本没在跑。")
    return 0


def cmd_errors(args):
    rows = K.read_rows(args.csv)
    status_col = K.column(rows, args.status_col) if args.status_col else None
    code_col = K.column(rows, "ErrorCode", "ErrCode")
    time_col = None
    for name in ("LastPushTime", "FirstPushTime", "CreateTime"):
        try:
            time_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    counter = {}
    for row in rows:
        code = str(K.field(row, code_col, default="")).strip()
        if not code:
            continue
        stamp = K.parse_dt(K.field(row, time_col)) if time_col else None
        entry = counter.setdefault(code, {"count": 0, "first": None, "last": None,
                                          "msg": str(K.field(row, "ErrorMsg", "Message", default=""))[:40]})
        entry["count"] += 1
        if stamp:
            entry["first"] = stamp if entry["first"] is None else min(entry["first"], stamp)
            entry["last"] = stamp if entry["last"] is None else max(entry["last"], stamp)
    table = []
    for code, entry in sorted(counter.items(), key=lambda kv: -kv[1]["count"]):
        table.append([code,
                      entry["msg"] or (ERROR_CODES.get(code, ("-", "-"))[0]),
                      str(entry["count"]),
                      entry["first"].strftime("%m-%d %H:%M") if entry["first"] else "-",
                      entry["last"].strftime("%m-%d %H:%M") if entry["last"] else "-"])
    print(f"# 错误码 TOP（{len(table)} 种）")
    print()
    print(K.md(table[: args.top], ["错误码", "说明", "次数", "首次", "末次"]) if table
          else "没有错误码记录。")
    print()
    print("> 首次与末次时间跨度大的错误码是长期存在的老问题，不是本次发布引入的。")
    return 0


def cmd_latency(args):
    rows = K.read_rows(args.csv)
    col = K.column(rows, args.col, "ElapsedMs", "CostMs", "Duration")
    values = [v for v in (K.as_float(K.field(r, col)) for r in rows) if v is not None]
    if not values:
        K.fail(f"列 `{col}` 没有数值")
    values.sort()
    p50 = values[int(len(values) * 0.5)]
    p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
    p99 = values[min(len(values) - 1, int(len(values) * 0.99))]
    print(f"# 耗时分布 · {args.col}（{len(values)} 条）")
    print()
    print(K.md([
        ["P50", K.fmt(p50, 0)],
        ["P95", K.fmt(p95, 0)],
        ["P99", K.fmt(p99, 0)],
        ["均值", K.fmt(statistics.fmean(values), 0)],
        ["最大", K.fmt(max(values), 0)],
        ["超时占比（> " + str(args.sla) + "ms）",
         K.pct(sum(1 for v in values if v > args.sla), len(values))],
    ], ["指标", "毫秒"]))
    print()
    if p95 > args.sla:
        print(f"**P95 超过 SLA（{args.sla} ms）**：先看对方接口 RT，再看本端重试退避是否过长。")
    else:
        print(f"P95 在 SLA（{args.sla} ms）以内。")
    return 0


def cmd_diagnose(args):
    code = (args.code or "").strip().upper()
    print(f"# 错误码诊断 · `{code or '(未提供)'}`")
    print()
    if code in ERROR_CODES:
        meaning, action = ERROR_CODES[code]
        print(K.md([[code, meaning, action]], ["错误码", "含义", "处置"]))
    else:
        print("内置映射未收录该错误码，请按下面顺序排查：")
        print()
    print("## 四步排查")
    print()
    print(K.md([
        ["1", "确认错误码来源", "本端预检 / 对方返回 / 网络层"],
        ["2", "取原始报文", "`LOG_StationCrossPushLog` 里同 `Id` 的请求体"],
        ["3", "对方系统对账", "对方是否有该工站/条码，时间是否一致"],
        ["4", "小流量重放", "单条重推，观察 `RequestTime` 是否推进及同键重复次数"],
    ], ["步", "动作", "关注点"]))
    print()
    print("> 「重试线程失效」特征：同一主键在日志里反复出现但 `RequestTime` 不推进，此时重推无意义。")
    return 0


def cmd_enum(args):
    print("# 集成相关状态码速查")
    print()
    print(K.md([
        ["PushStatus", "1 / 2 / 3", "成功 / 待重试 / 最终失败（以实际 DISTINCT 为准）"],
        ["ErrorMessage", "string", "对方返回的错误描述"],
        ["ElapsedMs", "int（现算）", "DATEDIFF(ms, RequestTime, CreateTime)，P95 > 3000 说明对方接口慢"],
        ["ErrorCode", "string（现算）", "PushStatus 非成功时即为错误码，规则 E1xxx 传输层 / E2xxx 业务层 / E3xxx 存储层"],
    ], ["字段", "取值", "含义"]))
    print()
    print("> 枚举语义每个环境可能不同，上线前务必 `SELECT DISTINCT` 确认。")
    print()
    print(K.md([[code, meaning, action] for code, (meaning, action) in ERROR_CODES.items()],
               ["错误码", "含义", "处置"]))
    return 0


def cmd_sql(args):
    K.sql_block("推送日志取数", SQL_PUSH, ["`LOG_*` 表没有 `IsDeleted` 列；耗时与错误码由 SQL 现算，库里没有这几个字段。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="integration", description="集成健康度分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("health", help="成功率")
    p.add_argument("--csv", required=True)
    p.add_argument("--status-col", dest="status_col", default="PushStatus")
    p.add_argument("--ok", default="1,SUCCESS,OK")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("errors", help="错误码 TOP")
    p.add_argument("--csv", required=True)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--status-col", dest="status_col", default=None)
    p.set_defaults(func=cmd_errors)

    p = sub.add_parser("latency", help="耗时分布")
    p.add_argument("--csv", required=True)
    p.add_argument("--col", default="ElapsedMs")
    p.add_argument("--sla", type=int, default=3000)
    p.set_defaults(func=cmd_latency)

    p = sub.add_parser("diagnose", help="错误码诊断")
    p.add_argument("--code", default=None)
    p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("enum", help="状态码速查")
    p.set_defaults(func=cmd_enum)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "统计 MES↔上位机接口成功率、错误码 TOP（含首次/末次时间）、耗时 P95，"
            "并提供错误码四步诊断与状态码速查。",
            [
                ("health --csv push.csv", "接口成功率", "离线"),
                ("errors --csv push.csv --top 10", "错误码 TOP", "离线"),
                ("latency --csv push.csv --col ElapsedMs", "耗时分布", "离线"),
                ("diagnose --code E1001", "错误码诊断", "-"),
                ("enum", "状态码速查", "-"),
                ("sql", "打印取数 SQL", "需取数"),
            ],
            tables=["LOG_StationCrossPushLog", "Pack_StationCrossInfo"],
            notes=["`LOG_*` 表没有 `IsDeleted` 列，加条件会直接报错。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
