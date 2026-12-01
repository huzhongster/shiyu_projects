# -*- coding: utf-8 -*-
"""core.config_manager —— 四类数据源的配置与连接工厂（单一真相源）。

与 changcheng_project/core/config_manager.py 同构，但扩为**三个异构数据源**：

    changcheng_project        jac_mock_project
    ---------------------     ------------------------------------------------
    单个 MySQL（3309）        mysql         → jac_poc_mes（MES 业务事实，19 表，只读）
                             archive_mysql → jac_agent   （会话/用量归档，可写）
    InfluxDB（技能层自读）     influxdb      → poc_ts      （3 measurement，192 series，只读）
    无                        neo4j         → neo4j       （9 label / 9 rel，只读）

优先级（每项独立生效）：环境变量 > ``config/db_config.json`` > 内置默认值。

环境变量：
    MySQL      JAC_DB_HOST / JAC_DB_PORT / JAC_DB_USER / JAC_DB_PASSWORD / JAC_DB_NAME
    Archive    JAC_ARCHIVE_DB_NAME（其余 host/port/user/password 复用 JAC_DB_*）
    InfluxDB   JAC_INFLUXDB_URL / JAC_INFLUXDB_ORG / JAC_INFLUXDB_BUCKET / JAC_INFLUXDB_TOKEN
    Neo4j      JAC_NEO4J_URI / JAC_NEO4J_USER / JAC_NEO4J_PASSWORD / JAC_NEO4J_DATABASE

设计取舍：
  * ``pymysql`` / ``influxdb_client`` / ``neo4j`` 全部**函数内导入**，
    便于没有数据库驱动的环境静态导入本模块（如纯 schema 校验、CI 单测）。
  * 归档库与 MES 库**物理隔离**：``poc_demo_data/sql/01_mysql_ddl.sql`` 含
    ``DROP TABLE IF EXISTS``，重灌 MES 数据会清空同库的会话历史。
  * 连接工厂只建连接，不做重试；重试与降级由调用方（``core/*_source.py``）决定。

用法::

    from core.config_manager import get_connection, influx_client, neo4j_driver

    conn = get_connection()            # MES 库
    conn = get_connection("archive_mysql")   # 归档库
    with influx_client() as ic: ...
    with neo4j_driver().session() as s: ...
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger("jac_s800.config_manager")

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "db_config.json"

# ── 内置默认值 ──
_DEFAULT_MYSQL: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "123456",
    "database": "jac_poc_mes",
    "charset": "utf8mb4",
    "connect_timeout": 10,
    "read_timeout": 60,
}
_DEFAULT_ARCHIVE_MYSQL: dict[str, Any] = {**_DEFAULT_MYSQL, "database": "jac_agent"}
_DEFAULT_INFLUX: dict[str, Any] = {
    "url": "http://localhost:8086",
    "org": "shiyu",
    "bucket": "poc_ts",
    "token": "",
    "timeout_ms": 30000,
}
_DEFAULT_NEO4J: dict[str, Any] = {
    "uri": "bolt://127.0.0.1:7687",
    "user": "neo4j",
    "password": "poc123456",
    "database": "neo4j",
    "max_connection_pool_size": 32,
}


# ─────────────────────────────────────────────────────────────
# 数据结构
# ─────────────────────────────────────────────────────────────
@dataclass
class DatabaseConfig:
    """单个 MySQL 连接的完整配置。"""

    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = "123456"
    database: str = "jac_poc_mes"
    charset: str = "utf8mb4"
    connect_timeout: int = 10
    read_timeout: int = 60

    def masked(self) -> dict[str, Any]:
        """脱敏视图，供日志/健康检查输出（永不回显密码）。"""
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": "***" if self.password else "",
            "database": self.database,
            "charset": self.charset,
        }

    def dsn(self) -> str:
        """mysql://user@host:port/db （不含密码）。"""
        return f"mysql://{self.user}@{self.host}:{self.port}/{self.database}"


@dataclass
class InfluxConfig:
    """InfluxDB 2.x 连接配置。"""

    url: str = "http://localhost:8086"
    org: str = "shiyu"
    bucket: str = "poc_ts"
    token: str = ""
    timeout_ms: int = 30000

    def masked(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "org": self.org,
            "bucket": self.bucket,
            "token": "***" if self.token else "",
        }

    def dsn(self) -> str:
        return f"influxdb://{self.org}@{self.url}/{self.bucket}"


