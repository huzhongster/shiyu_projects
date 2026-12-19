"""
权限系统综合测试套件
====================
覆盖：权限模型CRUD、AssetPermissionChecker、工具包装器、API路由

运行方式：
    cd /root/projects/shiyu_project/deepagent_plc
    python -m pytest tests/test_permission_system.py -v

    # 或单独运行
    python tests/test_permission_system.py
"""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch, PropertyMock

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)


# ============================================================
# 1. permission_models 测试（需要数据库连接，默认跳过）
# ============================================================

@unittest.skipUnless(
    os.environ.get("PLC_DB_HOST"),
    "跳过数据库测试：未设置 PLC_DB_HOST 环境变量",
)
class TestPermissionModelsDB(unittest.TestCase):
    """测试权限模型的数据库操作"""

    @classmethod
    def setUpClass(cls):
        from auth import permission_models as pm
        cls.pm = pm

    def test_01_init_tables(self):
        """验证表初始化不抛异常"""
        try:
            self.pm.init_permission_tables()
        except Exception as e:
            self.fail(f"init_permission_tables() 抛出异常: {e}")

    def test_02_list_roles(self):
        """列出角色（至少应有 admin/analyst/operator/viewer 四个预设角色）"""
        roles = self.pm.list_roles()
        self.assertIsInstance(roles, list)
        role_names = [r["name"] for r in roles]
        for expected in ["admin", "analyst", "operator", "viewer"]:
            self.assertIn(expected, role_names, f"缺少预设角色: {expected}")

    def test_03_list_assets(self):
        """列出资产"""
        assets = self.pm.list_assets()
        self.assertIsInstance(assets, list)
        self.assertGreater(len(assets), 0, "应至少有一个注册资产")

    def test_04_crud_role(self):
        """角色 CRUD"""
        # Create
        result = self.pm.create_role("test_role_x", "测试角色")
        self.assertTrue(result.get("success"), f"创建角色失败: {result}")
        role_id = result.get("role_id")

        # Update
        result = self.pm.update_role(role_id, name="test_role_y", description="更新后的角色")
        self.assertTrue(result.get("success"))

        # Delete
        result = self.pm.delete_role(role_id)
        self.assertTrue(result.get("success"))

    def test_05_role_permissions(self):
        """角色权限设置和读取"""
        # 创建临时角色
        result = self.pm.create_role("test_role_perm", "权限测试")
        self.assertTrue(result.get("success"))
        role_id = result.get("role_id")

        # 获取资产列表
        assets = self.pm.list_assets()
        self.assertGreater(len(assets), 0)
        asset_id = assets[0]["id"]

        try:
            # 设置权限
            result = self.pm.set_role_permission(role_id, asset_id, can_read=1, can_write=1)
            self.assertTrue(result.get("success"))

            # 读取权限
            perms = self.pm.get_role_permissions(role_id)
            self.assertIsInstance(perms, list)
            self.assertGreater(len(perms), 0)

            # 删除权限
            result = self.pm.delete_role_permission(role_id, asset_id)
            self.assertTrue(result.get("success"))
        finally:
            self.pm.delete_role(role_id)

    def test_06_user_roles(self):
        """用户-角色关联"""
        # 使用一个存在的用户ID（至少应有 admin 用户 id=1）
        roles = self.pm.get_user_roles(1)
        self.assertIsInstance(roles, list)

    def test_07_get_user_all_permissions(self):
        """获取用户所有权限（合并所有角色）"""
        perms = self.pm.get_user_all_permissions(1)
        self.assertIsInstance(perms, dict)

    def test_08_audit_log(self):
        """审计日志写入和查询"""
        self.pm.audit_log(
            user_id=1, username="admin",
            asset_type="database_table", asset_name="test_table",
            action="READ", detail="测试审计日志"
        )
        logs = self.pm.query_audit_logs(user_id=1, page=1, page_size=5)
        self.assertIsInstance(logs, dict)
        self.assertIn("data", logs)


