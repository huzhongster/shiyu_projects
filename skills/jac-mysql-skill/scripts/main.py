# -*- coding: utf-8 -*-
"""jac-mysql-skill :: scripts/main.py —— 涂装 MES 库（MySQL ``jac_paint_mes``）只读取数。

设计原则
--------
1. **只读**：所有 SQL 都过 ``jac_db._assert_readonly``（拒绝非 SELECT/WITH/SHOW，
   并在剔除字符串字面量后扫写操作关键字）。
2. **错误是给模型的输入**：查不到 / 列名错 / 表不存在，一律返回结构化
   ``{"ok": false, "kind": ..., "hint": ...}``，让 agent 能直接改参数重试。
3. **口径写进代码**：快照表去重、时间列别名、涂料批次口径，都由子命令固化。

子命令
------
    inventory            24 张涂装表的精确行数 + 列数
    columns <table>      表结构（列名/类型/可空/注释）
    query "<sql>"        受保护的只读查询（自动补 LIMIT）
    nok --group ...      NOK 归因（process/point/error/shift/equipment/operator/batch/day）
    defects              涂装缺陷事件分布（10 种缺陷码）
    check                口径自检（时间列 / 快照重复 / 缺陷码 / 曲线保留比例 / 旧表）
"""
from __future__ import annotations

import sys
import pathlib

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402
from typing import Any  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402

# 每张表真正的"时间列"。涂装域最容易记错的是 IQC（inspect_date，不是
# inspect_time）、SPC（trigger_time）、缺陷（detect_time）、参数结果（ts）。
TIME_COLUMNS: dict[str, str] = {
    "mes_paint_param_result": "ts",
    "mes_paint_curve_feature": "",
    "mes_paint_process_spec": "",
    "mes_defect_event": "detect_time",
    "mes_spc_event": "trigger_time",
    "mes_iqc_inspection": "inspect_date",
    "mes_rectify_order": "create_time",
    "mes_vehicle": "produce_date",
    "mes_equipment_health": "snapshot_date",
    "mes_supplier_profile": "snapshot_date",
    "mes_work_order": "plan_date",
    "mes_supplier_delivery": "actual_date",
    "mes_supplier_audit": "audit_date",
    "mes_supplier_process_sample": "measured_at",
}

# 快照表：没有唯一键，多期快照必须去重后使用。
SNAPSHOT_TABLES = {
    "mes_equipment_health": "equipment_id",
    "mes_supplier_profile": "supplier_code",
}

# NOK 归因维度 -> SQL 表达式（白名单，永不拼接用户输入）
NOK_GROUPS: dict[str, str] = {
    "process": "process_code",
    "point": "point_id",
    "error": "COALESCE(error_code, '(无)')",
    "shift": "COALESCE(`shift`, '(无)')",
    "equipment": "equipment_id",
    "operator": "operator_id",
    "batch": "COALESCE(batch_no, '(无)')",
    "day": "DATE(ts)",
}

PARAM_TABLE = "mes_paint_param_result"
PARAM_ROWS = 230_048
EXPECTED_TABLES = {
    "mes_defect_event", "mes_equipment", "mes_equipment_health",
    "mes_fmea_failure_mode", "mes_iqc_inspection", "mes_material_bom",
    "mes_paint_curve_feature", "mes_paint_param_result",
    "mes_paint_process_spec", "mes_rectify_order", "mes_spc_event",
    "mes_supplier", "mes_supplier_audit", "mes_supplier_delivery",
    "mes_supplier_material", "mes_supplier_metric_spec",
    "mes_supplier_process_sample", "mes_supplier_profile", "mes_trace_link",
    "mes_vehicle", "mes_work_order", "poc_acceptance_metric",
    "poc_ground_truth", "poc_test_case",
}
LEGACY_TABLES = {
    "mes_tightening_result", "mes_curve_feature", "mes_process_route",
    "mes_tool_metric", "mes_bolt_lot",
}


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #
def _tables() -> list[str]:
    return jac_db.list_tables(ordered=True)


