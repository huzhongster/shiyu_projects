# -*- coding: utf-8 -*-
"""jac_datasource —— 数据源连接参数的**唯一**解析层（技能侧）。

为什么需要它
------------
技能要同时跑在测试环境（本机 127.0.0.1）和生产环境（封闭信创网段的固定 IP）。
环境名已经有了（``JAC_ENV``），配置文件分层也有了
（``config/db_config.json`` + ``config/env/{env}/db_config.json``），
但历史实现是**各写一套**：

* ``jac_ts.td_config()``    —— env > profile JSON > 默认（正确）
* ``jac_graph.driver()``    —— **只读** ``JAC_NEO4J_URI``，默认写死 ``bolt://127.0.0.1:7687``
* ``jac_db.db_config()``    —— **只读** ``JAC_DB_*``，默认写死 ``127.0.0.1``
* ``jac_archive``           —— 又一套 ``_env()``/``_env_int()``

后三者在生产上只要没注入环境变量，就会**静默连上本机测试库**——
查询不报错、返回 0 行，是最难查的一类故障。本模块把它们统一成一条规则：

    环境变量 ``JAC_*`` > ``config/env/{env}/db_config.json[section]``
    > ``config/db_config.json[section]`` > 内置默认值

并且提供 :func:`assert_target`：``JAC_ENV=prod`` 时目标落在回环地址上直接抛
:class:`ConfigError`（fail-fast），而不是让技能连上 127.0.0.1 假装成功。

用法::

    import jac_datasource

    res = jac_datasource.resolve("neo4j")      # Mapping，可直接 res["uri"]
    jac_datasource.assert_target(res)          # prod 连回环 → raise

设计取舍
--------
* **只缓存文件读取**（``_file_section``），不缓存最终结果：环境变量可能在进程
  生命周期内被 ``setenv`` 改掉（测试最常这么做），缓存最终值会读到旧环境。
* 配置文件缺失**不抛异常**，退回内置默认；只有在 prod 且目标是回环地址时才抛。
* 本模块**不建连接**，只解析参数，因此可以在任何入口（server / 技能 / 自检）安全调用。
"""
from __future__ import annotations

import functools
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping
from urllib.parse import urlsplit

try:  # 包内相对导入 / 技能脚本平铺导入
    from . import jac_env
    from . import jac_paths
except ImportError:  # pragma: no cover - 取决于导入方式
    import jac_env  # type: ignore[no-redef]
    import jac_paths  # type: ignore[no-redef]

logger = logging.getLogger("jac_s800.datasource")

__all__ = [
    "ConfigError", "Resolution", "SECTIONS", "resolve", "get", "target",
    "assert_target", "describe", "describe_all", "reset_cache", "strict_enabled",
    "CONFIG_NAME",
]

CONFIG_NAME = "db_config.json"

#: 支持的数据源段落（与 ``config/db_config.json`` 的顶层键一一对应）
SECTIONS: tuple[str, ...] = (
    "mysql", "archive_mysql", "legacy_mysql", "toolsnet", "tdengine", "neo4j",
)

#: 段落 → {字段: 内置默认值}。顺序即输出顺序。
_DEFAULTS: dict[str, dict[str, Any]] = {
    "mysql": {
        "dialect": "mysql", "host": "127.0.0.1", "port": 3306,
        "user": "root", "password": "CHANGE_ME",
        "database": "jac_paint_mes", "schema": "",
    },
    "archive_mysql": {
        "dialect": "mysql", "host": "127.0.0.1", "port": 3306,
        "user": "root", "password": "CHANGE_ME",
        "database": "jac_paint_agent", "schema": "",
    },
    "legacy_mysql": {
        "dialect": "mysql", "host": "127.0.0.1", "port": 3306,
        "user": "root", "password": "CHANGE_ME",
        "database": "jac_poc_mes", "schema": "",
    },
    # ToolsNet（Atlas Copco 拧紧机）SQL Server 库 —— **只读**通道。
    # 与 pymysql/psycopg2 的 mysql/gauss 通道完全独立（见 ``skills/_shared/toolsnet_db.py``），
    # 因此 ``core/db_driver.py`` 不需要认识 ``mssql`` 方言。
    "toolsnet": {
        "dialect": "mssql", "host": "127.0.0.1", "port": 1433,
        "user": "sa", "password": "",
        "database": "AtlasCopco_ToolsNet_Database", "schema": "ACDC",
        "driver": "ODBC Driver 18 for SQL Server", "encrypt": "no",
    },
    "tdengine": {
        "url": "http://127.0.0.1:6041", "user": "root", "password": "CHANGE_ME",
        "token": "", "database": "paint_ts", "timeout_ms": 30000,
    },
    "neo4j": {
        "uri": "bolt://127.0.0.1:7687", "user": "neo4j", "password": "CHANGE_ME",
        "database": "neo4j", "max_connection_pool_size": 32,
    },
}

