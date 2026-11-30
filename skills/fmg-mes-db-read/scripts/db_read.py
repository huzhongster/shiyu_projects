# -*- coding: utf-8 -*-
"""元技能②：只读取数执行器。

把 ``sql-forge`` 产出的 SQL 真正跑一遍，或者按表抽样看数。**只读**、必然
``rollback()``、结果上限 200 行（可调至 20000）。

环境不可用（缺驱动 / 缺口令 / 连不上）时：
    - 默认**降级输出**「为什么不连上 + 可直接执行的 SQL」并 ``exit 0``；
    - 加 ``--strict`` 则 ``exit 3``（供 CI / 健康检查使用）。

用法::

    python skills/fmg-mes-db-read/scripts/db_read.py                 # 总览
    python skills/fmg-mes-db-read/scripts/db_read.py probe           # 连通性
    python skills/fmg-mes-db-read/scripts/db_read.py run --sql "SELECT TOP 5 * FROM Pack_GlueData"
    python skills/fmg-mes-db-read/scripts/db_read.py run --file q.sql --max-rows 500
    python skills/fmg-mes-db-read/scripts/db_read.py sample --table Pack_GlueData --n 10
    python skills/fmg-mes-db-read/scripts/db_read.py profile --table Pack_GlueData
"""
import argparse
import os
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

import dbkit as D  # noqa: E402
import skillkit as K  # noqa: E402

SKILL = "fmg-mes-db-read"

INCIDENTS = [
    ("驱动缺失 / 无法连接",
     "输出「## 数据库不可用（工具问题，不是数据问题）」", "阻断",
     "`pip install -r requirements.txt`；确认 `curl '/health?deep=1'` 里 `db.probe.ok=true`；恢复前不得下数据结论", "数据管理员", "立即"),
    ("SQL 被只读守卫拒绝",
     "输出「SQL 被拒绝」并列出原因", "提示",
     "改写为单条 SELECT/WITH；需要跨表就用 JOIN，不要拆成多条语句", "数据管理员", "记入周报"),
    ("结果被截断",
     "输出末尾出现「已截断」", "提示",
     "加 `--max-rows`；或先聚合（`metric summary`）再取数，别把明细拉满", "数据管理员", "记入周报"),
    ("全列常量 / 全空",
     "`profile` 输出 `常量=是` 或 `全空=是`", "重要",
     "该列数据源没采集（不是真的 0）：查采集点并联系设备/IT，禁止把常量当结论", "数据管理员 + 设备", "24 小时内"),
    ("误连测试数据源",
     "结果里出现 `MOCK-CODE-*` 或数值整齐等差", "重要",
     "只能验证链路与口径，禁止当过程能力汇报；换真实数据源重跑", "数据管理员", "24 小时内"),
]

_TYPES = ("normal", "strict")


def _handle_unavailable(sql: str, reason: str, strict: bool, title: str) -> int:
    """统一的「环境不可用」出口：默认 exit 0，--strict 时 exit 3。"""
    print(D.degraded(sql, reason, title=title))
    if strict:
        print("\n> `--strict` 已开启：环境不可用按失败处理（exit 3）。", file=sys.stderr)
        return 3
    return 0


def cmd_probe(args) -> int:
    info = D.probe()
    print("# 数据库连通性探测")
    print()
    print("| 项 | 值 |")
    print("|---|---|")
    for key, label in (
        ("server", "服务器"), ("port", "端口"), ("user", "登录"), ("database", "目标库"),
        ("drivers", "可用驱动"), ("has_password", "已配置口令"),
        ("driver", "实际驱动"), ("latency_ms", "延迟(ms)"),
        ("login", "实际登录"), ("database_actual", "实际库"),
    ):
        if key not in info:
            continue
        value = info[key]
        if isinstance(value, list):
            value = ", ".join(value) or "（无）"
        elif isinstance(value, bool):
            value = "是" if value else "否"
        print(f"| {label} | {value} |")
    print()
    if info.get("ok"):
        print(f"**可用**：`{info.get('version', '')}`")
        if any(str(info.get(key, "")).upper().startswith("MOCK") for key in ("database_actual",)):
            print("\n> 注意：目标库名以 MOCK 开头，说明这是合成数据源。")
        return 0
    print(D.degraded("SELECT TOP 1 @@VERSION;", info.get("reason", ""),
                     title="数据库不可用"))
    return 3 if args.strict else 0


