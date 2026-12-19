# -*- coding: utf-8 -*-
"""core.config_manager —— 四类数据源的配置与连接工厂（单一真相源）。

与 changcheng_project/core/config_manager.py 同构，但扩为**三个异构数据源**：

    changcheng_project        jac_mock_project
    ---------------------     ------------------------------------------------
    单个 MySQL（3309）        mysql         → jac_paint_mes（涂装业务事实，24 表，只读）
                             archive_mysql → jac_paint_agent（会话/用量归档，可写）
    无时序库                  tdengine      → paint_ts    （5 超级表，1440 行/子表，只读）
    无                        neo4j         → neo4j       （9 label / 9 rel，只读）

优先级（每项独立生效）：环境变量 > ``config/db_config.json`` > 内置默认值。

环境变量：
    MySQL      JAC_DB_HOST / JAC_DB_PORT / JAC_DB_USER / JAC_DB_PASSWORD / JAC_DB_NAME
    Archive    JAC_ARCHIVE_DB_NAME（其余 host/port/user/password 复用 JAC_DB_*）
    TDengine   JAC_TDENGINE_URL / JAC_TDENGINE_USER / JAC_TDENGINE_PASSWORD /
               JAC_TDENGINE_TOKEN / JAC_TDENGINE_DATABASE
    Neo4j      JAC_NEO4J_URI / JAC_NEO4J_USER / JAC_NEO4J_PASSWORD / JAC_NEO4J_DATABASE

设计取舍：
  * ``pymysql`` / ``neo4j`` 全部**函数内导入**，便于没有数据库驱动的环境
    静态导入本模块（如纯 schema 校验、CI 单测）。TDengine 走 REST，只用 httpx。
  * 归档库与 MES 库**物理隔离**：``poc_demo_data/sql/01_mysql_ddl.sql`` 含
    ``DROP TABLE IF EXISTS``，重灌 MES 数据会清空同库的会话历史。
  * 连接工厂只建连接，不做重试；重试与降级由调用方（``core/*_source.py``）决定。

用法::

    from core.config_manager import get_connection, ping_tdengine, neo4j_driver

    conn = get_connection()            # MES 库
    conn = get_connection("archive_mysql")   # 归档库
    with neo4j_driver().session() as s: ...
"""
from __future__ import annotations

import contextlib
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("jac_s800.config_manager")

#: 配置文件基名。真实路径由 ``core.config_env``（= jac_paths + jac_env）解析：
#: ``config/db_config.json`` 为底，``config/env/{JAC_ENV}/db_config.json`` 覆盖。
_CONFIG_NAME = "db_config.json"

# ── 内置默认值 ──
_DEFAULT_MYSQL: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "CHANGE_ME",
    "database": "jac_paint_mes",
    "charset": "utf8mb4",
    "connect_timeout": 10,
    "read_timeout": 60,
}
_DEFAULT_ARCHIVE_MYSQL: dict[str, Any] = {**_DEFAULT_MYSQL, "database": "jac_paint_agent"}
_DEFAULT_TDENGINE: dict[str, Any] = {
    "url": "http://127.0.0.1:6041",
    "user": "root",
    "password": "CHANGE_ME",
    "token": "",
    "database": "paint_ts",
    "timeout_ms": 30000,
}
_DEFAULT_NEO4J: dict[str, Any] = {
    "uri": "bolt://127.0.0.1:7687",
    "user": "neo4j",
    "password": "CHANGE_ME",
    "database": "neo4j",
    "max_connection_pool_size": 32,
}


# ─────────────────────────────────────────────────────────────
# 数据结构
# ─────────────────────────────────────────────────────────────
@dataclass
class DatabaseConfig:
    """单个关系库连接的完整配置（MySQL 或 GaussDB，由 ``dialect`` 区分）。

    ``database`` / ``schema`` 的语义随方言变化：

    * MySQL：``database`` 是库名，``schema`` 留空（表直接用库名限定）。
    * GaussDB：``database`` 是 M 兼容库名，``schema`` 是该库内的命名空间
      （本项目固定为 ``jac_paint_mes`` / ``jac_paint_agent``），连接时会拼进
      ``search_path``。
    """

    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = "CHANGE_ME"
    database: str = "jac_paint_mes"
    charset: str = "utf8mb4"
    connect_timeout: int = 10
    read_timeout: int = 60
    #: 数据库方言：``mysql`` / ``gaussdb``（见 ``core.db_driver``）
    dialect: str = "mysql"
    #: GaussDB 下的 schema 名；MySQL 下为空
    schema: str = ""
    #: 显式 search_path（逗号分隔）；留空则由 ``schema`` + ``public`` 推导
    search_path: str = ""

    def masked(self) -> dict[str, Any]:
        """脱敏视图，供日志/健康检查输出（永不回显密码）。"""
        return {
            "dialect": self.dialect,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": "***" if self.password else "",
            "database": self.database,
            "schema": self.schema,
            "charset": self.charset,
        }

    def dsn(self) -> str:
        """``<dialect>://user@host:port/db[.schema]``（不含密码）。"""
        tail = f"{self.database}.{self.schema}" if self.schema else self.database
        return f"{self.dialect or 'mysql'}://{self.user}@{self.host}:{self.port}/{tail}"