# ============================================================
# 2. AssetPermissionChecker 单元测试（无需数据库）
# ============================================================

class TestAssetPermissionChecker(unittest.TestCase):
    """测试 AssetPermissionChecker 核心逻辑"""

    def setUp(self):
        from auth.permission_checker import AssetPermissionChecker
        self.checker = AssetPermissionChecker(cache_ttl=5)

        # Mock 用户权限缓存
        self.checker._cache = {
            1: {
                "roles": ["analyst"],
                "permissions": {
                    "production_cycles": {"read": True, "write": False, "admin": False},
                    "alarm_events": {"read": True, "write": False, "admin": False},
                    "oee_daily_summary": {"read": True, "write": True, "admin": False},
                    "sensitive_config": {"read": False, "write": False, "admin": False},
                },
                "expires_at": time.time() + 60,
            },
            2: {
                "roles": ["admin"],
                "permissions": {},
                "expires_at": time.time() + 60,
            },
            3: {
                "roles": ["viewer"],
                "permissions": {
                    "production_cycles": {"read": True, "write": False, "admin": False},
                },
                "expires_at": time.time() + 60,
            },
        }

        # Mock 文件资产缓存
        self.checker._file_asset_cache = {
            "prefixes": [
                (20, "/root/projects/shiyu_project/log", "/log/", "/root/projects/shiyu_project/log"),
                (30, "/root/projects/shiyu_project/data/Log", "/data/Log/", "/root/projects/shiyu_project/data/Log"),
                (40, "/root/projects/shiyu_project/deepagent_plc/config", "/config/", "/root/projects/shiyu_project/deepagent_plc/config"),
            ]
        }
        self.checker._file_asset_cache_expires = time.time() + 60

    # ── SQL 表名提取 ──

    def test_extract_simple_select(self):
        tables = self.checker._extract_table_names("SELECT * FROM production_cycles")
        self.assertIn("production_cycles", tables)

    def test_extract_join(self):
        tables = self.checker._extract_table_names(
            "SELECT * FROM production_cycles JOIN alarm_events ON production_cycles.id = alarm_events.cycle_id"
        )
        self.assertIn("production_cycles", tables)
        self.assertIn("alarm_events", tables)

    def test_extract_backtick_table(self):
        tables = self.checker._extract_table_names("SELECT * FROM `production_cycles`")
        self.assertIn("production_cycles", tables)

    def test_extract_insert(self):
        tables = self.checker._extract_table_names(
            "INSERT INTO oee_daily_summary (id, oee) VALUES (1, 85.5)"
        )
        self.assertIn("oee_daily_summary", tables)

    def test_extract_empty_sql(self):
        self.assertEqual(self.checker._extract_table_names(""), [])
        self.assertEqual(self.checker._extract_table_names(None), [])

    def test_extract_deduplication(self):
        tables = self.checker._extract_table_names(
            "SELECT * FROM production_cycles WHERE id IN (SELECT cycle_id FROM production_cycles)"
        )
        # 应去重
        self.assertEqual(tables.count("production_cycles"), 1)

    # ── SQL 访问检查 ──

    def test_sql_access_allowed_read(self):
        allowed, reason, asset = self.checker.check_sql_access(
            1, "SELECT * FROM production_cycles", "read"
        )
        self.assertTrue(allowed, f"应允许读取: {reason}")

    def test_sql_access_denied_write(self):
        allowed, reason, asset = self.checker.check_sql_access(
            1, "UPDATE production_cycles SET status=1", "write"
        )
        self.assertFalse(allowed, "analyst 不应有 production_cycles 的写权限")

    def test_sql_access_denied_unknown_table(self):
        allowed, reason, asset = self.checker.check_sql_access(
            1, "SELECT * FROM unknown_table", "read"
        )
        self.assertFalse(allowed, "未注册表应默认拒绝")

    def test_sql_admin_bypass(self):
        allowed, reason, asset = self.checker.check_sql_access(
            2, "DROP TABLE production_cycles", "write"
        )
        self.assertTrue(allowed, "admin 应绕过所有检查")

    def test_sql_no_permission_for_sensitive_table(self):
        allowed, reason, asset = self.checker.check_sql_access(
            1, "SELECT * FROM sensitive_config", "read"
        )
        self.assertFalse(allowed, "不应有权访问敏感表")

    def test_sql_read_write_on_oee(self):
        # analyst 对 oee_daily_summary 有读写权限
        allowed, reason, asset = self.checker.check_sql_access(
            1, "UPDATE oee_daily_summary SET oee=90", "write"
        )
        self.assertTrue(allowed, f"analyst 应对 oee_daily_summary 有写权限: {reason}")

    # ── 文件访问检查 ──

    def test_file_access_matched_prefix(self):
        allowed, reason, asset = self.checker.check_file_access(
            1, "/root/projects/shiyu_project/log/output/test.csv", "read"
        )
        # viewer只有production_cycles的read，没有/log/资产的权限 → 应该被拒绝
        # 但这个测试用的是 user_id=1 (analyst)，他没有 /log/ 路径的权限在 setups 中
        self.assertFalse(allowed, "analyst 无 /log/ 权限应拒绝")

    def test_file_access_admin_bypass(self):
        allowed, reason, asset = self.checker.check_file_access(
            2, "/root/projects/shiyu_project/log/output/secret.csv", "read"
        )
        self.assertTrue(allowed, "admin 应绕过文件权限")

    def test_file_access_unregistered_path(self):
        allowed, reason, asset = self.checker.check_file_access(
            1, "/tmp/some_random_file.txt", "read"
        )
        self.assertTrue(allowed, "未注册路径应默认允许")

    # ── 可见表清单 ──

    def test_get_visible_tables_analyst(self):
        tables = self.checker.get_visible_tables(1, "read")
        self.assertIn("production_cycles", tables)
        self.assertIn("alarm_events", tables)
        self.assertIn("oee_daily_summary", tables)
        self.assertNotIn("sensitive_config", tables)

    def test_get_visible_tables_write(self):
        tables = self.checker.get_visible_tables(1, "write")
        self.assertIn("oee_daily_summary", tables)
        self.assertNotIn("production_cycles", tables)

    def test_get_user_roles(self):
        self.assertEqual(self.checker.get_user_roles(1), ["analyst"])
        self.assertEqual(self.checker.get_user_roles(2), ["admin"])

    # ── 缓存 ──

    def test_cache_invalidation_user(self):
        self.checker.invalidate_cache(1)
        self.assertNotIn(1, self.checker._cache)

    def test_cache_invalidation_all(self):
        self.checker.invalidate_cache()
        self.assertEqual(self.checker._cache, {})


