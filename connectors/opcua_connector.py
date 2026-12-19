# -*- coding: utf-8 -*-
"""
OPC-UA 连接器 (存根)
=====================
OPC-UA 工业协议连接器。由于完整 OPC-UA 依赖较重
(asyncua / opcua-asyncio)，此处提供接口存根，生产环境按需安装。

依赖: pip install asyncua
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

logger = logging.getLogger("deepagent_plc.connectors.opcua")

try:
    import asyncua
    HAS_ASYNCUA = True
except ImportError:
    HAS_ASYNCUA = False
    asyncua = None  # type: ignore


class OPCUAConnector(DataSourceConnector):
    """
    OPC-UA 连接器。

    连接参数示例:
        {
            "endpoint": "opc.tcp://10.0.0.100:4840/freeopcua/server/",
            "namespace": 0,
            "timeout": 10
        }

    当前状态: 接口存根（生产环境需安装 asyncua）
    """

    source_type = "opcua"

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._client: asyncua.Client | None = None
        self._config = config

    # ── DataSourceConnector 接口实现 ──

    async def connect(self) -> None:
        """建立 OPC-UA 连接。"""
        if not HAS_ASYNCUA:
            raise ImportError(
                "使用 OPC-UA 连接器需要安装 asyncua: pip install asyncua"
            )

        params = self._config.connection_params
        endpoint = params.get("endpoint", "opc.tcp://localhost:4840/freeopcua/server/")
        timeout = int(params.get("timeout", 10))

        self._client = asyncua.Client()
        self._client.session_timeout = timeout * 1000
        await self._client.connect()
        logger.info("OPC-UA 连接已建立 | endpoint=%s", endpoint)

    async def close(self) -> None:
        """断开连接。"""
        if self._client:
            await self._client.disconnect()
            self._client = None
            logger.info("OPC-UA 连接已断开")

    async def execute_query(
        self, node_ids: str, params: tuple | None = None
    ) -> QueryResult:
        """
        读取 OPC-UA 节点值。

        参数 node_ids: 逗号分隔的 NodeId 列表，如 "ns=2;i=1001,ns=2;i=1002"
        """
        if not self._client:
            await self.connect()

        import time
        t0 = time.monotonic()

        try:
            ids = [nid.strip() for nid in node_ids.split(",")]
            results: list[dict[str, Any]] = []
            columns = ["node_id", "display_name", "value", "data_type", "timestamp"]

            for nid in ids:
                node = self._client.get_node(nid)
                try:
                    value = await node.read_value()
                    display_name = (await node.read_display_name()).Text
                    data_type = (await node.read_data_type_as_variant_type()).name
                    results.append({
                        "node_id": nid,
                        "display_name": display_name,
                        "value": value,
                        "data_type": data_type,
                        "timestamp": str(getattr(value, "ServerTimestamp", "")),
                    })
                except Exception as e:
                    results.append({
                        "node_id": nid,
                        "display_name": "",
                        "value": None,
                        "data_type": "",
                        "timestamp": "",
                        "error": str(e),
                    })

            elapsed = (time.monotonic() - t0) * 1000
            return QueryResult(
                columns=columns,
                rows=results,
                row_count=len(results),
                elapsed_ms=round(elapsed, 2),
            )
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            return QueryResult(
                columns=[], rows=[], row_count=0,
                elapsed_ms=round(elapsed, 2), error=str(e),
            )

    async def discover_schema(
        self, table_names: list[str] | None = None
    ) -> list[TableSchema]:
        """
        发现 OPC-UA 节点树（作为"虚拟表"暴露）。

        将 OPC-UA 的根节点子树映射为:
          - opcua_nodes: 所有可访问节点的扁平列表
        """
        if not self._client:
            await self.connect()

        # 简单实现: 创建一个虚拟表表示 OPC-UA 节点
        columns = [
            ColumnInfo(column_name="node_id", data_type="string", nullable=False, is_primary_key=True,
                      business_meaning="OPC-UA NodeId"),
            ColumnInfo(column_name="display_name", data_type="string", nullable=True,
                      business_meaning="节点显示名称"),
            ColumnInfo(column_name="value", data_type="variant", nullable=True,
                      business_meaning="当前值"),
            ColumnInfo(column_name="data_type", data_type="string", nullable=True,
                      business_meaning="数据类型"),
        ]

        return [
            TableSchema(
                table_name="opcua_nodes",
                columns=columns,
                business_description="OPC-UA 地址空间的实时节点值虚拟表",
            )
        ]

    async def get_sample_data(
        self, table_name: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """获取 OPC-UA 节点样例。"""
        if not self._client:
            await self.connect()

        if table_name == "opcua_nodes":
            # 浏览根节点的前 limit 个子节点
            results: list[dict[str, Any]] = []
            try:
                root = self._client.get_root_node()
                children = await root.get_children()
                for child in children[:limit]:
                    try:
                        value = await child.read_value()
                        name = (await child.read_display_name()).Text
                        results.append({
                            "node_id": child.nodeid.to_string(),
                            "display_name": name,
                            "value": str(value)[:200],
                        })
                    except Exception:
                        pass
            except Exception as e:
                logger.warning("浏览 OPC-UA 根节点失败: %s", e)

            return results
        return []

    async def health_check(self) -> bool:
        """健康检查。"""
        if not self._client:
            if not HAS_ASYNCUA:
                logger.warning("OPC-UA 不可用: asyncua 未安装")
                return False
            try:
                await self.connect()
            except Exception:
                return False

        try:
            # 读取服务器状态节点（标准 OPC-UA）
            server_node = self._client.get_node("i=2256")  # Server_ServerStatus
            await server_node.read_value()
            return True
        except Exception:
            return False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and getattr(self._client, 'uaclient', None) is not None
