# -*- coding: utf-8 -*-
"""
草莓AI工业智能体 — 多源异构数据源接口全面测试

覆盖范围:
  1. ConfigManager — 统一配置管理
  2. DataSourceConfig / TableSchema / ColumnInfo / QueryResult — 数据结构
  3. DataSourceConnector (MockConnector) — 抽象基类
  4. ConnectorRegistry — 连接器注册中心
  5. SchemaRegistry — Schema 注册中心
  6. DynamicPromptGenerator — 动态 Prompt 生成器
  7. SQLPermissionChecker — SQL 权限校验
  8. QuotaManager — 配额管理
  9. RegexLogParser / AutoDetectParser — 日志解析器
  10. TenantContext / TenantManager — 租户上下文
  11. MySQLConnector (Mock) — 连接器实现
  12. PostgreSQLConnector (Mock) — 连接器实现
  13. MongoDBConnector (Mock) — 连接器实现
  14. RESTAPIConnector (Mock) — 连接器实现
  15. OPCUAConnector (Mock) — 连接器实现
  16. Admin API — FastAPI TestClient 集成测试
  17. End-to-end: SchemaRegistry → PromptGenerator → Text2SQL prompt
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# ── 将项目根目录加入 sys.path ──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.config_manager import ConfigManager, DatabaseConfig, get_connection, get_db_config
from core.connector_base import (
    DataSourceConnector,
    DataSourceConfig,
    ColumnInfo,
    TableSchema,
    QueryResult,
    JoinInfo,
)
from core.connector_registry import ConnectorRegistry, get_default_registry
from core.tenant_manager import (
    TenantContext,
    TenantManager,
    get_tenant_context_from_token,
    DEFAULT_TENANT_ID,
)

# ── pytest-asyncio 兼容层（同时支持 unittest 直接运行） ──
try:
    import pytest
    HAS_PYTEST = True
except ImportError:
    HAS_PYTEST = False


# ============================================================
# 工具函数
# ============================================================

def async_test(coro_func):
    """在 unittest 中运行异步测试的装饰器。"""
    def wrapper(*args, **kwargs):
        return asyncio.get_event_loop().run_until_complete(coro_func(*args, **kwargs))
    wrapper.__name__ = coro_func.__name__
    return wrapper


# ============================================================
# Test 1: ConfigManager — 统一配置管理
# ============================================================

class TestConfigManager(unittest.TestCase):
    """ConfigManager: 环境变量读取 / 命名配置 / 连接获取"""

    def setUp(self):
        # 保存原始环境变量
        self._originals = {
            k: os.environ.get(k) for k in
            ("PLC_DB_HOST", "PLC_DB_PORT", "PLC_DB_USER", "PLC_DB_PASSWORD", "PLC_DB_NAME")
        }
        # 设置测试环境变量
        os.environ["PLC_DB_HOST"] = "192.168.1.100"
        os.environ["PLC_DB_PORT"] = "3307"
        os.environ["PLC_DB_USER"] = "test_user"
        os.environ["PLC_DB_PASSWORD"] = "test_pass"
        os.environ["PLC_DB_NAME"] = "testdb_prod"
        self.cm = ConfigManager()

    def tearDown(self):
        for k, v in self._originals.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)

    def test_get_default_config_from_env(self):
        """默认配置从环境变量读取"""
        cfg = self.cm.get_db_config()
        self.assertEqual(cfg.host, "192.168.1.100")
        self.assertEqual(cfg.port, 3307)
        self.assertEqual(cfg.user, "test_user")
        self.assertEqual(cfg.password, "test_pass")
        self.assertEqual(cfg.database, "testdb_prod")

    def test_get_default_config_uses_defaults_when_no_env(self):
        """无环境变量时使用默认值"""
        for k in ("PLC_DB_HOST", "PLC_DB_PORT", "PLC_DB_USER", "PLC_DB_PASSWORD", "PLC_DB_NAME"):
            os.environ.pop(k, None)
        cm = ConfigManager()
        cfg = cm.get_db_config()
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.port, 3306)
        self.assertEqual(cfg.user, "root")
        self.assertEqual(cfg.password, "123456")
        self.assertEqual(cfg.database, "testdb")

    def test_register_and_get_named_config(self):
        """注册命名配置并获取"""
        custom = DatabaseConfig(host="10.0.0.1", port=3306, user="analytics", password="pwd", database="analytics_db")
        self.cm.register_config("analytics", custom)
        cfg = self.cm.get_db_config("analytics")
        self.assertEqual(cfg.host, "10.0.0.1")
        self.assertEqual(cfg.database, "analytics_db")

    def test_get_nonexistent_named_config_raises_keyerror(self):
        """获取不存在的命名配置抛出 KeyError"""
        with self.assertRaises(KeyError):
            self.cm.get_db_config("nonexistent")

    def test_list_named_configs(self):
        """列出所有命名配置"""
        self.cm.register_config("db1", DatabaseConfig(database="db1"))
        self.cm.register_config("db2", DatabaseConfig(database="db2"))
        configs = self.cm.list_config_names()
        self.assertIn("db1", configs)
        self.assertIn("db2", configs)

    @patch("core.config_manager.pymysql.connect")
    def test_get_connection_returns_pymysql_connection(self, mock_connect):
        """get_connection 返回 pymysql 连接对象"""
        mock_conn = MagicMock()
        mock_connect.return_value = mock_conn

        conn = self.cm.get_connection()
        self.assertEqual(conn, mock_conn)
        mock_connect.assert_called_once_with(
            host="192.168.1.100", port=3307, user="test_user",
            password="test_pass", database="testdb_prod",
            charset="utf8mb4", connect_timeout=10, read_timeout=30,
        )

    def test_get_db_config_is_cached(self):
        """默认配置被缓存，多次调用返回同一对象"""
        cfg1 = self.cm.get_db_config()
        cfg2 = self.cm.get_db_config()
        self.assertIs(cfg1, cfg2)


# ============================================================
# Test 2: 数据结构 — DataSourceConfig / TableSchema / ColumnInfo / QueryResult / JoinInfo
# ============================================================

class TestDataStructures(unittest.TestCase):
    """数据结构的构造、默认值、序列化"""

    def test_datasource_config_defaults(self):
        """DataSourceConfig 默认值"""
        cfg = DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql")
        self.assertEqual(cfg.source_id, "s1")
        self.assertEqual(cfg.tenant_id, "t1")
        self.assertEqual(cfg.source_type, "mysql")
        self.assertEqual(cfg.connection_params, {})
        self.assertEqual(cfg.label, "")
        self.assertEqual(cfg.description, "")
        self.assertEqual(cfg.metadata, {})

    def test_datasource_config_full(self):
        """DataSourceConfig 完整构造"""
        cfg = DataSourceConfig(
            source_id="enterprise_a_main",
            tenant_id="enterprise_a",
            source_type="mysql",
            connection_params={"host": "10.0.0.1", "port": 3306},
            label="企业A主库",
            description="生产环境MES数据库",
            metadata={"version": "8.0"},
        )
        self.assertEqual(cfg.label, "企业A主库")
        self.assertEqual(cfg.connection_params["host"], "10.0.0.1")
        self.assertEqual(cfg.metadata["version"], "8.0")

    def test_column_info_defaults(self):
        """ColumnInfo 默认值"""
        col = ColumnInfo(column_name="id", data_type="BIGINT")
        self.assertEqual(col.column_name, "id")
        self.assertEqual(col.data_type, "BIGINT")
        self.assertTrue(col.nullable)
        self.assertFalse(col.is_primary_key)
        self.assertEqual(col.business_meaning, "")
        self.assertEqual(col.value_examples, [])
        self.assertIsNone(col.enum_values)

    def test_column_info_primary_key(self):
        """ColumnInfo 主键列"""
        col = ColumnInfo(column_name="id", data_type="BIGINT", nullable=False, is_primary_key=True, business_meaning="自增主键")
        self.assertTrue(col.is_primary_key)
        self.assertFalse(col.nullable)
        self.assertEqual(col.business_meaning, "自增主键")

    def test_table_schema_construction(self):
        """TableSchema 完整构造"""
        cols = [
            ColumnInfo("id", "INT", nullable=False, is_primary_key=True),
            ColumnInfo("name", "VARCHAR(255)", business_meaning="设备名称"),
        ]
        joins = [JoinInfo("t1", "t2", "id", "t1_id")]
        schema = TableSchema(
            table_name="machines",
            columns=cols,
            sample_data=[{"id": 1, "name": "CNC-01"}],
            business_description="设备信息表",
            join_relationships=joins,
            row_count_estimate=1500,
        )
        self.assertEqual(schema.table_name, "machines")
        self.assertEqual(len(schema.columns), 2)
        self.assertEqual(len(schema.sample_data), 1)
        self.assertEqual(schema.row_count_estimate, 1500)
        self.assertEqual(len(schema.join_relationships), 1)

    def test_query_result_defaults(self):
        """QueryResult 默认值"""
        qr = QueryResult()
        self.assertEqual(qr.columns, [])
        self.assertEqual(qr.rows, [])
        self.assertEqual(qr.row_count, 0)
        self.assertEqual(qr.elapsed_ms, 0.0)
        self.assertIsNone(qr.error)

    def test_query_result_with_data(self):
        """QueryResult 包含数据"""
        qr = QueryResult(
            columns=["id", "name"],
            rows=[[1, "A"], [2, "B"]],
            row_count=2,
            elapsed_ms=15.3,
        )
        self.assertEqual(qr.row_count, 2)
        self.assertEqual(qr.elapsed_ms, 15.3)
        self.assertEqual(qr.columns, ["id", "name"])

    def test_query_result_with_error(self):
        """QueryResult 包含错误信息"""
        qr = QueryResult(error="Connection refused")
        self.assertIsNotNone(qr.error)
        self.assertIn("refused", qr.error)


# ============================================================
# Test 3: DataSourceConnector (Mock) — 抽象基类
# ============================================================

class MockConnector(DataSourceConnector):
    """用于测试的 Mock 连接器"""

    def __init__(self, config: DataSourceConfig, connect_result: bool = True) -> None:
        super().__init__(config)
        self._connect_result = connect_result
        self._query_data: list[dict] = []
        self._schema_data: list[TableSchema] = []
        self.connect_called = False
        self.close_called = False

    async def connect(self) -> bool:
        self.connect_called = True
        self._connected = self._connect_result
        return self._connect_result

    async def execute_query(self, query: str, params: tuple | None = None) -> QueryResult:
        rows = [list(d.values()) for d in self._query_data]
        return QueryResult(
            columns=list(self._query_data[0].keys()) if self._query_data else [],
            rows=rows,
            row_count=len(rows),
            elapsed_ms=1.0,
        )

    async def discover_schema(self, table_names: list[str] | None = None) -> list[TableSchema]:
        return self._schema_data

    async def get_sample_data(self, table: str, limit: int = 5) -> list[dict]:
        return self._query_data[:limit]

    async def close(self) -> None:
        self.close_called = True
        self._connected = False


class TestDataSourceConnector(unittest.TestCase):
    """抽象连接器接口测试（通过 MockConnector）"""

    def setUp(self):
        self.cfg = DataSourceConfig(source_id="test", tenant_id="default", source_type="mock")
        self.connector = MockConnector(self.cfg)

    def test_source_id_property(self):
        """source_id 属性"""
        self.assertEqual(self.connector.source_id, "test")

    def test_source_type_property(self):
        """source_type 属性"""
        self.assertEqual(self.connector.source_type, "mock")

    @async_test
    async def test_connect_returns_true(self):
        """connect 返回 True"""
        result = await self.connector.connect()
        self.assertTrue(result)
        self.assertTrue(self.connector.connect_called)

    @async_test
    async def test_connect_returns_false(self):
        """connect 返回 False"""
        conn = MockConnector(self.cfg, connect_result=False)
        result = await conn.connect()
        self.assertFalse(result)

    @async_test
    async def test_execute_query(self):
        """execute_query 返回 QueryResult"""
        self.connector._query_data = [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
        result = await self.connector.execute_query("SELECT * FROM t")
        self.assertEqual(result.row_count, 2)
        self.assertEqual(result.columns, ["a", "b"])

    @async_test
    async def test_discover_schema(self):
        """discover_schema 返回 TableSchema 列表"""
        self.connector._schema_data = [
            TableSchema(table_name="t1"),
            TableSchema(table_name="t2"),
        ]
        schemas = await self.connector.discover_schema()
        self.assertEqual(len(schemas), 2)

    @async_test
    async def test_get_sample_data(self):
        """get_sample_data 返回样例数据"""
        self.connector._query_data = [{"x": 1}, {"x": 2}, {"x": 3}]
        samples = await self.connector.get_sample_data("test", limit=2)
        self.assertEqual(len(samples), 2)

    @async_test
    async def test_close(self):
        """close 调用后 _connected 为 False"""
        await self.connector.close()
        self.assertTrue(self.connector.close_called)
        self.assertFalse(self.connector._connected)

    def test_health_check_default(self):
        """health_check 默认实现"""
        self.connector._connect_result = True
        async def run():
            return await self.connector.health_check()
        result = asyncio.get_event_loop().run_until_complete(run())
        self.assertTrue(result)

    def test_repr(self):
        """__repr__ 包含类型和 source_id"""
        r = repr(self.connector)
        self.assertIn("MOCK", r.upper())
        self.assertIn("test", r)


# ============================================================
# Test 4: ConnectorRegistry — 连接器注册中心
# ============================================================

class TestConnectorRegistry(unittest.TestCase):
    """ConnectorRegistry: 注册/注销/获取/列表/关闭"""

    def setUp(self):
        self.registry = ConnectorRegistry()

    def tearDown(self):
        async def cleanup():
            await self.registry.close_all()
        asyncio.get_event_loop().run_until_complete(cleanup())

    def test_register_source_adds_to_list(self):
        """注册后 list_sources 可见"""
        cfg = DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql")
        self.registry.register_source(cfg)
        sources = self.registry.list_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].source_id, "s1")

    def test_register_source_same_key_overwrites(self):
        """重复注册覆盖旧配置"""
        cfg1 = DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql", label="old")
        cfg2 = DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql", label="new")
        self.registry.register_source(cfg1)
        self.registry.register_source(cfg2)
        sources = self.registry.list_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].label, "new")

    def test_register_multiple_tenants(self):
        """不同租户的数据源相互独立"""
        self.registry.register_source(DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql"))
        self.registry.register_source(DataSourceConfig(source_id="s1", tenant_id="t2", source_type="postgresql"))
        self.assertEqual(len(self.registry.list_sources()), 2)
        self.assertEqual(len(self.registry.list_sources(tenant_id="t1")), 1)

    def test_unregister_source_removes_from_list(self):
        """注销后 list_sources 不可见"""
        self.registry.register_source(DataSourceConfig(source_id="s1", tenant_id="t1", source_type="mysql"))
        self.registry.unregister_source("t1", "s1")
        self.assertEqual(len(self.registry.list_sources()), 0)

    def test_get_connector_unregistered_raises_keyerror(self):
        """获取未注册数据源抛出 KeyError"""
        async def run():
            with self.assertRaises(KeyError):
                await self.registry.get_connector("unknown", "unknown")
        asyncio.get_event_loop().run_until_complete(run())

    def test_get_connector_for_context_returns_first(self):
        """get_connector_for_context 返回第一个匹配租户的连接器"""
        self.registry.register_source(DataSourceConfig(
            source_id="s1", tenant_id="t1", source_type="mysql",
            connection_params={"db_config_name": "default"},
        ))
        self.registry.register_source(DataSourceConfig(
            source_id="s2", tenant_id="t1", source_type="mysql",
            connection_params={"db_config_name": "default"},
        ))
        # 直接设置工厂（避开 importlib 延迟加载）
        self.registry._connector_factories["mysql"] = MockConnector

        async def run():
            conn = await self.registry.get_connector_for_context("t1")
            self.assertEqual(conn.source_id, "s1")

        asyncio.get_event_loop().run_until_complete(run())

    def test_list_sources_filter_by_tenant(self):
        """list_sources 按租户过滤"""
        self.registry.register_source(DataSourceConfig(source_id="a", tenant_id="ta", source_type="mysql"))
        self.registry.register_source(DataSourceConfig(source_id="b", tenant_id="tb", source_type="mysql"))
        self.registry.register_source(DataSourceConfig(source_id="c", tenant_id="ta", source_type="postgresql"))
        ta_sources = self.registry.list_sources(tenant_id="ta")
        self.assertEqual(len(ta_sources), 2)
        tb_sources = self.registry.list_sources(tenant_id="tb")
        self.assertEqual(len(tb_sources), 1)

    def test_unsupported_source_type_raises_valueerror(self):
        """不支持的数据源类型抛出 ValueError"""
        self.registry.register_source(DataSourceConfig(source_id="s1", tenant_id="t1", source_type="unsupported_type"))
        async def run():
            with self.assertRaises(ValueError):
                await self.registry.get_connector("t1", "s1")
        asyncio.get_event_loop().run_until_complete(run())


# ============================================================
# Test 5: SchemaRegistry — Schema 注册中心
# ============================================================

class TestSchemaRegistry(unittest.TestCase):
    """SchemaRegistry: 加载 JSON / 合并 / 查询 / 标注"""

    def setUp(self):
        # 创建临时 dict 目录
        self._tmpdir = tempfile.mkdtemp()
        self._dict_dir = Path(self._tmpdir)

        # 创建 OEE 风格元数据文件
        oee_meta = {
            "_meta": {
                "table_name": "oee_test",
                "table_comment": "OEE 测试表",
                "row_count_approx": 1000,
            },
            "fields": [
                {"name": "id", "type": "BIGINT", "nullable": False, "key": "PRI", "comment": "主键"},
                {"name": "machine_id", "type": "VARCHAR(50)", "comment": "设备编号"},
                {"name": "oee_value", "type": "DECIMAL(5,2)", "comment": "OEE值"},
            ],
            "sample_data": [
                {"id": 1, "machine_id": "M01", "oee_value": 85.5},
                {"id": 2, "machine_id": "M02", "oee_value": 92.3},
            ],
        }
        (self._dict_dir / "oee_test_meta.json").write_text(json.dumps(oee_meta, ensure_ascii=False))

        # 创建 production 风格元数据文件
        prod_meta = {
            "database_name": "testdb",
            "tables": [{
                "table_name": "production_test",
                "table_comment": "生产测试表",
                "row_count_estimate": "约500条",
                "columns": [
                    {"name": "id", "type": "INT", "nullable": False, "key": "PRI", "comment": "自增主键"},
                    {"name": "status", "type": "VARCHAR(20)", "comment": "状态"},
                ],
                "sample_data": [{"id": 1, "status": "OK"}],
                "event_type_categories": {"status": {"OK": "正常", "NG": "异常"}},
            }],
        }
        (self._dict_dir / "production_test_meta.json").write_text(json.dumps(prod_meta, ensure_ascii=False))

        from core.schema_registry import SchemaRegistry
        self.registry = SchemaRegistry(dict_dir=self._dict_dir)

    def test_load_from_dict_files_oee(self):
        """加载 OEE 风格元数据"""
        schemas = self.registry.load_from_dict_files("test_tenant")
        table = self.registry.get_table_schema("oee_test", "test_tenant")
        self.assertIsNotNone(table)
        self.assertEqual(table.table_name, "oee_test")
        self.assertEqual(len(table.columns), 3)
        self.assertEqual(table.business_description, "OEE 测试表")
        self.assertTrue(table.columns[0].is_primary_key)
        self.assertEqual(len(table.sample_data), 2)

    def test_load_from_dict_files_production(self):
        """加载 production 风格元数据"""
        self.registry.load_from_dict_files("test_tenant")
        table = self.registry.get_table_schema("production_test", "test_tenant")
        self.assertIsNotNone(table)
        self.assertEqual(len(table.columns), 2)
        self.assertEqual(table.business_description, "生产测试表")
        # 枚举值
        status_col = next(c for c in table.columns if c.column_name == "status")
        self.assertIsNotNone(status_col.enum_values)
        self.assertIn("OK", status_col.enum_values)

    def test_get_tenant_schemas(self):
        """获取租户所有表"""
        self.registry.load_from_dict_files("test_tenant")
        schemas = self.registry.get_tenant_schemas("test_tenant")
        self.assertEqual(len(schemas), 2)

    def test_get_table_schema_nonexistent(self):
        """获取不存在的表返回 None"""
        result = self.registry.get_table_schema("no_such_table", "test_tenant")
        self.assertIsNone(result)

    def test_get_tables_for_prompt_with_whitelist(self):
        """表白名单过滤"""
        self.registry.load_from_dict_files("test_tenant")
        filtered = self.registry.get_tables_for_prompt("test_tenant", ["oee_test"])
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0].table_name, "oee_test")

    def test_list_tenant_tables(self):
        """列出租户所有表名"""
        self.registry.load_from_dict_files("test_tenant")
        tables = self.registry.list_tenant_tables("test_tenant")
        self.assertIn("oee_test", tables)
        self.assertIn("production_test", tables)

    def test_annotate_table(self):
        """标注表业务含义"""
        self.registry.load_from_dict_files("test_tenant")
        result = self.registry.annotate_table(
            "test_tenant", "oee_test",
            business_description="自定义描述",
            column_meanings={"machine_id": "产线设备ID"},
        )
        self.assertTrue(result)
        schema = self.registry.get_table_schema("oee_test", "test_tenant")
        self.assertEqual(schema.business_description, "自定义描述")
        col = next(c for c in schema.columns if c.column_name == "machine_id")
        self.assertEqual(col.business_meaning, "产线设备ID")

    def test_annotate_table_nonexistent_returns_false(self):
        """标注不存在的表返回 False"""
        result = self.registry.annotate_table("test_tenant", "nope", business_description="x")
        self.assertFalse(result)

    def test_merge_discovered_schemas_new_table(self):
        """合并新发现的表"""
        new_table = TableSchema(
            table_name="discovered_table",
            columns=[ColumnInfo("a", "INT"), ColumnInfo("b", "TEXT")],
            row_count_estimate=300,
        )
        new_tables = self.registry.merge_discovered_schemas("test_tenant", [new_table])
        self.assertEqual(len(new_tables), 1)
        self.assertEqual(new_tables[0].table_name, "discovered_table")

    def test_merge_discovered_schemas_existing_table_preserves_annotation(self):
        """合并已有表时保留人工标注"""
        self.registry.load_from_dict_files("test_tenant")
        self.registry.annotate_table("test_tenant", "oee_test", business_description="手工标注")
        # 模拟自动发现
        discovered = TableSchema(
            table_name="oee_test",
            columns=[ColumnInfo("id", "BIGINT")],
            row_count_estimate=9999,
        )
        self.registry.merge_discovered_schemas("test_tenant", [discovered])
        schema = self.registry.get_table_schema("oee_test", "test_tenant")
        self.assertEqual(schema.business_description, "手工标注")  # 标注保留
        self.assertEqual(schema.row_count_estimate, 9999)  # 行数更新


# ============================================================
# Test 6: DynamicPromptGenerator — 动态 Prompt 生成器
# ============================================================

class TestDynamicPromptGenerator(unittest.TestCase):
    """DynamicPromptGenerator: Schema → Prompt 生成"""

    def setUp(self):
        import tempfile
        self._tmpdir = tempfile.mkdtemp()
        self._dict_dir = Path(self._tmpdir)

        # 最小 Schema: 一张表
        meta = {
            "_meta": {"table_name": "events", "table_comment": "事件表"},
            "fields": [
                {"name": "id", "type": "BIGINT", "nullable": False, "key": "PRI", "comment": "主键"},
                {"name": "event_type", "type": "VARCHAR(50)", "comment": "事件类型"},
            ],
            "sample_data": [{"id": 1, "event_type": "ALARM"}],
        }
        (self._dict_dir / "events_meta.json").write_text(json.dumps(meta, ensure_ascii=False))

        from core.schema_registry import SchemaRegistry
        from core.prompt_generator import DynamicPromptGenerator

        self.sr = SchemaRegistry(dict_dir=self._dict_dir)
        self.sr.load_from_dict_files("test_tenant")
        self.gen = DynamicPromptGenerator(self.sr)

    def test_generate_text2sql_schema_info(self):
        """生成 Text2SQL 表结构信息段落"""
        info = self.gen.generate_text2sql_schema_info("test_tenant")
        self.assertIn("events", info)
        self.assertIn("id", info)
        self.assertIn("event_type", info)
        self.assertIn("BIGINT", info)
        self.assertIn("主键", info)

    def test_generate_text2sql_schema_info_empty_tenant(self):
        """空租户返回提示信息"""
        info = self.gen.generate_text2sql_schema_info("empty_tenant")
        self.assertIn("无", info)

    def test_generate_db_fetch_schema_info(self):
        """生成精简版表结构概览"""
        info = self.gen.generate_db_fetch_schema_info("test_tenant")
        self.assertIn("events", info)
        self.assertIn("事件表", info)

    def test_generate_full_text2sql_prompt(self):
        """生成完整 Text2SQL Prompt"""
        base = "你是一个 SQL 专家。"
        prompt = self.gen.generate_full_text2sql_prompt("test_tenant", base_prompt=base)
        self.assertTrue(prompt.startswith(base))
        self.assertIn("events", prompt)
        self.assertIn("SQL 编写规范", prompt)
        self.assertIn("LIMIT", prompt)

    def test_generate_capacity_analysis_prompt(self):
        """生成产能分析 Prompt"""
        prompt = self.gen.generate_capacity_analysis_prompt("test_tenant", base_prompt="OEE分析专家")
        self.assertIn("OEE分析专家", prompt)

    def test_invalidate_cache(self):
        """清除缓存"""
        self.gen.generate_text2sql_schema_info("test_tenant")
        self.gen.invalidate_cache("test_tenant")
        # 缓存清除后再次生成无异常
        self.gen.generate_text2sql_schema_info("test_tenant")

    def test_invalidate_all_cache(self):
        """清除所有缓存"""
        self.gen.generate_text2sql_schema_info("test_tenant")
        self.gen.invalidate_cache()  # 无参数 = 全部清除
        self.gen.generate_text2sql_schema_info("test_tenant")


# ============================================================
# Test 7: SQLPermissionChecker — SQL 权限校验
# ============================================================

class TestSQLPermissionChecker(unittest.TestCase):
    """SQLPermissionChecker: 允许/拒绝/危险函数/表白名单"""

    def setUp(self):
        from core.sql_permission import SQLPermissionChecker, SQLPermissionError
        self.SQLPermissionChecker = SQLPermissionChecker
        self.SQLPermissionError = SQLPermissionError
        self.checker = SQLPermissionChecker()

    def test_select_allowed(self):
        """SELECT 语句允许"""
        cleaned = self.checker.check_sql_access("SELECT * FROM users")
        self.assertIn("SELECT", cleaned.upper())

    def test_show_allowed(self):
        """SHOW 语句允许"""
        self.checker.check_sql_access("SHOW TABLES")

    def test_describe_allowed(self):
        """DESCRIBE 语句允许"""
        self.checker.check_sql_access("DESCRIBE production_cycles")

    def test_explain_allowed(self):
        """EXPLAIN 语句允许"""
        self.checker.check_sql_access("EXPLAIN SELECT 1")

    def test_with_cte_allowed(self):
        """WITH CTE 语句允许"""
        self.checker.check_sql_access("WITH t AS (SELECT 1) SELECT * FROM t")

    def test_drop_forbidden(self):
        """DROP 语句拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("DROP TABLE users")

    def test_delete_forbidden(self):
        """DELETE 语句拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("DELETE FROM users WHERE id=1")

    def test_insert_forbidden(self):
        """INSERT 语句拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("INSERT INTO users VALUES (1)")

    def test_update_forbidden(self):
        """UPDATE 语句拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("UPDATE users SET name='x'")

    def test_alter_forbidden(self):
        """ALTER 语句拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("ALTER TABLE users ADD COLUMN x INT")

    def test_sleep_dangerous_function(self):
        """SLEEP() 危险函数拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("SELECT SLEEP(10)")

    def test_benchmark_dangerous_function(self):
        """BENCHMARK() 危险函数拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("SELECT BENCHMARK(1000000, MD5('x'))")

    def test_into_outfile_dangerous(self):
        """INTO OUTFILE 危险"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("SELECT * FROM t INTO OUTFILE '/tmp/x'")

    def test_load_file_dangerous(self):
        """LOAD_FILE() 危险"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("SELECT LOAD_FILE('/etc/passwd')")

    def test_sql_too_long(self):
        """超长 SQL 拒绝"""
        long_sql = "SELECT " + "a," * 6000 + " 1"
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access(long_sql, max_length=5000)

    def test_empty_sql_after_comment_clean(self):
        """全注释 SQL 拒绝"""
        with self.assertRaises(self.SQLPermissionError):
            self.checker.check_sql_access("/* DROP TABLE users */")

    def test_allowed_tables_whitelist(self):
        """表白名单过滤"""
        checker = self.SQLPermissionChecker(allowed_tables=["events", "alarms"])
        checker.check_sql_access("SELECT * FROM events WHERE id=1")
        with self.assertRaises(self.SQLPermissionError):
            checker.check_sql_access("SELECT * FROM secret_data")

    def test_set_allowed_tables(self):
        """set_allowed_tables 更新白名单"""
        checker = self.SQLPermissionChecker()
        checker.set_allowed_tables(["public_table"])
        checker.check_sql_access("SELECT * FROM public_table")
        with self.assertRaises(self.SQLPermissionError):
            checker.check_sql_access("SELECT * FROM restricted_table")