#: 段落 → {字段: 候选环境变量（按顺序取第一个已设置的）}。
#: 与 ``core/config_env._FIELD_ENV`` 保持**逐字一致**：两边各写一份不同的映射，
#: 就会出现「core 认为连的是生产、技能认为连的是测试」的漂移。
_FIELD_ENV: dict[str, dict[str, tuple[str, ...]]] = {
    "mysql": {
        "host": ("JAC_DB_HOST",),
        "port": ("JAC_DB_PORT",),
        "user": ("JAC_DB_USER",),
        "password": ("JAC_DB_PASSWORD",),
        "database": ("JAC_DB_NAME",),
        "dialect": ("JAC_DB_DIALECT",),
        "schema": ("JAC_DB_SCHEMA", "JAC_MES_DB_SCHEMA"),
    },
    "archive_mysql": {
        "host": ("JAC_ARCHIVE_DB_HOST", "JAC_DB_HOST"),
        "port": ("JAC_ARCHIVE_DB_PORT", "JAC_DB_PORT"),
        "user": ("JAC_ARCHIVE_DB_USER", "JAC_DB_USER"),
        "password": ("JAC_ARCHIVE_DB_PASSWORD", "JAC_DB_PASSWORD"),
        "database": ("JAC_ARCHIVE_DB_NAME", "JAC_DB_NAME"),
        "dialect": ("JAC_ARCHIVE_DB_DIALECT", "JAC_DB_DIALECT"),
        "schema": ("JAC_ARCHIVE_DB_SCHEMA", "JAC_DB_SCHEMA"),
    },
    "legacy_mysql": {
        "host": ("JAC_LEGACY_DB_HOST", "JAC_DB_HOST"),
        "port": ("JAC_LEGACY_DB_PORT", "JAC_DB_PORT"),
        "user": ("JAC_LEGACY_DB_USER", "JAC_DB_USER"),
        "password": ("JAC_LEGACY_DB_PASSWORD", "JAC_DB_PASSWORD"),
        "database": ("JAC_LEGACY_DB_NAME",),
        "dialect": ("JAC_LEGACY_DB_DIALECT", "JAC_DB_DIALECT"),
        "schema": ("JAC_LEGACY_DB_SCHEMA", "JAC_DB_SCHEMA"),
    },
    # 注意：toolsnet **故意不**回退到 ``JAC_DB_*``。
    # 回退的后果是「ToolsNet 没配好」会静默连到 MES 主库，查询报“对象不存在”，
    # 现象是一个和配置无关的怪错。宁可让 password 为空直接连不上。
    "toolsnet": {
        "host": ("JAC_TOOLSNET_HOST",),
        "port": ("JAC_TOOLSNET_PORT",),
        "user": ("JAC_TOOLSNET_USER",),
        "password": ("JAC_TOOLSNET_PASSWORD",),
        "database": ("JAC_TOOLSNET_NAME",),
        "dialect": ("JAC_TOOLSNET_DIALECT",),
        "schema": ("JAC_TOOLSNET_SCHEMA",),
        "driver": ("JAC_TOOLSNET_DRIVER",),
        "encrypt": ("JAC_TOOLSNET_ENCRYPT",),
    },
    "tdengine": {
        "url": ("JAC_TDENGINE_URL",),
        "user": ("JAC_TDENGINE_USER",),
        "password": ("JAC_TDENGINE_PASSWORD",),
        "token": ("JAC_TDENGINE_TOKEN",),
        "database": ("JAC_TDENGINE_DATABASE",),
        "timeout_ms": ("JAC_TDENGINE_TIMEOUT",),
    },
    "neo4j": {
        "uri": ("JAC_NEO4J_URI",),
        "user": ("JAC_NEO4J_USER",),
        "password": ("JAC_NEO4J_PASSWORD",),
        "database": ("JAC_NEO4J_DATABASE",),
        "max_connection_pool_size": ("JAC_NEO4J_POOL_SIZE",),
    },
}

#: 需要整数化的字段
_INT_FIELDS = {"port", "timeout_ms", "max_connection_pool_size"}

