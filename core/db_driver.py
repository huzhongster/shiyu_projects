# -*- coding: utf-8 -*-
"""core.db_driver —— MySQL / GaussDB(openGauss) 双栈驱动适配层。

## 为什么需要这一层

业务代码里的 SQL 是**按 MySQL 语法书写**的，而 GaussDB 的 **M（MySQL）兼容库**
在实际回归中可以原样执行它们（详见 ``tools/gaussdb_sql_compat.py`` 与
``docs/多数据库兼容开发规范.md``）。真正不能原样复用的只有三件事：

1. **驱动**：GaussDB 没有 MySQL 协议，``pymysql`` 连不上。
2. **元数据内省**：``information_schema`` 的 MySQL 扩展列
   （``COLUMN_TYPE`` / ``COLUMN_KEY`` / ``COLUMN_COMMENT``）、
   ``TABLE_SCHEMA = DATABASE()``、``information_schema.SCHEMATA`` 在 GaussDB 上不存在。
3. **命名空间**：MySQL 的「库」在 GaussDB 里只能靠 **schema** 承载，
   且连接时需要显式 ``search_path``。

所以本模块只做「驱动 + 游标 + 少量内省 SQL」，**不做 SQL 改写**。
正则改写 SQL 是上一轮兼容性 bug 的温床（``_extract_indexes`` 把 ``PRIMARY KEY``
当成索引名、``classify_error`` 把 42703 误判成用例缺陷），这里刻意不碰。

## 使用方式

::

    from core import db_driver
    conn = db_driver.connect(cfg, autocommit=False)   # cfg 可以是 DatabaseConfig 或 dict
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM mes_vehicle")
        print(cur.fetchone()["n"])
    conn.close()

``cfg`` 需要的字段：``dialect`` / ``host`` / ``port`` / ``user`` / ``password`` /
``database`` / ``charset`` / ``connect_timeout`` / ``read_timeout``（可选 ``schema``、
``search_path``）。缺项按 MySQL 默认值补齐，``dict`` 与 dataclass 都支持。

## 方言切换

``JAC_DB_DIALECT=mysql|gaussdb``（默认 ``mysql``，也可在 ``config/db_config.json``
的段落里写 ``"dialect": "gaussdb"``）。取值 ``gauss`` / ``opengauss`` /
``postgres`` 一律归一到 ``gaussdb``。

## 铁律（别改）

* **无参数时不传空元组**：``pymysql`` 与 ``psycopg2`` 都只在 ``args is not None``
  时才做 ``sql % args``，传 ``()`` 会让 ``LIKE '%xx'`` 抛
  ``TypeError: not enough arguments for format string``。
* **不要用 ``rowcount`` 判断「插入还是更新」**：MySQL upsert 更新返回 2，
  GaussDB/PG 恒为 1。需要自增主键请用 :func:`insert_returning`。
* **不要假设 ``"x"`` 能引用标识符**：M 兼容库里双引号是字符串字面量，
  标识符要么裸写，要么反引号（见 :func:`quote_ident`）。
"""
from __future__ import annotations

import importlib
import itertools
import logging
import os
import re
import time
from typing import Any, Iterable, Sequence

logger = logging.getLogger("jac_s800.db_driver")

__all__ = [
    "MYSQL",
    "GAUSS",
    "DIALECTS",
    "ENV_DIALECT",
    "PLACEHOLDER",
    "DbCursor",
    "DbConnection",
    "resolve_dialect",
    "is_gauss",
    "driver_name",
    "require_driver",
    "connect",
    "quote_ident",
    "insert_returning",
    "error_info",
    "classify_error",
    "is_duplicate_key",
    "is_table_missing",
    "is_column_missing",
    # 内省 SQL（方言相关）
    "sql_identity",
    "sql_current_namespace",
    "sql_count_tables",
    "sql_list_schemas",
    "sql_columns",
    "sql_table_exists",
    "sql_index_names",
]

# ═══════════════════════════════════════════════════════════════════════════
# 0. 常量
# ═══════════════════════════════════════════════════════════════════════════

MYSQL = "mysql"
GAUSS = "gaussdb"
DIALECTS = (MYSQL, GAUSS)

#: 切换方言的环境变量（优先级：显式参数 > 本变量 > 配置文件 > 默认 mysql）
ENV_DIALECT = "JAC_DB_DIALECT"

#: 两种方言都用 ``%s`` 占位符（``pymysql`` paramstyle=pyformat 的常见写法、
#: ``psycopg2`` paramstyle=pyformat）。这一点是本方案能"不重写 SQL"的前提。
PLACEHOLDER = "%s"

_GAUSS_ALIASES = {"gauss", "gaussdb", "opengauss", "open-gauss", "postgres", "postgresql", "pg"}
_MYSQL_ALIASES = {"mysql", "mariadb", "mariasql"}