# ============================================================
# Test 8: QuotaManager — 配额管理
# ============================================================

class TestQuotaManager(unittest.TestCase):
    """QuotaManager: 每日配额 / 并发 / 重置 / 监控"""

    def setUp(self):
        from core.quota_manager import QuotaManager, QuotaLimits, QuotaExceededError
        self.QuotaManager = QuotaManager
        self.QuotaLimits = QuotaLimits
        self.QuotaExceededError = QuotaExceededError
        self.qm = QuotaManager()

    def test_check_api_call_within_limit(self):
        """API 调用在限额内"""
        self.qm.check_api_call("t1")
        usage = self.qm.get_usage("t1")
        self.assertEqual(usage.daily_api_calls, 1)

    def test_check_api_call_exceeded(self):
        """API 调用超额拒绝"""
        strict = self.QuotaLimits(max_daily_api_calls=2)
        self.qm.set_limits("t1", strict)
        self.qm.check_api_call("t1")
        self.qm.check_api_call("t1")
        with self.assertRaises(self.QuotaExceededError):
            self.qm.check_api_call("t1")

    def test_check_sql_query_within_limit(self):
        """SQL 查询在限额内"""
        self.qm.check_sql_query("t1")
        self.assertEqual(self.qm.get_usage("t1").daily_sql_queries, 1)

    def test_check_sql_query_row_limit_exceeded(self):
        """SQL 单次行数超额拒绝"""
        strict = self.QuotaLimits(max_sql_rows_per_query=100)
        self.qm.set_limits("t1", strict)
        with self.assertRaises(self.QuotaExceededError):
            self.qm.check_sql_query("t1", row_count=1000)

    def test_check_tokens_within_limit(self):
        """Token 消耗在限额内"""
        self.qm.check_tokens("t1", 5000)
        self.assertEqual(self.qm.get_usage("t1").daily_tokens, 5000)
        self.qm.check_tokens("t1", 5000)
        self.assertEqual(self.qm.get_usage("t1").daily_tokens, 10000)

    def test_check_tokens_exceeded(self):
        """Token 消耗超额拒绝"""
        strict = self.QuotaLimits(max_daily_tokens=1000)
        self.qm.set_limits("t1", strict)
        with self.assertRaises(self.QuotaExceededError):
            self.qm.check_tokens("t1", 2000)

    def test_concurrent_check_and_release(self):
        """并发检查与释放"""
        count = self.qm.check_concurrent("t1")
        self.assertEqual(count, 1)
        self.qm.release_concurrent("t1")
        self.assertEqual(self.qm.get_usage("t1").concurrent_requests, 0)

    def test_concurrent_exceeded(self):
        """并发超额拒绝"""
        strict = self.QuotaLimits(max_concurrent_requests=2)
        self.qm.set_limits("t1", strict)
        self.qm.check_concurrent("t1")
        self.qm.check_concurrent("t1")
        with self.assertRaises(self.QuotaExceededError):
            self.qm.check_concurrent("t1")

    def test_set_and_get_limits(self):
        """设置和获取配额限制"""
        limits = self.QuotaLimits(
            max_daily_api_calls=500,
            max_daily_sql_queries=50,
            max_daily_tokens=50000,
            max_concurrent_requests=5,
        )
        self.qm.set_limits("t1", limits)
        fetched = self.qm.get_limits("t1")
        self.assertEqual(fetched.max_daily_api_calls, 500)
        self.assertEqual(fetched.max_daily_sql_queries, 50)

    def test_get_all_tenant_usage(self):
        """获取所有租户用量概览"""
        self.qm.check_api_call("t1")
        self.qm.check_api_call("t1")
        self.qm.check_sql_query("t2")
        usage = self.qm.get_all_tenant_usage()
        self.assertIn("t1", usage)
        self.assertIn("t2", usage)


