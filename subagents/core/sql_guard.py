# -*- coding: utf-8 -*-
"""只读 SQL 守卫与执行器。

安全边界在工具层：只允许单条 SELECT/CTE，拒绝任何 DDL/DML、批处理与
危险扩展；执行层再限制超时和返回行数，并回滚事务。
"""
from __future__ import annotations

import csv
import logging
import numbers
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config, dictionary

logger = logging.getLogger("mes.sql")

FORBIDDEN = {
    "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "EXEC", "EXECUTE", "GRANT", "REVOKE", "DENY", "BACKUP",
    "RESTORE", "DBCC", "SHUTDOWN", "USE", "KILL", "WAITFOR", "BULK",
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "WRITETEXT", "UPDATETEXT",
    # SELECT ... INTO 会创建新表，是只读守卫必须拦住的写路径。
    "INTO",
}

# 只读系统元数据视图，用于迁移前核查与容量评估。
SYSTEM_VIEWS = {
    "columns", "types", "tables", "schemas", "indexes", "objects",
    "dm_db_partition_stats", "dm_db_index_physical_stats",
    # 只读系统元数据视图（DDL 影响面分析用），不属于数据字典的业务表
    "sql_modules", "sql_expression_dependencies", "sql_dependencies",
    "all_objects", "all_columns",
}


def _normalize_table_ref(raw: str) -> tuple[str, str]:
    parts = [part.strip().strip("[]") for part in raw.split(".")]
    if len(parts) >= 2:
        return parts[-1], parts[-2].lower()
    return parts[0], ""