def _is_number(value) -> bool:
    """Decimal 也要认出来（pymssql 把 decimal 列返回成 ``Decimal``）。"""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    try:
        float(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _finish(result: D.QueryResult, args, sql: str) -> int:
    if not result.ok:
        if "连接失败" in result.message or "未安装" in result.message:
            return _handle_unavailable(sql, result.message, args.strict, "数据库不可用")
        print(f"## 查询失败\n\n- 原因：{result.message}")
        print()
        print(D.sql_fence(sql))
        return 3 if args.strict else 0

    print(f"## 查询结果（{result.n} 行 · {result.latency_ms} ms · {result.driver}）")
    print()
    if not result.rows:
        print("**0 行**：时间窗内没有数据，或筛选条件过严。先放宽条件跑通链路。")
        print()
        print(D.sql_fence(sql))
        return 0
    print(D.markdown(result.rows, result.headers))
    print()
    if result.truncated:
        print(f"> 已截断：仅显示前 {args.max_rows} 行。"
              "要全量请用 `fmg-mes-csv-export export` 落 CSV。")
    numeric: list[str] = []
    for index, header in enumerate(result.headers):
        sample_values = [row[index] for row in result.rows[:5]]
        if any(_is_number(value) for value in sample_values):
            numeric.append(header)
    if numeric:
        print(f"> 可继续分析：对 `{'`、`'.join(numeric[:4])}` 跑 "
              "`fmg-mes-csv-export export` → `fmg-mes-analysis-codegen run` 做分布/Cpk。")
    print()
    print(D.sql_fence(sql))
    return 0


def cmd_run(args) -> int:
    if args.file:
        if not os.path.isfile(args.file):
            K.fail(f"文件不存在：{args.file}")
        sql = open(args.file, encoding="utf-8-sig").read()
    else:
        sql = (args.sql or "").strip()
    if not sql:
        K.fail("请用 --sql '<语句>' 或 --file q.sql 提供查询")
    check = D.guard(sql)
    if not check.ok:
        print("## SQL 被拒绝（只读守卫）\n")
        for error in check.errors:
            print(f"- {error}")
        print()
        print("规则与 `subagents/core/sql_guard.py` 一致：单条 SELECT/WITH、禁写关键字、表名须在字典中。")
        return 3 if args.strict else 0
    for warning in check.warnings:
        print(f"> 提示：{warning}")
    result = D.query(sql, max_rows=args.max_rows, cap=D.MAX_ROWS_CAP)
    return _finish(result, args, sql)


def cmd_sample(args) -> int:
    table = D.table_info(args.table)["table"]
    sql = D.build_select(
        args.table,
        [c.strip() for c in args.cols.split(",") if c.strip()] or None,
        where=args.where or "", order_by=args.order or "", top=args.n,
        soft_delete=not args.no_soft_delete,
    )
    print(f"> 抽样口径：`{table}` 前 {args.n} 行"
          + ("（未加软删过滤）" if args.no_soft_delete else "（IsDeleted = 0）"))
    print()
    result = D.query(sql, max_rows=args.n)
    return _finish(result, args, sql)


def cmd_profile(args) -> int:
    """逐列画像：非空率 / distinct / 常量 / 数值范围 —— 生成分析代码前的必做一步。"""
    table = D.table_info(args.table)["table"].replace("dbo.", "")
    column_list = [c.strip() for c in args.cols.split(",") if c.strip()]
    if not column_list:
        if args.col:
            column_list = [args.col]
        else:
            column_list = [c["name"] for c in D.columns(table, with_audit=False)]
            numeric = D.numeric_columns(table)
            if numeric:
                column_list = numeric
    sql = D.build_select(table, column_list, top=args.max_rows,
                         soft_delete=not args.no_soft_delete)
    result = D.query(sql, max_rows=args.max_rows)
    if not result.ok:
        return _finish(result, args, sql)

    meta = {c: D.column_meta(table, c) for c in result.headers}
    profiles = D.column_profile(result.headers, result.rows, meta)
    print(f"# `{table}` 列画像（样本 {result.n} 行）")
    print()
    print("| 列 | 非空 | 空值率 | distinct | 常量 | 最小 | 最大 | 均值 |")
    print("|---|---|---|---|---|---|---|---|")
    for item in profiles:
        flag = "**是**" if item["constant"] else ("全空" if item["all_null"] else "")
        print("| `{}` | {} | {:.1%} | {} | {} | {} | {} | {} |".format(
            item["column"], item["non_null"], item["null_ratio"], item["distinct"],
            flag or "-",
            item.get("min", "-"), item.get("max", "-"), item.get("mean", "-")))
    constants = [p["column"] for p in profiles if p["constant"]]
    empties = [p["column"] for p in profiles if p["all_null"]]
    print()
    if constants:
        print(f"> **常量列**（{len(constants)} 个）：`{'`、`'.join(constants[:8])}` "
              "—— 数据源没采集到变化，**不能**当成「稳定」或「0」。")
    if empties:
        print(f"> **全空列**（{len(empties)} 个）：`{'`、`'.join(empties[:8])}` "
              "—— 参与均值/合格率前必须剔除。")
    if not constants and not empties:
        print("> 所有列都有变化且非空，可用于分析。")
    print()
    print(D.suggest_next(
        f"落盘：`python skills/fmg-mes-csv-export/scripts/csv_export.py export --table {table} --max-rows 20000`",
        "生成代码：`python skills/fmg-mes-analysis-codegen/scripts/codegen.py run --csv <上一步的csv> --metric all`",
    ).lstrip("\n"))
    return 0


# ------------------------------------------------------------------ 入口

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="db_read", description="元技能：只读取数执行器")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("probe", help="连通性探测（不含口令）")
    p.add_argument("--strict", action="store_true", help="不可用则 exit 3")
    p.set_defaults(func=cmd_probe, strict=False)

    p = sub.add_parser("run", help="执行一条只读 SQL")
    p.add_argument("--sql", default="", help="语句（与 --file 二选一）")
    p.add_argument("--file", default="", help="SQL 文件路径")
    p.add_argument("--max-rows", dest="max_rows", type=int, default=D.MAX_ROWS_DEFAULT)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("sample", help="按表抽样")
    p.add_argument("--table", required=True)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--cols", default="")
    p.add_argument("--where", default="")
    p.add_argument("--order", default="")
    p.add_argument("--no-soft-delete", action="store_true")
    p.add_argument("--max-rows", dest="max_rows", type=int, default=D.MAX_ROWS_DEFAULT)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_sample)

    p = sub.add_parser("profile", help="逐列画像（常量/全空列告警）")
    p.add_argument("--table", required=True)
    p.add_argument("--col", default="")
    p.add_argument("--cols", default="")
    p.add_argument("--max-rows", dest="max_rows", type=int, default=500)
    p.add_argument("--no-soft-delete", action="store_true")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_profile)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "在**只读**连接上取数：连通性探测、执行 SQL、按表抽样、逐列画像（自动标出"
            "常量列/全空列）。环境不可用时降级输出并 **exit 0**（`--strict` 才 exit 3），"
            "避免把「工具问题」误判成「数据问题」。",
            [
                ("probe", "连通性探测（驱动/登录/库/延迟）", "需取数"),
                ("run --sql '<语句>' | --file q.sql [--max-rows N]", "执行只读查询", "需取数"),
                ("sample --table <表> [--n 10] [--cols a,b]", "按表抽样看数", "需取数"),
                ("profile --table <表> [--cols a,b]", "逐列画像，识别常量/全空列", "需取数"),
            ],
            tables=["Pack_GlueData", "Pack_RouteProcessParameter"],
            notes=[
                "所有 SQL 都过只读守卫（与 `subagents/core/sql_guard.py` 同一套规则）。",
                "结果默认 200 行上限，`--max-rows` 可提到 20000；要全量请用 `fmg-mes-csv-export`。",
                "连接必然 `rollback()`；服务端账号本身也只读，写操作在服务端就会失败。",
            ],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