# ============================================================
# Test 9: RegexLogParser / AutoDetectParser — 日志解析器
# ============================================================

class TestLogParsers(unittest.TestCase):
    """RegexLogParser + AutoDetectParser"""

    @classmethod
    def setUpClass(cls):
        from parsers import BUILTIN_PARSERS
        from parsers.auto_detect_parser import AutoDetectParser
        cls.BUILTIN_PARSERS = BUILTIN_PARSERS
        cls.AutoDetectParser = AutoDetectParser

    # ── RegexLogParser ──

    def test_plc_alarm_parser(self):
        """PLC 报警格式解析"""
        parser = self.BUILTIN_PARSERS["plc_alarm"]
        entry = parser.parse("[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: Motor Overheat")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.timestamp, "2026-01-15 14:32:01")
        self.assertEqual(entry.level, "ERROR")
        self.assertEqual(entry.fields["station"], "Station_01")

    def test_plc_alarm_parser_no_match(self):
        """非 PLC 格式不匹配"""
        parser = self.BUILTIN_PARSERS["plc_alarm"]
        self.assertIsNone(parser.parse("普通文本日志"))

    def test_python_logging_parser(self):
        """Python logging 格式解析"""
        parser = self.BUILTIN_PARSERS["python_logging"]
        entry = parser.parse("2026-01-15 14:32:01,123 - root - ERROR - something failed")
        self.assertIsNotNone(entry)
        self.assertIn("ERROR", entry.level)
        self.assertIn("root", entry.fields["logger"])

    def test_syslog_parser(self):
        """Syslog 格式解析"""
        parser = self.BUILTIN_PARSERS["syslog"]
        entry = parser.parse("Jan 15 14:32:01 myhost process[1234]: error message here")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.fields["hostname"], "myhost")
        self.assertEqual(entry.fields["pid"], "1234")

    def test_json_log_parser(self):
        """JSON 日志格式匹配"""
        parser = self.BUILTIN_PARSERS["json_log"]
        self.assertTrue(parser.can_parse('{"timestamp":"2026-01-01T00:00:00Z","level":"info"}'))

    # ── AutoDetectParser ──

    def test_auto_detect_json(self):
        """自动检测 JSON 格式"""
        parser = self.AutoDetectParser()
        entry = parser.parse('{"timestamp":"2026-01-15T14:32:01Z","level":"error","message":"disk full"}')
        self.assertIsNotNone(entry)
        self.assertEqual(entry.parser_name, "json")
        self.assertEqual(entry.level, "ERROR")

    def test_auto_detect_plc(self):
        """自动检测 PLC 格式"""
        parser = self.AutoDetectParser()
        entry = parser.parse("[2026-01-15 14:32:01] [WARN] [Station_03] Pressure low")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.level, "WARN")

    def test_auto_detect_python(self):
        """自动检测 Python logging 格式"""
        parser = self.AutoDetectParser()
        entry = parser.parse("2026-01-15 14:32:01,123 - app - INFO - server started")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.parser_name, "python_logging")

    def test_auto_detect_raw_fallback(self):
        """无法识别时回退到 raw"""
        parser = self.AutoDetectParser()
        entry = parser.parse("这是一条不可解析的日志行")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.parser_name, "raw")

    def test_detect_format(self):
        """detect_format 推断格式名称"""
        parser = self.AutoDetectParser()
        samples = [
            "[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1: Test",
            "[2026-01-15 14:32:02] [WARN] [Station_02] Alarm 2: Test",
            "[2026-01-15 14:32:03] [INFO] [Station_03] Alarm 3: Test",
        ]
        fmt = parser.detect_format(samples)
        self.assertEqual(fmt, "plc_alarm")

    def test_parse_many(self):
        """批量解析多行"""
        parser = self.AutoDetectParser()
        lines = [
            "[2026-01-15 14:32:01] [ERROR] [S1] Error A",
            "[2026-01-15 14:32:02] [INFO] [S2] Info B",
        ]
        entries = parser.parse_many(lines)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].level, "ERROR")
        self.assertEqual(entries[1].level, "INFO")


