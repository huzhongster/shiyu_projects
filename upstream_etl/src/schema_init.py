"""建表入口：执行 sql/upstream_etl_schema.sql（GaussDB M 兼容）。"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from . import db

logger = logging.getLogger("upstream_etl.schema")

SQL_PATH = Path(__file__).resolve().parent.parent / "sql" / "upstream_etl_schema.sql"

_CREATE_INDEX_RE = re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\b", re.I)
_IF_NOT_EXISTS_RE = re.compile(r"\bIF\s+NOT\s+EXISTS\s+", re.I)
_ALREADY_EXISTS_MARKS = ("already exists", "duplicate", "已存在", "重复")

BUSINESS_TABLES = [
    "ods_srm_process_param",
    "ods_srm_process_param_detail",
    "ods_srm_quality_issue",
    "ods_qms_incoming_record",
    "ods_qms_incoming_badness",
    "ods_qms_allquestlist",
    "ods_qms_reject_disposition",
    "ods_qms_incoming_inspection",
]
BOOKKEEPING_TABLES = ["etl_sync_cursor", "etl_sync_run"]
ALL_TABLES = BUSINESS_TABLES + BOOKKEEPING_TABLES


def load_statements(sql_path: Path = SQL_PATH) -> list[str]:
    """按分号拆分 SQL，去掉整行注释（脚本内字符串字面量不含 '--'）。"""
    lines: list[str] = []
    for raw in sql_path.read_text(encoding="utf-8").splitlines():
        if raw.strip().startswith("--"):
            continue
        lines.append(raw)
    text = "\n".join(lines)
    return [stmt.strip() for stmt in text.split(";") if stmt.strip()]


def init_schema(conn, schema: str) -> list[str]:
    """确保 schema 存在并执行建表语句，返回已执行的语句首行列表。"""
    if not schema or not all(c.isalnum() or c == "_" for c in schema):
        raise ValueError(f"非法 schema：{schema!r}")
    cur = conn.cursor()
    executed: list[str] = []
    try:
        logger.info("[建表] schema=%s SQL文件=%s", schema, SQL_PATH)
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        cur.execute(f"SET search_path TO {schema}")
        for stmt in load_statements():
            first_line = stmt.splitlines()[0]
            logger.info("[建表] 执行: %s", first_line)
            if _CREATE_INDEX_RE.match(stmt):
                # 老版本 GaussDB / openGauss 不支持 CREATE INDEX IF NOT EXISTS（42601），
                # 改为去掉 IF NOT EXISTS 执行，并用保存点兜底「已存在」错误。
                plain = _IF_NOT_EXISTS_RE.sub("", stmt, count=1)
                cur.execute("SAVEPOINT etl_ddl")
                try:
                    cur.execute(plain)
                except Exception as exc:  # noqa: BLE001
                    cur.execute("ROLLBACK TO SAVEPOINT etl_ddl")
                    cur.execute("RELEASE SAVEPOINT etl_ddl")
                    msg = str(exc).lower()
                    if getattr(exc, "pgcode", None) == "42P07" or any(
                        k in msg for k in _ALREADY_EXISTS_MARKS
                    ):
                        logger.info("[建表] 索引已存在，跳过: %s", first_line)
                        continue
                    raise
                else:
                    cur.execute("RELEASE SAVEPOINT etl_ddl")
                    executed.append(first_line)
                continue
            cur.execute(stmt)
            executed.append(first_line)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
    logger.info("[建表] schema=%s 执行语句数=%d", schema, len(executed))
    return executed


def verify_schema(conn, schema: str) -> dict[str, bool]:
    """检查 10 张表是否存在。"""
    cur = conn.cursor()
    result: dict[str, bool] = {}
    try:
        for table in ALL_TABLES:
            cols = db.table_columns(cur, schema, table)
            result[table] = len(cols) > 0
            logger.info("[表校验] %s.%s exists=%s columns=%d", schema, table, result[table], len(cols))
    finally:
        cur.close()
    return result
