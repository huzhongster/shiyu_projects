# -*- coding: utf-8 -*-
"""jac-mysql-skill :: scripts/main.py —— MES 库（MySQL ``jac_poc_mes``）的只读取数与探查。

设计原则
--------
1. **只读**：所有 SQL 都过 ``jac_db._assert_readonly``（拒绝非 SELECT/WITH/SHOW，
   并在剔除字符串字面量后扫写操作关键字）。
2. **错误是给模型的输入**：查不到 / 列名错 / 表不存在，一律返回结构化
   ``{"ok": false, "kind": ..., "hint": ...}``，让 agent 能直接改参数重试。
3. **口径写进代码**：双投影不可相加、快照表去重、时间列别名，都由子命令固化，
   而不是靠提示词提醒。

子命令
------
    inventory            19 张表的精确行数 + 列数
    columns <table>      表结构（列名/类型/可空/注释）
    query "<sql>"        受保护的只读查询（自动补 LIMIT）
    nok --group ...      NOK 归因（door/error/shift/tool/point/operator/day）
    defects              缺陷事件分布
    check                口径自检（时间列 / 快照重复 / 缺陷码 / 曲线保留比例）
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

# 每张表真正的"时间列"。这是本项目最容易记错的地方：IQC 是 inspect_date
# （不是 inspect_time）、缺陷是 detect_time、SPC 是 trigger_time、拧紧是 ts。
TIME_COLUMNS: dict[str, str] = {
    "mes_tightening_result": "ts",
    "mes_defect_event": "detect_time",
    "mes_spc_event": "trigger_time",
    "mes_iqc_inspection": "inspect_date",
    "mes_rectify_order": "create_time",
    "mes_vehicle": "produce_date",
    "mes_equipment_health": "snapshot_date",
    "mes_supplier_profile": "snapshot_date",
    "mes_work_order": "plan_date",
}

# 快照表：没有唯一键，多期快照必须去重后使用。
SNAPSHOT_TABLES = {
    "mes_equipment_health": "equipment_id",
    "mes_supplier_profile": "supplier_code",
}

# NOK 归因维度 -> SQL 表达式（白名单，永不拼接用户输入）
NOK_GROUPS: dict[str, str] = {
    "door": "SUBSTRING(point_id, 1, 2)",
    "error": "COALESCE(error_code, '(无)')",
    "shift": "COALESCE(`shift`, '(无)')",
    "tool": "tool_id",
    "point": "point_id",
    "operator": "operator_id",
    "day": "DATE(ts)",
}

TIGHTENING_TABLE = "mes_tightening_result"


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #
def _tables() -> list[str]:
    """当前库的全部表名（按名排序）。"""
    rows = jac_db.query(
        "SELECT TABLE_NAME AS t FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() ORDER BY TABLE_NAME")
    return [r["t"] for r in rows]


def _require_table(table: str) -> str:
    """校验表名存在，否则抛 ValueError（jac_cli 会转成 bad_input 信封）。"""
    if not table or not table.replace("_", "").isalnum():
        raise ValueError(f"非法表名 {table!r}：只允许字母数字下划线")
    if not jac_db.table_exists(table):
        known = ", ".join(_tables())
        raise ValueError(f"表 {table!r} 不存在。当前库有以下表：{known}")
    return table


def _require_columns(table: str, names: list[str]) -> None:
    """断言列存在，避免模型写出 Unknown column 的 SQL。"""
    have = {c["name"] for c in jac_db.columns_of(table)}
    missing = [n for n in names if n not in have]
    if missing:
        raise ValueError(
            f"表 {table} 没有这些列：{missing}。实际列：{sorted(have)}")


def _as_dt(value: Any) -> datetime | None:
    """把 MAX(时间列) 的结果统一成 datetime（DATE 列给 date）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return None