def _require_table(table: str) -> str:
    if not table or not table.replace("_", "").isalnum():
        raise ValueError(f"非法表名 {table!r}：只允许字母数字下划线")
    if not jac_db.table_exists(table):
        known = ", ".join(_tables())
        raise ValueError(f"表 {table!r} 不存在。当前库有以下表：{known}")
    return table


def _require_columns(table: str, names: list[str]) -> None:
    have = {c["name"] for c in jac_db.columns_of(table)}
    missing = [n for n in names if n not in have]
    if missing:
        raise ValueError(
            f"表 {table} 没有这些列：{missing}。实际列：{sorted(have)}")


def _as_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return None


def _window(days: int, table: str = PARAM_TABLE,
            column: str | None = None) -> tuple[Any, Any]:
    """按"表里最后一条记录"向前推 ``days`` 天，返回 ``(start, end)``。

    刻意不用 ``NOW()``：演示数据是 2026-08 至 2026-11 的历史区间。
    """
    if days <= 0:
        return None, None
    col = column or TIME_COLUMNS.get(table, "ts")
    last = _as_dt(jac_db.scalar(f"SELECT MAX(`{col}`) FROM `{table}`"))
    if last is None:
        return None, None
    return last - timedelta(days=days), last


def _where_window(col: str, start: Any, end: Any) -> tuple[str, list[Any]]:
    if start is None or end is None:
        return "", []
    return f" WHERE `{col}` >= %s AND `{col}` <= %s", [start, end]


def _severity_agg() -> list[str]:
    """多值拼接聚合的候选写法（按方言排序，前者失败自动试后者）。

    现场实测（GaussDB M 兼容库，2026-12-09）：``GROUP_CONCAT(DISTINCT severity
    ORDER BY severity)`` **可以**执行；而 ``string_agg(DISTINCT severity, ',')
    `` 在聚合参数里同时带 ``DISTINCT`` 和第二实参时报 ``42601 syntax error at or
    near ")"``。所以 M / MySQL 一律先试 GROUP_CONCAT。

    但真正的 PostgreSQL 内核没有 ``GROUP_CONCAT``，所以仍保留 ``string_agg``
    作候选（去掉 DISTINCT，用 ``(id, 值)`` 去重会改变语义，所以直接不去重）。
    """
    dialect = str((jac_db.db_config() or {}).get("dialect") or "mysql").lower()
    mysql_first = f"GROUP_CONCAT(DISTINCT severity ORDER BY severity)"
    pg_form = "string_agg(DISTINCT severity, ',')"
    if dialect.startswith("gauss"):
        # M 兼容库：GROUP_CONCAT 可用；string_agg 现场 42601，只作兜底
        return [mysql_first, pg_form]
    if dialect.startswith("pg") or dialect.startswith("postgres"):
        return [pg_form]
    return [mysql_first]


def _rate(n_part: Any, n_total: Any) -> float | None:
    try:
        n_part, n_total = float(n_part or 0), float(n_total or 0)
    except (TypeError, ValueError):
        return None
    if n_total <= 0:
        return None
    return round(n_part / n_total * 100, 3)


# --------------------------------------------------------------------------- #
# 子命令实现
# --------------------------------------------------------------------------- #
def _inventory(args: argparse.Namespace) -> dict[str, Any]:
    """列出全部表的精确行数与列数。"""
    out = []
    for t in _tables():
        n_rows = jac_db.scalar(f"SELECT COUNT(*) FROM `{t}`", default=0)
        n_cols = len(jac_db.columns_of(t))
        out.append({"table": t, "rows": int(n_rows), "columns": int(n_cols),
                    "time_column": TIME_COLUMNS.get(t, ""),
                    "snapshot": t in SNAPSHOT_TABLES})
    return jac_cli.ok({
        # 不要用 SELECT DATABASE()：GaussDB 无该函数，schema 由 jac_db 统一解析
        "database": jac_db.namespace(),
        "table_count": len(out),
        "tables": out,
        "note": "行数为精确 COUNT(*)。mes_paint_param_result 是涂装工艺参数结果的"
                "唯一存放处（230,048 条）；TDengine paint_ts.st_equip_metric 是"
                "100 台设备的分钟级宽表（行数与覆盖范围以实时查询为准），两者粒度与语义不同，禁止相加。",
    })


