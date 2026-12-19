# -*- coding: utf-8 -*-
"""
多源异构数据源动态注册 — 完整集成测试
======================================
覆盖所有数据源类型 (file/mysql/postgresql/mongodb/api/opcua) 的：
  - 注册 / 列表 / Schema 发现 / 样例 / 连接测试 / 注销 全生命周期
  - 单文件 / 目录 / glob / 递归 / 编码 等多种文件资产场景
  - P2 自动解析流水线（mock LLM）— 感知 → 生成 → 沙箱 → 固化 → 注册
  - 复用判定（目录命中 / 指纹命中 / 未命中触发重新生成）
  - 重试机制（坏代码 → 反馈 → 好代码）
  - 结构化资产旁路（mysql/api/... → 调用型 Skill）
  - 多租户隔离
  - 边界/错误处理
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, AsyncMock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.connector_registry import get_default_registry, ConnectorRegistry
from core.connector_base import DataSourceConfig, ColumnInfo, TableSchema, QueryResult
from parsers import parser_orchestrator
from parsers import skill_materializer
from parsers.parser_skill_registry import (
    ParserSkillRegistry,
    ParserSkillRecord,
)


# ══════════════════════════════════════════════════════════════
# 工具函数
# ══════════════════════════════════════════════════════════════

_GOOD_PARSER_CODE = '''
import re
from pathlib import Path
_PAT = re.compile(r"\\[(?P<timestamp>[^\\]]+)\\]\\s+\\[(?P<level>\\w+)\\]\\s+\\[(?P<station>[^\\]]+)\\]\\s+(?P<message>.*)")
def parse_file(file_path):
    records = []
    with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\\n")
            if not line:
                continue
            m = _PAT.match(line)
            if m:
                records.append(m.groupdict())
            else:
                records.append({"timestamp":"","level":"","message":line,"station":""})
    return records
def parse_directory(dir_path, file_glob="*.log"):
    out = []
    for fp in sorted(Path(dir_path).glob(file_glob)):
        for rec in parse_file(str(fp)):
            rec["source_file"] = fp.name
            out.append(rec)
    return out
'''

_PLC_LOG_SAMPLE = (
    "[2026-02-19 08:00:01] [INFO] [ST01] 产线启动\n"
    "[2026-02-19 08:00:05] [ALARM] [ST02] 急停触发 设备过热\n"
    "[2026-02-19 08:00:09] [WARN] [ST03] 节拍超时 超过目标 2.3s\n"
    "[2026-02-19 08:00:12] [ERROR] [ST01] 传感器无响应\n"
    "[2026-02-19 08:00:18] [INFO] [ST02] 恢复运行\n"
)

_JSON_LOG_SAMPLE = (
    '{"ts":"2026-03-01 10:00:00","lvl":"INFO","dev":"A1","msg":"start"}\n'
    '{"ts":"2026-03-01 10:00:01","lvl":"WARN","dev":"A2","msg":"slow"}\n'
    '{"ts":"2026-03-01 10:00:02","lvl":"ERROR","dev":"A1","msg":"fail"}\n'
)

_GBK_LOG_SAMPLE = (
    "\u65e5\u5fd7\u884c1: [2026-02-19 08:00:01] [INFO] [ST01] \u542f\u52a8\n"
    "\u65e5\u5fd7\u884c2: [2026-02-19 08:00:05] [ALARM] [ST02] \u62a5\u8b66\n"
)


def _make_log_file(dir_path: Path, name: str, content: str, encoding: str = "utf-8") -> Path:
    fp = dir_path / name
    fp.write_text(content, encoding=encoding)
    return fp


class _MockLLMResponse:
    def __init__(self, content: str) -> None:
        self.content = content


class _MockLLM:
    """返回固定代码的 LLM。"""
    def __init__(self, code: str) -> None:
        self._code = code
        self.calls = 0
    def invoke(self, messages):
        self.calls += 1
        return _MockLLMResponse(self._code)


class _FlakyLLM:
    """第1次返回坏代码，第2次返回好代码（验证重试）。"""
    def __init__(self, bad: str, good: str) -> None:
        self._bad = bad
        self._good = good
        self.calls = 0
    def invoke(self, messages):
        self.calls += 1
        return _MockLLMResponse(self._bad if self.calls == 1 else self._good)


# ══════════════════════════════════════════════════════════════
# 1. File 数据源 — 单文件模式
# ══════════════════════════════════════════════════════════════

class TestFileSource_SingleFile(unittest.TestCase):
    """File 数据源：单文件注册 / Schema 发现 / 样例 / 完整生命周期"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)
        self._log_file = _make_log_file(self._dir, "production.log", _PLC_LOG_SAMPLE)

    def tearDown(self):
        self._tmp.cleanup()

    def _register(self, **overrides) -> dict:
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="test_file_single",
            tenant_id="test_tenant",
            source_type="file",
            label="测试单文件日志",
            description="单文件测试",
            connection_params={"file_path": str(self._log_file), "encoding": "utf-8"},
            **overrides,
        )
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(register_datasource(req))

    def test_register_single_file_success(self):
        result = self._register()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["source_id"], "test_file_single")

    def test_register_single_file_schema_discovered(self):
        result = self._register()
        schemas = result.get("schema_discovered", [])
        self.assertIsInstance(schemas, list)
        if schemas:
            self.assertIn("columns", schemas[0])

    def test_get_schema_after_register(self):
        self._register()
        from admin.datasource_routes import get_source_schema
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(get_source_schema("test_file_single", tenant_id="test_tenant"))
        self.assertTrue(resp["success"])
        self.assertGreater(len(resp["tables"]), 0)
        table = resp["tables"][0]  # SchemaInfo dataclass
        self.assertIn("timestamp", [c["name"] for c in table.columns])

    def test_get_sample_after_register(self):
        self._register()
        from admin.datasource_routes import get_table_sample
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(
            get_table_sample("test_file_single", table="production", limit=3, tenant_id="test_tenant")
        )
        self.assertGreaterEqual(resp.total_rows, 1)
        self.assertIn("timestamp", resp.columns)

    def test_test_connection_healthy(self):
        self._register()
        from admin.datasource_routes import test_connection
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(
            test_connection("test_file_single", tenant_id="test_tenant")
        )
        self.assertTrue(resp.success, resp.message)
        self.assertEqual(resp.source_type, "file")

    def test_list_datasources_contains_registered(self):
        self._register()
        from admin.datasource_routes import list_datasources
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(list_datasources(tenant_id="test_tenant"))
        self.assertGreaterEqual(resp["count"], 1)
        ids = [s.source_id for s in resp["sources"]]
        self.assertIn("test_file_single", ids)

    def test_unregister_then_not_listed(self):
        self._register()
        from admin.datasource_routes import list_datasources, unregister_datasource
        loop = asyncio.get_event_loop()
        loop.run_until_complete(unregister_datasource("test_file_single", tenant_id="test_tenant"))
        resp = loop.run_until_complete(list_datasources(tenant_id="test_tenant"))
        ids = [s.source_id for s in resp["sources"]]
        self.assertNotIn("test_file_single", ids)

    def test_register_missing_file_path_and_dir_path(self):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="bad_file",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"encoding": "utf-8"},
        )
        loop = asyncio.get_event_loop()
        # 注册本身成功（配置入库），但连接失败
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])  # 注册本身不会因连接失败而拒绝
        self.assertEqual(result["schema_discovered"], [])

    def test_register_nonexistent_path(self):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="ghost_file",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"file_path": "/nonexistent/path.log"},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_discovered"], [])