#: 需要反引号/双引号才能当标识符用的保留字（本项目实际用到的）
_RESERVED = frozenset(
    {
        "usage", "rows", "key", "keys", "groups", "rank", "window", "order",
        "group", "limit", "offset", "user", "table", "column", "describe",
        "read", "write", "analyze", "check", "references", "index", "status",
    }
)

_IDENT_OK = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SEARCH_PATH_OK = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# ═══════════════════════════════════════════════════════════════════════════
# 1. 方言判定
# ═══════════════════════════════════════════════════════════════════════════


def resolve_dialect(value: Any = None) -> str:
    """把任意写法（``gauss`` / ``openGauss`` / ``pg`` …）归一到 :data:`DIALECTS`。

    Args:
        value: 显式值（``None`` 时回落到 ``JAC_DB_DIALECT`` 环境变量）。

    Raises:
        ValueError: 无法识别的方言名（宁可直接报错，也不要静默连错库）。
    """
    raw = str(value if value not in (None, "") else os.environ.get(ENV_DIALECT, "") or MYSQL)
    key = raw.strip().lower()
    if key in ("", "auto", "default"):
        return MYSQL
    if key in _GAUSS_ALIASES:
        return GAUSS
    if key in _MYSQL_ALIASES:
        return MYSQL
    raise ValueError(
        f"未知数据库方言 {raw!r}（可用：mysql / gaussdb，或设 {ENV_DIALECT}）"
    )


def is_gauss(dialect: Any = None) -> bool:
    """当前（或指定）方言是否为 GaussDB。"""
    return resolve_dialect(dialect) == GAUSS


def driver_name(dialect: Any = None) -> str:
    """方言对应的 Python 驱动模块名。"""
    return "psycopg2" if is_gauss(dialect) else "pymysql"


def require_driver(dialect: Any = None):
    """导入并返回驱动模块；缺失时抛出带安装提示的 ``DriverUnavailable``。"""
    name = driver_name(dialect)
    try:
        return __import__(name)
    except ImportError as exc:  # pragma: no cover - 依赖缺失只在部署时发生
        hint = (
            "pip install psycopg2-binary  (GaussDB/openGauss 走 PostgreSQL 协议)"
            if name == "psycopg2"
            else "pip install pymysql"
        )
        raise DriverUnavailable(f"缺少数据库驱动 {name}：{hint}") from exc


class DriverUnavailable(RuntimeError):
    """数据库驱动未安装。"""


# ═══════════════════════════════════════════════════════════════════════════
# 2. 标识符引用
# ═══════════════════════════════════════════════════════════════════════════


def quote_ident(name: str, dialect: Any = None) -> str:
    """按方言引用标识符（表名/列名/schema 名）。

    * 名字是「安全的简单标识符」且不是保留字 → **裸写**（两边都认，最稳）。
    * MySQL → 反引号。
    * GaussDB → 反引号。

    为什么 GaussDB 也用反引号：本项目部署形态是 ``DBCOMPATIBILITY='M'`` 的
    MySQL 兼容库，那里**双引号是字符串字面量**（``CREATE TABLE "t"`` 直接
    42601）。若将来切到 PG 兼容库，需把这里改成双引号——这是唯一需要动的点。
    """
    raw = str(name or "").strip()
    if not raw:
        raise ValueError("标识符不能为空")
    if _IDENT_OK.match(raw) and raw.lower() not in _RESERVED:
        return raw
    if is_gauss(dialect):
        return "`" + raw.replace("`", "``") + "`"
    return "`" + raw.replace("`", "``") + "`"


# ═══════════════════════════════════════════════════════════════════════════
# 3. 配置读取（dataclass / dict 双支持）
# ═══════════════════════════════════════════════════════════════════════════


def _cfg(cfg: Any, key: str, default: Any = None) -> Any:
    """从 dataclass 或 dict 取配置项；``None`` / 空串视为未设置。"""
    if cfg is None:
        return default
    if isinstance(cfg, dict):
        val = cfg.get(key)
    else:
        val = getattr(cfg, key, None)
    return default if val in (None, "") else val


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _search_path_clause(cfg: Any, dialect: str) -> str:
    """构造 ``search_path`` 值（裸名，逗号分隔）。

    schema 名来自配置常量而非用户输入，仍然逐项校验，避免 ``options`` 被注入。
    """
    if not is_gauss(dialect):
        return ""
    raw = _cfg(cfg, "search_path") or ""
    if not raw:
        schema = _cfg(cfg, "schema") or ""
        parts = [str(schema)] if schema else []
        parts.append("public")
        raw = ",".join(parts)
    parts = [p.strip() for p in str(raw).replace(" ", ",").split(",") if p.strip()]
    for part in parts:
        if not _SEARCH_PATH_OK.match(part):
            raise ValueError(f"非法的 search_path 项 {part!r}（只允许 [A-Za-z0-9_]）")
    return ",".join(parts)


