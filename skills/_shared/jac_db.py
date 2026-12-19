# -*- coding: utf-8 -*-
"""jac_db —— MySQL（jac_paint_mes）只读访问层。

**本模块永不写库。** ``_assert_readonly()`` 会把任何 INSERT/UPDATE/DELETE/
DDL 拦下来 —— 这不是防御性冗余：``poc_demo_data`` 的重灌流程会 DROP 全部表，
agent 一句 "帮我修一下这条数据" 就可能把 23 万条涂装参数记录写脏。

连接每次调用新建、用完即关（AI 分析场景 QPS 极低，
连接池带来的复杂度大于收益；长连接还会被 MySQL ``wait_timeout`` 掐断）。
"""
from __future__ import annotations

import re
import sys
import logging
import time
from pathlib import Path
from typing import Any, Sequence

try:
    from . import jac_datasource, jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_datasource  # type: ignore[no-redef]
    import jac_env  # type: ignore[no-redef]

__all__ = [
    "connect", "query", "query_one", "scalar", "columns_of", "table_exists",
    "list_tables", "namespace", "READONLY_KEYWORDS", "DEFAULT_LIMIT",
]

DEFAULT_LIMIT = 500

logger = logging.getLogger("jac_s800.skills.db")


def _preview(sql: str, limit: int = 500) -> str:
    text = " ".join(str(sql or "").split())
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit})"


def _dsn(cfg: dict[str, Any]) -> str:
    return (
        f"{cfg.get('dialect')}://{cfg.get('user')}@"
        f"{cfg.get('host')}:{cfg.get('port')}/{cfg.get('database')}"
    )


def _load_driver():
    """导入 ``core.db_driver``。

    技能脚本由 ``core.skill_bridge`` 以 ``cwd=项目根目录`` 启动，正常能直接
    import；但技能也可能被外部工具单独执行（如 ``python skills/x/scripts/main.py``
    在别的 cwd 下），因此这里再按目录向上找一次项目根。
    """
    try:
        from core import db_driver  # type: ignore[import-not-found]

        return db_driver
    except ImportError:
        here = Path(__file__).resolve()
        for parent in here.parents:
            if (parent / "core" / "db_driver.py").is_file():
                if str(parent) not in sys.path:
                    sys.path.insert(0, str(parent))
                from core import db_driver  # type: ignore[import-not-found]

                return db_driver
        raise

# 只允许这些语句起始关键字
READONLY_KEYWORDS = ("select", "with", "show", "describe", "desc", "explain")

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|replace|drop|alter|create|truncate|rename|"
    r"grant|revoke|load\s+data|into\s+outfile|into\s+dumpfile)\b",
    re.IGNORECASE,
)


def _assert_readonly(sql: str) -> None:
    """校验 SQL 是只读语句。

    Raises:
        PermissionError: 出现写操作关键字或不是 SELECT/WITH 开头。
    """
    stripped = sql.strip().lstrip("(").strip()
    head = stripped.split(None, 1)[0].lower() if stripped else ""
    if head not in READONLY_KEYWORDS:
        raise PermissionError(
            f"jac_db 只允许只读查询，拒绝执行以 {head!r} 开头的语句。"
            f"允许: {', '.join(READONLY_KEYWORDS)}"
        )
    # 去掉字符串字面量后再查关键字，避免 'delete_flag' 这种列名误判
    scrubbed = re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", "''", stripped)
    hit = _FORBIDDEN.search(scrubbed)
    if hit:
        raise PermissionError(
            f"jac_db 检测到写操作关键字 {hit.group(0)!r}，拒绝执行。"
            "如需改数据请走独立的运维流程，不要通过分析技能修改生产库。"
        )


def db_config() -> dict[str, Any]:
    """MES 库连接配置（MySQL / GaussDB 通用）。

    参数来自 :func:`jac_datasource.resolve`：
    ``JAC_DB_*`` 环境变量 > ``config/env/{JAC_ENV}/db_config.json[mysql]``
    > ``config/db_config.json[mysql]`` > 内置默认。

    历史实现只读环境变量、host 默认 ``127.0.0.1`` —— 生产环境忘记注入
    ``JAC_DB_*`` 时会静默连上本机测试库。现在默认值来自配置文件，
    并且 ``JAC_ENV=prod`` 解析到回环地址会抛
    :class:`jac_datasource.ConfigError`。

    Raises:
        jac_datasource.ConfigError: 生产环境目标为回环地址。
        RuntimeError: 用户名为空。
    """
    db_driver = _load_driver()
    res = jac_datasource.assert_target("mysql")
    dialect = db_driver.resolve_dialect(str(res.values.get("dialect") or "mysql"))

    database = str(res.values.get("database") or "")
    if dialect == db_driver.GAUSS:
        # GaussDB 下两个“库”是同一个 M 兼容库的两个 schema
        database = jac_env.get("JAC_GAUSS_DB_NAME") or database

    user = str(res.values.get("user") or "")
    if not user:
        raise RuntimeError(
            "缺少 MySQL 用户名：请设置 JAC_DB_USER，"
            f"或在 config/env/{res.env}/db_config.json 的 mysql.user 填值"
        )
    try:
        port = int(res.values.get("port") or (3306 if dialect == db_driver.MYSQL else 5432))
    except (TypeError, ValueError):
        port = 3306 if dialect == db_driver.MYSQL else 5432

    schema = str(res.values.get("schema") or "")
    if dialect == db_driver.GAUSS:
        schema = (
            jac_env.get("JAC_DB_SCHEMA", "")
            or jac_env.get("JAC_MES_DB_SCHEMA", "")
            or schema
            or "jac_paint_mes"
        )

    return {
        "dialect": dialect,
        "host": str(res.values.get("host") or "127.0.0.1"),
        "port": port,
        "user": user,
        "password": str(res.values.get("password") or ""),
        "database": database,
        "schema": schema,
        "charset": "utf8mb4",
        "connect_timeout": 10,
        "read_timeout": 120,
    }


