# -*- coding: utf-8 -*-
"""
统一配置管理器
==============
消除散落在 6+ 个文件中的 DB_CONFIG 重复定义，提供单一数据源。

使用方式：
    from core.config_manager import get_db_config, get_connection

    config = get_db_config()              # 获取当前默认数据库配置
    config = get_db_config("analytics")   # 可按名称切换数据库
    conn = get_connection()               # 直接获取 pymysql 连接

环境变量（与现有保持兼容）：
    PLC_DB_HOST      — 数据库主机 (默认 127.0.0.1)
    PLC_DB_PORT      — 数据库端口 (默认 3306)
    PLC_DB_USER      — 数据库用户 (默认 root)
    PLC_DB_PASSWORD  — 数据库密码 (默认 123456)
    PLC_DB_NAME      — 默认数据库名 (默认 testdb)
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

import pymysql

logger = logging.getLogger("deepagent_plc.config_manager")

# ── 环境变量名前缀 ──
_ENV_HOST = "PLC_DB_HOST"
_ENV_PORT = "PLC_DB_PORT"
_ENV_USER = "PLC_DB_USER"
_ENV_PASSWORD = "PLC_DB_PASSWORD"
_ENV_DB_NAME = "PLC_DB_NAME"


@dataclass
class DatabaseConfig:
    """单个数据库连接的完整配置"""
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = "123456"
    database: str = "testdb"
    charset: str = "utf8mb4"
    # 可选扩展字段
    connect_timeout: int = 10
    read_timeout: int = 30


class ConfigManager:
    """
    统一配置管理器。

    - 从环境变量读取默认数据库配置
    - 支持按名称注册多个命名数据库配置（为多数据源做准备）
    - 提供 pymysql 连接工厂方法
    """

    def __init__(self) -> None:
        self._default_config: DatabaseConfig | None = None
        self._named_configs: dict[str, DatabaseConfig] = {}

    # ── 公开 API ──

    def get_db_config(self, name: str | None = None) -> DatabaseConfig:
        """
        获取数据库配置。

        Args:
            name: 配置名称。None 返回默认配置；否则返回已注册的命名配置。

        Returns:
            DatabaseConfig 实例

        Raises:
            KeyError: 指定的命名配置不存在
        """
        if name is None:
            if self._default_config is None:
                self._default_config = self._build_from_env()
            return self._default_config

        if name not in self._named_configs:
            raise KeyError(
                f"未找到命名数据库配置 '{name}'。"
                f"可用配置: {list(self._named_configs.keys())}"
            )
        return self._named_configs[name]

    def get_connection(self, name: str | None = None) -> pymysql.Connection:
        """
        获取 pymysql 数据库连接。

        Args:
            name: 配置名称，None=默认配置
        """
        cfg = self.get_db_config(name)
        logger.debug("创建数据库连接 | host=%s port=%d db=%s user=%s",
                     cfg.host, cfg.port, cfg.database, cfg.user)
        return pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset=cfg.charset,
            connect_timeout=cfg.connect_timeout,
            read_timeout=cfg.read_timeout,
        )

    def register_config(self, name: str, config: DatabaseConfig) -> None:
        """注册一个命名数据库配置（为多数据源场景做准备）。"""
        self._named_configs[name] = config
        logger.info("已注册命名数据库配置 | name=%s host=%s db=%s",
                    name, config.host, config.database)

    def list_config_names(self) -> list[str]:
        """列出所有已注册的命名配置。"""
        return list(self._named_configs.keys())

    def reload(self) -> None:
        """重新从环境变量加载默认配置（清除缓存）。"""
        self._default_config = None
        logger.info("默认数据库配置已重新加载")

    # ── 内部 ──

    def _build_from_env(self) -> DatabaseConfig:
        """从环境变量构建 DatabaseConfig（与现有 DB_CONFIG 完全兼容）。"""
        return DatabaseConfig(
            host=os.environ.get(_ENV_HOST, "127.0.0.1"),
            port=int(os.environ.get(_ENV_PORT, "3306")),
            user=os.environ.get(_ENV_USER, "root"),
            password=os.environ.get(_ENV_PASSWORD, "123456"),
            database=os.environ.get(_ENV_DB_NAME, "testdb"),
            charset="utf8mb4",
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


def get_connection(name: str | None = None) -> pymysql.Connection:
    """快捷函数：获取 pymysql 连接。"""
    return get_default_config_manager().get_connection(name)