# ═══════════════════════════════════════════════════════════════════════════
# 4. 游标 / 连接包装
# ═══════════════════════════════════════════════════════════════════════════


def _real_dict_cursor(mod: Any = None):
    """取 psycopg2 的 ``RealDictCursor``；驱动缺失/版本不符时返回 ``None``。

    ``gaussdb`` 官方驱动不一定有 ``extras``，所以取不到就退化为 None，
    由调用方决定是"报错"还是"接受 tuple"。
    """
    if mod is None:
        try:
            mod = require_driver(GAUSS)
        except DriverUnavailable:
            return None
    extras = getattr(mod, "extras", None)
    if extras is None:
        # `__import__("psycopg2")` 不会自动导入子模块 extras，必须显式 import
        try:
            extras = importlib.import_module(f"{getattr(mod, '__name__', 'psycopg2')}.extras")
        except Exception:  # noqa: BLE001 - 驱动没有 extras 子模块时降级
            return None
    return getattr(extras, "RealDictCursor", None)


class DbCursor:
    """统一游标：屏蔽 ``pymysql.DictCursor`` 与 ``psycopg2.RealDictCursor`` 的差异。

    * ``execute(sql, params)`` 返回**受影响行数**（pymysql 原生返回 rowcount，
      psycopg2 返回 ``None``，这里统一成 ``int``）。
    * ``params`` 为 ``None`` 时**只传一个实参**给驱动（见模块文档的"铁律"）。
    * 行对象保证是 ``dict``（GaussDB 侧固定用 ``RealDictCursor``）。
    """

    __slots__ = ("_cur", "dialect")

    def __init__(self, cur: Any, dialect: str) -> None:
        self._cur = cur
        self.dialect = dialect

    # ── 执行 ──
    def execute(self, sql: str, params: Sequence[Any] | None = None) -> int:
        if params is None:
            self._cur.execute(sql)
        else:
            self._cur.execute(sql, tuple(params))
        return int(getattr(self._cur, "rowcount", 0) or 0)

    def executemany(self, sql: str, seq_params: Iterable[Sequence[Any]]) -> int:
        rows = [tuple(p) for p in (seq_params or [])]
        if not rows:
            return 0
        self._cur.executemany(sql, rows)
        return int(getattr(self._cur, "rowcount", 0) or 0)

    # ── 取数 ──
    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self) -> list[Any]:
        return list(self._cur.fetchall() or [])

    def fetchmany(self, size: int = 1) -> list[Any]:
        return list(self._cur.fetchmany(size) or [])

    # ── 属性直通 ──
    @property
    def rowcount(self) -> int:
        return int(getattr(self._cur, "rowcount", 0) or 0)

    @property
    def lastrowid(self) -> int:
        return int(getattr(self._cur, "lastrowid", 0) or 0)

    @property
    def description(self):
        return getattr(self._cur, "description", None)

    @property
    def raw(self):
        """底层游标（只在确有方言特例时用）。"""
        return self._cur

    def close(self) -> None:
        self._cur.close()

    # ── 上下文管理 ──
    def __enter__(self) -> "DbCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __getattr__(self, name: str):
        return getattr(self._cur, name)

    def __iter__(self):
        return iter(self._cur)


class DbConnection:
    """统一连接：``cursor()`` 返回 :class:`DbCursor`，其余能力直通底层连接。"""

    __slots__ = ("_conn", "dialect", "dsn_label")

    def __init__(self, conn: Any, dialect: str, dsn_label: str = "") -> None:
        self._conn = conn
        self.dialect = dialect
        self.dsn_label = dsn_label

    def cursor(self, *args, **kwargs) -> DbCursor:
        if self.dialect == GAUSS and not args and "cursor_factory" not in kwargs:
            # 兜底：连接级未设 row_factory 时，这里显式要 RealDictCursor。
            # 少了这一步，psycopg2 返回 tuple，而全项目都按 dict 取值。
            factory = _real_dict_cursor()
            if factory is not None:
                kwargs["cursor_factory"] = factory
        return DbCursor(self._conn.cursor(*args, **kwargs), self.dialect)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            logger.warning("关闭数据库连接失败 | %s", self.dsn_label, exc_info=True)
            raise

    # ── 属性直通（autocommit / ping / server_version …）──
    @property
    def raw(self):
        return self._conn

    def __getattr__(self, name: str):
        return getattr(self._conn, name)

    def __enter__(self) -> "DbConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # 与 psycopg2 的语义保持一致：正常提交、异常回滚，退出即关
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            with_suppress_close(self._conn)


def with_suppress_close(conn: Any) -> None:
    """关闭连接且吞掉关闭阶段的异常（连接已断时 close 也会抛）。"""
    try:
        conn.close()
    except Exception:  # noqa: BLE001
        logger.warning("关闭连接失败（已忽略）", exc_info=True)


# ═══════════════════════════════════════════════════════════════════════════
# 5. 连接工厂
# ═══════════════════════════════════════════════════════════════════════════