@dataclass
class TDengineConfig:
    """TDengine 3.x REST 连接配置。"""

    url: str = "http://127.0.0.1:6041"
    user: str = "root"
    password: str = "CHANGE_ME"
    token: str = ""
    database: str = "paint_ts"
    timeout_ms: int = 30000

    def masked(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "user": self.user,
            "password": "***" if self.password else "",
            "token": "***" if self.token else "",
            "database": self.database,
        }

    def dsn(self) -> str:
        return f"tdengine://{self.user}@{self.url}/{self.database}"


@dataclass
class Neo4jConfig:
    """Neo4j Bolt 连接配置。"""

    uri: str = "bolt://127.0.0.1:7687"
    user: str = "neo4j"
    password: str = "CHANGE_ME"
    database: str = "neo4j"
    max_connection_pool_size: int = 32

    def masked(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "user": self.user,
            "password": "***" if self.password else "",
            "database": self.database,
        }

    def dsn(self) -> str:
        return f"neo4j://{self.user}@{self.uri}/{self.database}"


# ─────────────────────────────────────────────────────────────
# 配置文件读取
# ─────────────────────────────────────────────────────────────
def _load_file_config() -> dict[str, Any]:
    """读取配置：``config/db_config.json`` + ``config/env/{JAC_ENV}/db_config.json``。

    合并由 ``core.config_env.load_config_json`` 完成（section 级深合并）。
    缺失或损坏返回空 dict（不抛异常），由内置默认值兜底。
    """
    try:
        from core import config_env  # noqa: PLC0415 - 避免 config_env 反向依赖本模块

        return config_env.load_config_json(_CONFIG_NAME)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取数据源配置失败，回退到内置默认值: %s", exc)
        return {}


def _load_dotenv_once() -> None:
    """把仓库根 ``.env`` 灌进 ``os.environ``（只补缺失项，不覆盖）。

    为什么放在 ``core`` 而不是只在 ``server.py`` 里做：配置的**唯一入口**是
    这里。任何入口（server / tools/*.py / 回归脚本 / pytest）只要读配置，
    都应该拿到和线上一致的取值。否则会出这种怪事：
    ``bash tools/run_regression.sh`` 在干净 shell 里跑，preflight 报
    "TDengine 版本探测失败"（.env 里有），而服务本身查得好好的 —— 环境
    差异伪装成故障，把真正的回归失败淹掉。

    ``skills._shared.jac_env`` 不可用时静默跳过（config_manager 不反向依赖
    skills）。
    """
    try:
        from skills._shared import jac_env  # noqa: PLC0415

        jac_env.load_dotenv()
    except Exception:  # noqa: BLE001 - 缺 .env 或技能包未打包都不该影响启动
        logger.warning("config_manager 加载 .env 失败（已忽略）", exc_info=True)


# 导入即生效：本模块是配置的唯一入口，下面的 _merge 只在调用时读 os.environ，
# 所以这一步必须在任何 ConfigManager 实例化之前完成。
_load_dotenv_once()


def _section(raw: dict[str, Any], key: str) -> dict[str, Any]:
    """取文件配置的一个段落；兼容平铺写法（顶层直接是字段）。"""
    seg = raw.get(key)
    if isinstance(seg, dict):
        return {k: v for k, v in seg.items() if not k.startswith("_")}
    if key == "mysql" and "host" in raw:  # 完全平铺的老格式
        return {k: v for k, v in raw.items() if not k.startswith("_")}
    return {}


def _env(name: str) -> str | None:
    """读环境变量；空字符串视为未设置。"""
    val = os.environ.get(name)
    return val if val not in (None, "") else None