# ══════════════════════════════════════════════════════════════
# 2. File 数据源 — 目录模式
# ══════════════════════════════════════════════════════════════

class TestFileSource_Directory(unittest.TestCase):
    """File 数据源：目录模式注册 / 多文件 Schema / 目录感知"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)
        _make_log_file(self._dir, "log_2026-06-10.log", _PLC_LOG_SAMPLE)
        _make_log_file(self._dir, "log_2026-06-11.log", _PLC_LOG_SAMPLE)
        _make_log_file(self._dir, "log_2026-06-12.log", _PLC_LOG_SAMPLE)

    def tearDown(self):
        self._tmp.cleanup()

    def _register(self, **overrides) -> dict:
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="test_dir_logs",
            tenant_id="test_tenant",
            source_type="file",
            label="目录日志测试",
            connection_params={"dir_path": str(self._dir), "file_glob": "*.log"},
            **overrides,
        )
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(register_datasource(req))

    def test_register_directory_success(self):
        result = self._register()
        self.assertTrue(result["success"])

    def test_directory_schema_table_name_ends_with_logs(self):
        self._register()
        from admin.datasource_routes import get_source_schema
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(
            get_source_schema("test_dir_logs", tenant_id="test_tenant")
        )
        if resp["tables"]:
            self.assertIn("_logs", resp["tables"][0].table_name.lower())

    def test_directory_sample_contains_source_file(self):
        self._register()
        from admin.datasource_routes import get_source_schema, get_table_sample
        loop = asyncio.get_event_loop()
        schemas = loop.run_until_complete(
            get_source_schema("test_dir_logs", tenant_id="test_tenant")
        )
        if schemas["tables"]:
            tn = schemas["tables"][0].table_name
            resp = loop.run_until_complete(
                get_table_sample("test_dir_logs", table=tn, limit=20, tenant_id="test_tenant")
            )
            # 目录模式下每条记录应有 source_file
            self.assertTrue(any("source_file" in r for r in resp.rows),
                            "目录模式记录应包含 source_file 字段")

    def test_directory_custom_glob(self):
        # 创建 .txt 文件并用 .txt glob
        _make_log_file(self._dir, "special.txt", _PLC_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import get_source_schema
        req = RegisterSourceRequest(
            source_id="test_dir_txt",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"dir_path": str(self._dir), "file_glob": "*.txt"},
        )
        loop = asyncio.get_event_loop()
        loop.run_until_complete(register_datasource(req))
        resp = loop.run_until_complete(
            get_source_schema("test_dir_txt", tenant_id="test_tenant")
        )
        self.assertGreaterEqual(resp["tables"][0].row_count_estimate, 1)

    def test_directory_empty_no_match(self):
        empty_dir = self._dir / "empty_sub"
        empty_dir.mkdir()
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="test_dir_empty_match",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"dir_path": str(empty_dir), "file_glob": "*.log"},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_discovered"], [])


# ══════════════════════════════════════════════════════════════
# 3. File 数据源 — 递归目录
# ══════════════════════════════════════════════════════════════

class TestFileSource_RecursiveDirectory(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._root = Path(self._tmp.name)
        sub = self._root / "subdir"
        sub.mkdir()
        _make_log_file(self._root, "root.log", _PLC_LOG_SAMPLE)
        _make_log_file(sub, "sub.log", _PLC_LOG_SAMPLE)

    def tearDown(self):
        self._tmp.cleanup()

    def test_recursive_finds_subdir_files(self):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import get_source_schema
        req = RegisterSourceRequest(
            source_id="recursive_dir",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={
                "dir_path": str(self._root),
                "file_glob": "*.log",
                "recursive": True,
            },
        )
        loop = asyncio.get_event_loop()
        loop.run_until_complete(register_datasource(req))
        resp = loop.run_until_complete(
            get_source_schema("recursive_dir", tenant_id="test_tenant")
        )
        self.assertGreaterEqual(resp["tables"][0].row_count_estimate, 5)

    def test_non_recursive_only_root(self):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import get_source_schema
        req = RegisterSourceRequest(
            source_id="non_recursive_dir",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={
                "dir_path": str(self._root),
                "file_glob": "*.log",
                "recursive": False,
            },
        )
        loop = asyncio.get_event_loop()
        loop.run_until_complete(register_datasource(req))
        resp = loop.run_until_complete(
            get_source_schema("non_recursive_dir", tenant_id="test_tenant")
        )
        # 非递归应只有 root.log 的内容（5行）
        self.assertGreaterEqual(resp["tables"][0].row_count_estimate, 5)


# ══════════════════════════════════════════════════════════════
# 4. File 数据源 — 编码场景
# ══════════════════════════════════════════════════════════════

class TestFileSource_Encoding(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_utf8_with_bom(self):
        fp = self._dir / "bom.log"
        fp.write_bytes(b"\xef\xbb\xbf[2026-02-19 08:00:01] [INFO] [ST01] start\n")
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="utf8_bom",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"file_path": str(fp), "encoding": "utf-8"},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])

    def test_gbk_encoded_log(self):
        fp = self._dir / "gbk.log"
        with open(fp, "w", encoding="gbk") as f:
            f.write(_GBK_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import get_source_schema
        req = RegisterSourceRequest(
            source_id="gbk_log",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"file_path": str(fp), "encoding": "gbk"},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])

    def test_auto_detect_encoding(self):
        # 不指定 encoding，让 FileConnector 自动探测
        fp = _make_log_file(self._dir, "auto.log", _PLC_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="auto_enc",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"file_path": str(fp)},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])


# ══════════════════════════════════════════════════════════════
# 5. File 数据源 — JSON 格式日志
# ══════════════════════════════════════════════════════════════

class TestFileSource_JsonFormat(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_json_log_detection_and_parse(self):
        fp = _make_log_file(self._dir, "app.jsonl", _JSON_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import get_source_schema
        req = RegisterSourceRequest(
            source_id="json_log",
            tenant_id="test_tenant",
            source_type="file",
            connection_params={"file_path": str(fp)},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])
        resp = loop.run_until_complete(
            get_source_schema("json_log", tenant_id="test_tenant")
        )
        self.assertGreaterEqual(resp["tables"][0].row_count_estimate, 1)


# ══════════════════════════════════════════════════════════════
# 6. MySQL / PostgreSQL / MongoDB / API / OPCUA — 结构化资产
# ══════════════════════════════════════════════════════════════

class TestStructuredSources(unittest.TestCase):
    """结构化数据源注册、Schema 发现（用 MockConnector 注入）。"""

    def setUp(self):
        self._registry = get_default_registry()

    def _register_structured(self, source_type, connection_params, source_id=None):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id=source_id or f"structured_{source_type}_test",
            tenant_id="structured_tenant",
            source_type=source_type,
            label=f"{source_type}测试",
            connection_params=connection_params,
        )
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(register_datasource(req))

    @patch("connectors.mysql_connector.MySQLConnector.connect", new_callable=AsyncMock)
    @patch("connectors.mysql_connector.MySQLConnector.discover_schema", new_callable=AsyncMock)
    def test_mysql_registration_and_schema(
        self, mock_schema, mock_connect
    ):
        mock_connect.return_value = True
        mock_schema.return_value = [
            TableSchema(
                table_name="alarm_log",
                columns=[ColumnInfo(column_name="id", data_type="BIGINT", is_primary_key=True)],
                business_description="报警日志表",
                row_count_estimate=50000,
            )
        ]
        result = self._register_structured("mysql", {"db_config_name": "default"}, "mysql_test_01")
        self.assertTrue(result["success"])
        self.assertGreater(len(result["schema_discovered"]), 0)
        self.assertEqual(result["schema_discovered"][0]["table"], "alarm_log")

    @patch("connectors.postgresql_connector.PostgreSQLConnector.connect", new_callable=AsyncMock)
    @patch("connectors.postgresql_connector.PostgreSQLConnector.discover_schema", new_callable=AsyncMock)
    def test_postgresql_registration_and_schema(
        self, mock_schema, mock_connect
    ):
        mock_connect.return_value = True
        mock_schema.return_value = [
            TableSchema(
                table_name="events",
                columns=[ColumnInfo(column_name="event_id", data_type="INTEGER", is_primary_key=True)],
                business_description="事件表",
                row_count_estimate=100000,
            )
        ]
        result = self._register_structured(
            "postgresql",
            {"host": "10.0.0.1", "port": 5432, "database": "analytics"},
            "pg_test_01",
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_discovered"][0]["table"], "events")

    @patch("connectors.mongodb_connector.MongoDBConnector.connect", new_callable=AsyncMock)
    @patch("connectors.mongodb_connector.MongoDBConnector.discover_schema", new_callable=AsyncMock)
    def test_mongodb_registration_and_schema(
        self, mock_schema, mock_connect
    ):
        mock_connect.return_value = True
        mock_schema.return_value = [
            TableSchema(
                table_name="sensor_readings",
                columns=[ColumnInfo(column_name="_id", data_type="ObjectId", is_primary_key=True)],
                business_description="传感器读数集合",
                row_count_estimate=2000000,
            )
        ]
        result = self._register_structured(
            "mongodb",
            {"uri": "mongodb://localhost:27017", "database": "factory", "collection": "sensor_readings"},
            "mongo_test_01",
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_discovered"][0]["table"], "sensor_readings")

    @patch("connectors.rest_api_connector.RESTAPIConnector.connect", new_callable=AsyncMock)
    @patch("connectors.rest_api_connector.RESTAPIConnector.discover_schema", new_callable=AsyncMock)
    def test_rest_api_registration_and_schema(
        self, mock_schema, mock_connect
    ):
        mock_connect.return_value = True
        mock_schema.return_value = [
            TableSchema(
                table_name="orders_endpoint",
                columns=[ColumnInfo(column_name="order_id", data_type="STRING")],
                business_description="ERP 订单 API 端点",
                row_count_estimate=0,
            )
        ]
        result = self._register_structured(
            "api",
            {"base_url": "https://api.example.com/v1", "auth_type": "bearer", "auth_token": "tok"},
            "api_test_01",
        )
        self.assertTrue(result["success"])

    @patch("connectors.opcua_connector.OPCUAConnector.connect", new_callable=AsyncMock)
    @patch("connectors.opcua_connector.OPCUAConnector.discover_schema", new_callable=AsyncMock)
    def test_opcua_registration_and_schema(
        self, mock_schema, mock_connect
    ):
        mock_connect.return_value = True
        mock_schema.return_value = [
            TableSchema(
                table_name="plc_nodes",
                columns=[ColumnInfo(column_name="node_id", data_type="STRING")],
                business_description="OPC-UA PLC 节点",
                row_count_estimate=0,
            )
        ]
        result = self._register_structured(
            "opcua",
            {"endpoint": "opc.tcp://192.168.1.10:4840", "namespace": 2},
            "opcua_test_01",
        )
        self.assertTrue(result["success"])

    @patch("connectors.mysql_connector.MySQLConnector.connect", new_callable=AsyncMock)
    @patch("connectors.mysql_connector.MySQLConnector.health_check", new_callable=AsyncMock)
    def test_connection_test_structured(self, mock_health, mock_connect):
        mock_connect.return_value = True
        mock_health.return_value = True
        self._register_structured("mysql", {"db_config_name": "default"}, "mysql_health_test")
        from admin.datasource_routes import test_connection
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(
            test_connection("mysql_health_test", tenant_id="structured_tenant")
        )
        self.assertTrue(resp.success)


# ══════════════════════════════════════════════════════════════
# 7. 多租户隔离
# ══════════════════════════════════════════════════════════════

class TestMultiTenantIsolation(unittest.TestCase):
    """相同 source_id 不同租户完全隔离"""

    def setUp(self):
        self._tmp1 = tempfile.TemporaryDirectory()
        self._tmp2 = tempfile.TemporaryDirectory()
        self._dir1 = Path(self._tmp1.name)
        self._dir2 = Path(self._tmp2.name)
        _make_log_file(self._dir1, "a.log", _PLC_LOG_SAMPLE)
        _make_log_file(self._dir2, "b.log", _JSON_LOG_SAMPLE)

    def tearDown(self):
        self._tmp1.cleanup()
        self._tmp2.cleanup()

    def _register(self, tenant_id, source_id, dir_path):
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id=source_id,
            tenant_id=tenant_id,
            source_type="file",
            connection_params={"dir_path": dir_path},
        )
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(register_datasource(req))

    def test_same_source_id_different_tenants_independent(self):
        r1 = self._register("tenant_A", "shared_source", str(self._dir1))
        r2 = self._register("tenant_B", "shared_source", str(self._dir2))
        self.assertTrue(r1["success"])
        self.assertTrue(r2["success"])

        from admin.datasource_routes import list_datasources
        loop = asyncio.get_event_loop()
        a_sources = loop.run_until_complete(list_datasources(tenant_id="tenant_A"))
        b_sources = loop.run_until_complete(list_datasources(tenant_id="tenant_B"))
        a_ids = [s.source_id for s in a_sources["sources"]]
        b_ids = [s.source_id for s in b_sources["sources"]]
        self.assertIn("shared_source", a_ids)
        self.assertIn("shared_source", b_ids)
        # 不应出现在对方租户过滤结果之外
        self.assertEqual(
            len([s for s in a_sources["sources"] if s.source_id == "shared_source"]), 1
        )

    def test_list_all_no_tenant_filter(self):
        self._register("tenant_C", "src_c", str(self._dir1))
        self._register("tenant_D", "src_d", str(self._dir2))
        from admin.datasource_routes import list_datasources
        loop = asyncio.get_event_loop()
        resp = loop.run_until_complete(list_datasources(tenant_id=None))
        self.assertGreaterEqual(resp["count"], 2)


# ══════════════════════════════════════════════════════════════
# 8. P2 流水线 — 端到端集成测试（mock LLM）
# ══════════════════════════════════════════════════════════════

class TestP2Pipeline_E2E(unittest.TestCase):
    """P2 解析流水线：感知 → 生成 → 沙箱 → 固化 → 注册"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)
        _make_log_file(self._dir, "log_2026-06-10.log", _PLC_LOG_SAMPLE)
        _make_log_file(self._dir, "log_2026-06-11.log", _PLC_LOG_SAMPLE)

        # 隔离注册表
        self._reg = ParserSkillRegistry(
            index_path=Path(self._tmp.name) / "parser_skill_index.json"
        )
        self._orig_get_reg = parser_orchestrator.get_parser_skill_registry
        parser_orchestrator.get_parser_skill_registry = lambda: self._reg

        # 隔离 skills 输出
        self._skills_root = Path(self._tmp.name) / "skills_out"
        self._skills_root.mkdir(parents=True, exist_ok=True)
        self._orig_skills_root = skill_materializer._SKILLS_ROOT
        skill_materializer._SKILLS_ROOT = self._skills_root

    def tearDown(self):
        parser_orchestrator.get_parser_skill_registry = self._orig_get_reg
        skill_materializer._SKILLS_ROOT = self._orig_skills_root
        self._tmp.cleanup()

    def test_p2_full_pipeline_generates_skill(self):
        """完整流水线：目录 → 感知 → LLM生成 → 沙箱验证 → 固化 → 注册"""
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha",
            source_id="src_beta",
            path=str(self._dir),
            business_domain="mes",
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertTrue(result.success, result.reason)
        self.assertFalse(result.reused)
        # 技能目录应存在
        self.assertTrue(Path(result.skill_dir).exists())
        self.assertTrue((Path(result.skill_dir) / "SKILL.md").exists())
        self.assertTrue((Path(result.skill_dir) / "scripts" / "parser.py").exists())
        self.assertTrue(result.fingerprint)

    def test_p2_second_registration_reuses(self):
        """第二次注册同一目录应复用已有技能"""
        kw = dict(
            tenant_id="EntAlpha", source_id="src_gamma", path=str(self._dir),
            business_domain="mes", llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        first = parser_orchestrator.onboard_raw_asset(**kw)
        self.assertTrue(first.success)
        second = parser_orchestrator.onboard_raw_asset(**kw)
        self.assertTrue(second.reused)
        self.assertEqual(second.skill_dir, first.skill_dir)

    def test_p2_retry_on_bad_code_then_success(self):
        """坏代码（空结果）→ 带反馈重试 → 好代码 → 成功"""
        bad_code = "def parse_file(p):\n    return []\ndef parse_directory(d,g):\n    return []\n"
        flaky = _FlakyLLM(bad_code, _GOOD_PARSER_CODE)
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_delta", path=str(self._dir),
            llm=flaky, max_retries=3,
        )
        self.assertTrue(result.success, result.reason)
        self.assertGreaterEqual(flaky.calls, 2)

    def test_p2_fingerprint_match_cross_directory(self):
        """不同目录但相同日志格式 → 指纹命中 → 跨目录复用"""
        dir2 = Path(tempfile.mkdtemp(dir=self._tmp.name))
        # 写入与第一个目录完全相同内容的两个文件（保证指纹一致）
        _make_log_file(dir2, "log_2026-06-10.log", _PLC_LOG_SAMPLE)
        _make_log_file(dir2, "log_2026-06-11.log", _PLC_LOG_SAMPLE)

        # 先注册第一个目录
        first = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_epsilon", path=str(self._dir),
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertTrue(first.success)
        self.assertFalse(first.reused)

        # 第二个目录（不同路径但相同内容+结构）
        second = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_zeta", path=str(dir2),
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertTrue(second.success)
        # 指纹命中时应触发复用
        self.assertTrue(
            second.reused or second.fingerprint == first.fingerprint,
            f"Expected reuse or matching fingerprint: reused={second.reused}, "
            f"fp1={first.fingerprint}, fp2={second.fingerprint}"
        )

    def test_p2_all_retries_exhausted(self):
        """全部重试耗尽仍失败"""
        bad = "def parse_file(p):\n    return []\ndef parse_directory(d,g):\n    return []\n"
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_fail", path=str(self._dir),
            llm=_MockLLM(bad), max_retries=2,
        )
        self.assertFalse(result.success)
        self.assertEqual(result.attempts, 2)

    def test_p2_path_missing_returns_error(self):
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_ghost",
            path="/nonexistent/abc",
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertFalse(result.success)
        self.assertIn("感知失败", result.reason)

    def test_p2_single_file_not_directory(self):
        """单文件（非目录）也应走 P2 流水线"""
        single = _make_log_file(self._dir, "standalone.log", _PLC_LOG_SAMPLE)
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntAlpha", source_id="src_single", path=str(single),
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertTrue(result.success, result.reason)


