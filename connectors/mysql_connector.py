# -*- coding: utf-8 -*-
"""
MySQL 连接器
============
基于 pymysql 实现 DataSourceConnector 接口。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import pymysql

from core.connector_base import (
    ColumnInfo,
    DataSourceConfig,
    DataSourceConnector,
    JoinInfo,
    QueryResult,
    TableSchema,
)
from core.config_manager import get_default_config_manager

logger = logging.getLogger("deepagent_plc.connectors.mysql")


class MySQLConnector(DataSourceConnector):
    """
    MySQL 数据库连接器。

    使用方式：
        config = DataSourceConfig(
            source_id="enterprise_a_main",
            tenant_id="enterprise_a",
            source_type="mysql",
            connection_params={"db_config_name": "default"},
        )
        connector = MySQLConnector(config)
        await connector.connect()
        schemas = await connector.discover_schema()
        result = await connector.execute_query("SELECT * FROM oee_daily_summary LIMIT 10")
        await connector.close()
    """

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._conn: pymysql.Connection | None = None
        self._db_config_name: str = config.connection_params.get("db_config_name", "default")

    # ── DataSourceConnector 接口实现 ──

    async def connect(self) -> bool:
        """建立 pymysql 连接。"""
        try:
            cfg_mgr = get_default_config_manager()
            if self._db_config_name == "default" or not cfg_mgr.list_config_names():
                db_cfg = cfg_mgr.get_db_config()
            else:
                db_cfg = cfg_mgr.get_db_config(self._db_config_name)

            self._conn = pymysql.connect(
                host=db_cfg.host,
                port=db_cfg.port,
                user=db_cfg.user,
                password=db_cfg.password,
                database=db_cfg.database,
                charset=db_cfg.charset,
                connect_timeout=db_cfg.connect_timeout,
                read_timeout=db_cfg.read_timeout,
                # 可选：从 connection_params 传入额外参数
                **{k: v for k, v in self.config.connection_params.items()
                   if k not in ("db_config_name",)},
            )
            self._connected = True
            logger.info("MySQL 连接成功 | source_id=%s host=%s db=%s",
                        self.source_id, db_cfg.host, db_cfg.database)
            return True
        except Exception as e:
            logger.error("MySQL 连接失败 | source_id=%s error=%s", self.source_id, e)
            self._connected = False
            return False

    async def execute_query(self, query: str, params: tuple | None = None) -> QueryResult:
        """执行 SQL 查询并返回统一 QueryResult。"""
        if not self._conn:
            raise RuntimeError("连接未建立，请先调用 connect()")

        t0 = time.monotonic()
        try:
            with self._conn.cursor() as cur:
                cur.execute(query, params or ())
                rows = cur.fetchall()
                columns = [desc[0] for desc in cur.description] if cur.description else []

            elapsed = (time.monotonic() - t0) * 1000
            logger.info("SQL 执行成功 | source_id=%s rows=%d elapsed=%.1fms",
                        self.source_id, len(rows), elapsed)

            return QueryResult(
                columns=columns,
                rows=[list(row) for row in rows],
                row_count=len(rows),
                elapsed_ms=round(elapsed, 2),
            )
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            logger.error("SQL 执行失败 | source_id=%s error=%s elapsed=%.1fms",
                         self.source_id, e, elapsed)
            return QueryResult(
                error=str(e),
                elapsed_ms=round(elapsed, 2),
            )

    async def discover_schema(self, table_names: list[str] | None = None) -> list[TableSchema]:
        """自动发现 MySQL 数据库的所有表及其字段信息。"""
        if not self._conn:
            raise RuntimeError("连接未建立，请先调用 connect()")

        schemas: list[TableSchema] = []

        try:
            # 获取所有表名
            with self._conn.cursor() as cur:
                cur.execute("SHOW TABLES")
                all_tables = [row[0] for row in cur.fetchall()]

            target_tables = table_names if table_names else all_tables

            for table_name in target_tables:
                if table_name not in all_tables:
                    logger.warning("表不存在，跳过 | table=%s", table_name)
                    continue

                # 获取列信息
                columns: list[ColumnInfo] = []
                with self._conn.cursor() as cur:
                    cur.execute(f"DESCRIBE `{table_name}`")
                    for row in cur.fetchall():
                        columns.append(ColumnInfo(
                            column_name=row[0],
                            data_type=row[1],
                            nullable=(row[2] == "YES"),
                            is_primary_key=(row[3] == "PRI"),
                        ))

                # 获取样例数据
                samples = await self.get_sample_data(table_name, limit=3)

                # 估算行数
                row_count = 0
                try:
                    with self._conn.cursor() as cur:
                        cur.execute(f"SELECT COUNT(*) FROM `{table_name}`")
                        row_count = cur.fetchone()[0]
                except Exception:
                    pass

                schemas.append(TableSchema(
                    table_name=table_name,
                    columns=columns,
                    sample_data=samples,
                    row_count_estimate=row_count,
                ))

            logger.info("Schema 发现完成 | source_id=%s tables=%d",
                        self.source_id, len(schemas))
        except Exception as e:
            logger.error("Schema 发现失败 | source_id=%s error=%s", self.source_id, e)

        return schemas

    async def get_sample_data(self, table: str, limit: int = 5) -> list[dict[str, Any]]:
        """获取表的前 N 行样例数据。"""
        if not self._conn:
            raise RuntimeError("连接未建立，请先调用 connect()")

        try:
            with self._conn.cursor(pymysql.cursors.DictCursor) as cur:
                cur.execute(f"SELECT * FROM `{table}` LIMIT %s", (limit,))
                rows = cur.fetchall()
                # 将 datetime 等不可序列化类型转为字符串
                result: list[dict[str, Any]] = []
                for row in rows:
                    cleaned = {}
                    for k, v in row.items():
                        if hasattr(v, "isoformat"):
                            cleaned[k] = v.isoformat()
                        elif isinstance(v, bytes):
                            cleaned[k] = v.decode("utf-8", errors="replace")
                        else:
                            cleaned[k] = v
                    result.append(cleaned)
                return result
        except Exception as e:
            logger.warning("获取样例数据失败 | table=%s error=%s", table, e)
            return []

    async def close(self) -> None:
        """关闭连接。"""
        if self._conn:
            try:
                self._conn.close()
                logger.info("MySQL 连接已关闭 | source_id=%s", self.source_id)
            except Exception as e:
                logger.warning("关闭 MySQL 连接时发生异常 | error=%s", e)
            finally:
                self._conn = None
                self._connected = False

    # ── 便捷属性 ──

    @property
    def raw_connection(self) -> pymysql.Connection | None:
        """获取底层 pymysql.Connection（用于需要原生连接的场景）。"""
        return self._conn