def _merge(defaults: dict[str, Any], file_seg: dict[str, Any], env_map: dict[str, str]) -> dict[str, Any]:
    """三层合并：内置默认值 → 文件 → 环境变量。"""
    merged: dict[str, Any] = dict(defaults)
    merged.update(file_seg)
    for key, env_name in env_map.items():
        val = _env(env_name)
        if val is not None:
            merged[key] = val
    return merged


def _as_int(value: Any, default: int, label: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        logger.warning("%s 非法（%r），回退到 %s", label, value, default)
        return default


# ─────────────────────────────────────────────────────────────
# 配置管理器
# ─────────────────────────────────────────────────────────────
class ConfigManager:
    """统一配置管理器（MySQL / TDengine / Neo4j）。

    所有 ``get_*_config()`` 结果被缓存；``reload()`` 清缓存（测试或改配置文件后用）。
    """

    def __init__(self) -> None:
        self._mysql: dict[str, DatabaseConfig] = {}
        self._tdengine: TDengineConfig | None = None
        self._neo4j: Neo4jConfig | None = None
        self._file: dict[str, Any] | None = None

    # ── 文件配置（惰性读一次）──
    @property
    def _raw(self) -> dict[str, Any]:
        if self._file is None:
            self._file = _load_file_config()
        return self._file

    # ── MySQL ──
    _MYSQL_ENV = {
        "host": "JAC_DB_HOST",
        "port": "JAC_DB_PORT",
        "user": "JAC_DB_USER",
        "password": "JAC_DB_PASSWORD",
        "database": "JAC_DB_NAME",
        "dialect": "JAC_DB_DIALECT",
    }

    def get_db_config(self, name: str | None = None) -> DatabaseConfig:
        """获取 MySQL 配置。

        name:
            ``None`` / ``"mysql"``  → 涂装 MES 事实库（JAC_DB_NAME，默认 jac_paint_mes）
            ``"archive_mysql"``     → 归档库（JAC_ARCHIVE_DB_NAME，默认 jac_paint_agent）
        """
        key = (name or "mysql").strip()
        if key in self._mysql:
            return self._mysql[key]
        cfg = self._build_mysql(key)
        self._mysql[key] = cfg
        return cfg

    def _build_mysql(self, key: str) -> DatabaseConfig:
        if key == "archive_mysql":
            defaults = _DEFAULT_ARCHIVE_MYSQL
            file_seg = {**_section(self._raw, "mysql"), **_section(self._raw, "archive_mysql")}
            env_map = dict(self._MYSQL_ENV)
            env_map["database"] = "JAC_ARCHIVE_DB_NAME"
            schema_env, schema_fallback = "JAC_ARCHIVE_DB_SCHEMA", "JAC_DB_SCHEMA"
        elif key == "mysql":
            defaults = _DEFAULT_MYSQL
            file_seg = _section(self._raw, "mysql")
            env_map = dict(self._MYSQL_ENV)
            schema_env, schema_fallback = "JAC_DB_SCHEMA", "JAC_DB_SCHEMA"
        else:
            raise KeyError(f"未找到命名 MySQL 配置 '{key}'。可用：mysql / archive_mysql")

        merged = _merge(defaults, file_seg, env_map)
        # 方言：显式参数已合并进 merged；非法值直接抛（宁可不启动，也别连错库）
        from core import db_driver  # noqa: PLC0415 - 避免与 db_driver 循环导入

        dialect = db_driver.resolve_dialect(merged.get("dialect"))

        if dialect == db_driver.GAUSS:
            # GaussDB：两个 schema 通常在同一个 M 兼容库里，允许用 JAC_GAUSS_DB_NAME
            # 一次指定库名，避免 MySQL 的 JAC_DB_NAME / JAC_ARCHIVE_DB_NAME 各写一份。
            merged["database"] = (
                _env("JAC_GAUSS_DB_NAME") or str(merged.get("database") or defaults["database"])
            )
            # 归档库 schema：只认 JAC_ARCHIVE_DB_SCHEMA / 归档配置里的 schema / 默认归档库名。
            # 不能回退到 JAC_DB_SCHEMA（那是 MES schema）：否则现场只配了
            # JAC_DB_SCHEMA=jac_paint_mes 而漏配 JAC_ARCHIVE_DB_SCHEMA 时，归档连接
            # 会落到 jac_paint_mes，导致 jac_user / jac_captcha 等表全部找不到。
            if key == "archive_mysql":
                schema = (
                    _env(schema_env)
                    or str(merged.get("schema") or "")
                    or str(defaults["database"] or "jac_paint_agent")
                )
            else:
                schema = (
                    _env(schema_env)
                    or str(merged.get("schema") or "")
                    or str(defaults["database"])
                )
        else:
            schema = str(merged.get("schema") or "")

        return DatabaseConfig(
            host=str(merged["host"]),
            port=_as_int(merged.get("port"), int(defaults["port"]), f"{key}.port"),
            user=str(merged["user"]),
            password=str(merged["password"]),
            database=str(merged["database"]),
            charset=str(merged.get("charset") or "utf8mb4"),
            connect_timeout=_as_int(merged.get("connect_timeout"), 10, f"{key}.connect_timeout"),
            read_timeout=_as_int(merged.get("read_timeout"), 60, f"{key}.read_timeout"),
            dialect=dialect,
            schema=schema,
            search_path=str(merged.get("search_path") or _env("JAC_DB_SEARCH_PATH") or ""),
        )

    def get_connection(self, name: str | None = None):
        """获取数据库连接（MySQL 或 GaussDB，非 autocommit）。

        返回 :class:`core.db_driver.DbConnection`，其 ``cursor()`` 的行为与
        ``pymysql.DictCursor`` 一致（行是 ``dict``），业务代码无需改动。
        """
        from core import db_driver  # noqa: PLC0415

        cfg = self.get_db_config(name)
        logger.debug("创建数据库连接 | %s", cfg.dsn())
        return db_driver.connect(cfg, autocommit=False)

    @contextlib.contextmanager
    def connection(self, name: str | None = None):
        """连接上下文管理器（自动关闭；异常时回滚）。"""
        conn = self.get_connection(name)
        try:
            yield conn
        except Exception:
            with contextlib.suppress(Exception):
                conn.rollback()
            raise
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    # ── TDengine（唯一时序库）──
    _TDENGINE_ENV = {
        "url": "JAC_TDENGINE_URL",
        "user": "JAC_TDENGINE_USER",
        "password": "JAC_TDENGINE_PASSWORD",
        "token": "JAC_TDENGINE_TOKEN",
        "database": "JAC_TDENGINE_DATABASE",
    }

    def get_tdengine_config(self) -> TDengineConfig:
        if self._tdengine is not None:
            return self._tdengine
        merged = _merge(_DEFAULT_TDENGINE, _section(self._raw, "tdengine"), self._TDENGINE_ENV)
        self._tdengine = TDengineConfig(
            url=str(merged["url"]).rstrip("/"),
            user=str(merged["user"]),
            password=str(merged["password"]),
            token=str(merged.get("token") or ""),
            database=str(merged["database"]),
            timeout_ms=_as_int(merged.get("timeout_ms"), 30000, "tdengine.timeout_ms"),
        )
        return self._tdengine

    # ── Neo4j ──
    _NEO4J_ENV = {
        "uri": "JAC_NEO4J_URI",
        "user": "JAC_NEO4J_USER",
        "password": "JAC_NEO4J_PASSWORD",
        "database": "JAC_NEO4J_DATABASE",
    }

    def get_neo4j_config(self) -> Neo4jConfig:
        if self._neo4j is not None:
            return self._neo4j
        merged = _merge(_DEFAULT_NEO4J, _section(self._raw, "neo4j"), self._NEO4J_ENV)
        self._neo4j = Neo4jConfig(
            uri=str(merged["uri"]),
            user=str(merged["user"]),
            password=str(merged["password"]),
            database=str(merged["database"]),
            max_connection_pool_size=_as_int(
                merged.get("max_connection_pool_size"), 32, "neo4j.max_connection_pool_size"
            ),
        )
        return self._neo4j

    def neo4j_driver(self):
        """返回 Neo4j Driver 单例（进程内复用，含连接池）。

        注意：Driver 线程安全且应长期复用；**不要**每次查询新建再关。
        进程退出时由 close() 关闭。
        """
        if getattr(self, "_neo4j_driver", None) is not None:
            return self._neo4j_driver
        from neo4j import GraphDatabase

        cfg = self.get_neo4j_config()
        logger.info("创建 Neo4j driver")
        driver = GraphDatabase.driver(
            cfg.uri,
            auth=(cfg.user, cfg.password),
            max_connection_pool_size=cfg.max_connection_pool_size,
        )
        self._neo4j_driver = driver
        return driver

    def neo4j_session(self):
        """返回 ``with`` 可用的 session（自动选 database）。"""
        cfg = self.get_neo4j_config()
        return self.neo4j_driver().session(database=cfg.database)

    # ── 生命周期 ──
    def reload(self) -> None:
        """清空全部缓存（改过 config/db_config.json 或环境变量后调用）。"""
        self._mysql.clear()
        self._tdengine = None
        self._neo4j = None
        self._file = None
        logger.info("数据源配置缓存已清空")

    def close(self) -> None:
        """释放长连接（进程退出/测试隔离用）。"""
        driver = getattr(self, "_neo4j_driver", None)
        if driver is not None:
            try:
                driver.close()
                logger.info("Neo4j driver 已关闭")
            except Exception:
                logger.exception("Neo4j driver 关闭失败")
            self._neo4j_driver = None

    def describe(self) -> dict[str, Any]:
        """全部数据源的脱敏视图（供 /health 与日志）。"""
        return {
            "environment": self.environment(),
            "mysql": self.get_db_config("mysql").masked(),
            "archive_mysql": self.get_db_config("archive_mysql").masked(),
            "tdengine": self.get_tdengine_config().masked(),
            "neo4j": self.get_neo4j_config().masked(),
        }

    def environment(self) -> dict[str, Any]:
        """当前环境与配置来源（不含任何口令）。"""
        try:
            from core import config_env  # noqa: PLC0415

            return config_env.describe_sources()
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}

    def validate(self) -> dict[str, Any]:
        """启动前配置校验（生产环境要求无占位符/空口令/演示口令）。"""
        from core import config_env  # noqa: PLC0415

        return config_env.validate_environment()