def connect(
    cfg: Any = None,
    *,
    autocommit: bool = False,
    database: str | None = None,
    statement_timeout_ms: int | None = None,
) -> DbConnection:
    """建立 MySQL 或 GaussDB 连接。

    Args:
        cfg: ``DatabaseConfig`` 或同名字段的 ``dict``。
        autocommit: 是否自动提交（``CREATE DATABASE`` / 只读查询用 True）。
        database: 覆盖 ``cfg.database``（bootstrap 阶段连系统库时用）。
        statement_timeout_ms: 语句超时（GaussDB 走 ``options``；MySQL 用
            ``read_timeout``，这里不额外设置）。

    Raises:
        DriverUnavailable: 驱动缺失。
        ValueError: ``search_path`` 非法。
    """
    dialect = resolve_dialect(_cfg(cfg, "dialect"))
    mod = require_driver(dialect)
    host = str(_cfg(cfg, "host", "127.0.0.1"))
    port = _as_int(_cfg(cfg, "port", 3306 if dialect == MYSQL else 5432), 3306)
    user = str(_cfg(cfg, "user", "root"))
    password = str(_cfg(cfg, "password", ""))
    dbname = str(database or _cfg(cfg, "database", ""))
    connect_timeout = _as_int(_cfg(cfg, "connect_timeout", 10), 10)
    read_timeout = _as_int(_cfg(cfg, "read_timeout", 60), 60)
    backend = "gaussdb" if dialect == GAUSS else "mysql"
    label = f"{backend}"
    logger.debug("建立数据库连接 | backend=%s autocommit=%s", backend, autocommit)
    started = time.monotonic()

    try:
        if dialect == MYSQL:
            charset = str(_cfg(cfg, "charset", "utf8mb4"))
            raw = mod.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=dbname or None,
                charset=charset,
                cursorclass=mod.cursors.DictCursor,
                connect_timeout=connect_timeout,
                read_timeout=read_timeout,
                autocommit=bool(autocommit),
            )
            conn = DbConnection(raw, dialect, label)
        else:
            # ── GaussDB / openGauss（PostgreSQL 协议）──
            options: list[str] = []
            search_path = _search_path_clause(cfg, dialect)
            if search_path:
                options.append(f"-c search_path={search_path}")
            timeout_ms = _as_int(statement_timeout_ms or _cfg(cfg, "statement_timeout_ms", 0), 0)
            if timeout_ms > 0:
                options.append(f"-c statement_timeout={timeout_ms}")

            kwargs: dict[str, Any] = {
                "host": host,
                "port": port,
                "user": user,
                "password": password,
                "dbname": dbname or "postgres",
                "connect_timeout": connect_timeout,
                "application_name": "jac_paint_agent",
                "client_encoding": "UTF8",
            }
            if options:
                kwargs["options"] = " ".join(options)
            # 行对象必须是 dict（与 MySQL 侧 DictCursor 对齐），否则上层
            # row["col"] / row.get(...) 全部抛 TypeError。
            factory = _real_dict_cursor(mod)
            if factory is not None:
                kwargs["cursor_factory"] = factory

            raw = mod.connect(**kwargs)
            # psycopg2 只能连上之后再设 autocommit（CREATE DATABASE 必须非事务）
            try:
                raw.autocommit = bool(autocommit)
            except Exception:  # noqa: BLE001 - openGauss 老版本驱动可能不认
                logger.warning(
                    "设置 autocommit 失败，沿用驱动默认值 | %s", label, exc_info=True,
                )
            conn = DbConnection(raw, dialect, label)
    except Exception as exc:
        elapsed = (time.monotonic() - started) * 1000
        logger.error("数据库连接失败 | backend=%s elapsed_ms=%.1f error=%s",
                     backend, elapsed, type(exc).__name__)
        try:
            from core import audit_log

            audit_log.emit("backend.connect", "failure", reason="connect_failed",
                           details={"backend": backend, "latencyMs": round(elapsed, 1),
                                    "errorType": type(exc).__name__})
        except Exception:  # noqa: BLE001
            pass
        raise

    elapsed = (time.monotonic() - started) * 1000
    logger.debug("数据库连接成功 | backend=%s elapsed_ms=%.1f", backend, elapsed)
    try:
        from core import audit_log

        audit_log.emit("backend.connect", "success", details={
            "backend": backend, "latencyMs": round(elapsed, 1), "success": True,
        })
    except Exception:  # noqa: BLE001
        pass
    return conn


# ═══════════════════════════════════════════════════════════════════════════
# 6. 自增主键回填
# ═══════════════════════════════════════════════════════════════════════════


_LAST_ID_SAVEPOINT_SEQ = itertools.count(1)


