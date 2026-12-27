# -*- coding: utf-8 -*-
"""GaussDB 只读核对。

三层约束：
1. 只接受 GaussDB，不提供 MySQL 回退；
2. 连接使用只读事务，SQL 客户端只放行单条 SELECT/WITH；
3. 预检读取账户权限，发现可写权限时数据库核对不执行。
"""
from __future__ import annotations

import re
from typing import Any

from .config import Config, ConfigError, DbSettings

_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMMENT_RE = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)
_WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|"
    r"call|do|copy|execute|vacuum|analyze|comment|lock|set|reset|into)\b",
    re.I,
)

DEFAULT_TABLES = (
    "jac_rectify_ticket",
    "jac_rectify_event",
    "jac_alarm_event",
    "jac_supplier_scorecard",
    "jac_supplier_dim_score",
    "jac_pfmea_record",
    "jac_kb_document",
    "jac_vision_task",
    "jac_user",
    "jac_conversation",
    "jac_health_score_snapshot",
    "jac_audit_anchor",
    "jac_auth_config_state",
    "jac_auth_session",
    "jac_auth_global_lock",
    "jac_resource_quota",
    "jac_resource_usage",
)


class DbUnavailable(RuntimeError):
    pass


def guarded_sql(sql: str) -> str:
    """只接受单条查询语句；供内部常量 SQL 使用，不接受外部输入。"""
    text = _COMMENT_RE.sub(" ", sql).strip()
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if ";" in text:
        raise ValueError("只允许单条 SQL")
    head = text.lstrip().lower()
    if not (head.startswith("select ") or head.startswith("with ")):
        raise ValueError("只允许 SELECT/WITH 查询")
    if _WRITE_WORDS.search(text):
        raise ValueError("SQL 含写操作或会话设置关键字")
    return text


def _ident(name: str) -> str:
    if not _TABLE_RE.match(name):
        raise ValueError(f"非法标识符：{name}")
    return f"`{name}`"


class GaussDBCheck:
    def __init__(self, config: Config):
        self.config = config
        self.config_error = ""
        try:
            self.settings: DbSettings | None = config.db_settings()
        except ConfigError as exc:
            self.settings = None
            self.config_error = str(exc)
        self._conn: Any = None
        self.preflight_info: dict[str, Any] = {}

    @property
    def configured(self) -> bool:
        return self.settings is not None

    def _connect(self) -> Any:
        if self._conn is not None:
            return self._conn
        if not self.settings:
            raise DbUnavailable(self.config_error or "未配置 GaussDB 只读连接")
        try:
            import psycopg2  # noqa: PLC0415
            import psycopg2.extras  # noqa: PLC0415
        except ImportError as exc:
            raise DbUnavailable(
                "缺少 GaussDB 厂商提供的 psycopg2 驱动；不能用 MySQL 驱动替代"
            ) from exc

        s = self.settings
        try:
            conn = psycopg2.connect(
                host=s.host,
                port=s.port,
                dbname=s.database,
                user=s.user,
                password=s.password,
                connect_timeout=10,
                application_name="jac_prod_acceptance",
                options=f"-c statement_timeout={int(s.statement_timeout_ms)}",
            )
        except Exception as exc:  # noqa: BLE001
            raise DbUnavailable(f"GaussDB 连接失败：{type(exc).__name__}") from None

        try:
            # 只读事务是最后一道闸门；不支持时宁可阻塞，也不冒险继续。
            conn.set_session(readonly=True, autocommit=False)
        except Exception as exc:  # noqa: BLE001
            conn.close()
            raise DbUnavailable(f"无法建立只读事务：{type(exc).__name__}") from None
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    def query(self, sql: str, params: tuple[Any, ...] = (), *, max_rows: int = 200) -> list[dict[str, Any]]:
        text = guarded_sql(sql)
        conn = self._connect()
        try:
            from psycopg2.extras import RealDictCursor  # noqa: PLC0415

            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(text, params)
                rows = cur.fetchmany(max_rows + 1)
            conn.rollback()
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise DbUnavailable(f"GaussDB 查询失败：{type(exc).__name__}") from None
        if len(rows) > max_rows:
            raise ValueError(f"查询结果超过 {max_rows} 行上限")
        return [dict(r) for r in rows]

    def _scalar(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        rows = self.query(sql, params, max_rows=1)
        if not rows:
            return None
        return next(iter(rows[0].values()))

    def preflight(self) -> dict[str, Any]:
        if self.preflight_info:
            return self.preflight_info
        if not self.settings:
            raise DbUnavailable(self.config_error or "未配置 GaussDB")
        s = self.settings

        version = str(self._scalar("SELECT version() AS v") or "")
        lowered = version.lower()
        mysql_like = ("mysql" in lowered or "mariadb" in lowered)
        is_gauss = s.server_marker in lowered
        if mysql_like and not is_gauss:
            raise DbUnavailable("目标数据库是 MySQL/MariaDB，拒绝执行")

        db_row = self.query(
            "SELECT current_database() AS db, current_schema() AS schema", max_rows=1
        )[0]
        schema_rows = self.query(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name IN (%s, %s)",
            (s.archive_schema, s.mes_schema),
            max_rows=2,
        )
        found_schemas = sorted(str(r.get("schema_name")) for r in schema_rows)

        tables = self._tables(s.archive_schema)
        writable: list[str] = []
        for table in tables:
            if table not in set(DEFAULT_TABLES):
                continue
            qualified = f"{s.archive_schema}.{table}"
            for privilege in ("INSERT", "UPDATE", "DELETE"):
                try:
                    allowed = self._scalar(
                        "SELECT has_table_privilege(current_user, %s, %s) AS p",
                        (qualified, privilege),
                    )
                except DbUnavailable:
                    writable.append(f"{table}:{privilege}:unknown")
                    continue
                if allowed:
                    writable.append(f"{table}:{privilege}")

        self.preflight_info = {
            "serverVersion": version[:200],
            "serverMarker": s.server_marker,
            "isGaussDB": is_gauss,
            "database": str(db_row.get("db") or ""),
            "currentSchema": str(db_row.get("schema") or ""),
            "expectedDatabase": s.database,
            "schemasFound": found_schemas,
            "archiveSchema": s.archive_schema,
            "mesSchema": s.mes_schema,
            "archiveTables": len(tables),
            "writablePrivileges": writable[:20],
            "readOnlyAccount": not writable,
            "statementTimeoutMs": s.statement_timeout_ms,
        }
        return self.preflight_info

    def _tables(self, schema: str) -> list[str]:
        rows = self.query(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
            (schema,),
            max_rows=1000,
        )
        return sorted(str(r.get("table_name")) for r in rows if r.get("table_name"))

    def table_columns(self, schema: str, tables: tuple[str, ...]) -> dict[str, set[str]]:
        placeholders = ", ".join(["%s"] * len(tables))
        rows = self.query(
            "SELECT table_name, column_name FROM information_schema.columns "
            f"WHERE table_schema = %s AND table_name IN ({placeholders})",
            (schema, *tables),
            max_rows=2000,
        )
        out: dict[str, set[str]] = {}
        for row in rows:
            out.setdefault(str(row.get("table_name")), set()).add(str(row.get("column_name")))
        return out

    def sample_latest(self, schema: str, table: str, columns: str, limit: int = 100) -> list[dict[str, Any]]:
        _ident(table)
        cols = ", ".join(_ident(c.strip()) for c in columns.split(",") if c.strip())
        sql = f"SELECT {cols} FROM {_ident(schema)}.{_ident(table)} ORDER BY id DESC LIMIT %s"
        return self.query(sql, (int(limit),), max_rows=limit)