# ─────────────────────────────────────────────────────────────
# 模块级单例与快捷函数
# ─────────────────────────────────────────────────────────────
_default_config_manager: ConfigManager | None = None


def get_default_config_manager() -> ConfigManager:
    """获取全局 ConfigManager 单例。"""
    global _default_config_manager
    if _default_config_manager is None:
        _default_config_manager = ConfigManager()
    return _default_config_manager


def get_db_config(name: str | None = None) -> DatabaseConfig:
    """快捷函数：获取 MySQL 配置。"""
    return get_default_config_manager().get_db_config(name)


def get_connection(name: str | None = None):
    """快捷函数：获取 pymysql 连接。"""
    return get_default_config_manager().get_connection(name)


def connection(name: str | None = None):
    """快捷函数：MySQL 连接上下文管理器。"""
    return get_default_config_manager().connection(name)


def get_tdengine_config() -> TDengineConfig:
    return get_default_config_manager().get_tdengine_config()


def get_neo4j_config() -> Neo4jConfig:
    return get_default_config_manager().get_neo4j_config()


def neo4j_driver():
    return get_default_config_manager().neo4j_driver()


def neo4j_session():
    return get_default_config_manager().neo4j_session()


# ─────────────────────────────────────────────────────────────
# 连通性探测（供 /health，永不抛异常）
# ─────────────────────────────────────────────────────────────
def _emit_backend(name: str, ok: bool, elapsed_ms: float, error_type: str = "") -> None:
    try:
        from core import audit_log

        audit_log.emit(
            "backend.connect", "success" if ok else "failure",
            reason="ok" if ok else "connect_failed",
            details={"backend": name, "latencyMs": round(elapsed_ms, 1),
                     "errorType": error_type or None, "success": ok},
        )
    except Exception:  # noqa: BLE001
        pass


