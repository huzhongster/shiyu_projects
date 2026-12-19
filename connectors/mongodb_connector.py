# -*- coding: utf-8 -*-
"""
MongoDB 连接器
===============
基于 motor 的异步 MongoDB 数据源连接器。
继承 DataSourceConnector 抽象基类。

依赖: pip install motor
"""

from __future__ import annotations

import logging
from typing import Any

from core.connector_base import (
    DataSourceConnector,
    DataSourceConfig,
    ColumnInfo,
    TableSchema,
    QueryResult,
)

logger = logging.getLogger("deepagent_plc.connectors.mongodb")

try:
    import motor.motor_asyncio as motor
    HAS_MOTOR = True
except ImportError:
    HAS_MOTOR = False
    motor = None  # type: ignore


class MongoDBConnector(DataSourceConnector):
    """
    MongoDB 异步连接器。

    连接参数示例:
        {
            "uri": "mongodb://user:pass@host:27017",
            "database": "plc_db"
        }

    MongoDB 的"表"映射为 Collection。
    """

    source_type = "mongodb"

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._client: motor.AsyncIOMotorClient | None = None
        self._db: motor.AsyncIOMotorDatabase | None = None
        self._config = config

    # ── DataSourceConnector 接口实现 ──

    async def connect(self) -> None:
        """建立连接。"""
        if not HAS_MOTOR:
            raise ImportError(
                "使用 MongoDB 连接器需要安装 motor: pip install motor"
            )

        params = self._config.connection_params
        uri = params.get("uri", "mongodb://localhost:27017")
        db_name = params.get("database", "test")

        self._client = motor.AsyncIOMotorClient(uri, serverSelectionTimeoutMS=5000)
        self._db = self._client[db_name]

        # 验证连接
        await self._client.admin.command("ping")
        logger.info("MongoDB 连接已建立 | source=%s db=%s",
                    self._config.source_id, db_name)

    async def close(self) -> None:
        """关闭连接。"""
        if self._client:
            self._client.close()
            self._client = None
            self._db = None
            logger.info("MongoDB 连接已关闭")

    async def execute_query(
        self, query_json: str, params: tuple | None = None
    ) -> QueryResult:
        """
        执行 MongoDB 查询。

        query_json 格式:
            {
                "collection": "events",
                "filter": {"station": "A01"},
                "projection": {"_id": 0},
                "sort": [("timestamp", -1)],
                "limit": 100
            }
        """
        if not self._db:
            await self.connect()

        import json
        import time
        t0 = time.monotonic()

        try:
            spec = json.loads(query_json)
        except json.JSONDecodeError:
            # 如果不是 JSON，当作 pipeline 查询
            spec = {"collection": "events", "filter": {}}

        collection_name = spec.get("collection", "events")
        filter_doc = spec.get("filter", {})
        projection = spec.get("projection", None)
        sort_list = spec.get("sort", None)
        limit_val = spec.get("limit", 1000)

        try:
            collection = self._db[collection_name]
            cursor = collection.find(filter_doc, projection)

            if sort_list:
                cursor = cursor.sort(sort_list)
            if limit_val:
                cursor = cursor.limit(limit_val)

            docs = await cursor.to_list(length=limit_val)

            elapsed = (time.monotonic() - t0) * 1000

            # 提取字段名（从所有文档中收集）
            all_keys: list[str] = []
            seen: set[str] = set()
            for doc in docs:
                for key in doc:
                    if key not in seen:
                        all_keys.append(key)
                        seen.add(key)

            return QueryResult(
                columns=all_keys,
                rows=[{k: self._serialize(v) for k, v in d.items()} for d in docs],
                row_count=len(docs),
                elapsed_ms=round(elapsed, 2),
            )
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            logger.error("MongoDB 查询失败 | collection=%s error=%s",
                        collection_name, e)
            return QueryResult(
                columns=[], rows=[], row_count=0,
                elapsed_ms=round(elapsed, 2), error=str(e),
            )

    async def discover_schema(
        self, table_names: list[str] | None = None
    ) -> list[TableSchema]:
        """
        发现 MongoDB Collection 结构。

        通过采样文档推断字段类型。
        """
        if not self._db:
            await self.connect()

        schemas: list[TableSchema] = []

        if table_names:
            collections = table_names
        else:
            collections = await self._db.list_collection_names()

        for coll_name in collections:
            collection = self._db[coll_name]
            # 采样 100 个文档推断字段
            sample_docs = await collection.find().limit(100).to_list(length=100)

            # 推断字段和类型
            field_types: dict[str, set[str]] = {}
            for doc in sample_docs:
                for key, value in doc.items():
                    if key not in field_types:
                        field_types[key] = set()
                    field_types[key].add(self._infer_type(value))

            columns = [
                ColumnInfo(
                    column_name=field,
                    data_type=" | ".join(sorted(types)) if types else "unknown",
                    nullable=True,
                    is_primary_key=(field == "_id"),
                )
                for field, types in field_types.items()
            ]

            # 估算文档数
            try:
                count = await collection.estimated_document_count()
            except Exception:
                count = 0

            schemas.append(TableSchema(
                table_name=coll_name,
                columns=columns,
                row_count_estimate=int(count),
                sample_data=sample_docs[:5],
            ))

        return schemas

    async def get_sample_data(
        self, table_name: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """获取 Collection 样例数据。"""
        if not self._db:
            await self.connect()

        collection = self._db[table_name]
        docs = await collection.find().limit(limit).to_list(length=limit)
        return [{k: self._serialize(v) for k, v in d.items()} for d in docs]

    async def health_check(self) -> bool:
        """健康检查。"""
        if not self._client:
            try:
                await self.connect()
            except Exception:
                return False

        try:
            await self._client.admin.command("ping")
            return True
        except Exception:
            return False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._db is not None

    # ── 辅助 ──

    @staticmethod
    def _infer_type(value: Any) -> str:
        """推断 MongoDB 值对应的类型名。"""
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "bool"
        if isinstance(value, int):
            return "int"
        if isinstance(value, float):
            return "float"
        if isinstance(value, str):
            return "string"
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        return type(value).__name__

    @staticmethod
    def _serialize(value: Any) -> Any:
        """将 MongoDB 特殊类型序列化为 JSON 兼容格式。"""
        if value is None:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {k: MongoDBConnector._serialize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [MongoDBConnector._serialize(v) for v in value]
        return str(value)