#: 打印时必须遮蔽的字段
_SECRET_FIELDS = {"password", "token"}

#: GaussDB 方言别名（与 ``core/config_env`` / ``core.db_driver`` 一致）
_GAUSS_ALIASES = {"gauss", "gaussdb", "opengauss", "open-gauss", "postgres", "postgresql", "pg"}

#: 回环/本机地址：生产环境解析到这些值 = 配置没生效
_LOOPBACK_HOSTS = {"", "127.0.0.1", "localhost", "::1", "0.0.0.0", "host.docker.internal"}

#: ``JAC_STRICT_ENV``：显式覆盖严格模式（默认 prod 开、test 关）
_STRICT_ENV = "JAC_STRICT_ENV"


class ConfigError(RuntimeError):
    """数据源配置不可用或与环境不匹配（生产连到回环地址等）。"""


@dataclass(frozen=True)
class Resolution(Mapping):
    """一次数据源解析的结果（只读 Mapping，可直接 ``res["uri"]``）。

    Attributes:
        env: 解析时使用的环境（``test`` / ``prod``）。
        section: 数据源段落名（``mysql`` / ``tdengine`` / ``neo4j`` …）。
        values: 合并后的字段值（已做类型转换与归一化）。
        sources: ``field -> "env:JAC_X" | "profile" | "base" | "default"``，
            用于排查「这个值到底从哪来的」。
        files: 参与解析的配置文件（基础层在前）。
    """

    env: str
    section: str
    values: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    files: tuple[str, ...] = ()

    # ---- Mapping 协议 ----
    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)

    # ---- 便捷属性 ----
    @property
    def target(self) -> str:
        """「连到哪」的人读形式：``http://host:6041`` / ``bolt://host:7687`` / ``host:3306``。"""
        return _target_of(self.section, self.values)

    @property
    def source(self) -> str:
        """整体来源的粗粒度标签（取 ``host``/``uri``/``url`` 的来源）。"""
        for key in ("url", "uri", "host"):
            if key in self.sources:
                return self.sources[key]
        return "default"

    @property
    def redacted(self) -> dict[str, Any]:
        """可直接打印/入信封的脱敏视图。"""
        return {
            key: (jac_env.masked(str(value)) if key in _SECRET_FIELDS else value)
            for key, value in self.values.items()
        }

    def describe(self) -> dict[str, Any]:
        return {
            "env": self.env,
            "section": self.section,
            "target": self.target,
            "source": self.source,
            "sources": dict(self.sources),
            "files": list(self.files),
            "values": self.redacted,
        }


# ============================================================
# 文件读取（唯一被缓存的部分）
# ============================================================
def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("数据源配置解析失败，按缺失处理 | file=%s", path, exc_info=True)
        return {}
    return doc if isinstance(doc, dict) else {}


def _strip(doc: dict[str, Any]) -> dict[str, Any]:
    """去掉 ``_comment`` 一类说明字段，避免它们被当成连接参数。"""
    return {k: v for k, v in doc.items() if not str(k).startswith("_")}


@functools.lru_cache(maxsize=32)
def _file_layers(section: str, env: str) -> tuple[dict[str, Any], dict[str, Any], tuple[str, ...]]:
    """返回 ``(基础段, 环境覆盖段, 参与的文件列表)``。

    缓存键带 ``env``：同一进程切环境不会读到上一个环境的连接串。
    文件不存在时对应层为空 dict，不抛异常。
    """
    base_path = jac_paths.CONFIG_DIR / CONFIG_NAME
    profile_path = jac_paths.profile_config_path(CONFIG_NAME, env)

    base_doc = _read_json(base_path)
    profile_doc = _read_json(profile_path) if profile_path != base_path else {}

    base_seg = _strip(base_doc.get(section) or {}) if isinstance(base_doc.get(section), dict) else {}
    profile_seg = _strip(profile_doc.get(section) or {}) if isinstance(profile_doc.get(section), dict) else {}

    files = [str(base_path)] if base_doc else []
    if profile_seg:
        files.append(str(profile_path))
    return base_seg, profile_seg, tuple(files)


def reset_cache() -> None:
    """清空文件层缓存（测试里切换 ``JAC_ENV`` / 改配置后调用）。"""
    clear = getattr(_file_layers, "cache_clear", None)
    if callable(clear):
        clear()


