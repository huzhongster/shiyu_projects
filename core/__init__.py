# -*- coding: utf-8 -*-
"""
core/ — 平台核心抽象层
======================
提供统一配置管理、数据源连接器抽象、租户上下文管理、连接器注册中心等基础设施。

模块说明：
  - config_manager     : 统一数据库配置管理（消除散落各处的 DB_CONFIG）
  - connector_base     : 数据源连接器抽象基类 + 数据结构定义
  - tenant_manager     : 多租户上下文管理
  - connector_registry : 连接器注册中心
  - schema_registry    : Schema 元数据注册中心
  - prompt_generator   : 动态 Prompt 生成器
  - sql_permission     : SQL 权限校验
  - quota_manager      : 配额管理
"""

from .config_manager import ConfigManager, get_db_config, get_connection, get_default_config_manager
from .connector_base import (
    DataSourceConnector,
    DataSourceConfig,
    TableSchema,
    ColumnInfo,
    QueryResult,
    JoinInfo,
)
from .tenant_manager import TenantContext, TenantManager, get_tenant_context_from_token
from .connector_registry import ConnectorRegistry, get_default_registry
from .schema_registry import SchemaRegistry, get_schema_registry
from .prompt_generator import DynamicPromptGenerator, get_prompt_generator
from .sql_permission import SQLPermissionChecker, SQLPermissionError, get_sql_permission_checker
from .quota_manager import QuotaManager, QuotaLimits, QuotaUsage, QuotaExceededError, get_quota_manager

__all__ = [
    # config
    "ConfigManager",
    "get_db_config",
    "get_connection",
    "get_default_config_manager",
    # connector
    "DataSourceConnector",
    "DataSourceConfig",
    "TableSchema",
    "ColumnInfo",
    "QueryResult",
    "JoinInfo",
    # tenant
    "TenantContext",
    "TenantManager",
    "get_tenant_context_from_token",
    # registry
    "ConnectorRegistry",
    "get_default_registry",
]
