# -*- coding: utf-8 -*-
"""
PostgreSQL 连接器
==================
基于 asyncpg 的异步 PostgreSQL 数据源连接器。
继承 DataSourceConnector 抽象基类。

依赖: pip install asyncpg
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

logger = logging.getLogger("deepagent_plc.connectors.postgresql")

# asyncpg 是可选依赖
try:
    import asyncpg
    HAS_ASYNCPG = True
except ImportError:
    HAS_ASYNCPG = False
    asyncpg = None  # type: ignore


class PostgreSQLConnector(DataSourceConnector):
    """
    PostgreSQL 异步连接器。

    连接参数示例:
        {
            "host": "10.0.0.1",
            "port": 5432,
            "database": "plc_data",
            "user": "reader",
            "password": "..."
        }
    """

    source_type = "postgresql"

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._pool: asyncpg.Pool | None = None
        self._config = config

    # ── DataSourceConnector 接口实现 ──

    async def connect(self) -> None:
        """建立连接池。"""
        if not HAS_ASYNCPG:
            raise ImportError(
                "使用 PostgreSQL 连接器需要安装 asyncpg: pip install asyncpg"
            )

        params = self._config.connection_params
        self._pool = await asyncpg.create_pool(
            host=params.get("host", "localhost"),
            port=int(params.get("port", 5432)),
            user=params.get("user", "postgres"),
            password=params.get("password", ""),
            database=params.get("database", "postgres"),
            min_size=1,
            max_size=5,
            command_timeout=30,
        )
        logger.info("PostgreSQL 连接池已创建 | source=%s", self._config.source_id)

    async def close(self) -> None:
        """关闭连接池。"""
        if self._pool:
            await self._pool.close()
            self._pool = None
            logger.info("PostgreSQL 连接池已关闭")

    async def execute_query(self, sql: str, params: tuple | None = None) -> QueryResult:
        """执行 SQL 查询。"""
        if not self._pool:
            await self.connect()

        import time
        t0 = time.monotonic()

        try:
            async with self._pool.acquire() as conn:  # type: ignore
                if params:
                    rows = await conn.fetch(sql, *params)
                else:
                    rows = await conn.fetch(sql)

                columns = list(rows[0].keys()) if rows else []
                elapsed = (time.monotonic() - t0) * 1000

                return QueryResult(
                    columns=columns,
                    rows=[dict(r) for r in rows],
                    row_count=len(rows),
                    elapsed_ms=round(elapsed, 2),
                )
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            logger.error("PostgreSQL 查询失败 | sql=%s error=%s", sql[:100], e)
            return QueryResult(
                columns=[],
                rows=[],
                row_count=0,
                elapsed_ms=round(elapsed, 2),
                error=str(e),
            )

    async def discover_schema(
        self, table_names: list[str] | None = None
    ) -> list[TableSchema]:
        """发现数据库表结构。"""
        if not self._pool:
            await self.connect()

        schemas: list[TableSchema] = []

        # 获取表列表
        if table_names:
            target_tables = table_names
        else:
            rows = await self._pool.fetch(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )
            target_tables = [r["table_name"] for r in rows]

        for table in target_tables:
            col_rows = await self._pool.fetch(
                "SELECT column_name, data_type, is_nullable, "
                "column_default, ordinal_position "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = $1 "
                "ORDER BY ordinal_position",
                table,
            )

            # 获取主键
            pk_rows = await self._pool.fetch(
                "SELECT kcu.column_name "
                "FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu "
                "  ON tc.constraint_name = kcu.constraint_name "
                "WHERE tc.table_schema = 'public' "
                "  AND tc.table_name = $1 "
                "  AND tc.constraint_type = 'PRIMARY KEY'",
                table,
            )
            pk_columns = {r["column_name"] for r in pk_rows}

            columns = [
                ColumnInfo(
                    column_name=r["column_name"],
                    data_type=r["data_type"],
                    nullable=(r["is_nullable"] == "YES"),
                    is_primary_key=(r["column_name"] in pk_columns),
                )
                for r in col_rows
            ]

            # 估算行数
            try:
                count_row = await self._pool.fetchrow(
                    f'SELECT reltuples::bigint AS estimate FROM pg_class WHERE relname = $1',
                    table,
                )
                estimate = count_row["estimate"] if count_row else 0
            except Exception:
                estimate = 0

            schemas.append(TableSchema(
                table_name=table,
                columns=columns,
                row_count_estimate=int(estimate),
            ))

        return schemas

    async def get_sample_data(
        self, table_name: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """获取表样例数据。"""
        if not self._pool:
            await self.connect()

        rows = await self._pool.fetch(
            f'SELECT * FROM "{table_name}" LIMIT {int(limit)}'
        )
        return [dict(r) for r in rows]

    async def health_check(self) -> bool:
        """健康检查。"""
        if not self._pool:
            try:
                await self.connect()
            except Exception:
                return False

        try:
            async with self._pool.acquire() as conn:  # type: ignore
                await conn.fetch("SELECT 1")
            return True
        except Exception:
            return False

    @property
    def is_connected(self) -> bool:
        return self._pool is not None