def _first_row_value(row: Any) -> Any:
    """从 dict / RealDictRow / tuple 行里取第一列。"""
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    values = getattr(row, "values", None)
    if callable(values):
        try:
            return next(iter(values()), None)
        except Exception:  # noqa: BLE001
            pass
    try:
        return row[0]
    except Exception:  # noqa: BLE001
        return None


def _id_as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _insert_table_name(sql: str) -> str:
    """从 INSERT SQL 中取目标表名（用于 GaussDB 序列回退）。"""
    m = re.search(r"(?is)\binsert\s+(?:ignore\s+)?into\s+([`\"A-Za-z0-9_.]+)", sql or "")
    if not m:
        return ""
    raw = m.group(1).strip().strip("`\"")
    # `schema`.`table` / schema.table：按点号拆开清理每一段
    parts = [p.strip().strip("`\"") for p in raw.split(".") if p.strip()]
    return parts[-1] if parts else ""


def _run_last_id_candidate(cur: Any, sql: str, params: Sequence[Any] | None = None):
    """执行一条「取最近自增值」候选 SQL；失败时用 SAVEPOINT 恢复事务。

    返回 ``(value, executed_ok)``。GaussDB M 兼容模式不支持
    ``INSERT ... RETURNING``（``FeatureNotSupported``），所以这里依次尝试
    ``LAST_INSERT_ID()``、``LASTVAL()``，最后再走 ``pg_get_serial_sequence +
    CURRVAL`` 回退。每次尝试前打 SAVEPOINT，避免某条函数在 GaussDB 上不存在时
    把整个事务置为 aborted。
    """
    sp = f"jac_last_id_{next(_LAST_ID_SAVEPOINT_SEQ)}"
    has_sp = False
    try:
        cur.execute(f"SAVEPOINT {sp}")
        has_sp = True
    except Exception:  # noqa: BLE001 - autocommit / 不支持 SAVEPOINT 时直接尝试
        has_sp = False
    try:
        if params is None:
            cur.execute(sql)
        else:
            cur.execute(sql, tuple(params))
        row = cur.fetchone()
    except Exception:  # noqa: BLE001
        if has_sp:
            try:
                cur.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                cur.execute(f"RELEASE SAVEPOINT {sp}")
            except Exception:  # noqa: BLE001
                logger.debug("回滚 last_id 探测 SAVEPOINT 失败 | %s", sp, exc_info=True)
        return None, False
    if has_sp:
        try:
            cur.execute(f"RELEASE SAVEPOINT {sp}")
        except Exception:  # noqa: BLE001
            pass
    return _first_row_value(row), True


def _gauss_last_insert_id(cur: Any, sql: str, id_column: str = "id") -> int:
    """GaussDB 侧不依赖 ``RETURNING`` 取刚插入行的自增主键。"""
    any_ok = False
    for cand_sql in (
        "SELECT LAST_INSERT_ID() AS id",
        "SELECT LASTVAL() AS id",
    ):
        value, ok = _run_last_id_candidate(cur, cand_sql, None)
        if ok:
            any_ok = True
            n = _id_as_int(value)
            if n > 0:
                return n

    # 序列回退：先 pg_get_serial_sequence，再查 information_schema 默认值
    table = _insert_table_name(sql)
    seq = ""
    if table:
        seq_val, seq_ok = _run_last_id_candidate(
            cur, "SELECT pg_get_serial_sequence(%s, %s) AS seq", (table, id_column)
        )
        if seq_ok:
            any_ok = True
            seq = str(seq_val or "").strip()
        if not seq:
            default_val, def_ok = _run_last_id_candidate(
                cur,
                "SELECT column_default AS seq FROM information_schema.columns "
                "WHERE table_schema = CURRENT_SCHEMA() AND table_name = %s "
                "AND column_name = %s",
                (table, id_column),
            )
            if def_ok:
                any_ok = True
                m = re.search(r"nextval\(\s*'([^']+)'", str(default_val or ""))
                if m:
                    seq = m.group(1)
    if seq:
        value, ok = _run_last_id_candidate(
            cur, "SELECT CURRVAL(%s) AS id", (seq,)
        )
        if ok:
            any_ok = True
            n = _id_as_int(value)
            if n > 0:
                return n

    if any_ok:
        return 0
    raise RuntimeError(
        "GaussDB 无法获取刚插入行的自增主键：LAST_INSERT_ID() / LASTVAL() / "
        "CURRVAL 均不可用（生产环境不支持 INSERT ... RETURNING）"
    )


