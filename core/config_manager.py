# -*- coding: utf-8 -*-
"""core.config_manager — MySQL 连接配置与工厂（单一真相源）。

与 deepagent_plc/core/config_manager.py 同构，差异：

  * 环境变量前缀由 ``PLC_DB_*`` 改为 ``CC_DB_*``（CC = ChangCheng）
  * 默认端口 3306 → **3309**，默认库 testdb → **changcheng_plc**
    （同机 3306=shiyu、3307=ont-mysql、3308=jac 已被占用）
  * 增加 ``config/db_config.json`` 作为第二配置源，优先级：
        env  >  config/db_config.json  >  内置默认值

环境变量：
    CC_DB_HOST      数据库主机（默认 127.0.0.1）
    CC_DB_PORT      数据库端口（默认 3309）
    CC_DB_USER      数据库用户（默认 root）
    CC_DB_PASSWORD  数据库密码（默认 123456）
    CC_DB_NAME      默认数据库名（默认 changcheng_plc）

用法::

    from core.config_manager import get_connection, get_db_config

    cfg = get_db_config()
    conn = get_connection()
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("changcheng_plc.config_manager")

# ── 环境变量名 ──
_ENV_HOST = "CC_DB_HOST"
_ENV_PORT = "CC_DB_PORT"
_ENV_USER = "CC_DB_USER"
_ENV_PASSWORD = "CC_DB_PASSWORD"
_ENV_DB_NAME = "CC_DB_NAME"

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "db_config.json"

# ── 内置默认值 ──
_DEFAULTS: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 3309,
    "user": "root",
    "password": "123456",
    "database": "changcheng_plc",
    "charset": "utf8mb4",
    "connect_timeout": 10,
    "read_timeout": 60,
}


@dataclass
class DatabaseConfig:
    """单个数据库连接的完整配置。"""

    host: str = "127.0.0.1"
    port: int = 3309
    user: str = "root"
    password: str = "123456"
    database: str = "changcheng_plc"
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


def _load_file_config() -> dict[str, Any]:
    """读取 config/db_config.json；缺失或损坏时返回空 dict（不抛异常）。"""
    if not _CONFIG_PATH.exists():
        return {}
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("config/db_config.json 解析失败，回退到内置默认值: %s", exc)
        return {}
    # 允许 {"mysql": {...}} 或平铺两种写法
    if isinstance(raw.get("mysql"), dict):
        return dict(raw["mysql"])
    return dict(raw)


class ConfigManager:
    """统一配置管理器。

    - 默认配置由 env / config/db_config.json / 内置默认值三层合并
    - 支持按名称注册多个命名数据库配置（为多数据源预留）
    - 提供 pymysql 连接工厂方法
    """

    def __init__(self) -> None:
        self._default_config: DatabaseConfig | None = None
        self._named_configs: dict[str, DatabaseConfig] = {}

    # ── 公开 API ──

    def get_db_config(self, name: str | None = None) -> DatabaseConfig:
        """获取数据库配置。name=None 返回默认配置。"""
        if name is None:
            if self._default_config is None:
                self._default_config = self._build()
            return self._default_config
        if name not in self._named_configs:
            raise KeyError(
                f"未找到命名数据库配置 '{name}'。可用配置: {list(self._named_configs.keys())}"
            )
        return self._named_configs[name]

    def get_connection(self, name: str | None = None):
        """获取 pymysql 连接。pymysql 在函数内导入，便于无 DB 环境下静态导入本模块。"""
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

    def register_config(self, name: str, config: DatabaseConfig) -> None:
        """注册一个命名数据库配置。"""
        self._named_configs[name] = config
        logger.info("已注册命名数据库配置 | name=%s %s", name, config.dsn())

    def list_config_names(self) -> list[str]:
        """列出所有已注册的命名配置。"""
        return list(self._named_configs.keys())

    def reload(self) -> None:
        """重新加载默认配置（清除缓存）。"""
        self._default_config = None
        logger.info("默认数据库配置已重新加载")

    # ── 内部 ──

    def _build(self) -> DatabaseConfig:
        """三层合并：内置默认值 → config/db_config.json → 环境变量。"""
        merged: dict[str, Any] = dict(_DEFAULTS)
        merged.update({k: v for k, v in _load_file_config().items() if v is not None})

        env_map = {
            "host": _ENV_HOST,
            "port": _ENV_PORT,
            "user": _ENV_USER,
            "password": _ENV_PASSWORD,
            "database": _ENV_DB_NAME,
        }
        for key, env_name in env_map.items():
            val = os.environ.get(env_name)
            if val is not None and val != "":
                merged[key] = val

        try:
            merged["port"] = int(merged["port"])
        except (TypeError, ValueError):
            logger.warning("CC_DB_PORT 非法（%r），回退到 %s", merged.get("port"), _DEFAULTS["port"])
            merged["port"] = _DEFAULTS["port"]
        for _k in ("connect_timeout", "read_timeout"):
            try:
                merged[_k] = int(merged[_k])
            except (TypeError, ValueError):
                merged[_k] = _DEFAULTS[_k]

        return DatabaseConfig(
            host=str(merged["host"]),
            port=merged["port"],
            user=str(merged["user"]),
            password=str(merged["password"]),
            database=str(merged["database"]),
            charset=str(merged.get("charset") or "utf8mb4"),
            connect_timeout=merged["connect_timeout"],
            read_timeout=merged["read_timeout"],
        )


# ── 模块级单例 ──

_default_config_manager: ConfigManager | None = None


def get_default_config_manager() -> ConfigManager:
    """获取全局 ConfigManager 单例。"""
    global _default_config_manager
    if _default_config_manager is None:
        _default_config_manager = ConfigManager()
    return _default_config_manager


def get_db_config(name: str | None = None) -> DatabaseConfig:
    """快捷函数：获取数据库配置。"""
    return get_default_config_manager().get_db_config(name)


def get_connection(name: str | None = None):
    """快捷函数：获取 pymysql 连接。"""
    return get_default_config_manager().get_connection(name)


def ping() -> dict[str, Any]:
    """连通性探测（供 /health 使用，永不抛异常）。"""
    cfg = get_db_config()
    try:
        conn = get_connection()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE() AS db, VERSION() AS ver")
            row = cur.fetchone()
        return {"ok": True, "dsn": cfg.dsn(), "database": row[0], "server_version": row[1]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dsn": cfg.dsn(), "error": f"{type(exc).__name__}: {exc}"}
    finally:
        conn.close()