def namespace() -> str:
    """当前命名空间（MySQL: 库名；GaussDB: schema 名）—— 内省 SQL 用。"""
    cfg = db_config()
    return str(cfg.get("schema") or cfg.get("database") or "")


def connect(*, autocommit: bool = True):
    """建立 MES 库连接（行对象为 ``dict``，便于直接转 JSON）。

    方言由 ``JAC_DB_DIALECT`` 控制，驱动差异全部在 ``core.db_driver`` 内。
    """
    db_driver = _load_driver()
    cfg = db_config()
    started = time.perf_counter()
    logger.debug("MES 连接 | dsn=%s autocommit=%s", _dsn(cfg), autocommit)
    try:
        conn = db_driver.connect(cfg, autocommit=autocommit)
    except Exception:
        logger.exception(
            "MES 连接失败 | dsn=%s elapsed_ms=%.1f",
            _dsn(cfg), (time.perf_counter() - started) * 1000,
        )
        raise
    logger.debug(
        "MES 连接成功 | dsn=%s elapsed_ms=%.1f",
        _dsn(cfg), (time.perf_counter() - started) * 1000,
    )
    return conn


def query(sql: str, params: Sequence[Any] | None = None, *,
          limit: int | None = None) -> list[dict[str, Any]]:
    """执行只读查询并返回行列表。

    Args:
        sql: 必须是一条 SELECT/WITH/SHOW。
        params: ``%s`` 占位符参数（**永远用参数化，别拼字符串**）。
        limit: 若给出且 SQL 里没有 ``LIMIT``，自动追加 ``LIMIT n``。
    """
    try:
        _assert_readonly(sql)
    except PermissionError:
        logger.warning("MES 只读守卫拒绝 | sql=%s", _preview(sql))
        raise
    if limit and limit > 0 and not re.search(r"\blimit\b", sql, re.IGNORECASE):
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {int(limit)}"
    started = time.perf_counter()
    try:
        conn = connect()
        try:
            with conn.cursor() as cur:
                # 关键：pymysql 只在 args is not None 时才做 `sql % args`，
                # 所以「无参数」必须不传第二个实参。传 `()` 会让任何含字面量 %
                # 的 SQL（如 LIKE '%4821'）抛
                # TypeError: not enough arguments for format string，
                # 症状是「模型一用 LIKE / 取模就失败」，还会被重试放大成死循环。
                if params:
                    cur.execute(sql, params)
                else:
                    cur.execute(sql)
                rows = list(cur.fetchall())
        finally:
            conn.close()
    except Exception:
        logger.exception(
            "MES 查询失败 | sql=%s params=%d elapsed_ms=%.1f",
            _preview(sql), len(params or []), (time.perf_counter() - started) * 1000,
        )
        raise
    logger.debug(
        "MES 查询完成 | sql=%s rows=%d elapsed_ms=%.1f",
        _preview(sql), len(rows), (time.perf_counter() - started) * 1000,
    )
    return rows


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    """返回第一行，无结果返回 None。"""
    rows = query(sql, params, limit=1)
    return rows[0] if rows else None


def scalar(sql: str, params: Sequence[Any] | None = None, default: Any = None) -> Any:
    """返回第一行第一列的值。"""
    row = query_one(sql, params)
    if not row:
        return default
    return next(iter(row.values()), default)


def columns_of(table: str) -> list[dict[str, Any]]:
    """取表结构（列名/类型/是否可空/注释），用于自检与给模型解释字段。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        raise ValueError(f"非法表名: {table!r}")
    db_driver = _load_driver()
    dialect = db_driver.resolve_dialect(jac_env.get("JAC_DB_DIALECT", "mysql"))
    return query(db_driver.sql_columns(dialect), (namespace(), table))


def table_exists(table: str) -> bool:
    """判断当前库（GaussDB: 当前 schema）是否有该表。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        return False
    db_driver = _load_driver()
    dialect = db_driver.resolve_dialect(jac_env.get("JAC_DB_DIALECT", "mysql"))
    return bool(scalar(db_driver.sql_table_exists(dialect), (namespace(), table), 0))


def list_tables(ordered: bool = False) -> list[str]:
    """当前命名空间里的表名列表。

    技能里别再手写 ``information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()``
    —— GaussDB 既没有 ``DATABASE()`` 也没有该表。
    """
    db_driver = _load_driver()
    dialect = db_driver.resolve_dialect(jac_env.get("JAC_DB_DIALECT", "mysql"))
    if db_driver.is_gauss(dialect):
        sql = (
            "SELECT table_name AS t FROM information_schema.tables "
            "WHERE table_schema = %s"
        )
    else:
        sql = (
            "SELECT TABLE_NAME AS t FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = %s"
        )
    if ordered:
        sql += " ORDER BY t"
    return [str(r.get("t") or "") for r in query(sql, (namespace(),))]