def _columns(args: argparse.Namespace) -> dict[str, Any]:
    """查看单表结构。"""
    table = _require_table(args.table)
    cols = jac_db.columns_of(table)
    return jac_cli.ok({
        "table": table,
        "row_count": int(jac_db.scalar(f"SELECT COUNT(*) FROM `{table}`", default=0)),
        "time_column": TIME_COLUMNS.get(table, ""),
        "columns": [{"name": c["name"], "type": c["type"],
                     "nullable": c["nullable"] == "YES",
                     "comment": c.get("comment") or ""} for c in cols],
    })


def _query(args: argparse.Namespace) -> dict[str, Any]:
    """执行一条只读 SQL。"""
    sql = (args.sql or "").strip()
    if not sql:
        raise ValueError("SQL 为空")
    rows = jac_db.query(sql, limit=args.limit or 50)
    return jac_cli.ok({
        "sql": sql,
        "row_count": len(rows),
        "rows": rows,
        "truncated_hint": ("结果已按 --limit 截断；需要更多请加聚合或调大 --limit"
                           if len(rows) >= (args.limit or 50) else ""),
    })


def _nok(args: argparse.Namespace) -> dict[str, Any]:
    """NOK 归因：按工序/测点/错误码/班次/设备/操作工/涂料批次/日期汇总。"""
    if args.group not in NOK_GROUPS:
        raise ValueError(f"不支持的 --group={args.group!r}，可选：{sorted(NOK_GROUPS)}")
    _require_columns(PARAM_TABLE,
                     ["ts", "point_id", "status_code", "error_code", "shift"])
    days = args.days if args.days else 30
    start, end = _window(days)
    where, params = _where_window("ts", start, end)
    expr = NOK_GROUPS[args.group]

    rows = jac_db.query(
        f"SELECT {expr} AS bucket, COUNT(*) AS n, "
        f"SUM(status_code = 'NOK') AS n_nok "
        f"FROM `{PARAM_TABLE}`{where} "
        f"GROUP BY bucket ORDER BY n_nok DESC, n DESC LIMIT %s",
        params + [max(1, int(args.limit or 50))])

    total = sum(int(r["n"]) for r in rows)
    nok = sum(int(r["n_nok"] or 0) for r in rows)
    for r in rows:
        r["n"], r["n_nok"] = int(r["n"]), int(r["n_nok"] or 0)
        r["nok_rate_pct"] = _rate(r["n_nok"], r["n"])

    return jac_cli.ok({
        "table": PARAM_TABLE,
        "group": args.group,
        "window": {"days": days,
                   "start": start.strftime("%Y-%m-%d %H:%M:%S") if start else None,
                   "end": end.strftime("%Y-%m-%d %H:%M:%S") if end else None},
        "totals": {"n": total, "n_nok": nok, "nok_rate_pct": _rate(nok, total)},
        "buckets": rows,
        "note": "判定 NOK 用 status_code='NOK'；实测值列是 measure_value，"
                "时间列是 ts。行数来自 MySQL 单库，不要与 TDengine 的 14.4 万行相加。",
    })