def insert_returning(
    conn: DbConnection,
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    id_column: str = "id",
) -> int:
    """执行 INSERT 并返回自增主键。

    MySQL 用 ``cursor.lastrowid``；GaussDB **不使用** ``RETURNING``
    （部分生产 GaussDB M 兼容版本报 ``FeatureNotSupported: INSERT ... RETURNING
    is not supported``），改为 INSERT 后查询会话级最近自增值
    （``LAST_INSERT_ID()`` → ``LASTVAL()`` → 序列 ``CURRVAL``），语义等价且兼容
    各版本 GaussDB。

    注意：调用方传入的 SQL 不要自带 ``RETURNING``。
    """
    body = (sql or "").strip().rstrip(";")
    # 容忍无 ``dialect`` 属性的连接（单测的假对象、旧代码传入的原生连接）
    dialect = resolve_dialect(getattr(conn, "dialect", None))
    if dialect == MYSQL:
        with conn.cursor() as cur:
            if params is None:
                cur.execute(body)
            else:
                cur.execute(body, params)
            new_id = getattr(cur, "lastrowid", 0)
        conn.commit()
        return int(new_id or 0)

    if re.search(r"(?i)\breturning\b", body):
        raise ValueError("GaussDB 的 insert_returning 不接受 SQL 自带 RETURNING")
    try:
        with conn.cursor() as cur:
            if params is None:
                cur.execute(body)
            else:
                cur.execute(body, params)
            new_id = _gauss_last_insert_id(cur, body, id_column=id_column)
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    return int(new_id or 0)


def insert_id(
    cur: Any,
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    id_column: str = "id",
    dialect: Any = None,
) -> int:
    """在**已有事务游标**里执行 INSERT 并返回自增主键（**不 commit**）。

    为什么需要它：``insert_returning()`` 会自己 ``commit``，没法参与调用方
    的多步事务（例如「写消息 + 更新会话头」必须同一个事务）。而
    ``cur.lastrowid`` 在 GaussDB 上恒为 0 —— 业务拿到 ``id=0`` 不会报错，
    只是静默丢主键（前端拿 0 去查详情就查不到），比抛异常更难查。

    GaussDB 侧同样不依赖 ``RETURNING``：INSERT 后用会话级最近自增值回填，
    候选函数/序列回退逻辑与 :func:`insert_returning` 共用。
    """
    body = (sql or "").strip().rstrip(";")
    resolved = resolve_dialect(dialect)
    if resolved == MYSQL:
        if params is None:
            cur.execute(body)
        else:
            cur.execute(body, params)
        return int(getattr(cur, "lastrowid", 0) or 0)

    if re.search(r"(?i)\breturning\b", body):
        raise ValueError("GaussDB 的 insert_id 不接受 SQL 自带 RETURNING")
    if params is None:
        cur.execute(body)
    else:
        cur.execute(body, params)
    return _gauss_last_insert_id(cur, body, id_column=id_column)


# ═══════════════════════════════════════════════════════════════════════════
# 7. 异常归一
# ═══════════════════════════════════════════════════════════════════════════

DUPLICATE_KEY = "duplicate_key"
NOT_NULL = "not_null"
FOREIGN_KEY = "foreign_key"
TABLE_MISSING = "table_missing"
COLUMN_MISSING = "column_missing"
NAME_CONFLICT = "name_conflict"
DUPLICATE_COLUMN = "duplicate_column"
SYNTAX = "syntax"
PERMISSION = "permission"
AUTH = "auth"
CONNECT = "connect"
DEADLOCK = "deadlock"
LOCK_TIMEOUT = "lock_timeout"
UNKNOWN = "unknown"

#: MySQL errno → 归一类别
_MYSQL_CODES = {
    1062: DUPLICATE_KEY,
    1048: NOT_NULL,
    1451: FOREIGN_KEY,
    1452: FOREIGN_KEY,
    1146: TABLE_MISSING,
    1054: COLUMN_MISSING,
    1050: NAME_CONFLICT,
    1061: NAME_CONFLICT,
    1060: DUPLICATE_COLUMN,
    1064: SYNTAX,
    1142: PERMISSION,
    1143: PERMISSION,
    1044: PERMISSION,
    1045: AUTH,
    2003: CONNECT,
    2002: CONNECT,
    2013: CONNECT,
    1213: DEADLOCK,
    1205: LOCK_TIMEOUT,
}

#: SQLSTATE → 归一类别（GaussDB 用 ``exc.pgcode``）
_SQLSTATE_CODES = {
    "23505": DUPLICATE_KEY,
    "23502": NOT_NULL,
    "23503": FOREIGN_KEY,
    "42P01": TABLE_MISSING,
    "42703": COLUMN_MISSING,
    "42P07": NAME_CONFLICT,
    "42701": DUPLICATE_COLUMN,
    "42601": SYNTAX,
    "42501": PERMISSION,
    "28000": AUTH,
    "28P01": AUTH,
    "08001": CONNECT,
    "08006": CONNECT,
    "08003": CONNECT,
    "40001": DEADLOCK,
    "55P03": LOCK_TIMEOUT,
}