# ============================================================
# 3. 工具包装器测试（无需数据库）
# ============================================================

class TestToolWrappers(unittest.TestCase):
    """测试工具包装器的权限拦截逻辑"""

    def setUp(self):
        from auth.tool_wrappers import (
            wrap_execute_sqls, wrap_read_file, wrap_write_file,
            wrap_edit_file, _extract_sqls_from_payload,
        )
        from auth.permission_checker import AssetPermissionChecker

        self.checker = AssetPermissionChecker(cache_ttl=60)
        self.checker._cache = {
            10: {
                "roles": ["operator"],
                "permissions": {
                    "alarm_events": {"read": True, "write": False, "admin": False},
                },
                "expires_at": time.time() + 999,
            },
        }
        # 无权限的用户
        self.checker._cache[20] = {
            "roles": ["viewer"],
            "permissions": {},
            "expires_at": time.time() + 999,
        }

        # Mock 原始函数
        self.original_execute_sqls = MagicMock(return_value='{"result": true}')
        self.original_read_file = MagicMock(return_value="file content")
        self.original_write_file = MagicMock(return_value="write success")
        self.original_edit_file = MagicMock(return_value="edit success")

        self.wrap_execute_sqls = wrap_execute_sqls
        self.wrap_read_file = wrap_read_file
        self.wrap_write_file = wrap_write_file
        self.wrap_edit_file = wrap_edit_file
        self._extract_sqls = _extract_sqls_from_payload

    def _make_ctx(self, user_id, username="test"):
        return lambda: {"user_id": user_id, "username": username, "roles": [], "ip_address": "127.0.0.1"}

    # ── execute_sqls 包装 ──

    def test_execute_sqls_allowed(self):
        wrapped = self.wrap_execute_sqls(
            self.original_execute_sqls, self.checker, self._make_ctx(10)
        )
        result = wrapped('{"sqls": [{"sql": "SELECT * FROM alarm_events"}]}')
        self.original_execute_sqls.assert_called_once()
        parsed = json.loads(result)
        self.assertTrue(parsed.get("result"))

    def test_execute_sqls_denied(self):
        wrapped = self.wrap_execute_sqls(
            self.original_execute_sqls, self.checker, self._make_ctx(10)
        )
        result = wrapped('{"sqls": [{"sql": "SELECT * FROM sensitive_config"}]}')
        self.original_execute_sqls.assert_not_called()
        parsed = json.loads(result)
        self.assertTrue(parsed.get("denied"))

    def test_execute_sqls_unauthenticated(self):
        wrapped = self.wrap_execute_sqls(
            self.original_execute_sqls, self.checker,
            lambda: {"user_id": 0, "username": "anon", "roles": [], "ip_address": ""}
        )
        result = wrapped('SELECT 1')
        self.original_execute_sqls.assert_not_called()
        parsed = json.loads(result)
        self.assertTrue(parsed.get("denied"))

    # ── read_file 包装 ──

    def test_read_file_unregistered_path(self):
        wrapped = self.wrap_read_file(
            self.original_read_file, self.checker, self._make_ctx(10)
        )
        result = wrapped("/tmp/test.txt")
        self.assertEqual(result, "file content")

    # ── write_file 包装 ──

    def test_write_file_by_operator(self):
        wrapped = self.wrap_write_file(
            self.original_write_file, self.checker, self._make_ctx(10)
        )
        result = wrapped("/tmp/output.txt", "data")
        self.assertEqual(result, "write success")

    # ── edit_file 包装 ──

    def test_edit_file_by_operator(self):
        wrapped = self.wrap_edit_file(
            self.original_edit_file, self.checker, self._make_ctx(10)
        )
        result = wrapped("/tmp/file.txt", "old", "new")
        self.assertEqual(result, "edit success")

    # ── SQL 提取 ──

    def test_extract_sqls_json_format(self):
        payload = '{"sqls": [{"sql": "SELECT 1"}, {"sql": "SELECT 2"}]}'
        result = self._extract_sqls(payload)
        self.assertEqual(len(result), 2)

    def test_extract_sqls_single_sql(self):
        result = self._extract_sqls("SELECT * FROM test")
        self.assertEqual(result, ["SELECT * FROM test"])

    def test_extract_sqls_dict_with_sqls_list(self):
        payload = '{"sqls": ["SELECT 1", "SELECT 2"]}'
        result = self._extract_sqls(payload)
        self.assertEqual(result, ["SELECT 1", "SELECT 2"])