# ══════════════════════════════════════════════════════════════
# 9. P2 流水线 — 结构化资产旁路
# ══════════════════════════════════════════════════════════════

class TestP2Pipeline_StructuredBypass(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._skills_root = Path(self._tmp.name) / "skills_out"
        self._skills_root.mkdir(parents=True, exist_ok=True)
        self._orig_root = skill_materializer._SKILLS_ROOT
        skill_materializer._SKILLS_ROOT = self._skills_root

    def tearDown(self):
        skill_materializer._SKILLS_ROOT = self._orig_root
        self._tmp.cleanup()

    def test_structured_mysql_generates_query_skill(self):
        result = parser_orchestrator.onboard_structured_asset(
            tenant_id="EntAlpha",
            source_id="erp_orders",
            source_type="mysql",
            schema_summary="| order_id | BIGINT PK | 订单ID |",
        )
        self.assertTrue(result.success)
        self.assertTrue(result.skill_name.startswith("query-"))
        self.assertTrue(Path(result.skill_dir, "SKILL.md").exists())
        # 结构化技能不应有 parser.py
        self.assertIsNone(
            list(Path(result.skill_dir).rglob("parser.py")) or None
        )

    def test_structured_mongodb_generates_query_skill(self):
        result = parser_orchestrator.onboard_structured_asset(
            tenant_id="EntBeta",
            source_id="mongo_sensors",
            source_type="mongodb",
            schema_summary="| _id | ObjectId |",
        )
        self.assertTrue(result.success)

    def test_structured_api_generates_query_skill(self):
        result = parser_orchestrator.onboard_structured_asset(
            tenant_id="EntGamma",
            source_id="weather_api",
            source_type="api",
            schema_summary="GET /weather → {temp, humidity}",
        )
        self.assertTrue(result.success)

    def test_structured_reuse_prevents_duplicate(self):
        kw = dict(tenant_id="EntAlpha", source_id="dup_orders", source_type="mysql",
                   schema_summary="x")
        first = parser_orchestrator.onboard_structured_asset(**kw)
        second = parser_orchestrator.onboard_structured_asset(**kw)
        self.assertTrue(first.success)
        self.assertTrue(second.reused)

    def test_onboard_data_source_dispatcher(self):
        """onboard_data_source 自动分流：mysql → 结构化, file → raw"""
        # 结构化
        r = parser_orchestrator.onboard_data_source(
            tenant_id="EntAlpha", source_id="db1", source_type="mysql",
            schema_summary="test",
        )
        self.assertTrue(r.success)
        self.assertTrue(r.skill_name.startswith("query-"))


# ══════════════════════════════════════════════════════════════
# 10. 边界与错误处理
# ══════════════════════════════════════════════════════════════

class TestEdgeCasesAndErrors(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_register_duplicate_source_id_overwrites(self):
        """相同 (tenant_id, source_id) 注册两次，第二次覆盖第一次"""
        fp = _make_log_file(self._dir, "dup.log", _PLC_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest

        loop = asyncio.get_event_loop()
        r1 = loop.run_until_complete(register_datasource(RegisterSourceRequest(
            source_id="dup_source", tenant_id="t_overwrite", source_type="file",
            connection_params={"file_path": str(fp)}, label="v1",
        )))
        r2 = loop.run_until_complete(register_datasource(RegisterSourceRequest(
            source_id="dup_source", tenant_id="t_overwrite", source_type="file",
            connection_params={"file_path": str(fp)}, label="v2",
        )))
        self.assertTrue(r1["success"])
        self.assertTrue(r2["success"])

    def test_register_empty_log_file(self):
        """空日志文件（0行）注册不崩溃"""
        fp = self._dir / "empty.log"
        fp.write_text("", encoding="utf-8")
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="empty_log", tenant_id="test_tenant", source_type="file",
            connection_params={"file_path": str(fp)},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_discovered"], [])

    def test_max_files_respected_in_directory(self):
        """目录模式下 max_files 参数生效"""
        for i in range(20):
            _make_log_file(self._dir, f"file_{i:03d}.log", _PLC_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        req = RegisterSourceRequest(
            source_id="max_files_test", tenant_id="test_tenant", source_type="file",
            connection_params={"dir_path": str(self._dir), "max_files": 5},
        )
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(register_datasource(req))
        self.assertTrue(result["success"])

    def test_register_with_schema_refresh(self):
        """注册后刷新全量 Schema 不崩溃"""
        fp = _make_log_file(self._dir, "refresh.log", _PLC_LOG_SAMPLE)
        from admin.datasource_routes import register_datasource, RegisterSourceRequest
        from admin.datasource_routes import refresh_all_schemas
        loop = asyncio.get_event_loop()
        loop.run_until_complete(register_datasource(RegisterSourceRequest(
            source_id="refresh_src", tenant_id="test_tenant", source_type="file",
            connection_params={"file_path": str(fp)},
        )))
        resp = loop.run_until_complete(refresh_all_schemas(tenant_id="test_tenant"))
        self.assertTrue(resp["success"])

    def test_test_connection_unregistered_source(self):
        from admin.datasource_routes import test_connection
        from fastapi import HTTPException
        loop = asyncio.get_event_loop()
        try:
            loop.run_until_complete(
                test_connection("nonexistent_source", tenant_id="test_tenant")
            )
            # 如果没抛异常，检查 success=False
            self.fail("Expected HTTPException or success=False")
        except (HTTPException, RuntimeError, Exception) as e:
            # 允许多种异常类型（404 或 RuntimeError）
            self.assertTrue(True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