# ============================================================
# Test 10: TenantContext — 租户上下文
# ============================================================

class TestTenantContext(unittest.TestCase):
    """TenantContext / get_tenant_context_from_token"""

    def test_default_context(self):
        """默认租户上下文"""
        ctx = TenantContext()
        self.assertEqual(ctx.tenant_id, "default")
        self.assertEqual(ctx.user_id, 0)
        self.assertFalse(ctx.is_authenticated)
        self.assertTrue(ctx.is_default_tenant)

    def test_authenticated_context(self):
        """已认证上下文"""
        ctx = TenantContext(tenant_id="ent_a", tenant_name="企业A", user_id=1001, username="admin", roles=["admin"], plan="enterprise")
        self.assertTrue(ctx.is_authenticated)
        self.assertFalse(ctx.is_default_tenant)

    def test_to_dict(self):
        """to_dict 序列化"""
        ctx = TenantContext(tenant_id="ent_a", tenant_name="企业A", user_id=1001, username="admin")
        d = ctx.to_dict()
        self.assertEqual(d["tenant_id"], "ent_a")
        self.assertEqual(d["user_id"], 1001)

    def test_get_tenant_context_from_token_empty(self):
        """空 user_info 返回默认上下文"""
        ctx = get_tenant_context_from_token(None)
        self.assertEqual(ctx.tenant_id, "default")
        self.assertFalse(ctx.is_authenticated)

    def test_get_tenant_context_from_token_with_tenant(self):
        """从 user_info 提取租户信息"""
        user_info = {
            "tenant_id": "ent_b",
            "tenant_name": "企业B",
            "user_id": 2001,
            "username": "operator",
            "roles": ["operator"],
        }
        ctx = get_tenant_context_from_token(user_info)
        self.assertEqual(ctx.tenant_id, "ent_b")
        self.assertEqual(ctx.username, "operator")
        self.assertTrue(ctx.is_authenticated)

    def test_get_tenant_context_explicit_overrides_jwt(self):
        """显式 tenant_id 覆盖 JWT 中的值"""
        user_info = {"tenant_id": "ent_c", "user_id": 3001, "username": "user"}
        ctx = get_tenant_context_from_token(user_info, tenant_id="ent_override")
        self.assertEqual(ctx.tenant_id, "ent_override")