# ============================================================
# 4. 权限上下文生成测试
# ============================================================

class TestPermissionContextBuilder(unittest.TestCase):
    """测试 _build_permission_context 函数（内联实现，避免 server.py 导入链）"""

    def setUp(self):
        from auth.permission_checker import AssetPermissionChecker

        self.checker = AssetPermissionChecker(cache_ttl=60)
        self.checker._cache = {
            42: {
                "roles": ["analyst"],
                "permissions": {
                    "production_cycles": {"read": True, "write": False, "admin": False},
                    "oee_daily_summary": {"read": True, "write": True, "admin": False},
                },
                "expires_at": time.time() + 999,
            },
            99: {
                "roles": ["admin"],
                "permissions": {},
                "expires_at": time.time() + 999,
            },
            999: {
                "roles": ["viewer"],
                "permissions": {},
                "expires_at": time.time() + 999,
            },
        }

        # 替换全局单例
        import auth
        auth._permission_checker = self.checker

    @staticmethod
    def _build_permission_context(user_context: dict) -> str | None:
        """
        与 server.py 中 _build_permission_context 完全相同的实现，
        用于避免导入 server.py 时触发 uvicorn 等依赖。
        """
        if not user_context or not user_context.get("user_id"):
            return None

        roles = user_context.get("roles", [])
        if "admin" in roles:
            return None  # admin 无需权限上下文

        user_id = user_context["user_id"]
        import auth
        checker = auth._permission_checker
        visible_tables = checker.get_visible_tables(user_id, "read")

        if not visible_tables:
            return (
                "[权限上下文] 当前用户无任何数据库表访问权限。"
                "如需执行 SQL 分析，请先联系管理员分配权限。"
            )

        lines = [
            "[权限上下文] 当前用户可访问的数据库表如下：",
            ", ".join(visible_tables),
            "执行 SQL 查询时请仅使用以上表，访问未授权表会被拒绝。",
        ]
        return "\n".join(lines)

    def test_admin_no_context(self):
        ctx = {"user_id": 99, "roles": ["admin"], "username": "admin"}
        result = self._build_permission_context(ctx)
        self.assertIsNone(result)

    def test_analyst_has_context(self):
        ctx = {"user_id": 42, "roles": ["analyst"], "username": "analyst"}
        result = self._build_permission_context(ctx)
        self.assertIsNotNone(result)
        self.assertIn("production_cycles", result)
        self.assertIn("oee_daily_summary", result)

    def test_empty_user_no_context(self):
        self.assertIsNone(self._build_permission_context({}))
        self.assertIsNone(self._build_permission_context({"user_id": 0}))

    def test_viewer_no_permissions_context(self):
        """viewer 角色无任何表权限时的提示"""
        ctx = {"user_id": 999, "roles": ["viewer"], "username": "guest"}
        result = self._build_permission_context(ctx)
        self.assertIsNotNone(result)
        self.assertIn("无任何数据库表访问权限", result)


