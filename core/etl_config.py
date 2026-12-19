# -*- coding: utf-8 -*-
"""core.etl_config —— 健康日快照 ETL 的**独立写入通道**配置。

为什么单独一份配置
------------------
应用运行期的 ``JAC_DB_*`` / ``config_manager.get_db_config("mysql")`` 是
**只读 MES 通道**（``skills/_shared/jac_db.py`` 还有语句级只读守卫）。
``health_daily_etl`` 需要按日 ``DELETE + INSERT`` 写 ``mes_equipment_health``，
必须使用独立账号，不能复用应用只读凭据：

    JAC_ETL_DB_*  >  config/env/{env}/db_config.json[etl_mysql]
                  >  config/db_config.json[etl_mysql]

**没有** ``JAC_DB_*`` 回退。配置缺失时 ETL 预检返回 ``config_missing`` 并跳过，
不会影响 Web 服务启动；这也意味着“忘了配 ETL”不会被误当成“用 root 写 MES”。

生产建议 DBA 创建 ``CHANGE_ME``，只授予 ``mes_equipment_health`` 的
SELECT / INSERT / DELETE（GaussDB M 兼容库下 schema 为 ``jac_paint_mes``）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from core import config_env, db_driver

__all__ = [
    "PLACEHOLDER",
    "EtlConfigError",
    "EtlDbConfig",
    "enabled",
    "load",
    "assert_target",
]

PLACEHOLDER = config_env.PLACEHOLDER
_PLACEHOLDERS = (PLACEHOLDER, "CHANGE_ME")

#: 目标表所在库/模式（与 poc_demo_data/sql/01_mysql_ddl.sql 一致）
MES_DATABASE = "jac_paint_mes"
MES_SCHEMA = "jac_paint_mes"


class EtlConfigError(RuntimeError):
    """ETL 写入配置缺失、占位符未替换或目标库不匹配。"""


@dataclass(frozen=True)
class EtlDbConfig:
    """一条 ETL 写连接（与 ``core.config_manager.DatabaseConfig`` 字段兼容）。"""

    dialect: str
    host: str
    port: int
    user: str
    password: str
    database: str
    schema: str = ""
    charset: str = "utf8mb4"
    connect_timeout: int = 10
    read_timeout: int = 60
    search_path: str = ""
    statement_timeout_ms: int = 0

    def dsn(self) -> str:
        tail = f"{self.database}.{self.schema}" if self.schema else self.database
        return f"{self.dialect}://{self.user}@{self.host}:{self.port}/{tail}"

    def masked(self) -> dict[str, Any]:
        return {
            "dialect": self.dialect,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": "***" if self.password else "",
            "database": self.database,
            "schema": self.schema,
        }

    def as_connect_dict(self) -> dict[str, Any]:
        return {
            "dialect": self.dialect,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
            "schema": self.schema,
            "charset": self.charset,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
            "search_path": self.search_path,
            "statement_timeout_ms": self.statement_timeout_ms,
        }


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else None


def _pick(segment: dict[str, Any], field: str, env_name: str, default: Any = None) -> Any:
    value = _env(env_name)
    if value is None:
        value = segment.get(field)
    return default if value in (None, "") else value


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _segment() -> dict[str, Any]:
    try:
        doc = config_env.load_config_json("db_config.json")
    except Exception:  # noqa: BLE001 - 配置损坏按缺失处理，预检会给出明确状态
        return {}
    seg = doc.get("etl_mysql") if isinstance(doc, dict) else None
    if not isinstance(seg, dict):
        return {}
    return {k: v for k, v in seg.items() if not str(k).startswith("_")}


def enabled() -> bool:
    """ETL 总开关；缺省开启，``JAC_HEALTH_ETL_ENABLED=0`` 关闭。"""
    raw = _env("JAC_HEALTH_ETL_ENABLED")
    if raw is None:
        raw = _segment().get("enabled")
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "disabled")


def load() -> EtlDbConfig:
    """读取并校验 ETL 写配置；任何缺项都抛 :class:`EtlConfigError`。"""
    seg = _segment()
    dialect = db_driver.resolve_dialect(
        _pick(seg, "dialect", "JAC_ETL_DB_DIALECT", "mysql")
    )
    host = str(_pick(seg, "host", "JAC_ETL_DB_HOST", "") or "").strip()
    port = _as_int(_pick(seg, "port", "JAC_ETL_DB_PORT", 3306 if dialect == "mysql" else 5432),
                   3306 if dialect == "mysql" else 5432)
    user = str(_pick(seg, "user", "JAC_ETL_DB_USER", "") or "").strip()
    password = str(_pick(seg, "password", "JAC_ETL_DB_PASSWORD", "") or "")
    database = str(_pick(seg, "database", "JAC_ETL_DB_NAME", "") or "").strip()
    schema = str(_pick(seg, "schema", "JAC_ETL_DB_SCHEMA", "") or "").strip()
    search_path = str(_pick(seg, "search_path", "JAC_ETL_DB_SEARCH_PATH", "") or "").strip()
    charset = str(_pick(seg, "charset", "JAC_ETL_DB_CHARSET", "utf8mb4") or "utf8mb4")
    connect_timeout = _as_int(
        _pick(seg, "connect_timeout", "JAC_ETL_DB_CONNECT_TIMEOUT", 10), 10
    )
    read_timeout = _as_int(_pick(seg, "read_timeout", "JAC_ETL_DB_READ_TIMEOUT", 60), 60)
    statement_timeout_ms = _as_int(
        _pick(seg, "statement_timeout_ms", "JAC_ETL_DB_STATEMENT_TIMEOUT_MS", 0), 0
    )

    missing = [
        name for name, value in (
            ("host", host), ("user", user), ("password", password), ("database", database),
        ) if not str(value).strip()
    ]
    if missing:
        raise EtlConfigError(
            "ETL 写库配置缺失：" + ", ".join(missing)
            + "（设置 JAC_ETL_DB_* 或 config/*/db_config.json[etl_mysql]）"
        )
    for label, value in (("host", host), ("user", user), ("password", password),
                         ("database", database), ("schema", schema)):
        if any(mark in str(value) for mark in _PLACEHOLDERS):
            raise EtlConfigError(f"ETL 写库配置 {label} 仍是占位符（{value}）")
    if dialect == db_driver.MYSQL and not schema:
        schema = ""
    return EtlDbConfig(
        dialect=dialect,
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        schema=schema,
        charset=charset,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        search_path=search_path,
        statement_timeout_ms=statement_timeout_ms,
    )


def _row_get(row: Any, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[0]  # pragma: no cover - 正常连接返回 dict
    except Exception:  # noqa: BLE001
        return None


def assert_target(conn: Any, cfg: EtlDbConfig) -> dict[str, str]:
    """校验“连上的是不是 MES 写目标”，不一致立即抛错（绝不先 DELETE）。

    * MySQL：``DATABASE()`` 必须等于 ``cfg.database``；
    * GaussDB M：``current_database()`` 必须等于库名，``current_schema()``
      必须等于 ``cfg.schema``（默认 ``jac_paint_mes``）。
    """
    with conn.cursor() as cur:
        if cfg.dialect == db_driver.MYSQL:
            # 走 db_driver 的方言内省出口，避免业务代码出现 MySQL-only 的
            # DATABASE() 字面量（兼容性测试会拦）。
            cur.execute(db_driver.sql_identity(cfg.dialect))
            row = cur.fetchone()
            actual_db = str(_row_get(row, "db") or "")
            actual_schema = actual_db
        else:
            cur.execute(
                "SELECT current_database() AS db, current_schema() AS sch"
            )
            row = cur.fetchone()
            actual_db = str(_row_get(row, "db") or "")
            actual_schema = str(_row_get(row, "sch") or "")
    if actual_db != cfg.database:
        raise EtlConfigError(
            f"ETL 目标库不匹配：期望 database={cfg.database!r}，实际 {actual_db!r}"
        )
    if cfg.dialect != db_driver.MYSQL and cfg.schema and actual_schema != cfg.schema:
        raise EtlConfigError(
            f"ETL 目标 schema 不匹配：期望 {cfg.schema!r}，实际 {actual_schema!r}"
        )
    return {"database": actual_db, "schema": actual_schema}
