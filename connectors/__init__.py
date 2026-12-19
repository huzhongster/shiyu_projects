# -*- coding: utf-8 -*-
"""
connectors/ — 数据源连接器实现
===============================
每种数据源类型对应一个连接器实现，均继承自 core.connector_base.DataSourceConnector。

已实现：
  - MySQLConnector        : MySQL 数据库连接器
  - PostgreSQLConnector   : PostgreSQL 数据库连接器 (asyncpg)
  - MongoDBConnector      : MongoDB 连接器 (motor)
  - RESTAPIConnector      : REST API 数据源连接器
  - OPCUAConnector        : OPC-UA 工业协议连接器 (存根)
  - FileConnector         : 日志/文本文件连接器 (自动格式检测)
"""

from .mysql_connector import MySQLConnector
from .postgresql_connector import PostgreSQLConnector
from .mongodb_connector import MongoDBConnector
from .rest_api_connector import RESTAPIConnector
from .opcua_connector import OPCUAConnector
from .file_connector import FileConnector

__all__ = [
    "MySQLConnector",
    "PostgreSQLConnector",
    "MongoDBConnector",
    "RESTAPIConnector",
    "OPCUAConnector",
    "FileConnector",
]