# ============================================================
# 5. API 路由测试（集成测试）
# ============================================================

@unittest.skipUnless(
    os.environ.get("PLC_DB_HOST"),
    "跳过 API 集成测试：未设置 PLC_DB_HOST 环境变量",
)
class TestPermissionAPIIntegration(unittest.TestCase):
    """FastAPI TestClient 集成测试"""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from server import app
        from auth.auth_routes import _get_current_user, _require_admin

        cls.client = TestClient(app)

        # Override dependencies to mock auth
        async def mock_get_user():
            return {"user_id": 1, "username": "admin", "role": "admin"}

        async def mock_require_admin():
            return {"user_id": 1, "username": "admin", "role": "admin"}

        app.dependency_overrides[_get_current_user] = mock_get_user
        app.dependency_overrides[_require_admin] = mock_require_admin

    @classmethod
    def tearDownClass(cls):
        from server import app
        app.dependency_overrides.clear()

    def test_list_assets(self):
        response = self.client.get("/api/assets")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIsInstance(data["data"], list)

    def test_list_roles(self):
        response = self.client.get("/api/roles")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])

    def test_get_role_permissions(self):
        response = self.client.get("/api/roles/1/permissions")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])

    def test_get_user_roles(self):
        response = self.client.get("/api/users/1/roles")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])

    def test_query_audit_logs(self):
        response = self.client.get("/api/audit/access-logs?page=1&page_size=10")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("data", data)


# ============================================================
# 主入口
# ============================================================

if __name__ == "__main__":
    print("=" * 60)
    print("权限系统综合测试套件")
    print("=" * 60)
    print()
    print("运行所有测试:")
    print("  python -m pytest tests/test_permission_system.py -v")
    print()
    print("数据库测试需要设置环境变量 PLC_DB_HOST")
    print("单元测试（无需数据库）可以直接运行")
    print()

    unittest.main(verbosity=2)