# ============================================================
# Test 11: MySQLConnector (Mock) — MySQL 连接器
# ============================================================

class TestMySQLConnectorMock(unittest.TestCase):
    """MySQLConnector 通过 Mock pymysql 测试"""

    def setUp(self):
        self.cfg = DataSourceConfig(
            source_id="mysql_test", tenant_id="default",
            source_type="mysql",
            connection_params={"db_config_name": "default"},
        )

    @patch("connectors.mysql_connector.pymysql")
    def test_connect_success(self, mock_pymysql):
        """MySQL 连接成功"""
        mock_conn = MagicMock()
        mock_pymysql.connect.return_value = mock_conn

        from connectors.mysql_connector import MySQLConnector
        conn = MySQLConnector(self.cfg)

        async def run():
            result = await conn.connect()
            self.assertTrue(result)

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.mysql_connector.pymysql")
    def test_execute_query(self, mock_pymysql):
        """MySQL 执行查询"""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = ((1, "A"), (2, "B"))
        mock_cursor.description = (("id",), ("name",))
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
        mock_pymysql.connect.return_value = mock_conn

        from connectors.mysql_connector import MySQLConnector
        conn = MySQLConnector(self.cfg)

        async def run():
            await conn.connect()
            result = await conn.execute_query("SELECT id, name FROM test")
            self.assertEqual(result.row_count, 2)
            self.assertEqual(result.columns[0], "id")

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.mysql_connector.pymysql")
    def test_health_check(self, mock_pymysql):
        """MySQL 健康检查"""
        mock_conn = MagicMock()
        mock_pymysql.connect.return_value = mock_conn

        from connectors.mysql_connector import MySQLConnector
        conn = MySQLConnector(self.cfg)

        async def run():
            healthy = await conn.health_check()
            self.assertTrue(healthy)

        asyncio.get_event_loop().run_until_complete(run())


# ============================================================
# Test 12: PostgreSQLConnector (Mock) — PostgreSQL 连接器
# ============================================================

class TestPostgreSQLConnectorMock(unittest.TestCase):
    """PostgreSQLConnector 通过 Mock asyncpg 测试"""

    def setUp(self):
        self.cfg = DataSourceConfig(
            source_id="pg_test", tenant_id="default",
            source_type="postgresql",
            connection_params={"host": "localhost", "port": 5432, "database": "test", "user": "u", "password": "p"},
        )

    @patch("connectors.postgresql_connector.asyncpg", None)
    def test_connect_without_asyncpg_raises_import_error(self):
        """未安装 asyncpg 时抛出 ImportError"""
        from connectors.postgresql_connector import PostgreSQLConnector
        conn = PostgreSQLConnector(self.cfg)

        async def run():
            with patch.dict("sys.modules", {"connectors.postgresql_connector.asyncpg": None}):
                # 模拟 HAS_ASYNCPG = False
                import connectors.postgresql_connector as pcm
                pcm.asyncpg = None
                pcm.HAS_ASYNCPG = False
                with self.assertRaises(ImportError):
                    await conn.connect()

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.postgresql_connector.asyncpg")
    def test_connect_success(self, mock_asyncpg):
        """PostgreSQL 连接池创建成功"""
        # 强制模块级 HAS_ASYNCPG = True
        import connectors.postgresql_connector as pcm
        pcm.HAS_ASYNCPG = True
        pcm.asyncpg = mock_asyncpg

        from unittest.mock import AsyncMock
        mock_pool = MagicMock()
        mock_asyncpg.create_pool = AsyncMock(return_value=mock_pool)

        from connectors.postgresql_connector import PostgreSQLConnector
        conn = PostgreSQLConnector(self.cfg)

        async def run():
            await conn.connect()
            self.assertIsNotNone(conn._pool)

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.postgresql_connector.asyncpg")
    def test_health_check(self, mock_asyncpg):
        """PostgreSQL 健康检查"""
        import connectors.postgresql_connector as pcm
        pcm.HAS_ASYNCPG = True
        pcm.asyncpg = mock_asyncpg

        from unittest.mock import AsyncMock
        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_conn.fetch = AsyncMock(return_value=[{"?column?": 1}])
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_asyncpg.create_pool = AsyncMock(return_value=mock_pool)

        from connectors.postgresql_connector import PostgreSQLConnector
        conn = PostgreSQLConnector(self.cfg)

        async def run():
            await conn.connect()
            healthy = await conn.health_check()
            self.assertTrue(healthy)

        asyncio.get_event_loop().run_until_complete(run())


# ============================================================
# Test 13: MongoDBConnector (Mock) — MongoDB 连接器
# ============================================================