def error_info(exc: BaseException) -> dict[str, Any]:
    """把驱动异常拆成 ``{kind, code, sqlstate, message}``（永不抛）。"""
    code = getattr(exc, "pgcode", None)
    sqlstate = code
    errno = None
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        errno = args[0]
    if code is None:
        code = errno
    kind = UNKNOWN
    if sqlstate and str(sqlstate) in _SQLSTATE_CODES:
        kind = _SQLSTATE_CODES[str(sqlstate)]
    elif errno is not None and errno in _MYSQL_CODES:
        kind = _MYSQL_CODES[errno]
    return {
        "kind": kind,
        "code": code,
        "sqlstate": sqlstate,
        "errno": errno,
        "message": str(exc),
        "type": type(exc).__name__,
    }


def classify_error(exc: BaseException) -> str:
    """返回归一后的错误类别（见模块常量 ``DUPLICATE_KEY`` 等）。"""
    return str(error_info(exc)["kind"])


def is_duplicate_key(exc: BaseException) -> bool:
    """唯一键冲突（MySQL 1062 / SQLSTATE 23505）。"""
    return classify_error(exc) == DUPLICATE_KEY


def is_table_missing(exc: BaseException) -> bool:
    """表不存在（MySQL 1146 / SQLSTATE 42P01）。"""
    return classify_error(exc) == TABLE_MISSING


def is_column_missing(exc: BaseException) -> bool:
    """列不存在（MySQL 1054 / SQLSTATE 42703）。"""
    return classify_error(exc) == COLUMN_MISSING


# ═══════════════════════════════════════════════════════════════════════════
# 8. 内省 SQL（方言相关，业务代码不要再手写 information_schema）
# ═══════════════════════════════════════════════════════════════════════════


def sql_identity(dialect: Any = None) -> str:
    """当前库/模式 + 服务器版本（``/health`` 与启动自检用）。

    返回的列名固定为 ``db`` / ``ver``，调用方不用关心方言。
    """
    if is_gauss(dialect):
        return "SELECT current_schema() AS db, version() AS ver"
    return "SELECT DATABASE() AS db, VERSION() AS ver"


def sql_current_namespace(dialect: Any = None) -> str:
    """当前库/schema 名。返回值列名固定为 ``ns``，调用方不用关心方言。

    MySQL 用 ``DATABASE()``，GaussDB 用 ``current_schema()``；业务/DDL 代码
    不要直接拼这两个函数（双栈纪律）。
    """
    if is_gauss(dialect):
        return "SELECT current_schema() AS ns"
    return "SELECT DATABASE() AS ns"


def sql_count_tables(dialect: Any = None) -> str:
    """统计当前命名空间内的表数量（参数：schema 名）。"""
    if is_gauss(dialect):
        return (
            "SELECT COUNT(*) AS n FROM information_schema.tables "
            "WHERE table_schema = %s"
        )
    return "SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s"


def sql_list_schemas(dialect: Any = None) -> str:
    """列出「库」（MySQL: SCHEMATA；GaussDB: pg_namespace）。参数：库名。"""
    if is_gauss(dialect):
        return "SELECT nspname AS name FROM pg_catalog.pg_namespace WHERE nspname = %s"
    return "SELECT SCHEMA_NAME AS name FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s"


def sql_columns(dialect: Any = None) -> str:
    """取列结构（列名 / 类型 / 可空 / 默认 / 注释 / 主键）。

    参数顺序：``(schema, table)``。返回列名固定为
    ``name / type / nullable / default_value / comment / col_key``。
    """
    if is_gauss(dialect):
        # PG 系没有 COLUMN_TYPE / COLUMN_COMMENT / COLUMN_KEY，用 pg_catalog 拼出来。
        # 注意必须用 EXISTS 子查询判定「是否主键/唯一键成员」：
        # 直接 LEFT JOIN pg_index 会让「一列属于 N 个索引」变成 N 行
        # （调用方拿到重复列名），且未命中任何索引时 col_key 会落成假 'MUL'。
        #
        # 语义对齐 MySQL：PRI 是「属于主键」= 联合主键的每一列都给 PRI；
        # 而 UNI / MUL 只看**索引首列**（MySQL 对复合索引的第 2..n 列给空）。
        # P 键保持 ANY，UNI/MUL 用 indkey[0]（int2vector 0 基下标）。
        return (
            "SELECT a.attname AS name, "
            "format_type(a.atttypid, a.atttypmod) AS type, "
            "CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END AS nullable, "
            "pg_get_expr(d.adbin, d.adrelid) AS default_value, "
            "COALESCE(col_description(c.oid, a.attnum), '') AS comment, "
            "CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index pki "
            "                    WHERE pki.indrelid = c.oid AND pki.indisprimary "
            "                      AND a.attnum = ANY(pki.indkey)) THEN 'PRI' "
            "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index uki "
            "                    WHERE uki.indrelid = c.oid AND uki.indisunique "
            "                      AND a.attnum = uki.indkey[0]) THEN 'UNI' "
            "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index mki "
            "                    WHERE mki.indrelid = c.oid "
            "                      AND a.attnum = mki.indkey[0]) THEN 'MUL' "
            "     ELSE '' END AS col_key "
            "FROM pg_catalog.pg_attribute a "
            "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_catalog.pg_attrdef d "
            "       ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "WHERE n.nspname = %s AND c.relname = %s "
            "  AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY a.attnum"
        )
    return (
        "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
        "COLUMN_DEFAULT AS default_value, COLUMN_COMMENT AS comment, "
        "COLUMN_KEY AS col_key "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
        "ORDER BY ORDINAL_POSITION"
    )