def _defects(args: argparse.Namespace) -> dict[str, Any]:
    """涂装缺陷事件分布（10 种缺陷码）。"""
    table = "mes_defect_event"
    _require_columns(table, ["defect_code", "detect_time", "severity"])
    days = args.days if args.days else 30
    start, end = _window(days, table)
    where, params = _where_window("detect_time", start, end)

    # 聚合写法按候选依次重试：M 兼容库认 GROUP_CONCAT 却不认 string_agg(DISTINCT ..)
    # 的两实参写法，而纯 PG 内核反过来 —— 逐个试比猜方言更可靠（最坏多一次往返）。
    by_code: list[dict[str, Any]] = []
    last_exc: Exception | None = None
    for agg in _severity_agg():
        try:
            by_code = jac_db.query(
                f"SELECT defect_code, COUNT(*) AS n, {agg} AS severities "
                f"FROM `{table}`{where} GROUP BY defect_code ORDER BY n DESC",
                params)
            break
        except Exception as exc:  # noqa: BLE001 - 换下一种聚合写法
            last_exc = exc
    if not by_code and last_exc is not None:
        raise last_exc
    by_day = jac_db.query(
        f"SELECT DATE(detect_time) AS d, COUNT(*) AS n "
        f"FROM `{table}`{where} GROUP BY d ORDER BY d DESC LIMIT %s",
        params + [max(1, int(args.limit or 50))])
    total = int(jac_db.scalar(f"SELECT COUNT(*) FROM `{table}`", default=0))

    return jac_cli.ok({
        "table": table,
        "window_days": days,
        "total_rows_in_table": total,
        "by_code": [{"defect_code": r["defect_code"], "n": int(r["n"]),
                     "severities": r["severities"]} for r in by_code],
        "by_day": [{"date": str(r["d"]), "n": int(r["n"])} for r in by_day],
        "note": "涂装缺陷码共 10 种（D-SAG/D-COL/D-ADH/...）；"
                "缺陷事件是车身级质量事实，不要与参数结果行数相加。",
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    """口径自检：把"提示词里的红线"变成机器断言。"""
    problems: list[str] = []
    checks: dict[str, Any] = {}

    tables = set(_tables())
    checks["table_count"] = len(tables)
    if len(tables) != len(EXPECTED_TABLES):
        problems.append(f"表数 {len(tables)} ≠ {len(EXPECTED_TABLES)}")
    missing = sorted(EXPECTED_TABLES - tables)
    if missing:
        problems.append(f"缺少涂装表：{missing}")
    legacy = sorted(LEGACY_TABLES & tables)
    checks["legacy_tables"] = legacy
    if legacy:
        problems.append(f"出现非涂装域表：{legacy}")

    # 1) 时间列必须真实存在
    time_cols = {}
    for table, col in TIME_COLUMNS.items():
        if not col:
            continue
        if table not in tables:
            problems.append(f"缺表 {table}")
            continue
        have = {c["name"] for c in jac_db.columns_of(table)}
        time_cols[table] = {"column": col, "exists": col in have}
        if col not in have:
            problems.append(f"{table}.{col} 不存在（候选：{sorted(have)}）")
    checks["time_columns"] = time_cols

    # 2) 快照表重复度
    snap = {}
    for table, key in SNAPSHOT_TABLES.items():
        if table not in tables:
            continue
        row = jac_db.query_one(
            f"SELECT COUNT(*) AS n, COUNT(DISTINCT `{key}`) AS n_keys, "
            f"COUNT(DISTINCT snapshot_date) AS n_snap FROM `{table}`")
        n, n_keys = int(row["n"]), int(row["n_keys"])
        snap[table] = {"rows": n, "distinct_keys": n_keys,
                       "snapshots": int(row["n_snap"]),
                       "dup_factor": round(n / n_keys, 2) if n_keys else None}
        if n != n_keys:
            problems.append(
                f"{table} 有 {n} 行但只有 {n_keys} 个 {key}：使用前必须按 "
                f"snapshot_date 取最新一期")
    checks["snapshot_dedup"] = snap

    # 3) 缺陷码集合
    codes = [r["defect_code"] for r in jac_db.query(
        "SELECT DISTINCT defect_code FROM mes_defect_event ORDER BY defect_code")]
    checks["defect_codes"] = codes
    if len(codes) != 10:
        problems.append(f"缺陷码 {len(codes)} 个 ≠ 10：{codes}")
    if "D-SLIP" in codes:
        problems.append("缺陷码里出现了 D-SLIP —— 涂装域不存在该码")

    # 4) 参数结果关键列与总行数
    need = ["ts", "point_id", "process_code", "equipment_id", "measure_value",
            "status_code", "error_code", "batch_no", "record_id"]
    _require_columns(PARAM_TABLE, need)
    n_rows = int(jac_db.scalar(f"SELECT COUNT(*) FROM `{PARAM_TABLE}`", default=0))
    checks["param_columns_ok"] = True
    checks["param_rows"] = n_rows
    if n_rows != PARAM_ROWS:
        problems.append(f"{PARAM_TABLE} 行数 {n_rows} ≠ {PARAM_ROWS}")

    # 5) 工艺规格 56 点
    n_spec = int(jac_db.scalar(
        "SELECT COUNT(*) FROM mes_paint_process_spec", default=0))
    checks["process_spec_points"] = n_spec
    if n_spec != 56:
        problems.append(f"mes_paint_process_spec 点数 {n_spec} ≠ 56")

    # 6) 曲线特征对 OK 抽样、对 NOK 全留（≈20%）
    curve: dict[str, Any] = {}
    if "mes_paint_curve_feature" in tables:
        counts = {r["s"]: int(r["n"]) for r in jac_db.query(
            "SELECT p.status_code AS s, COUNT(*) AS n "
            "FROM mes_paint_param_result p "
            "JOIN mes_paint_curve_feature c ON c.record_id = p.record_id "
            "GROUP BY p.status_code")}
        total_ok = int(jac_db.scalar(
            "SELECT COUNT(*) FROM mes_paint_param_result WHERE status_code = 'OK'",
            default=0))
        total_nok = int(jac_db.scalar(
            "SELECT COUNT(*) FROM mes_paint_param_result WHERE status_code = 'NOK'",
            default=0))
        curve = {
            "ok_with_curve": counts.get("OK", 0),
            "nok_with_curve": counts.get("NOK", 0),
            "ok_total": total_ok, "nok_total": total_nok,
            "ok_retention_pct": _rate(counts.get("OK", 0), total_ok),
            "nok_retention_pct": _rate(counts.get("NOK", 0), total_nok),
        }
        if (curve["nok_retention_pct"] or 0) < 99:
            problems.append("NOK 曲线保留率不是 100%，曲线表口径已变")
        if (curve["ok_retention_pct"] or 0) > 35:
            problems.append("OK 曲线保留比例异常偏高，请确认是否被全量回灌")
    checks["curve_feature"] = curve

    return jac_cli.ok({"checks": checks, "problems": problems,
                       "status": "ok" if not problems else "warn"})


_HANDLERS = {
    "inventory": _inventory,
    "columns": _columns,
    "query": _query,
    "nok": _nok,
    "defects": _defects,
    "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    """子命令行解析器（通用参数同时挂在顶层与各子命令上）。"""
    ap = jac_cli.build_parser("江淮涂装车间 MES 库（MySQL jac_paint_mes）只读取数与结构探查")
    common = jac_cli.common_parent()
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    sub.add_parser("inventory", parents=[common],
                   help="列出全部表的精确行数（COUNT(*)）与列数")
    p = sub.add_parser("columns", parents=[common], help="查看单表结构")
    p.add_argument("table", help="表名，如 mes_paint_param_result")
    p = sub.add_parser("query", parents=[common], help="执行一条只读 SQL（自动补 LIMIT）")
    p.add_argument("sql", help="SELECT/WITH/SHOW 开头的语句")
    p = sub.add_parser("nok", parents=[common], help="NOK 归因（默认近 30 天）")
    p.add_argument("--group", default="process", choices=sorted(NOK_GROUPS),
                   help="归因维度（默认 process）")
    p.set_defaults(days=30)
    p = sub.add_parser("defects", parents=[common], help="涂装缺陷事件分布（默认近 30 天）")
    p.set_defaults(days=30)
    sub.add_parser("check", parents=[common], help="口径自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    """按子命令分派。"""
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