@dataclass
class Neo4jConfig:
    """Neo4j Bolt 连接配置。"""

    uri: str = "bolt://127.0.0.1:7687"
    user: str = "neo4j"
    password: str = "poc123456"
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
    """读取 config/db_config.json；缺失或损坏返回空 dict（不抛异常）。"""
    if not _CONFIG_PATH.exists():
        return {}
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("config/db_config.json 解析失败，回退到内置默认值: %s", exc)
        return {}
    return raw if isinstance(raw, dict) else {}


def _load_dotenv_once() -> None:
    """把仓库根 ``.env`` 灌进 ``os.environ``（只补缺失项，不覆盖）。

    为什么放在 ``core`` 而不是只在 ``server.py`` 里做：配置的**唯一入口**是
    这里。任何入口（server / tools/*.py / 回归脚本 / pytest）只要读配置，
    都应该拿到和线上一致的取值。否则会出这种怪事：
    ``bash tools/run_regression.sh`` 在干净 shell 里跑，preflight 报
    "InfluxDB token 未配置"（.env 里有），而服务本身查得好好的 —— 环境
    差异伪装成故障，把真正的回归失败淹掉。

    ``skills._shared.jac_env`` 不可用时静默跳过（config_manager 不反向依赖
    skills）。
    """
    try:
        from skills._shared import jac_env  # noqa: PLC0415

        jac_env.load_dotenv()
    except Exception:  # noqa: BLE001 - 缺 .env 或技能包未打包都不该影响启动
        pass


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
    """统一配置管理器（三类数据源 + 命名 MySQL 配置）。

    所有 ``get_*_config()`` 结果被缓存；``reload()`` 清缓存（测试或改配置文件后用）。
    """

    def __init__(self) -> None:
        self._mysql: dict[str, DatabaseConfig] = {}
        self._influx: InfluxConfig | None = None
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
    }

    def get_db_config(self, name: str | None = None) -> DatabaseConfig:
        """获取 MySQL 配置。

        name:
            ``None`` / ``"mysql"``  → MES 事实库（JAC_DB_NAME，默认 jac_poc_mes）
            ``"archive_mysql"``     → 归档库（JAC_ARCHIVE_DB_NAME，默认 jac_agent）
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
        elif key == "mysql":
            defaults = _DEFAULT_MYSQL
            file_seg = _section(self._raw, "mysql")
            env_map = dict(self._MYSQL_ENV)
        else:
            raise KeyError(f"未找到命名 MySQL 配置 '{key}'。可用：mysql / archive_mysql")

        merged = _merge(defaults, file_seg, env_map)
        return DatabaseConfig(
            host=str(merged["host"]),
            port=_as_int(merged.get("port"), int(defaults["port"]), f"{key}.port"),
            user=str(merged["user"]),
            password=str(merged["password"]),
            database=str(merged["database"]),
            charset=str(merged.get("charset") or "utf8mb4"),
            connect_timeout=_as_int(merged.get("connect_timeout"), 10, f"{key}.connect_timeout"),
            read_timeout=_as_int(merged.get("read_timeout"), 60, f"{key}.read_timeout"),
        )

    def get_connection(self, name: str | None = None):
        """获取 pymysql 连接（非 autocommit；只读场景由调用方控制）。"""
        import pymysql

        cfg = self.get_db_config(name)
        logger.debug("创建数据库连接 | %s", cfg.dsn())
        return pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset=cfg.charset,
            connect_timeout=cfg.connect_timeout,
            read_timeout=cfg.read_timeout,
            autocommit=False,
        )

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

    # ── InfluxDB ──
    _INFLUX_ENV = {
        "url": "JAC_INFLUXDB_URL",
        "org": "JAC_INFLUXDB_ORG",
        "bucket": "JAC_INFLUXDB_BUCKET",
        "token": "JAC_INFLUXDB_TOKEN",
    }

    def get_influx_config(self) -> InfluxConfig:
        if self._influx is not None:
            return self._influx
        merged = _merge(_DEFAULT_INFLUX, _section(self._raw, "influxdb"), self._INFLUX_ENV)
        self._influx = InfluxConfig(
            url=str(merged["url"]),
            org=str(merged["org"]),
            bucket=str(merged["bucket"]),
            token=str(merged.get("token") or ""),
            timeout_ms=_as_int(merged.get("timeout_ms"), 30000, "influxdb.timeout_ms"),
        )
        return self._influx

    def influx_client(self):
        """返回新的 ``InfluxDBClient``（调用方负责 close / with）。

        token 为空时抛 RuntimeError —— 这是**配置错误**而非数据错误，
        必须在启动期暴露，不能静默降级成「查不到数据」。
        """
        from influxdb_client import InfluxDBClient

        cfg = self.get_influx_config()
        if not cfg.token:
            raise RuntimeError(
                "InfluxDB token 未配置。请设置环境变量 JAC_INFLUXDB_TOKEN，"
                "或写入 config/db_config.json 的 influxdb.token。"
            )
        return InfluxDBClient(url=cfg.url, token=cfg.token, org=cfg.org, timeout=cfg.timeout_ms)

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
        进程退出时由 atexit 关闭。
        """
        if getattr(self, "_neo4j_driver", None) is not None:
            return self._neo4j_driver
        from neo4j import GraphDatabase

        cfg = self.get_neo4j_config()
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
        self._influx = None
        self._neo4j = None
        self._file = None
        logger.info("数据源配置缓存已清空")

    def close(self) -> None:
        """释放长连接（进程退出/测试隔离用）。"""
        driver = getattr(self, "_neo4j_driver", None)
        if driver is not None:
            with contextlib.suppress(Exception):
                driver.close()
            self._neo4j_driver = None

    def describe(self) -> dict[str, Any]:
        """全部数据源的脱敏视图（供 /health 与日志）。"""
        return {
            "mysql": self.get_db_config("mysql").masked(),
            "archive_mysql": self.get_db_config("archive_mysql").masked(),
            "influxdb": self.get_influx_config().masked(),
            "neo4j": self.get_neo4j_config().masked(),
        }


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