def _window(days: int, table: str = TIGHTENING_TABLE,
            column: str | None = None) -> tuple[Any, Any]:
    """按"表里最后一条记录"向前推 ``days`` 天，返回 ``(start, end)``。

    刻意不用 ``NOW()``：演示数据是 2026-08 ~ 2026-11 的历史区间，用当前时间
    会得到空窗口。``days <= 0`` 表示不限制，返回 ``(None, None)``。
    """
    if days <= 0:
        return None, None
    col = column or TIME_COLUMNS.get(table, "ts")
    last = _as_dt(jac_db.scalar(f"SELECT MAX(`{col}`) FROM `{table}`"))
    if last is None:
        return None, None
    return last - timedelta(days=days), last


def _where_window(col: str, start: Any, end: Any) -> tuple[str, list[Any]]:
    """拼时间窗 WHERE 片段（参数化，绝不拼字符串）。"""
    if start is None or end is None:
        return "", []
    return f" WHERE `{col}` >= %s AND `{col}` <= %s", [start, end]


def _rate(n_part: Any, n_total: Any) -> float | None:
    """百分比，保留 3 位小数。"""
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
    """列出全部表的精确行数与列数。

    ``information_schema.TABLE_ROWS`` 对 InnoDB 只是估算值，报数会被质疑
    （"到底 230,048 还是 23 万"），所以这里逐表 ``COUNT(*)``。
    """
    out = []
    for t in _tables():
        n_rows = jac_db.scalar(f"SELECT COUNT(*) FROM `{t}`", default=0)
        n_cols = jac_db.scalar(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (t,), 0)
        out.append({"table": t, "rows": int(n_rows), "columns": int(n_cols),
                    "time_column": TIME_COLUMNS.get(t, ""),
                    "snapshot": t in SNAPSHOT_TABLES})
    return jac_cli.ok({
        "database": jac_db.scalar("SELECT DATABASE()"),
        "table_count": len(out),
        "tables": out,
        "note": "行数为精确 COUNT(*)。mes_tightening_result 与 InfluxDB 的 "
                "tightening_result 是同一事实的两个投影，禁止相加。",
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
    """NOK 归因：按门 / 错误码 / 班次 / 工具 / 点位 / 操作工 / 日期汇总。"""
    if args.group not in NOK_GROUPS:
        raise ValueError(f"不支持的 --group={args.group!r}，可选：{sorted(NOK_GROUPS)}")
    _require_columns(TIGHTENING_TABLE,
                     ["ts", "point_id", "status_code", "error_code", "shift"])
    days = args.days if args.days else 30  # 本子命令默认看近 30 天
    start, end = _window(days)
    where, params = _where_window("ts", start, end)
    expr = NOK_GROUPS[args.group]

    rows = jac_db.query(
        f"SELECT {expr} AS bucket, COUNT(*) AS n, "
        f"SUM(status_code = 'NOK') AS n_nok "
        f"FROM `{TIGHTENING_TABLE}`{where} "
        f"GROUP BY bucket ORDER BY n_nok DESC, n DESC LIMIT %s",
        params + [max(1, int(args.limit or 50))])

    total = sum(int(r["n"]) for r in rows)
    nok = sum(int(r["n_nok"] or 0) for r in rows)
    for r in rows:
        r["n"], r["n_nok"] = int(r["n"]), int(r["n_nok"] or 0)
        r["nok_rate_pct"] = _rate(r["n_nok"], r["n"])

    return jac_cli.ok({
        "table": TIGHTENING_TABLE,
        "group": args.group,
        "window": {"days": days,
                   "start": start.strftime("%Y-%m-%d %H:%M:%S") if start else None,
                   "end": end.strftime("%Y-%m-%d %H:%M:%S") if end else None},
        "totals": {"n": total, "n_nok": nok, "nok_rate_pct": _rate(nok, total)},
        "buckets": rows,
        "note": "判定 NOK 用 status_code='NOK'。行数来自 MySQL 单库，"
                "不要与 InfluxDB 的 230,048 相加。",
    })


def _defects(args: argparse.Namespace) -> dict[str, Any]:
    """缺陷事件分布（缺陷码只有 6 种，且**没有** D-SLIP）。"""
    table = "mes_defect_event"
    _require_columns(table, ["defect_code", "detect_time", "severity"])
    days = args.days if args.days else 30
    start, end = _window(days, table)
    where, params = _where_window("detect_time", start, end)

    by_code = jac_db.query(
        f"SELECT defect_code, COUNT(*) AS n, "
        f"GROUP_CONCAT(DISTINCT severity ORDER BY severity) AS severities "
        f"FROM `{table}`{where} GROUP BY defect_code ORDER BY n DESC",
        params)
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
        "note": "缺陷码只有 6 种，D-SLIP 不存在（E-SLIP 是拧紧表的错误码，"
                "不是缺陷事件）。缺陷事件总量很小，不足以做相关性分析。",
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    """口径自检：把"提示词里的红线"变成机器断言。"""
    problems: list[str] = []
    checks: dict[str, Any] = {}

    # 1) 时间列必须真实存在
    time_cols = {}
    for table, col in TIME_COLUMNS.items():
        if not jac_db.table_exists(table):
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
        if not jac_db.table_exists(table):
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
    if "D-SLIP" in codes:
        problems.append("缺陷码里出现了 D-SLIP —— 该码不存在，是错误码 E-SLIP 被误用")

    # 4) 拧紧结果关键列（口径命脉）
    need = ["ts", "point_id", "tool_id", "status_code", "error_code", "shift",
            "operator_id", "bolt_lot", "record_id"]
    _require_columns(TIGHTENING_TABLE, need)
    checks["tightening_columns_ok"] = True
    checks["tightening_rows"] = int(
        jac_db.scalar(f"SELECT COUNT(*) FROM `{TIGHTENING_TABLE}`", default=0))

    # 5) mes_curve_feature 的 OK 保留比例（≈20%，所以不能用来算 NOK 率）
    curve = {}
    if jac_db.table_exists("mes_curve_feature"):
        rows = jac_db.query(
            "SELECT t.status_code AS s, COUNT(*) AS n "
            "FROM mes_tightening_result t "
            "JOIN mes_curve_feature c ON c.record_id = t.record_id "
            "GROUP BY t.status_code")
        counts = {r["s"]: int(r["n"]) for r in rows}
        total_ok = int(jac_db.scalar(
            "SELECT COUNT(*) FROM mes_tightening_result WHERE status_code = 'OK'",
            default=0))
        total_nok = int(jac_db.scalar(
            "SELECT COUNT(*) FROM mes_tightening_result WHERE status_code = 'NOK'",
            default=0))
        curve = {
            "ok_with_curve": counts.get("OK", 0),
            "nok_with_curve": counts.get("NOK", 0),
            "ok_total": total_ok, "nok_total": total_nok,
            "ok_retention_pct": _rate(counts.get("OK", 0), total_ok),
            "nok_retention_pct": _rate(counts.get("NOK", 0), total_nok),
        }
        if (curve["ok_retention_pct"] or 0) > 90:
            problems.append("mes_curve_feature 的 OK 保留比例异常偏高，"
                            "请确认样本是否被全量回灌")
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
    ap = jac_cli.build_parser("江淮尊界 S800 MES 库（MySQL）只读取数与结构探查")
    common = jac_cli.common_parent()
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    sub.add_parser("inventory", parents=[common],
                   help="列出全部表的精确行数（COUNT(*)）与列数")
    p = sub.add_parser("columns", parents=[common], help="查看单表结构")
    p.add_argument("table", help="表名，如 mes_iqc_inspection")
    p = sub.add_parser("query", parents=[common], help="执行一条只读 SQL（自动补 LIMIT）")
    p.add_argument("sql", help="SELECT/WITH/SHOW 开头的语句")
    p = sub.add_parser("nok", parents=[common], help="NOK 归因（默认近 30 天）")
    p.add_argument("--group", default="door", choices=sorted(NOK_GROUPS),
                   help="归因维度（默认 door）")
    p.set_defaults(days=30)
    p = sub.add_parser("defects", parents=[common], help="缺陷事件分布（默认近 30 天）")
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
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