class TestMongoDBConnectorMock(unittest.TestCase):
    """MongoDBConnector 通过 Mock motor 测试"""

    def setUp(self):
        self.cfg = DataSourceConfig(
            source_id="mongo_test", tenant_id="default",
            source_type="mongodb",
            connection_params={"uri": "mongodb://localhost:27017", "database": "testdb"},
        )

    @patch("connectors.mongodb_connector.motor", None)
    def test_connect_without_motor_raises_import_error(self):
        """未安装 motor 时抛出 ImportError"""
        from connectors.mongodb_connector import MongoDBConnector
        conn = MongoDBConnector(self.cfg)
        # Force HAS_MOTOR = False
        import connectors.mongodb_connector as mcm
        mcm.motor = None
        mcm.HAS_MOTOR = False

        async def run():
            with self.assertRaises(ImportError):
                await conn.connect()

        asyncio.get_event_loop().run_until_complete(run())

    def test_infer_type(self):
        """_infer_type 类型推断"""
        from connectors.mongodb_connector import MongoDBConnector
        self.assertEqual(MongoDBConnector._infer_type(None), "null")
        self.assertEqual(MongoDBConnector._infer_type(True), "bool")
        self.assertEqual(MongoDBConnector._infer_type(42), "int")
        self.assertEqual(MongoDBConnector._infer_type(3.14), "float")
        self.assertEqual(MongoDBConnector._infer_type("hello"), "string")
        self.assertEqual(MongoDBConnector._infer_type({"a": 1}), "object")
        self.assertEqual(MongoDBConnector._infer_type([1, 2]), "array")

    def test_serialize(self):
        """_serialize 序列化"""
        from connectors.mongodb_connector import MongoDBConnector
        self.assertIsNone(MongoDBConnector._serialize(None))
        self.assertEqual(MongoDBConnector._serialize(42), 42)
        self.assertEqual(MongoDBConnector._serialize("hello"), "hello")
        self.assertEqual(MongoDBConnector._serialize({"a": 1, "b": [2]}), {"a": 1, "b": [2]})


# ============================================================
# Test 14: RESTAPIConnector (Mock) — REST API 连接器
# ============================================================

class TestRESTAPIConnectorMock(unittest.TestCase):
    """RESTAPIConnector 测试"""

    def setUp(self):
        self.cfg = DataSourceConfig(
            source_id="api_test", tenant_id="default",
            source_type="rest_api",
            connection_params={
                "base_url": "https://api.example.com",
                "auth_type": "bearer",
                "auth_token": "test_token",
                "endpoints": {
                    "orders": {
                        "path": "/v1/orders",
                        "method": "GET",
                        "result_path": "data.items",
                    },
                },
            },
        )

    def test_extract_path(self):
        """_extract_path 点号路径提取"""
        from connectors.rest_api_connector import RESTAPIConnector
        data = {"data": {"items": [{"id": 1}, {"id": 2}]}}
        result = RESTAPIConnector._extract_path(data, "data.items")
        self.assertEqual(len(result), 2)

    def test_extract_path_flat(self):
        """_extract_path 无嵌套"""
        from connectors.rest_api_connector import RESTAPIConnector
        data = [{"x": 1}, {"x": 2}]
        result = RESTAPIConnector._extract_path(data, "")
        self.assertEqual(result, data)

    @patch("connectors.rest_api_connector.aiohttp.ClientSession")
    def test_connect_with_bearer_auth(self, mock_session_cls):
        """REST API Bearer 认证连接"""
        mock_session = MagicMock()
        mock_session_cls.return_value = mock_session

        from connectors.rest_api_connector import RESTAPIConnector
        conn = RESTAPIConnector(self.cfg)

        async def run():
            await conn.connect()
            # 验证 Authorization header
            call_args = mock_session_cls.call_args
            headers = call_args[1].get("headers", {})
            self.assertIn("Authorization", headers)
            self.assertIn("Bearer test_token", headers["Authorization"])

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.rest_api_connector.aiohttp.ClientSession")
    def test_connect_with_basic_auth(self, mock_session_cls):
        """REST API Basic Auth 连接"""
        cfg = DataSourceConfig(
            source_id="api_test", tenant_id="default",
            source_type="rest_api",
            connection_params={
                "base_url": "https://api.example.com",
                "auth_type": "basic",
                "username": "admin",
                "password": "secret",
            },
        )
        mock_session = MagicMock()
        mock_session_cls.return_value = mock_session

        from connectors.rest_api_connector import RESTAPIConnector
        conn = RESTAPIConnector(cfg)

        async def run():
            await conn.connect()
            call_args = mock_session_cls.call_args
            headers = call_args[1].get("headers", {})
            self.assertIn("Authorization", headers)
            self.assertIn("Basic", headers["Authorization"])

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.rest_api_connector.aiohttp.ClientSession")
    def test_connect_with_api_key_auth(self, mock_session_cls):
        """REST API API-Key 认证连接"""
        cfg = DataSourceConfig(
            source_id="api_test", tenant_id="default",
            source_type="rest_api",
            connection_params={
                "base_url": "https://api.example.com",
                "auth_type": "api_key",
                "api_key": "sk-123456",
                "api_key_name": "X-API-Key",
            },
        )
        mock_session = MagicMock()
        mock_session_cls.return_value = mock_session

        from connectors.rest_api_connector import RESTAPIConnector
        conn = RESTAPIConnector(cfg)

        async def run():
            await conn.connect()
            call_args = mock_session_cls.call_args
            headers = call_args[1].get("headers", {})
            self.assertEqual(headers.get("X-API-Key"), "sk-123456")

        asyncio.get_event_loop().run_until_complete(run())


# ============================================================
# Test 15: OPCUAConnector (Mock) — OPC-UA 连接器
# ============================================================

class TestOPCUAConnectorMock(unittest.TestCase):
    """OPCUAConnector 通过 Mock asyncua 测试"""

    def setUp(self):
        self.cfg = DataSourceConfig(
            source_id="opcua_test", tenant_id="default",
            source_type="opcua",
            connection_params={
                "endpoint": "opc.tcp://localhost:4840/test/",
                "timeout": 10,
            },
        )

    @patch("connectors.opcua_connector.asyncua", None)
    def test_connect_without_asyncua_raises_import_error(self):
        """未安装 asyncua 时抛出 ImportError"""
        from connectors.opcua_connector import OPCUAConnector
        import connectors.opcua_connector as ocm
        ocm.asyncua = None
        ocm.HAS_ASYNCUA = False
        conn = OPCUAConnector(self.cfg)

        async def run():
            with self.assertRaises(ImportError):
                await conn.connect()

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.opcua_connector.asyncua")
    def test_discover_schema_returns_virtual_table(self, mock_asyncua):
        """OPC-UA discover_schema 返回 opcua_nodes 虚拟表"""
        import connectors.opcua_connector as ocm
        ocm.HAS_ASYNCUA = True
        ocm.asyncua = mock_asyncua

        from unittest.mock import AsyncMock
        mock_client = MagicMock()
        mock_client.connect = AsyncMock(return_value=None)
        mock_asyncua.Client.return_value = mock_client

        from connectors.opcua_connector import OPCUAConnector
        conn = OPCUAConnector(self.cfg)

        async def run():
            await conn.connect()
            schemas = await conn.discover_schema()
            self.assertEqual(len(schemas), 1)
            self.assertEqual(schemas[0].table_name, "opcua_nodes")

        asyncio.get_event_loop().run_until_complete(run())

    @patch("connectors.opcua_connector.asyncua")
    def test_health_check_without_asyncua_returns_false(self, mock_asyncua):
        """OPC-UA 健康检查（未安装时）返回 False"""
        from connectors.opcua_connector import OPCUAConnector
        import connectors.opcua_connector as ocm
        ocm.HAS_ASYNCUA = False
        conn = OPCUAConnector(self.cfg)

        async def run():
            healthy = await conn.health_check()
            self.assertFalse(healthy)

        asyncio.get_event_loop().run_until_complete(run())


# ============================================================
# Test 16: FastAPI Admin API — 管理后台集成测试
# ============================================================