def strip_comments_and_literals(sql: str) -> str:
    """单次扫描剥离注释与字符串字面量，保留标识符（含 [] / ""）。

    不能先用正则删 ``--``：字符串里的 ``'--'`` 会被误删，后面的写语句反而被
    当成注释吞掉。状态机同时处理单引号转义、括号标识符和嵌套块注释。
    """
    text = str(sql or "")
    out: list[str] = []
    i = 0
    size = len(text)
    while i < size:
        char = text[i]
        if char == "'":
            out.append("''")
            i += 1
            while i < size:
                if text[i] == "'":
                    if i + 1 < size and text[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if char == "-" and i + 1 < size and text[i + 1] == "-":
            i += 2
            while i < size and text[i] not in "\r\n":
                i += 1
            out.append(" ")
            continue
        if char == "/" and i + 1 < size and text[i + 1] == "*":
            i += 2
            depth = 1
            while i < size and depth:
                if text[i] == "/" and i + 1 < size and text[i + 1] == "*":
                    depth += 1
                    i += 2
                    continue
                if text[i] == "*" and i + 1 < size and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                    continue
                i += 1
            out.append(" ")
            continue
        if char in ("[", '"'):
            close = "]" if char == "[" else '"'
            out.append(char)
            i += 1
            while i < size:
                out.append(text[i])
                if text[i] == close:
                    if i + 1 < size and text[i + 1] == close:
                        out.append(text[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        out.append(char)
        i += 1
    return "".join(out)


@dataclass
class SqlCheck:
    ok: bool
    errors: list[str]
    warnings: list[str]
    statements: int


def validate_sql(sql: str) -> SqlCheck:
    errors: list[str] = []
    warnings: list[str] = []
    cleaned = strip_comments_and_literals(sql).strip()
    if not cleaned:
        return SqlCheck(False, ["SQL 为空。"], [], 0)

    # 只允许末尾一个可选分号，禁止分号拼接第二条语句。
    body = cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned
    if ";" in body:
        errors.append("检测到多条语句；只允许单条 SELECT/CTE。")
    statements = 1

    head = body.lstrip("(").strip()
    if not re.match(r"^(SELECT|WITH)\b", head, re.I):
        errors.append("只允许 SELECT 或 WITH 查询，禁止修改数据或结构。")

    for token in sorted(FORBIDDEN):
        if re.search(rf"\b{re.escape(token)}\b", body, re.I):
            errors.append(f"禁止关键字：{token}")
    if re.search(r"\bxp_[A-Za-z0-9_]+", body, re.I):
        errors.append("禁止扩展存储过程 xp_*。")
    if re.search(r"\bsp_[A-Za-z0-9_]+", body, re.I):
        warnings.append("出现 sp_* 名称；确认只是业务字段而非存储过程。")

    # 表名必须来自字典；CTE 名和只读系统元数据视图先排除。
    ctes = set(re.findall(r"(?:WITH|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", body, re.I))
    known = set(dictionary.table_map())
    for raw_ref in re.findall(
        r"\b(?:FROM|JOIN)\s+((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}\[?[A-Za-z_][A-Za-z0-9_]*\]?)",
        body,
        re.I,
    ):
        raw, schema = _normalize_table_ref(raw_ref)
        if raw in ctes:
            continue
        if schema in {"sys", "information_schema"} and raw.lower() in SYSTEM_VIEWS:
            continue
        if raw not in known:
            errors.append(f"未知表：{raw_ref}")

    # 逗号连接的第二张表也必须来自字典：旧正则只看 FROM 后第一个表，
    # `FROM Pack_Route, Pack_Unknown` 会漏掉后面的未知表。
    table_ref = r"((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}\[?[A-Za-z_][A-Za-z0-9_]*\]?)"
    for left, right in re.findall(
        rf"\bFROM\s+{table_ref}\s*,\s*{table_ref}", body, re.I
    ):
        for raw_ref in (left, right):
            raw, schema = _normalize_table_ref(raw_ref)
            if raw in ctes:
                continue
            if schema in {"sys", "information_schema"} and raw.lower() in SYSTEM_VIEWS:
                continue
            if raw not in known:
                errors.append(f"未知表：{raw_ref}")

    if "SELECT *" in re.sub(r"\s+", " ", body).upper():
        warnings.append("SELECT * 会放大 I/O 与契约漂移风险，建议显式列名。")
    if not re.search(r"\b(TOP\s+\d+|OFFSET\s+\d+\s+ROWS)\b", body, re.I):
        warnings.append("未看到 TOP/OFFSET；执行器仍会截断到 MES_MAX_ROWS。")
    return SqlCheck(not errors, errors, warnings, statements)


def _md_table(rows: list[tuple[Any, ...]], headers: list[str]) -> str:
    def clean(value: Any) -> str:
        if value is None:
            return "NULL"
        return str(value).replace("|", "\\|").replace("\n", " ")[:300]

    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows:
        out.append("| " + " | ".join(clean(v) for v in row) + " |")
    return "\n".join(out)


def _sql_preview(sql: str, limit: int = 600) -> str:
    text = " ".join(str(sql or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _connect() -> tuple[Any, str]:
    """建立只读连接，返回 ``(connection, driver)``。

    优先 ODBC（能带 ``ApplicationIntent=ReadOnly`` 走只读路由），不可用时退回
    pymssql（纯 TDS，不需要安装 ODBC 驱动）。两者都没有就抛 ImportError。
    """
    odbc_error: Exception | None = None
    started = time.perf_counter()
    logger.info(
        "SQL 连接开始 | candidates=odbc,pymssql | server=%s | port=%s | "
        "database=%s | user=%s | timeout=%ss | readonly=true",
        config.DB_SERVER, config.DB_PORT, config.DB_NAME, config.DB_USER,
        config.SQL_TIMEOUT_SECONDS,
    )
    if config.DB_CONNECTION:
        try:
            import pyodbc  # type: ignore

            if pyodbc.drivers():
                conn = pyodbc.connect(
                    config.DB_CONNECTION, timeout=config.SQL_TIMEOUT_SECONDS
                )
                logger.info(
                    "SQL 连接成功 | driver=pyodbc | server=%s | database=%s | "
                    "elapsed=%.0fms | readonly=true",
                    config.DB_SERVER, config.DB_NAME,
                    (time.perf_counter() - started) * 1000,
                )
                return conn, "pyodbc"
            odbc_error = RuntimeError("未安装 ODBC 驱动")
            logger.info("ODBC 驱动不可用，回退 pymssql | reason=%s", odbc_error)
        except ImportError as exc:
            odbc_error = exc
            logger.info("pyodbc 未安装，回退 pymssql | %s", exc)
        except Exception as exc:  # 驱动装但连不上，先记下，试试 pymssql
            odbc_error = exc
            logger.warning(
                "ODBC 连接失败，回退 pymssql | %s: %s",
                type(exc).__name__, str(exc)[:300], exc_info=True,
            )

    try:
        import pymssql  # type: ignore
    except ImportError:
        logger.error("数据库驱动不可用：pyodbc/pymssql 均未安装")
        raise ImportError(
            "pyodbc/pymssql 均不可用。装 pymssql（pip install pymssql）"
            "或安装 ODBC Driver 18 并配置 MES_DB_CONNECTION。"
        ) from odbc_error

    if not config.has_db():
        logger.error("数据库未配置口令：config/db_config.json 或 MES_DB_PASSWORD")
        raise RuntimeError(
            "未配置数据库口令：config/db_config.json 的 password，或环境变量 MES_DB_PASSWORD"
        )
    try:
        conn = pymssql.connect(
            server=config.DB_SERVER,
            port=str(config.DB_PORT),
            user=config.DB_USER,
            password=config.DB_PASSWORD,
            database=config.DB_NAME,
            timeout=config.SQL_TIMEOUT_SECONDS,
            login_timeout=min(15, config.SQL_TIMEOUT_SECONDS),
            charset="UTF-8",
            appname="mes-agent-readonly",
        )
    except Exception as exc:  # 连接失败要带堆栈写入日志，再交给上层转成可读消息
        logger.exception(
            "SQL 连接失败 | driver=pymssql | server=%s | port=%s | database=%s | "
            "user=%s | timeout=%ss | %s: %s",
            config.DB_SERVER, config.DB_PORT, config.DB_NAME, config.DB_USER,
            config.SQL_TIMEOUT_SECONDS, type(exc).__name__, str(exc)[:300],
        )
        raise
    logger.info(
        "SQL 连接成功 | driver=pymssql | server=%s | port=%s | database=%s | "
        "user=%s | elapsed=%.0fms | readonly=true",
        config.DB_SERVER, config.DB_PORT, config.DB_NAME, config.DB_USER,
        (time.perf_counter() - started) * 1000,
    )
    return conn, "pymssql"


def _execute(sql: str, max_rows: int | None = None, cap: int = 2000) -> dict[str, Any]:
    """执行单条只读查询，返回结构化结果。

    ``{"ok": bool, "message": str, "headers": [...], "rows": [...], "truncated": bool}``
    —— 失败时只有 ``message``，成功时 ``message`` 是一行摘要（“返回 N 行…”）。
    """
    check = validate_sql(sql)
    if not check.ok:
        logger.warning(
            "SQL 被拒绝 | errors=%s | warnings=%s | sql=%s",
            check.errors, check.warnings, _sql_preview(sql),
        )
        return {"ok": False, "message": "SQL 被拒绝：\n- " + "\n- ".join(check.errors)}
    if not config.ALLOW_SQL_EXECUTION:
        logger.warning("SQL 被禁用（MES_ALLOW_SQL=0）| sql=%s", _sql_preview(sql))
        return {
            "ok": False,
            "message": "当前配置禁止执行 SQL（MES_ALLOW_SQL=0）。可只返回 SQL 供人工复核。",
        }
    if not config.has_db():
        logger.warning("SQL 未执行：数据库未配置 | sql=%s", _sql_preview(sql))
        return {
            "ok": False,
            "message": (
                "未配置数据库连接（MES_DB_PASSWORD / MES_DB_CONNECTION），无法执行。\n"
                "已通过只读校验的 SQL 如下，可导出 CSV 后交给分析工具：\n\n```sql\n"
                + sql.strip() + "\n```"
            ),
        }

    limit = min(max_rows or config.MAX_ROWS, cap)
    started = time.time()
    conn = None
    logger.info(
        "SQL 执行开始 | max_rows=%s | timeout=%ss | sql=%s",
        limit, config.SQL_TIMEOUT_SECONDS, _sql_preview(sql),
    )
    try:
        conn, driver = _connect()
    except ImportError as exc:
        logger.error("SQL 无法连接：驱动缺失 | %s", exc)
        return {"ok": False, "message": f"无法连接数据库：{exc}"}
    except Exception as exc:  # 连接失败要原样反馈，而不是伪装成空结果
        logger.error(
            "SQL 无法连接 | %s: %s | sql=%s",
            type(exc).__name__, str(exc)[:300], _sql_preview(sql),
        )
        return {"ok": False, "message": f"数据库连接失败：{type(exc).__name__}: {exc}"}
    try:
        if driver == "pyodbc":
            conn.autocommit = False
        cursor = conn.cursor()
        if driver == "pyodbc":
            cursor.timeout = config.SQL_TIMEOUT_SECONDS
        cursor.execute(sql)
        if cursor.description is None:
            logger.warning("SQL 查询未返回结果集 | driver=%s | sql=%s", driver, _sql_preview(sql))
            return {"ok": False, "message": "查询未返回结果集。"}
        headers = [d[0] for d in cursor.description]
        rows = cursor.fetchmany(limit + 1)
        truncated = len(rows) > limit
        rows = [tuple(r) for r in rows[:limit]]
        elapsed = time.time() - started
        logger.info(
            "SQL 执行完成 | driver=%s | rows=%d | truncated=%s | columns=%d | "
            "elapsed=%.2fs | sql=%s",
            driver, len(rows), truncated, len(headers), elapsed, _sql_preview(sql),
        )
        prefix = (
            f"返回 {len(rows)} 行"
            + ("（已截断）" if truncated else "")
            + f"，耗时 {elapsed:.2f}s。\n\n"
        )
        return {
            "ok": True,
            "message": prefix,
            "headers": headers,
            "rows": rows,
            "truncated": truncated,
        }
    except Exception as exc:  # 数据库错误需要原样反馈给分析代理
        logger.exception(
            "SQL 执行失败 | driver=%s | elapsed=%.2fs | %s: %s | sql=%s",
            driver, time.time() - started, type(exc).__name__, str(exc)[:500],
            _sql_preview(sql),
        )
        return {"ok": False, "message": f"数据库执行失败：{type(exc).__name__}: {exc}"}
    finally:
        if conn is not None:
            try:
                conn.rollback()
                conn.close()
            except Exception:
                logger.debug("SQL 连接关闭失败（已忽略）", exc_info=True)


def run_readonly_sql(sql: str, max_rows: int | None = None) -> str:
    result = _execute(sql, max_rows=max_rows)
    if not result["ok"]:
        return result["message"]
    return result["message"] + _md_table(result["rows"], result["headers"])


def _csv_target(filename: str) -> Path:
    """把导出的 CSV 固定在项目 ``tmp/`` 下，只接受纯文件名，杜绝路径穿越。"""
    name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", filename or "").strip(".-")
    if not name:
        name = "sql-export-" + time.strftime("%Y%m%d-%H%M%S")
    if not name.lower().endswith(".csv"):
        name += ".csv"
    target_dir = Path(config.PROJECT_ROOT) / "tmp"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / name


def run_sql_to_csv(
    sql: str,
    filename: str = "",
    max_rows: int = 20000,
) -> str:
    """执行只读查询并把**全部结果行**写成 UTF-8 BOM 的 CSV，返回文件绝对路径。

    这是「数据库 → 能力分析」的桥梁：``analyze_csv_cpk`` / ``compare_csv_groups``
    等工具只吃 CSV，靠它把取数结果落盘。文件放在 ``tmp/``，可通过 ``/download``
    下发（该目录在白名单内）。
    """
    result = _execute(sql, max_rows=max_rows, cap=20000)
    if not result["ok"]:
        return result["message"]
    headers = result["headers"]
    rows = result["rows"]
    if not rows:
        return "查询返回 0 行，未生成 CSV。请先确认时间窗与过滤条件（不要用空结果算 Cpk）。"

    target = _csv_target(filename)
    try:
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(["" if v is None else v for v in row])
    except OSError as exc:
        logger.exception("SQL CSV 写入失败 | path=%s | rows=%d", target, len(rows))
        return f"CSV 写入失败：{type(exc).__name__}: {exc}"

    try:
        logger.info(
            "SQL CSV 导出完成 | rows=%d | bytes=%d | path=%s",
            len(rows), target.stat().st_size, target,
        )
    except OSError:
        logger.info("SQL CSV 导出完成 | rows=%d | path=%s", len(rows), target)
    numeric = _numeric_columns(headers, rows)
    lines = [
        result["message"].rstrip(),
        f"CSV 已导出：`{target}`",
        f"列（{len(headers)}）：{', '.join(str(h) for h in headers)}",
    ]
    if numeric:
        lines.append(
            "可做能力分析的数值列："
            + ", ".join(f"`{name}`" for name in numeric[:12])
        )
    lines.append(
        "下一步：调用 `analyze_csv_cpk(csv_path=上面的路径, value_column=<列>, lsl=..., usl=...)`；"
        "要按点位/设备/班次分别出结果就加 `group_column=<分组列>`。"
    )
    return "\n".join(lines)


def _numeric_columns(headers: list[str], rows: list[tuple[Any, ...]], sample: int = 200) -> list[str]:
    """挑出真正可参与统计的数值列（采样判断，跳过全空列）。"""
    numeric: list[str] = []
    for index, name in enumerate(headers):
        seen = 0
        ok = 0
        for row in rows[:sample]:
            value = row[index] if index < len(row) else None
            if value is None or value == "":
                continue
            seen += 1
            if isinstance(value, numbers.Number) and not isinstance(value, bool):
                ok += 1
        if seen and ok / seen >= 0.9:
            numeric.append(str(name))
    return numeric




def build_select(
    table: str,
    columns: list[str] | None = None,
    where: str = "",
    order_by: str = "",
    top: int = 100,
) -> str:
    table_info = dictionary.get_table(table)
    tname = dictionary.short(table_info["table"])
    available = dictionary.column_names(tname)
    selected = columns or [c["name"] for c in dictionary.columns(tname, with_audit=False)]
    unknown = [c for c in selected if c not in available and c != "*"]
    if unknown:
        raise ValueError(f"列不存在：{', '.join(unknown)}；先调用 describe_table 查看字段。")
    quoted = ", ".join("*" if c == "*" else f"[{c}]" for c in selected)
    sql = f"SELECT TOP {max(1, min(top, 5000))} {quoted}\nFROM [{tname}]"
    if where.strip():
        sql += f"\nWHERE {where.strip()}"
    if order_by.strip():
        sql += f"\nORDER BY {order_by.strip()}"
    return sql + ";"