# ============================================================
# 解析
# ============================================================
def _process_env_applies(env: str) -> bool:
    """进程环境变量是否属于「目标环境」。

    只有目标环境与当前进程 ``JAC_ENV`` 一致时环境变量才参与解析。
    否则（例如测试进程里显式问 ``resolve("neo4j", env="prod")``）会把测试库的
    ``JAC_NEO4J_URI=bolt://127.0.0.1:7687`` 误算成生产配置。
    """
    try:
        return jac_paths.resolve_env() == env
    except Exception:  # noqa: BLE001 - 未知环境名不该让解析直接崩
        return False


def _coerce(field_name: str, value: Any) -> Any:
    if value is None:
        return None
    if field_name in _INT_FIELDS:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return value
    return value


def _normalize(section: str, field_name: str, value: Any) -> Any:
    """归一化：URL 去掉尾斜杠、字符串去空白。"""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if field_name in ("url", "uri"):
        return text.rstrip("/")
    return text


def resolve(section: str, env: str | None = None) -> Resolution:
    """解析某个数据源段落的连接参数。

    Args:
        section: :data:`SECTIONS` 之一。
        env: 环境名（可写别名）；``None`` 时按 ``JAC_ENV`` 解析。

    Returns:
        :class:`Resolution`（Mapping，可直接当 dict 用）。

    Raises:
        ValueError: 段落名不认识。
        UnknownEnvironmentError: 环境名拼错（由 ``jac_paths`` 抛出）。
    """
    if section not in SECTIONS:
        raise ValueError(f"未知数据源段落 {section!r}，可选：{', '.join(SECTIONS)}")

    jac_env.ensure_loaded()  # 首次调用时把 .env / .env.{env} 灌进进程环境；幂等
    name = jac_paths.resolve_env(env)
    base_seg, profile_seg, files = _file_layers(section, name)
    use_env = _process_env_applies(name)

    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for field_name, default in _DEFAULTS[section].items():
        value: Any = None
        source = "default"

        if use_env:
            for env_key in _FIELD_ENV.get(section, {}).get(field_name, ()):
                raw = os.environ.get(env_key)
                if raw is not None and str(raw).strip() != "":
                    value, source = raw, f"env:{env_key}"
                    break

        if source == "default":
            if field_name in profile_seg and profile_seg[field_name] not in (None, ""):
                value, source = profile_seg[field_name], "profile"
            elif field_name in base_seg and base_seg[field_name] not in (None, ""):
                value, source = base_seg[field_name], "base"

        if source == "default":
            values[field_name] = default
        else:
            coerced = _coerce(field_name, value)
            values[field_name] = default if coerced is None else coerced
        sources[field_name] = source

    _post_process(section, values, sources, name)
    return Resolution(env=name, section=section, values=values, sources=sources, files=files)


def _post_process(section: str, values: dict[str, Any], sources: dict[str, str], env: str) -> None:
    """段落级归一化：GaussDB 的端口/库名/schema、URL 尾斜杠。"""
    for key in list(values):
        values[key] = _normalize(section, key, values[key])

    if section == "toolsnet":
        # 只做方言小写归一；端口非法时退回 1433，避免 pyodbc 收到 "1433 " 之类。
        values["dialect"] = str(values.get("dialect") or "mssql").strip().lower()
        if not isinstance(values.get("port"), int):
            values["port"] = 1433
        values["encrypt"] = str(values.get("encrypt") or "no").strip().lower()
        return

    if section not in ("mysql", "archive_mysql", "legacy_mysql"):
        return

    dialect = str(values.get("dialect") or "mysql").strip().lower()
    values["dialect"] = dialect
    if dialect not in _GAUSS_ALIASES:
        return

    # GaussDB：两个「库」其实是同一个 M 兼容库下的两个 schema
    if sources.get("database", "default") == "default":
        gauss_db = os.environ.get("JAC_GAUSS_DB_NAME", "").strip()
        if gauss_db and _process_env_applies(env):
            values["database"] = gauss_db
            sources["database"] = "env:JAC_GAUSS_DB_NAME"
    if sources.get("port", "default") == "default":
        values["port"] = 5432
    if not values.get("schema"):
        default_schema = {"mysql": "jac_paint_mes", "archive_mysql": "jac_paint_agent"}.get(section, "")
        if default_schema:
            values["schema"] = default_schema
            sources["schema"] = "default:gaussdb"


def get(section: str, field_name: str, default: Any = None, env: str | None = None) -> Any:
    """读单个字段（等价于 ``resolve(section, env).values.get(field_name, default)``）。"""
    res = resolve(section, env)
    value = res.values.get(field_name, default)
    return default if value in (None, "") else value