def sql_table_exists(dialect: Any = None) -> str:
    """表是否存在。参数：``(schema, table)``。"""
    if is_gauss(dialect):
        return (
            "SELECT COUNT(*) AS n FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s"
        )
    return "SELECT COUNT(*) AS n FROM information_schema.TABLES " "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s"


# ═══════════════════════════════════════════════════════════════════════════
# 9. 方言 SQL 片段（业务 SQL 里不要再硬编码 NOW(3) / DATE_ADD / INTERVAL）
# ═══════════════════════════════════════════════════════════════════════════


def sql_now(frac: int = 3, dialect: Any = None) -> str:
    """当前时间表达式。MySQL：``NOW(3)``；GaussDB：``CURRENT_TIMESTAMP(3)``。

    ``NOW(3)`` 在 PG 系是「函数 now 不存在」（42883），必须换成标准写法。
    """
    f = int(frac or 0)
    if is_gauss(dialect):
        return f"CURRENT_TIMESTAMP({f})" if f > 0 else "CURRENT_TIMESTAMP"
    return f"NOW({f})" if f > 0 else "NOW()"


def sql_seconds_ago(seconds_ph: str = "%s", frac: int = 3, dialect: Any = None) -> str:
    """「当前时间 - N 秒」表达式，``seconds_ph`` 是秒数的占位符。

    两个被现场实打实拒掉的写法，别再试：

    * ``make_interval(secs => %s)`` → ``42883 Function make_interval(secs :=
      integer) does not exist``（GaussDB 内核源自 PG 9.2，没有 9.4 才引入的函数）
    * ``(%s * INTERVAL '1 second')`` → ``42601 syntax error at or near ")"``
      —— M 兼容库的 ``INTERVAL`` 走 **MySQL 文法** ``INTERVAL expr unit``，
      字符串字面量后面没有单位关键字，解析器就卡在紧跟的 ``)`` 上

    正确的 Gauss 写法是 MySQL 风格的 ``INTERVAL %s SECOND``（现场 ``dt_02``
    ``NOW(3) - INTERVAL %s SECOND`` 实测 PASS，占位符放到 ``expr`` 位置没问题）：

        CURRENT_TIMESTAMP(3) - INTERVAL %s SECOND

    把 ``NOW(3)`` 换成 ``CURRENT_TIMESTAMP(3)`` 只是为了让 A/PG 兼容模式也能跑
    （那里 ``now(integer)`` 不存在，42883）；真要换成标准 PG 写法只能把字面量
    放到外面（``%s * INTERVAL '1 second'``），**不能**写 ``INTERVAL '1 second'``
    本身（现场 42601）。
    """
    return f"{sql_now(frac, dialect)} - INTERVAL {seconds_ph} SECOND"


def sql_add_days(ts_ph: str = "%s", days: int = 1, dialect: Any = None) -> str:
    """「时间参数 + N 天」表达式。

    ⚠ 两个被现场拒掉的写法：

    * ``CAST(%s AS timestamp)`` → ``42601 syntax error at or near "timestamp"``
      （M 兼容的 ``CAST`` 走 MySQL 文法，类型名只认 ``CHAR/DATE/DATETIME/
      DECIMAL/SIGNED/…``）
    * ``(%s + INTERVAL '1 day')`` → ``42601 syntax error at or near ")"``
      （同上：``INTERVAL`` 后面必须是 ``expr unit``，不能是一整个字符串字面量）

    所以 Gauss 分支直接用 MySQL 的 ``DATE_ADD``：现场 ``dt_03``
    ``DATE_ADD(%s, INTERVAL 1 DAY)`` 实测 PASS。两库输出相同是**故意的**——
    M 兼容库对 MySQL 日期写法完全兼容，把差异集中在这个函数里，将来真要部署
    A/PG 模式只需改这一处（那里要改成 ``(%s::timestamp + INTERVAL '1 day')``）。
    """
    d = int(days)
    return f"DATE_ADD({ts_ph}, INTERVAL {d} DAY)"


def sql_index_names(dialect: Any = None) -> str:
    """某表的索引名清单。参数：``(schema, table)``。"""
    if is_gauss(dialect):
        return (
            "SELECT i.relname AS name FROM pg_catalog.pg_index x "
            "JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid "
            "JOIN pg_catalog.pg_class t ON t.oid = x.indrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = %s AND t.relname = %s"
        )
    return (
        "SELECT DISTINCT INDEX_NAME AS name FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s"
    )
