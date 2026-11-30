# -*- coding: utf-8 -*-
"""元技能③：取数落 CSV。

把「一条只读查询」变成**可追溯的文件**：``data/exports/<时间戳>[-标签]/<名字>.csv``
（UTF-8 BOM，Excel 直开不乱码）+ 同名 ``.meta.json``（SQL、列名、行数、sha256）+
目录级 ``manifest.json``。

用法::

    python skills/fmg-mes-csv-export/scripts/csv_export.py                    # 总览
    python skills/fmg-mes-csv-export/scripts/csv_export.py export --table Pack_GlueData --cols GlueSpeed,GlueWidth --max-rows 5000
    python skills/fmg-mes-csv-export/scripts/csv_export.py export --sql "SELECT ..." --name glue_cpk
    python skills/fmg-mes-csv-export/scripts/csv_export.py verify --csv data/exports/20261124-101500/glue.csv
    python skills/fmg-mes-csv-export/scripts/csv_export.py list
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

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

SKILL = "fmg-mes-csv-export"

INCIDENTS = [
    ("数据库不可用",
     "输出「## 数据库不可用（工具问题，不是数据问题）」", "阻断",
     "按提示装驱动 / 复核 `/health?deep=1`；**恢复前不得下任何数据结论**，也不要手工造 CSV 顶上", "数据管理员", "立即"),
    ("导出路径越界",
     "输出「错误：--out 必须位于 …」", "阻断",
     "只允许写 `data/exports/`、`tmp/`、`log/output/`、`log/reports/`；不要往项目根写文件", "数据管理员", "立即"),
    ("行数被截断",
     "输出末尾出现「已截断」", "重要",
     "该 CSV 不能当全量用；加大 `--max-rows` 或先聚合再导", "数据管理员", "24 小时内"),
    ("CSV 打开乱码",
     "Excel 里中文变方块", "提示",
     "本技能写 UTF-8 BOM，正常应直开；若仍乱码说明文件被别处转存过，重导一次", "数据管理员", "记入周报"),
    ("verify 校验失败",
     "输出 sha256 或行数不一致", "重要",
     "文件被改过或写入不完整：重导一次；已发出的结论需回溯", "数据管理员", "24 小时内"),
]

#: 允许写出的目录（与 ``core/paths.py::DOWNLOAD_ROOTS`` 一致）。
ALLOWED_ROOTS = (
    D.PROJECT_ROOT / "data",
    D.PROJECT_ROOT / "tmp",
    D.PROJECT_ROOT / "log" / "output",
    D.PROJECT_ROOT / "log" / "reports",
)


def _check_out(path: str) -> str:
    """``--out`` 必须落在白名单目录内，否则直接拒绝（防止往项目根/代码目录写）。"""
    target = os.path.abspath(path)
    for root in ALLOWED_ROOTS:
        root_abs = os.path.abspath(str(root))
        if target == root_abs or target.startswith(root_abs + os.sep):
            os.makedirs(target, exist_ok=True)
            return target
    allowed = "、".join(f"`{os.path.relpath(str(r), D.PROJECT_ROOT)}/`" for r in ALLOWED_ROOTS)
    K.fail(f"--out 必须位于 {allowed} 之一，收到：{path}")


def _sql_from_args(args) -> tuple[str, str]:
    """返回 ``(SQL, 来源说明)``：``--sql`` / ``--file`` / ``--table`` 三选一。"""
    if args.file:
        if not os.path.isfile(args.file):
            K.fail(f"文件不存在：{args.file}")
        return open(args.file, encoding="utf-8-sig").read(), f"file:{args.file}"
    if args.sql:
        return args.sql.strip(), "inline"
    if args.table:
        date_col = args.date_col or (D.time_columns(args.table) or [""])[0]
        where = args.where or ""
        if date_col and args.date_from:
            where = (where + " AND " if where else "") + f"[{date_col}] >= '{args.date_from}'"
        if date_col and args.date_to:
            where = (where + " AND " if where else "") + f"[{date_col}] < '{args.date_to}'"
        sql = D.build_select(
            args.table,
            [c.strip() for c in args.cols.split(",") if c.strip()] or None,
            where=where, order_by=args.order or "", top=args.max_rows,
            soft_delete=not args.no_soft_delete,
        )
        # build_select 的 TOP 已是 --max-rows，取数时再兜一层上限
        return sql, f"table:{args.table}"
    K.fail("请提供 --sql '<语句>'、--file q.sql 或 --table <表> 之一")
    return "", ""  # pragma: no cover


def cmd_export(args) -> int:
    sql, source = _sql_from_args(args)
    check = D.guard(sql)
    if not check.ok:
        print("## SQL 被拒绝（只读守卫）\n")
        for error in check.errors:
            print(f"- {error}")
        return 3 if args.strict else 0
    for warning in check.warnings:
        print(f"> 提示：{warning}")

    result = D.query(sql, max_rows=args.max_rows, cap=D.MAX_ROWS_CAP)
    if not result.ok:
        if "连接失败" in result.message or "未安装" in result.message:
            print(D.degraded(sql, result.message, title="数据库不可用"))
            return 3 if args.strict else 0
        print(f"## 导出失败\n\n- 原因：{result.message}")
        print()
        print(D.sql_fence(sql))
        return 3 if args.strict else 0
    if not result.rows:
        print("## 0 行，未生成文件")
        print()
        print("时间窗内没有数据，或筛选条件过严。先放宽条件跑通链路，再逐步收窄。")
        print()
        print(D.sql_fence(sql))
        return 0

    out_dir = _check_out(args.out) if args.out else D.new_export_dir(args.tag or "")
    name = D.safe_name(args.name or _default_name(args, sql), default="export")
    target = os.path.join(str(out_dir), name)

    meta = D.write_csv(
        result.headers, result.rows, Path(target),
        sql=sql, table=args.table or "",
        extra={
            "source": source,
            "driver": result.driver,
            "latency_ms": result.latency_ms,
            "truncated": result.truncated,
            "max_rows": args.max_rows,
            "profile": D.column_profile(result.headers, result.rows),
        },
    )
    _update_manifest(str(out_dir), meta)

    print(f"# 已导出 {meta['rows']} 行")
    print()
    print(f"- CSV：`{os.path.relpath(meta['csv'], D.PROJECT_ROOT)}`")
    print(f"- 元信息：`{os.path.relpath(meta['meta'], D.PROJECT_ROOT)}`")
    print(f"- 大小：{meta['bytes'] / 1024:.1f} KB · 列数：{len(meta['columns'])} · "
          f"耗时 {result.latency_ms} ms · 驱动 `{result.driver}`")
    if result.truncated:
        print(f"\n> **已截断**：只取了前 {args.max_rows} 行，不能当全量口径用。")
    print()
    print("## 列画像（导前必看：常量列 / 全空列）")
    print()
    profile = meta["profile"]
    print("| 列 | 非空 | 空值率 | distinct | 常量 | 最小 | 最大 | 均值 |")
    print("|---|---|---|---|---|---|---|---|")
    for item in profile:
        flag = "**是**" if item["constant"] else ("全空" if item["all_null"] else "-")
        print("| `{}` | {} | {:.1%} | {} | {} | {} | {} | {} |".format(
            item["column"], item["non_null"], item["null_ratio"], item["distinct"], flag,
            item.get("min", "-"), item.get("max", "-"), item.get("mean", "-")))
    constants = [p["column"] for p in profile if p["constant"]]
    empties = [p["column"] for p in profile if p["all_null"]]
    print()
    if constants:
        print(f"> **常量列**：`{'`、`'.join(constants[:8])}` —— 数据源没采集到变化，"
              "分析时剔除，不要当「稳定」。")
    if empties:
        print(f"> **全空列**：`{'`、`'.join(empties[:8])}` —— 参与任何比率前必须剔除。")
    print(D.suggest_next(
        f"生成并执行分析：`python skills/fmg-mes-analysis-codegen/scripts/codegen.py run "
        f"--csv {os.path.relpath(meta['csv'], D.PROJECT_ROOT)} --metric all`",
        f"只看前几行：`python skills/fmg-mes-dict/scripts/mes.py head {os.path.relpath(meta['csv'], D.PROJECT_ROOT)}`",
    ).lstrip("\n"))
    return 0


def _default_name(args, sql: str) -> str:
    if args.table:
        return f"{args.table}.csv"
    table = ""
    match = re.search(r"\bFROM\s+\[?([A-Za-z_][A-Za-z0-9_]*)\]?", sql, re.I)
    if match:
        table = match.group(1)
    return f"{table or 'query'}.csv"


def _update_manifest(out_dir: str, meta: dict) -> None:
    """目录级清单：一次导多份时能看到「这批数据的口径是否一致」。"""
    path = os.path.join(out_dir, "manifest.json")
    data = {"dir": out_dir, "files": []}
    if os.path.isfile(path):
        try:
            data = json.loads(open(path, encoding="utf-8").read())
        except (OSError, json.JSONDecodeError):
            data = {"dir": out_dir, "files": []}
    data.setdefault("files", []).append({
        "csv": os.path.basename(meta["csv"]),
        "rows": meta["rows"],
        "columns": len(meta["columns"]),
        "bytes": meta["bytes"],
        "sha256": meta["sha256"],
        "table": meta.get("table", ""),
        "generated_at": meta["generated_at"],
    })
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def cmd_verify(args) -> int:
    path = os.path.abspath(args.csv)
    if not os.path.isfile(path):
        K.fail(f"文件不存在：{args.csv}")
    meta = D.read_meta(path)
    if not meta:
        print(f"## 缺少元信息\n\n`{args.csv}` 旁边没有 `.meta.json`，无法校验。"
              "\n请用本技能重新导出（`export` 会自动写元信息）。")
        return 3 if args.strict else 0

    import csv as _csv

    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(_csv.reader(handle))
    header = rows[0] if rows else []
    body = rows[1:]
    checks = [
        ("行数", meta.get("rows"), len(body)),
        ("列数", len(meta.get("columns") or []), len(header)),
        ("列名", meta.get("columns"), header),
        ("sha256", meta.get("sha256"), D.sha256_file(Path(path))),
    ]
    print(f"# 校验 `{os.path.basename(path)}`")
    print()
    print("| 项 | 元信息 | 实测 | 结论 |")
    print("|---|---|---|---|")
    ok = True
    for label, expected, actual in checks:
        same = expected == actual
        ok = ok and same
        show_expected = expected if label != "sha256" else str(expected)[:12]
        show_actual = actual if label != "sha256" else str(actual)[:12]
        print(f"| {label} | {show_expected} | {show_actual} | {'一致' if same else '**不一致**'} |")
    print()
    print(f"结论：**{'校验通过' if ok else '校验失败'}**·导出时间 {meta.get('generated_at', '?')}"
          f"·来源 `{meta.get('source', '?')}`")
    if not ok:
        print("\n> 文件被改过或写入不完整。已发出的结论需回溯；建议重导一次。")
        return 3
    print()
    print(D.sql_fence(str(meta.get("sql") or "")))
    return 0


def cmd_list(args) -> int:
    root = D.exports_root()
    if not root.is_dir():
        print("## 还没有导出目录\n")
        print(f"`{os.path.relpath(str(root), D.PROJECT_ROOT)}/` 不存在。先跑一次 `export`。")
        return 0
    entries = []
    for name in sorted(os.listdir(root), reverse=True):
        directory = root / name
        if not directory.is_dir():
            continue
        csvs = sorted(p for p in directory.glob("*.csv"))
        entries.append((name, csvs))
        if len(entries) >= args.limit:
            break
    if not entries:
        print("## 还没有导出文件\n")
        return 0
    print(f"# 导出目录（最近 {len(entries)} 批）")
    print()
    print("| 批次 | 文件 | 行数 | 大小 | 导出时间 |")
    print("|---|---|---|---|---|")
    for name, csvs in entries:
        if not csvs:
            print(f"| `{name}` | （空目录） | - | - | - |")
            continue
        for csv_path in csvs:
            meta = D.read_meta(csv_path)
            size = csv_path.stat().st_size / 1024
            print(f"| `{name}` | `{csv_path.name}` | {meta.get('rows', '?')} | "
                  f"{size:.1f} KB | {meta.get('generated_at', '?')} |")
    print()
    print(f"> 根目录：`{os.path.relpath(str(root), D.PROJECT_ROOT)}/`；"
          "删旧批次直接删目录，不影响任何代码。")
    return 0


# ------------------------------------------------------------------ 入口

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="csv_export", description="元技能：只读取数落 CSV")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("export", help="执行只读查询并落 CSV（含 .meta.json）")
    p.add_argument("--sql", default="")
    p.add_argument("--file", default="")
    p.add_argument("--table", default="")
    p.add_argument("--cols", default="")
    p.add_argument("--where", default="")
    p.add_argument("--order", default="")
    p.add_argument("--date-col", dest="date_col", default="")
    p.add_argument("--from", dest="date_from", default=None)
    p.add_argument("--to", dest="date_to", default=None)
    p.add_argument("--no-soft-delete", action="store_true")
    p.add_argument("--max-rows", dest="max_rows", type=int, default=20000)
    p.add_argument("--name", default="", help="CSV 文件名（不含目录）")
    p.add_argument("--tag", default="", help="批次目录后缀，便于区分用途")
    p.add_argument("--out", default="", help="直接指定目录（必须在白名单内）")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("verify", help="用 .meta.json 校验 CSV 完整性")
    p.add_argument("--csv", required=True)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("list", help="列出最近导出的批次")
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=cmd_list)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "把一条只读查询落成**可追溯的 CSV**：UTF-8 BOM（Excel 直开不乱码）、"
            "同目录 `.meta.json`（SQL / 列名 / 行数 / sha256）、`manifest.json`（批次清单），"
            "并顺带打印列画像（常量列 / 全空列）与下一步命令。",
            [
                ("export --table <表> [--cols ..] [--from --to] [--max-rows N]", "按表取数落盘", "需取数"),
                ("export --sql '<语句>' [--name x.csv]", "按自备 SQL 落盘", "需取数"),
                ("verify --csv <文件>", "校验行数/列名/sha256", "离线"),
                ("list [--limit 10]", "列出最近导出的批次", "离线"),
            ],
            tables=["Pack_GlueData", "Pack_RouteProcessParameter"],
            notes=[
                "输出目录固定为 `data/exports/<时间戳>[-标签]/`；`--out` 也只允许白名单目录。",
                "单文件上限 20000 行（`--max-rows`），超了会标注「已截断」，不能当全量口径。",
                "数据库不可用时降级输出并 exit 0（`--strict` 才 exit 3），**不要手工造 CSV 顶上**。",
            ],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