def _host_of(value: Any) -> str:
    text = str(value or "").strip()
    if "://" in text:
        try:
            return (urlsplit(text).hostname or "").strip().lower()
        except ValueError:
            return ""
    if text.startswith("/"):  # unix socket
        return ""
    return text.split(":", 1)[0].strip().lower()


def _target_of(section: str, values: Mapping[str, Any]) -> str:
    if section == "tdengine":
        return str(values.get("url") or "")
    if section == "neo4j":
        return str(values.get("uri") or "")
    return f"{values.get('host')}:{values.get('port')}"


def _host_of_resolution(res: Resolution) -> str:
    if res.section == "tdengine":
        return _host_of(res.values.get("url"))
    if res.section == "neo4j":
        return _host_of(res.values.get("uri"))
    return _host_of(res.values.get("host"))


# ============================================================
# 生产护栏
# ============================================================
def strict_enabled(env: str | None = None) -> bool:
    """是否启用严格校验：``JAC_STRICT_ENV`` 优先，否则 prod 开、test 关。"""
    raw = (os.environ.get(_STRICT_ENV) or "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on", "y")
    return jac_paths.resolve_env(env) == "prod"


def _prod_hosts() -> set[str]:
    """从生产覆盖文件里收集主机名（模板占位符不计），用于反向告警。"""
    try:
        path = jac_paths.profile_config_path(CONFIG_NAME, "prod")
        doc = _read_json(path)
    except Exception:  # noqa: BLE001
        return set()
    hosts: set[str] = set()
    for section in SECTIONS:
        seg = doc.get(section)
        if not isinstance(seg, dict):
            continue
        for key in ("url", "uri", "host"):
            host = _host_of(seg.get(key))
            if host and host not in _LOOPBACK_HOSTS and "change_me" not in host:
                hosts.add(host)
    return hosts


def assert_target(section: str | Resolution, env: str | None = None) -> Resolution:
    """护栏：生产环境不得连到回环地址；测试环境连到生产地址只告警。

    ``JAC_ENV=prod`` 且解析出的目标是 ``127.0.0.1`` / ``localhost`` 时抛
    :class:`ConfigError` —— 这几乎总是「生产没注入环境变量」的症状，
    静默连过去会得到一堆看似正常的空结果。

    Args:
        section: 段落名，或已经解析好的 :class:`Resolution`。
        env: 环境名（传 Resolution 时忽略）。

    Returns:
        传入/解析出的 :class:`Resolution`（便于链式调用 ``res = assert_target(resolve("x"))``）。
    """
    res = section if isinstance(section, Resolution) else resolve(section, env)
    host = _host_of_resolution(res)
    loopback = host in _LOOPBACK_HOSTS

    if res.env == "prod" and loopback and strict_enabled(res.env):
        raise ConfigError(
            f"生产环境（JAC_ENV=prod）的 {res.section} 目标解析为回环地址 {res.target or '(空)'}。"
            f"这不是可用配置：说明 {res.section} 的连接参数既没在 .env.prod 里，"
            f"也没出现在 config/env/prod/{CONFIG_NAME}。"
            f"请检查 .env.prod 是否被加载（JAC_ALLOW_ENV_FALLBACK 不要开），"
            f"或显式设置对应的 JAC_* 环境变量。当前来源：{res.sources}"
        )

    if res.env != "prod" and host in _prod_hosts():
        logger.warning(
            "测试环境（JAC_ENV=%s）的 %s 目标指向生产地址 %s；来源=%s。"
            "如确需只读排障请显式确认，避免误写生产库。",
            res.env, res.section, res.target, res.sources,
        )
    return res


# ============================================================
# 诊断
# ============================================================
def describe(section: str, env: str | None = None) -> dict[str, Any]:
    """单个数据源的来源与目标（脱敏），用于 ``--datasources`` / 日志。"""
    return resolve(section, env).describe()


def describe_all(env: str | None = None) -> dict[str, Any]:
    """所有数据源的解析摘要（脱敏）。解析失败的段落记 error，不中断。"""
    name = jac_paths.resolve_env(env)
    out: dict[str, Any] = {
        "env": name,
        "strict": strict_enabled(name),
        "sections": {},
        "dotenv": jac_env.describe_env_sources(name).get("dotenv_files", []),
    }
    for section in SECTIONS:
        try:
            out["sections"][section] = describe(section, name)
        except Exception as exc:  # noqa: BLE001
            out["sections"][section] = {"error": f"{type(exc).__name__}: {exc}"}
    return out