def ping_mysql(name: str | None = None) -> dict[str, Any]:
    """关系库连通性探测（MySQL / GaussDB 通用，返回值键名不变）。

    ``database`` 在 GaussDB 下是 ``current_schema()`` —— 前端/健康检查只把它
    当「当前命名空间」展示，语义一致。
    """
    from core import db_driver  # noqa: PLC0415

    cfg = get_db_config(name)
    dsn = cfg.dsn()
    started = time.monotonic()
    logger.debug("连通性探测开始 | source=mysql")
    try:
        conn = get_connection(name)
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("MySQL 连通性探测失败 | elapsed_ms=%.1f type=%s", elapsed, type(exc).__name__)
        _emit_backend("mysql", False, elapsed, type(exc).__name__)
        return {"ok": False, "dsn": dsn, "error": f"{type(exc).__name__}: {exc}"}
    try:
        namespace = cfg.schema or cfg.database
        with conn.cursor() as cur:
            cur.execute(db_driver.sql_identity(cfg.dialect))
            row = cur.fetchone() or {}
            cur.execute(db_driver.sql_count_tables(cfg.dialect), (namespace,))
            tables = int((cur.fetchone() or {}).get("n") or 0)
        elapsed = (time.monotonic() - started) * 1000
        logger.info("MySQL 连通性探测成功 | elapsed_ms=%.1f", elapsed)
        _emit_backend("mysql", True, elapsed)
        return {
            "ok": True,
            "dsn": dsn,
            "dialect": cfg.dialect,
            "database": row.get("db"),
            "server_version": row.get("ver"),
            "tables": tables,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("MySQL 连通性探测失败（查询阶段）| elapsed_ms=%.1f type=%s",
                     elapsed, type(exc).__name__)
        _emit_backend("mysql", False, elapsed, type(exc).__name__)
        return {"ok": False, "dsn": dsn, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def ping_tdengine() -> dict[str, Any]:
    """TDengine 连通性探测（版本 + 库内超级表清单）。

    走 6041 端口的 ``/rest/sql``，不依赖官方客户端。**永不抛异常**：
    时序库挂了只该让 ``/health`` 变红，不该让服务起不来。
    """
    cfg = get_tdengine_config()
    dsn = cfg.dsn()
    started = time.monotonic()
    logger.debug("连通性探测开始 | source=tdengine")
    try:
        import httpx

        headers = {"Content-Type": "text/plain; charset=utf-8"}
        auth = None
        if cfg.token:
            headers["Authorization"] = f"Taosd {cfg.token}"
        else:
            auth = (cfg.user, cfg.password)
        with httpx.Client(timeout=cfg.timeout_ms / 1000.0) as http:
            def _sql(q: str) -> dict[str, Any]:
                resp = http.post(
                    cfg.url + "/rest/sql", content=q.encode("utf-8"), headers=headers, auth=auth
                )
                resp.raise_for_status()
                return resp.json()

            ver = _sql("SELECT SERVER_VERSION() AS v")
            tables = _sql(f"SHOW {cfg.database}.STABLES")
        version = (ver.get("data") or [[None]])[0][0]
        stables = sorted(str(row[0]) for row in (tables.get("data") or []))
        elapsed = (time.monotonic() - started) * 1000
        logger.info("TDengine 连通性探测成功 | elapsed_ms=%.1f", elapsed)
        _emit_backend("tdengine", True, elapsed)
        return {
            "ok": True,
            "dsn": dsn,
            "server_version": version,
            "database": cfg.database,
            "stables": stables,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("TDengine 连通性探测失败 | elapsed_ms=%.1f type=%s",
                     elapsed, type(exc).__name__)
        _emit_backend("tdengine", False, elapsed, type(exc).__name__)
        return {"ok": False, "dsn": dsn, "error": f"{type(exc).__name__}: {exc}"}


def ping_neo4j() -> dict[str, Any]:
    """Neo4j 连通性探测（节点/关系计数）。"""
    cfg = get_neo4j_config()
    dsn = cfg.dsn()
    started = time.monotonic()
    logger.debug("连通性探测开始 | source=neo4j")
    try:
        with neo4j_session() as s:
            nodes = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
            rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            labels = sorted(r["label"] for r in s.run("CALL db.labels() YIELD label RETURN label"))
        elapsed = (time.monotonic() - started) * 1000
        logger.info("Neo4j 连通性探测成功 | elapsed_ms=%.1f", elapsed)
        _emit_backend("neo4j", True, elapsed)
        return {
            "ok": True,
            "dsn": dsn,
            "nodes": int(nodes),
            "relationships": int(rels),
            "labels": labels,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("Neo4j 连通性探测失败 | elapsed_ms=%.1f type=%s", elapsed, type(exc).__name__)
        _emit_backend("neo4j", False, elapsed, type(exc).__name__)
        return {"ok": False, "dsn": dsn, "error": f"{type(exc).__name__}: {exc}"}


def ping_all() -> dict[str, Any]:
    """全部数据源连通性总览（供 /health?deep=1）。"""
    return {
        "mysql": ping_mysql("mysql"),
        "archive_mysql": ping_mysql("archive_mysql"),
        "tdengine": ping_tdengine(),
        "neo4j": ping_neo4j(),
    }