def get_influx_config() -> InfluxConfig:
    return get_default_config_manager().get_influx_config()


def influx_client():
    return get_default_config_manager().influx_client()


def get_neo4j_config() -> Neo4jConfig:
    return get_default_config_manager().get_neo4j_config()


def neo4j_driver():
    return get_default_config_manager().neo4j_driver()


def neo4j_session():
    return get_default_config_manager().neo4j_session()


# ─────────────────────────────────────────────────────────────
# 连通性探测（供 /health，永不抛异常）
# ─────────────────────────────────────────────────────────────
def ping_mysql(name: str | None = None) -> dict[str, Any]:
    """MySQL 连通性探测。"""
    cfg = get_db_config(name)
    try:
        conn = get_connection(name)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE() AS db, VERSION() AS ver")
            row = cur.fetchone()
            cur.execute("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s", (cfg.database,))
            tables = cur.fetchone()[0]
        return {
            "ok": True,
            "dsn": cfg.dsn(),
            "database": row[0],
            "server_version": row[1],
            "tables": int(tables),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def ping_influx() -> dict[str, Any]:
    """InfluxDB 连通性探测（列出 bucket 内 measurement）。"""
    cfg = get_influx_config()
    try:
        with influx_client() as ic:
            health = ic.health()
            tables = ic.query_api().query(
                'import "influxdata/influxdb/schema"\n'
                f'schema.measurements(bucket:"{cfg.bucket}")'
            )
            measurements = sorted({rec.get_value() for t in tables for rec in t.records})
        return {
            "ok": True,
            "dsn": cfg.dsn(),
            "status": getattr(health, "status", "unknown"),
            "server_version": getattr(health, "version", "unknown"),
            "measurements": measurements,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}


def ping_neo4j() -> dict[str, Any]:
    """Neo4j 连通性探测（节点/关系计数）。"""
    cfg = get_neo4j_config()
    try:
        with neo4j_session() as s:
            nodes = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
            rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            labels = sorted(r["label"] for r in s.run("CALL db.labels() YIELD label RETURN label"))
        return {
            "ok": True,
            "dsn": cfg.dsn(),
            "nodes": int(nodes),
            "relationships": int(rels),
            "labels": labels,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}


def ping_all() -> dict[str, Any]:
    """三库连通性总览（供 /health?deep=1）。"""
    return {
        "mysql": ping_mysql("mysql"),
        "archive_mysql": ping_mysql("archive_mysql"),
        "influxdb": ping_influx(),
        "neo4j": ping_neo4j(),
    }
