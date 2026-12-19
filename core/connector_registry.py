# -*- coding: utf-8 -*-
"""
连接器注册中心
==============
管理所有数据源连接器的生命周期：注册、获取、健康检查、销毁。

设计原则：
  - 以 (tenant_id, source_id) 为键管理连接器实例
  - 支持懒加载：首次访问时才建立连接
  - 支持连接池化（后续扩展）
"""

from __future__ import annotations

import logging
from typing import Any

from core.connector_base import DataSourceConnector, DataSourceConfig
from core.tenant_manager import DEFAULT_TENANT_ID

logger = logging.getLogger("deepagent_plc.connector_registry")


class ConnectorRegistry:
    """
    连接器注册中心。

    使用方式：
        registry = ConnectorRegistry()

        # 注册数据源
        config = DataSourceConfig(
            source_id="enterprise_a_main",
            tenant_id="enterprise_a",
            source_type="mysql",
            connection_params={"db_config_name": "default"},
        )
        registry.register_source(config)

        # 获取连接器（自动建立连接）
        connector = await registry.get_connector("enterprise_a", "enterprise_a_main")
        result = await connector.execute_query("SELECT 1")
    """

    def __init__(self) -> None:
        # 数据源配置注册表: (tenant_id, source_id) → DataSourceConfig
        self._source_configs: dict[tuple[str, str], DataSourceConfig] = {}
        # 连接器实例池: (tenant_id, source_id) → DataSourceConnector
        self._connectors: dict[tuple[str, str], DataSourceConnector] = {}
        # 连接器工厂: source_type → factory function
        self._connector_factories: dict[str, type] = {}

        # 注册内置连接器类型
        self._register_builtin_factories()

    # ── 公开 API ──

    def register_source(self, config: DataSourceConfig) -> None:
        """
        注册一个数据源配置。

        Args:
            config: 数据源配置
        """
        key = (config.tenant_id, config.source_id)
        self._source_configs[key] = config
        # 清除已有的连接器实例（配置可能已更新）
        if key in self._connectors:
            old_connector = self._connectors.pop(key)
            logger.info("数据源配置更新，已清除旧连接器 | tenant=%s source=%s",
                        config.tenant_id, config.source_id)
        logger.info("数据源已注册 | tenant=%s source=%s type=%s",
                    config.tenant_id, config.source_id, config.source_type)

    def unregister_source(self, tenant_id: str, source_id: str) -> None:
        """注销数据源并关闭连接。"""
        key = (tenant_id, source_id)
        if key in self._connectors:
            import asyncio
            try:
                asyncio.create_task(self._connectors[key].close())
            except Exception:
                pass
            del self._connectors[key]
        if key in self._source_configs:
            del self._source_configs[key]
        logger.info("数据源已注销 | tenant=%s source=%s", tenant_id, source_id)

    async def get_connector(
        self,
        tenant_id: str = DEFAULT_TENANT_ID,
        source_id: str = "default",
    ) -> DataSourceConnector:
        """
        获取（或创建并连接）一个数据源连接器。

        Args:
            tenant_id: 租户 ID
            source_id: 数据源 ID

        Returns:
            已连接的 DataSourceConnector 实例

        Raises:
            KeyError: 数据源未注册
            ConnectionError: 无法建立连接
        """
        key = (tenant_id, source_id)

        # 返回已缓存的连接器
        if key in self._connectors:
            return self._connectors[key]

        # 查找配置
        if key not in self._source_configs:
            raise KeyError(
                f"数据源未注册: tenant={tenant_id} source={source_id}。"
                f"请先调用 register_source() 注册该数据源。"
            )

        config = self._source_configs[key]

        # 查找连接器工厂
        factory = self._connector_factories.get(config.source_type)
        if factory is None:
            supported = list(self._connector_factories.keys())
            raise ValueError(
                f"不支持的数据源类型 '{config.source_type}'。"
                f"支持的类型: {supported}"
            )

        # 创建并连接
        connector = factory(config)
        success = await connector.connect()
        if not success:
            raise ConnectionError(
                f"无法连接数据源: tenant={tenant_id} source={source_id} "
                f"type={config.source_type}"
            )

        self._connectors[key] = connector
        logger.info("连接器已创建并连接 | tenant=%s source=%s type=%s",
                    tenant_id, source_id, config.source_type)
        return connector

    async def get_connector_for_context(
        self,
        tenant_id: str,
        source_id: str | None = None,
    ) -> DataSourceConnector:
        """
        根据租户上下文获取连接器（便捷方法）。

        如果只传 tenant_id，返回该租户的第一个已注册数据源。
        """
        if source_id:
            return await self.get_connector(tenant_id, source_id)

        # 查找该租户的所有数据源，返回第一个
        for (t, s), _ in self._source_configs.items():
            if t == tenant_id:
                return await self.get_connector(tenant_id, s)

        raise KeyError(f"租户 {tenant_id} 下没有已注册的数据源")

    def list_sources(self, tenant_id: str | None = None) -> list[DataSourceConfig]:
        """
        列出数据源配置。

        Args:
            tenant_id: 过滤租户，None=返回全部
        """
        if tenant_id:
            return [
                cfg for (t, _), cfg in self._source_configs.items()
                if t == tenant_id
            ]
        return list(self._source_configs.values())

    async def close_all(self) -> None:
        """关闭所有连接器。"""
        for key, connector in list(self._connectors.items()):
            try:
                await connector.close()
            except Exception as e:
                logger.warning("关闭连接器异常 | key=%s error=%s", key, e)
        self._connectors.clear()
        logger.info("所有连接器已关闭")

    def supported_types(self) -> list[str]:
        """返回当前运行时已成功注册工厂的所有数据源类型。

        前端/管理端可据此判断哪些类型可以选择注册。
        """
        return sorted(self._connector_factories.keys())

    # ── 内部 ──

    def _register_builtin_factories(self) -> None:
        """注册内置连接器工厂。

        各个连接器可能依赖不同的第三方库（pymysql/asyncpg/motor/httpx/opcua 等）。
        如果对应库未安装，该类型工厂会被跳过（不影响其他类型），并通过 WARNING 日志
        输出完整 traceback 方便定位。
        """
        import importlib
        import traceback

        factories = {
            "mysql":        ("connectors.mysql_connector",        "MySQLConnector"),
            "postgresql":   ("connectors.postgresql_connector",   "PostgreSQLConnector"),
            "mongodb":      ("connectors.mongodb_connector",      "MongoDBConnector"),
            "rest_api":     ("connectors.rest_api_connector",     "RESTAPIConnector"),
            "api":          ("connectors.rest_api_connector",     "RESTAPIConnector"),
            "opcua":        ("connectors.opcua_connector",        "OPCUAConnector"),
            "file":         ("connectors.file_connector",         "FileConnector"),
        }

        for source_type, (module_path, class_name) in factories.items():
            try:
                mod = importlib.import_module(module_path)
                cls = getattr(mod, class_name)
                self._connector_factories[source_type] = cls
                logger.info("已注册连接器工厂 | type=%s class=%s", source_type, class_name)
            except ImportError as e:
                logger.warning(
                    "连接器 %s 注册失败（依赖库可能未安装，不影响其他类型）。"
                    "可通过 pip install 对应依赖修复。| module=%s error=%s",
                    source_type, module_path, e,
                )
            except Exception:
                logger.warning(
                    "连接器 %s 注册异常（完整 traceback 如下）| module=%s",
                    source_type, module_path,
                )
                traceback.print_exc()


# ── 模块级单例 ──

_default_registry: ConnectorRegistry | None = None


def get_default_registry() -> ConnectorRegistry:
    """获取全局 ConnectorRegistry 单例。"""
    global _default_registry
    if _default_registry is None:
        _default_registry = ConnectorRegistry()
    return _default_registry
