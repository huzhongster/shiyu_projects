# -*- coding: utf-8 -*-
"""
数据源连接器抽象基类
====================
定义所有数据源连接器必须实现的统一接口，以及相关的数据结构。

设计原则：
  - 所有异构数据源（MySQL / PostgreSQL / MongoDB / File / REST API / OPC-UA）都遵循同一套契约
  - 每个连接器自带 discover_schema() 能力，让系统在接入新数据源时能自动感知数据结构
  - 通过 get_sample_data() 提供样例数据，帮助 LLM 理解字段语义
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


# ============================================================
# 数据结构定义
# ============================================================

@dataclass
class DataSourceConfig:
    """数据源配置（对应一个具体的数据库实例 / 文件目录 / API endpoint）"""
    source_id: str                       # 全局唯一数据源 ID
    tenant_id: str                       # 所属租户 ID
    source_type: str                     # "mysql" | "postgresql" | "mongodb" | "file" | "api" | "opcua"
    connection_params: dict[str, Any] = field(default_factory=dict)  # 连接参数
    label: str = ""                      # 中文名称
    description: str = ""                # 数据源描述
    metadata: dict[str, Any] = field(default_factory=dict)  # 扩展元数据


@dataclass
class ColumnInfo:
    """列/字段信息"""
    column_name: str                     # 字段名
    data_type: str = ""                  # 数据类型 (VARCHAR, INT, DATETIME, etc.)
    nullable: bool = True
    is_primary_key: bool = False
    business_meaning: str = ""           # 业务含义描述，如"设备编号"、"停机开始时间"
    value_examples: list[str] = field(default_factory=list)    # 样例值
    enum_values: list[str] | None = None                       # 枚举值列表


@dataclass
class JoinInfo:
    """表关联关系"""
    left_table: str
    right_table: str
    left_column: str
    right_column: str
    join_type: str = "INNER"             # INNER / LEFT / RIGHT


@dataclass
class TableSchema:
    """数据表/集合的 Schema 信息"""
    table_name: str                      # 表名 / 集合名
    columns: list[ColumnInfo] = field(default_factory=list)
    sample_data: list[dict[str, Any]] = field(default_factory=list)  # 样例数据
    business_description: str = ""       # 业务含义描述
    join_relationships: list[JoinInfo] = field(default_factory=list) # 表关联关系
    row_count_estimate: int = 0          # 行数估算


@dataclass
class QueryResult:
    """查询结果"""
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    elapsed_ms: float = 0.0
    error: str | None = None


# ============================================================
# 抽象连接器接口
# ============================================================

class DataSourceConnector(ABC):
    """
    所有数据源连接器的抽象基类。

    子类必须实现所有抽象方法。每个连接器对应一个数据源实例。
    """

    def __init__(self, config: DataSourceConfig) -> None:
        self.config = config
        self._connected = False

    @property
    def source_id(self) -> str:
        return self.config.source_id

    @property
    def source_type(self) -> str:
        return self.config.source_type

    @abstractmethod
    async def connect(self) -> bool:
        """
        建立连接。

        Returns:
            True 连接成功，False 连接失败
        """
        ...

    @abstractmethod
    async def execute_query(self, query: str, params: tuple | None = None) -> QueryResult:
        """
        执行查询。

        Args:
            query: SQL 语句 / MongoDB 查询 JSON / API 请求体 等
            params: 参数化查询参数

        Returns:
            QueryResult 统一查询结果
        """
        ...

    @abstractmethod
    async def discover_schema(self, table_names: list[str] | None = None) -> list[TableSchema]:
        """
        自动发现数据源的 Schema 结构。

        Args:
            table_names: 指定要发现的表名列表，None=发现所有

        Returns:
            TableSchema 列表
        """
        ...

    @abstractmethod
    async def get_sample_data(self, table: str, limit: int = 5) -> list[dict[str, Any]]:
        """
        获取表的样例数据。

        Args:
            table: 表名
            limit: 返回行数

        Returns:
            样例数据列表，每行为一个 dict
        """
        ...

    @abstractmethod
    async def close(self) -> None:
        """关闭连接，释放资源。"""
        ...

    async def health_check(self) -> bool:
        """健康检查（默认尝试连接）。"""
        try:
            return await self.connect()
        except Exception:
            return False

    def __repr__(self) -> str:
        return f"<{self.source_type.upper()}Connector source_id={self.source_id!r}>"