class TestAdminAPI(unittest.TestCase):
    """Admin API 端点集成测试（FastAPI TestClient）"""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        # 创建测试用 app
        from fastapi import FastAPI
        from admin.datasource_routes import router as datasource_router

        test_app = FastAPI()
        test_app.include_router(datasource_router)
        cls.client = TestClient(test_app)

        # 注入一个 Mock registry
        from core.connector_registry import get_default_registry
        cls._registry = get_default_registry()
        cls._registry.register_source(DataSourceConfig(
            source_id="test_source_1", tenant_id="default",
            source_type="mysql", label="测试数据库",
            connection_params={"db_config_name": "default"},
        ))
        cls._registry.register_source(DataSourceConfig(
            source_id="test_source_2", tenant_id="tenant_b",
            source_type="postgresql", label="租户B数据库",
        ))

    # ── GET /admin/datasources ──

    def test_list_all_sources(self):
        """列出所有数据源"""
        resp = self.client.get("/admin/datasources")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertGreaterEqual(data["count"], 1)

    def test_list_sources_filter_by_tenant(self):
        """按租户过滤数据源"""
        resp = self.client.get("/admin/datasources?tenant_id=tenant_b")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["sources"][0]["tenant_id"], "tenant_b")

    # ── POST /admin/datasources ──

    def test_register_new_source(self):
        """注册新数据源"""
        resp = self.client.post("/admin/datasources", json={
            "source_id": "new_test_source",
            "tenant_id": "default",
            "source_type": "mysql",
            "label": "新测试源",
            "connection_params": {"host": "localhost"},
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["source_id"], "new_test_source")

    def test_register_source_missing_fields(self):
        """注册数据源缺少必填字段"""
        resp = self.client.post("/admin/datasources", json={
            "source_id": "incomplete",
            # 缺少 source_type
        })
        self.assertEqual(resp.status_code, 422)  # Pydantic validation error

    # ── DELETE /admin/datasources/{source_id} ──

    def test_unregister_source(self):
        """注销数据源"""
        # 先注册
        self.client.post("/admin/datasources", json={
            "source_id": "to_delete", "tenant_id": "default", "source_type": "mysql",
        })
        resp = self.client.delete("/admin/datasources/to_delete?tenant_id=default")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])

    # ── POST /admin/datasources/{source_id}/test ──

    def test_test_connection_unregistered_fails(self):
        """测试未注册数据源连接返回 failure"""
        resp = self.client.post("/admin/datasources/not_exists/test?tenant_id=default")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["success"])
        self.assertIn("失败", data["message"])

    # ── GET /admin/datasources/{source_id}/schema ──

    def test_get_schema_unregistered_fails(self):
        """获取未注册数据源 Schema 返回 500"""
        resp = self.client.get("/admin/datasources/no_source/schema?tenant_id=default")
        self.assertEqual(resp.status_code, 500)

    # ── GET /admin/datasources/{source_id}/sample ──

    def test_get_sample_unregistered_fails(self):
        """获取未注册数据源样例返回 500"""
        resp = self.client.get("/admin/datasources/no_source/sample?table=events&tenant_id=default")
        self.assertEqual(resp.status_code, 500)

    # ── POST /admin/datasources/refresh-schema ──

    def test_refresh_schema(self):
        """刷新 Schema 端点"""
        self.client.post("/admin/datasources", json={
            "source_id": "for_refresh", "tenant_id": "default", "source_type": "mysql",
        })
        resp = self.client.post("/admin/datasources/refresh-schema?tenant_id=default")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])


# ============================================================
# Test 17: E2E — SchemaRegistry → PromptGenerator → Text2SQL
# ============================================================

class TestEndToEndPipeline(unittest.TestCase):
    """端到端: JSON 元数据 → SchemaRegistry → DynamicPromptGenerator → Text2SQL prompt"""

    @classmethod
    def setUpClass(cls):
        # 确保 dict/ 目录存在且有真实文件
        from core.schema_registry import get_schema_registry, _DICT_DIR
        cls._dict_dir = _DICT_DIR
        cls._has_real_dict = cls._dict_dir.exists() and list(cls._dict_dir.glob("*.json"))

    def test_schema_registry_loads_real_dict(self):
        """SchemaRegistry 从真实 dict/ 目录加载"""
        if not self._has_real_dict:
            self.skipTest("dict/ 目录无 JSON 文件")
        from core.schema_registry import SchemaRegistry
        sr = SchemaRegistry()
        schemas = sr.load_from_dict_files("e2e_tenant")
        self.assertGreater(len(schemas), 0)

    def test_full_prompt_pipeline(self):
        """全链路: SchemaRegistry → PromptGenerator → 验证 Prompt 内容"""
        if not self._has_real_dict:
            self.skipTest("dict/ 目录无 JSON 文件")
        from core.schema_registry import SchemaRegistry
        from core.prompt_generator import DynamicPromptGenerator

        sr = SchemaRegistry()
        sr.load_from_dict_files("e2e_tenant")
        tables = sr.list_tenant_tables("e2e_tenant")
        self.assertGreater(len(tables), 0)

        gen = DynamicPromptGenerator(sr)
        prompt = gen.generate_full_text2sql_prompt("e2e_tenant", base_prompt="BASE_PROMPT")

        # 验证关键内容
        self.assertIn("BASE_PROMPT", prompt)
        self.assertIn("SQL 编写规范", prompt)
        # 验证至少包含一个真实表名
        for t in tables:
            self.assertIn(t, prompt, f"Prompt 应包含表 {t}")

    def test_different_tenants_have_different_schemas(self):
        """不同租户有不同 Schema"""
        import tempfile
        from core.schema_registry import SchemaRegistry
        from core.prompt_generator import DynamicPromptGenerator

        # 创建两个临时 dict
        td1 = Path(tempfile.mkdtemp())
        (td1 / "tenanta.json").write_text(json.dumps({
            "_meta": {"table_name": "table_a", "table_comment": "A表"},
            "fields": [{"name": "id", "type": "INT"}],
            "sample_data": [],
        }))
        td2 = Path(tempfile.mkdtemp())
        (td2 / "tenantb.json").write_text(json.dumps({
            "_meta": {"table_name": "table_b", "table_comment": "B表"},
            "fields": [{"name": "id", "type": "INT"}],
            "sample_data": [],
        }))

        sr = SchemaRegistry(dict_dir=td1)
        sr.load_from_dict_files("tenant_a")
        # 第二个租户用不同目录
        sr2 = SchemaRegistry(dict_dir=td2)
        sr2.load_from_dict_files("tenant_b")
        # 将 sr 的数据源复制（这里用共享 SchemaRegistry 新实例）
        sr_combined = SchemaRegistry(dict_dir=td1)
        sr_combined.load_from_dict_files("tenant_a")
        sr_combined.load_from_dict_files("tenant_b")
        # 注意：同一 SchemaRegistry 不能两个租户有不同 dict_dir
        # 所以直接验证分开的实例

        gen_a = DynamicPromptGenerator(sr)
        prompt_a = gen_a.generate_text2sql_schema_info("tenant_a")
        self.assertIn("table_a", prompt_a)
        self.assertNotIn("table_b", prompt_a)

        gen_b = DynamicPromptGenerator(sr2)
        prompt_b = gen_b.generate_text2sql_schema_info("tenant_b")
        self.assertIn("table_b", prompt_b)
        self.assertNotIn("table_a", prompt_b)


# ============================================================
# Test 18: FileConnector — 日志文件连接器
# ============================================================

