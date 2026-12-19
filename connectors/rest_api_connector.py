# -*- coding: utf-8 -*-
"""
REST API 数据源连接器
======================
将外部 REST API 作为数据源接入。
支持 GET/POST 请求、分页、认证、JSON 结果映射为虚拟表。

使用场景:
  - MES 系统 REST API
  - 内部微服务接口
  - 第三方数据平台 API
"""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

from core.connector_base import (
    DataSourceConnector,
    DataSourceConfig,
    ColumnInfo,
    TableSchema,
    QueryResult,
)

logger = logging.getLogger("deepagent_plc.connectors.rest_api")


class RESTAPIConnector(DataSourceConnector):
    """
    REST API 连接器。

    连接参数示例:
        {
            "base_url": "https://mes-api.example.com/api/v1",
            "auth_type": "bearer",       # none | basic | bearer | api_key
            "auth_token": "xxx",
            "headers": {"X-Custom": "value"},
            "timeout": 30
        }

    每个"虚拟表"映射到一个 API 端点，在 connection_params.endpoints 中配置:
        "endpoints": {
            "production_orders": {
                "path": "/orders",
                "method": "GET",
                "pagination": {"type": "page", "page_param": "page", "size_param": "page_size"},
                "result_path": "data.items"  # JSON 路径提取结果数组
            }
        }
    """

    source_type = "rest_api"

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._session: aiohttp.ClientSession | None = None
        self._base_url: str = ""
        self._config = config

    # ── DataSourceConnector 接口实现 ──

    async def connect(self) -> None:
        """建立 HTTP 会话。"""
        params = self._config.connection_params
        self._base_url = params.get("base_url", "").rstrip("/")

        headers: dict[str, str] = {
            "User-Agent": "DeepAgent-PLC/1.0",
            "Accept": "application/json",
        }

        # 认证
        auth_type = params.get("auth_type", "none")
        if auth_type == "bearer":
            headers["Authorization"] = f"Bearer {params.get('auth_token', '')}"
        elif auth_type == "basic":
            import base64
            creds = base64.b64encode(
                f"{params.get('username', '')}:{params.get('password', '')}".encode()
            ).decode()
            headers["Authorization"] = f"Basic {creds}"
        elif auth_type == "api_key":
            key_name = params.get("api_key_name", "X-API-Key")
            headers[key_name] = params.get("api_key", "")

        # 合并自定义 headers
        for k, v in params.get("headers", {}).items():
            headers[k] = v

        timeout = aiohttp.ClientTimeout(total=int(params.get("timeout", 30)))
        self._session = aiohttp.ClientSession(headers=headers, timeout=timeout)
        logger.info("REST API 会话已建立 | base_url=%s", self._base_url)

    async def close(self) -> None:
        """关闭 HTTP 会话。"""
        if self._session:
            await self._session.close()
            self._session = None
            logger.info("REST API 会话已关闭")

    async def execute_query(
        self, query_spec: str, params: tuple | None = None
    ) -> QueryResult:
        """
        执行 API 查询。

        query_spec 格式:
            {
                "endpoint": "production_orders",
                "params": {"status": "active"},
                "limit": 100
            }
            或简写: "endpoint_name" （使用默认参数）
        """
        if not self._session:
            await self.connect()

        import time
        t0 = time.monotonic()

        try:
            spec = json.loads(query_spec) if query_spec.startswith("{") else {"endpoint": query_spec}
        except json.JSONDecodeError:
            spec = {"endpoint": query_spec}

        endpoint_name = spec.get("endpoint", "")
        endpoints = self._config.connection_params.get("endpoints", {})

        if endpoint_name not in endpoints:
            return QueryResult(
                columns=[], rows=[], row_count=0, elapsed_ms=0,
                error=f"未知的端点: {endpoint_name}. 可用: {list(endpoints.keys())}",
            )

        endpoint_config = endpoints[endpoint_name]
        path = endpoint_config.get("path", "")
        method = endpoint_config.get("method", "GET").upper()
        result_path = endpoint_config.get("result_path", "")

        url = f"{self._base_url}{path}"
        query_params = spec.get("params", {})

        try:
            if method == "GET":
                async with self._session.get(url, params=query_params) as resp:
                    data = await resp.json()
            elif method == "POST":
                async with self._session.post(url, json=query_params) as resp:
                    data = await resp.json()
            else:
                return QueryResult(
                    columns=[], rows=[], row_count=0, elapsed_ms=0,
                    error=f"不支持的 HTTP 方法: {method}",
                )

            # 从嵌套 JSON 中提取结果数组
            items = self._extract_path(data, result_path) if result_path else data
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list):
                items = []

            limit = spec.get("limit", 1000)
            items = items[:limit]

            # 提取列名
            all_keys: list[str] = []
            seen: set[str] = set()
            for item in items:
                if isinstance(item, dict):
                    for k in item:
                        if k not in seen:
                            all_keys.append(k)
                            seen.add(k)

            elapsed = (time.monotonic() - t0) * 1000
            return QueryResult(
                columns=all_keys,
                rows=items,
                row_count=len(items),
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
        从配置的端点列表生成虚拟表 Schema。

        每个端点在 Schema 中对应一张虚拟表。
        """
        endpoints = self._config.connection_params.get("endpoints", {})

        if table_names:
            target_endpoints = {
                k: v for k, v in endpoints.items() if k in table_names
            }
        else:
            target_endpoints = endpoints

        schemas: list[TableSchema] = []
        for name, config in target_endpoints.items():
            # 尝试获取样例数据以推断列
            columns: list[ColumnInfo] = []
            sample_data: list[dict] = []
            try:
                result = await self.execute_query(json.dumps({"endpoint": name, "limit": 5}))
                if result.columns:
                    columns = [
                        ColumnInfo(
                            column_name=col,
                            data_type="string",
                            nullable=True,
                        )
                        for col in result.columns
                    ]
                sample_data = result.rows[:3]
            except Exception:
                pass

            schemas.append(TableSchema(
                table_name=name,
                columns=columns,
                business_description=config.get("description", f"API 端点: {config.get('path', '')}"),
                sample_data=sample_data,
            ))

        return schemas

    async def get_sample_data(
        self, table_name: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """获取端点的样例数据。"""
        result = await self.execute_query(
            json.dumps({"endpoint": table_name, "limit": limit})
        )
        return result.rows

    async def health_check(self) -> bool:
        """健康检查：请求 base_url。"""
        if not self._session:
            try:
                await self.connect()
            except Exception:
                return False

        try:
            async with self._session.get(self._base_url) as resp:
                return resp.status < 500
        except Exception:
            return False

    @property
    def is_connected(self) -> bool:
        return self._session is not None and not self._session.closed

    # ── 辅助 ──

    @staticmethod
    def _extract_path(data: dict, path: str) -> Any:
        """
        按点号分隔的 JSON 路径提取数据。

        例: "data.items" → data["data"]["items"]
        """
        if not path:
            return data
        current = data
        for key in path.split("."):
            if isinstance(current, dict):
                current = current.get(key, {})
            elif isinstance(current, list):
                try:
                    current = current[int(key)]
                except (ValueError, IndexError):
                    current = {}
            else:
                return {}
        return current