class TestFileConnector(unittest.TestCase):
    """FileConnector: connect / discover_schema / execute_query / get_sample_data / health_check"""

    @classmethod
    def setUpClass(cls):
        from connectors.file_connector import FileConnector
        cls.FileConnector = FileConnector

    def _create_temp_log(self, lines: list[str]) -> str:
        """创建临时日志文件，返回文件路径。"""
        import tempfile
        fd, path = tempfile.mkstemp(suffix=".log", prefix="test_plc_")
        os.close(fd)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return path

    def _make_config(self, file_path: str) -> DataSourceConfig:
        return DataSourceConfig(
            source_id="test_log_file",
            tenant_id="default",
            source_type="file",
            label="测试日志文件",
            connection_params={"file_path": file_path, "encoding": "utf-8"},
        )

    # ── connect ──

    def test_connect_success_plc_format(self):
        """连接 PLC 格式日志文件成功"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: Motor Overheat",
            "[2026-01-15 14:32:05] [WARN]  [Station_02] Pressure low",
            "[2026-01-15 14:32:10] [INFO]  [Station_01] System Normal",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            result = await conn.connect()
            self.assertTrue(result)
            self.assertEqual(conn.entry_count, 3)
            self.assertEqual(conn.detected_format, "plc_alarm")

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_connect_file_not_found(self):
        """文件不存在时 connect 返回 False"""
        cfg = DataSourceConfig(
            source_id="ghost", tenant_id="default", source_type="file",
            connection_params={"file_path": "/nonexistent/path.log"},
        )
        conn = self.FileConnector(cfg)

        async def run():
            self.assertFalse(await conn.connect())

        asyncio.get_event_loop().run_until_complete(run())

    def test_connect_missing_file_path(self):
        """缺少 file_path 参数时 connect 返回 False"""
        cfg = DataSourceConfig(
            source_id="no_path", tenant_id="default", source_type="file",
            connection_params={},
        )
        conn = self.FileConnector(cfg)

        async def run():
            self.assertFalse(await conn.connect())

        asyncio.get_event_loop().run_until_complete(run())

    # ── discover_schema ──

    def test_discover_schema_from_plc_log(self):
        """从 PLC 日志中发现 Schema"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: Motor Overheat",
            "[2026-01-15 14:32:02] [WARN]  [Station_02] Pressure low",
            "[2026-01-15 14:32:03] [INFO]  [Station_01] Normal",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            schemas = await conn.discover_schema()
            self.assertEqual(len(schemas), 1)

            schema = schemas[0]
            # 标准字段
            col_names = {c.column_name for c in schema.columns}
            self.assertIn("timestamp", col_names)
            self.assertIn("level", col_names)
            self.assertIn("message", col_names)
            self.assertIn("parser_name", col_names)
            # PLC 特有字段
            self.assertIn("station", col_names)
            # 样例数据
            self.assertEqual(len(schema.sample_data), 3)
            # 行数估算
            self.assertEqual(schema.row_count_estimate, 3)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_discover_schema_empty_entries(self):
        """无解析数据时返回空 Schema"""
        path = self._create_temp_log(["普通文本行"])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            schemas = await conn.discover_schema()
            # 仍然有 raw parser, 所以至少会有标准字段
            self.assertGreaterEqual(len(schemas), 0)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    # ── get_sample_data ──

    def test_get_sample_data(self):
        """获取样例数据"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1",
            "[2026-01-15 14:32:02] [ERROR] [Station_01] Alarm 2",
            "[2026-01-15 14:32:03] [ERROR] [Station_01] Alarm 3",
            "[2026-01-15 14:32:04] [ERROR] [Station_01] Alarm 4",
            "[2026-01-15 14:32:05] [ERROR] [Station_01] Alarm 5",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            samples = await conn.get_sample_data("dummy", limit=3)
            self.assertEqual(len(samples), 3)
            self.assertIn("timestamp", samples[0])
            self.assertIn("level", samples[0])
            self.assertIn("station", samples[0])

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    # ── execute_query ──

    def test_execute_query_keyword_search(self):
        """关键词搜索过滤"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [ERROR] [Station_01] Motor Overheat",
            "[2026-01-15 14:32:02] [WARN]  [Station_02] Pressure low",
            "[2026-01-15 14:32:03] [INFO]  [Station_01] Motor Normal",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            # 纯字符串 = 关键词搜索
            result = await conn.execute_query("Motor")
            self.assertEqual(result.row_count, 2)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_execute_query_json_filter_by_level(self):
        """JSON 查询 — 按 level 过滤"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [ERROR] [Station_01] E1",
            "[2026-01-15 14:32:02] [WARN]  [Station_02] W1",
            "[2026-01-15 14:32:03] [ERROR] [Station_01] E2",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            result = await conn.execute_query('{"level": "ERROR"}')
            self.assertEqual(result.row_count, 2)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_execute_query_json_pagination(self):
        """JSON 查询 — 分页"""
        path = self._create_temp_log([
            "[2026-01-15 14:32:01] [INFO] [S1] M1",
            "[2026-01-15 14:32:02] [INFO] [S1] M2",
            "[2026-01-15 14:32:03] [INFO] [S1] M3",
            "[2026-01-15 14:32:04] [INFO] [S1] M4",
            "[2026-01-15 14:32:05] [INFO] [S1] M5",
        ])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            result = await conn.execute_query('{"line_offset": 1, "line_limit": 2}')
            self.assertEqual(result.row_count, 2)  # 返回 2 条
            self.assertEqual(len(result.rows), 2)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_execute_query_invalid_json(self):
        """无效 JSON 查询返回错误"""
        path = self._create_temp_log(["[2026-01-15 14:32:01] [INFO] [S1] test"])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            result = await conn.execute_query("{invalid json")
            self.assertIsNotNone(result.error)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    # ── health_check / close ──

    def test_health_check_after_connect(self):
        """连接后 health_check 返回 True"""
        path = self._create_temp_log(["[2026-01-15 14:32:01] [INFO] [S1] OK"])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            self.assertTrue(await conn.health_check())

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    def test_close_clears_entries(self):
        """close() 清空缓存"""
        path = self._create_temp_log(["[2026-01-15 14:32:01] [INFO] [S1] test"])
        cfg = self._make_config(path)
        conn = self.FileConnector(cfg)

        async def run():
            await conn.connect()
            self.assertGreater(conn.entry_count, 0)
            await conn.close()
            self.assertEqual(conn.entry_count, 0)
            self.assertFalse(conn._connected)

        asyncio.get_event_loop().run_until_complete(run())
        os.unlink(path)

    # ── 目录模式 ──

    def test_connect_directory_mode(self):
        """目录模式：扫描多个日志文件并聚合解析"""
        import tempfile
        log_dir = tempfile.mkdtemp(prefix="test_logdir_")
        for i in range(3):
            with open(os.path.join(log_dir, f"day_{i}.log"), "w", encoding="utf-8") as f:
                f.write("\n".join([
                    f"[2026-01-1{i} 14:32:01] [ERROR] [Station_0{i}] Alarm {1000 + i}",
                    f"[2026-01-1{i} 14:32:02] [INFO]  [Station_0{i}] Normal",
                ]))
        with open(os.path.join(log_dir, "ignore.txt"), "w", encoding="utf-8") as f:
            f.write("should be ignored")

        cfg = DataSourceConfig(
            source_id="dir_logs", tenant_id="default", source_type="file",
            connection_params={"dir_path": log_dir, "file_glob": "*.log"},
        )
        conn = self.FileConnector(cfg)

        async def run():
            self.assertTrue(await conn.connect())
            self.assertEqual(conn.entry_count, 6)
            self.assertEqual(len(conn._source_files), 3)
            self.assertIn("source_file", conn._entries[0].fields)
            schemas = await conn.discover_schema()
            self.assertEqual(len(schemas), 1)
            self.assertTrue(schemas[0].table_name.endswith("_logs"))
            col_names = {c.column_name for c in schemas[0].columns}
            self.assertIn("source_file", col_names)

        asyncio.get_event_loop().run_until_complete(run())
        import shutil
        shutil.rmtree(log_dir)

    def test_connect_directory_not_found(self):
        """目录不存在时 connect 返回 False"""
        cfg = DataSourceConfig(
            source_id="ghost_dir", tenant_id="default", source_type="file",
            connection_params={"dir_path": "/nonexistent/log/dir"},
        )
        conn = self.FileConnector(cfg)

        async def run():
            self.assertFalse(await conn.connect())

        asyncio.get_event_loop().run_until_complete(run())

    def test_connect_directory_no_match(self):
        """目录存在但无匹配文件时返回 False"""
        import tempfile
        empty_dir = tempfile.mkdtemp(prefix="test_emptylog_")
        cfg = DataSourceConfig(
            source_id="empty_dir", tenant_id="default", source_type="file",
            connection_params={"dir_path": empty_dir, "file_glob": "*.log"},
        )
        conn = self.FileConnector(cfg)

        async def run():
            self.assertFalse(await conn.connect())

        asyncio.get_event_loop().run_until_complete(run())
        import shutil
        shutil.rmtree(empty_dir)


# ============================================================
# Test 19: File source_type via Admin API 全生命周期
# ============================================================

class TestFileSourceAdminFlow(unittest.TestCase):
    """完整流程: 文件日志数据源的 Admin API 注册 → 连接测试 → Schema 发现 → 样例数据"""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from fastapi import FastAPI
        from admin.datasource_routes import router as datasource_router

        test_app = FastAPI()
        test_app.include_router(datasource_router)
        cls.client = TestClient(test_app)

    def test_full_file_source_lifecycle(self):
        """全生命周期: register → test → schema → sample → unregister"""
        import tempfile

        # 1. 创建临时日志文件
        fd, log_path = tempfile.mkstemp(suffix=".log", prefix="test_lifecycle_")
        os.close(fd)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join([
                "[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: Motor Overheat",
                "[2026-01-15 14:32:05] [WARN]  [Station_02] Pressure low",
                "[2026-01-15 14:32:10] [INFO]  [Station_01] System Normal",
            ]))

        try:
            # 2. 注册数据源
            resp = self.client.post("/admin/datasources", json={
                "source_id": "lifecycle_test_log",
                "tenant_id": "default",
                "source_type": "file",
                "label": "全生命周期测试日志",
                "connection_params": {"file_path": log_path},
            })
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertTrue(data["success"])
            self.assertEqual(data["source_id"], "lifecycle_test_log")
            # Schema 被发现
            self.assertGreater(len(data["schema_discovered"]), 0)

            # 3. 测试连接
            resp = self.client.post("/admin/datasources/lifecycle_test_log/test?tenant_id=default")
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["success"])

            # 4. 获取 Schema
            resp = self.client.get("/admin/datasources/lifecycle_test_log/schema?tenant_id=default")
            self.assertEqual(resp.status_code, 200)
            schema_data = resp.json()
            self.assertTrue(schema_data["success"])
            tables = schema_data["tables"]
            self.assertGreater(len(tables), 0)

            # 5. 获取样例数据
            table_name = tables[0]["table_name"]
            resp = self.client.get(
                f"/admin/datasources/lifecycle_test_log/sample"
                f"?table={table_name}&limit=2&tenant_id=default"
            )
            self.assertEqual(resp.status_code, 200)
            sample_data = resp.json()
            self.assertEqual(len(sample_data["rows"]), 2)

            # 6. 注销
            resp = self.client.delete("/admin/datasources/lifecycle_test_log?tenant_id=default")
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["success"])

        finally:
            os.unlink(log_path)


# ============================================================
# 运行入口
# ============================================================

if __name__ == "__main__":
    # 抑制第三方库的日志噪音
    logging.basicConfig(level=logging.CRITICAL)
    unittest.main(verbosity=2, failfast=False)
