"""
测试夹具 (Fixtures)
===================
共享 mock 对象与 FastAPI TestClient。

⚠ 关键设计：必须在导入 auth 模块之前 mock 掉 pymysql 和 redis，
   因为 auth/models.py 在模块加载时会自动执行 init_tables()。
   使用 session-scoped start() 方式确保 mock 在测试收集阶段就已生效。
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# 确保项目根在 sys.path 中
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ── 在 conftest 加载时立即启动全局 mock ──
# 这样后续任何 auth 模块导入都不会触发真实网络/数据库连接。

_mock_pymysql_patcher = patch("pymysql.connect")
_mock_redis_patcher = patch("redis.Redis")

MockConnect = _mock_pymysql_patcher.start()
MockRedis = _mock_redis_patcher.start()


def _make_mock_conn():
    """构造一个假的 pymysql.Connection。"""
    conn = MagicMock(name="pymysql.Connection")
    cursor = MagicMock(name="pymysql.Cursor")

    # cursor(context manager) 协议 — conn.cursor() 返回一个上下文管理器
    ctx = MagicMock()
    ctx.__enter__.return_value = cursor
    ctx.__exit__.return_value = False
    conn.cursor.return_value = ctx

    # 默认值
    cursor.lastrowid = 1
    cursor.rowcount = 1
    cursor.fetchone.return_value = None
    cursor.fetchall.return_value = []

    return conn


def _make_mock_redis():
    """构造一个假的 redis.Redis 客户端。"""
    r = MagicMock(name="redis.Redis")
    r.ping.return_value = True
    r.get.return_value = None
    r.setex.return_value = True
    r.delete.return_value = True
    r.ttl.return_value = -1  # key 不存在 → 无频率限制
    return r


MockConnect.side_effect = _make_mock_conn
MockRedis.side_effect = _make_mock_redis


def pytest_unconfigure():
    """pytest 结束时的清理。"""
    _mock_pymysql_patcher.stop()
    _mock_redis_patcher.stop()


# ── 辅助：重置 mock 状态 ──

@pytest.fixture(autouse=True)
def _reset_mocks():
    """每个测试用例前重置所有 mock 的调用记录。"""
    MockConnect.reset_mock(side_effect=True)
    MockRedis.reset_mock(side_effect=True)
    yield


# ── 可复用的测试数据 ──

@pytest.fixture
def sample_user_dict():
    """标准测试用户字典（不含 password_hash）。"""
    return {
        "id": 1,
        "username": "testuser",
        "phone": "13800138000",
        "email": "test@example.com",
        "role": "operator",
        "is_active": 1,
        "created_at": "2026-06-01 10:00:00",
        "updated_at": "2026-06-01 10:00:00",
    }


@pytest.fixture
def sample_user_with_hash(sample_user_dict):
    """包含 password_hash 的用户字典。"""
    from auth.models import hash_password
    u = dict(sample_user_dict)
    u["password_hash"] = hash_password("correct_password")
    return u


@pytest.fixture
def admin_user_dict():
    """管理员用户字典。"""
    from auth.models import hash_password
    return {
        "id": 99,
        "username": "admin",
        "password_hash": hash_password("admin123"),
        "phone": "13900139000",
        "email": "admin@example.com",
        "role": "admin",
        "is_active": 1,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-01 00:00:00",
    }


@pytest.fixture
def disabled_user_dict():
    """被禁用的用户字典。"""
    from auth.models import hash_password
    return {
        "id": 2,
        "username": "disabled_user",
        "password_hash": hash_password("any_password"),
        "phone": "13700137000",
        "email": "disabled@example.com",
        "role": "operator",
        "is_active": 0,
        "created_at": "2026-05-01 10:00:00",
        "updated_at": "2026-05-15 10:00:00",
    }


# ── FastAPI TestClient ──
# 注意：不直接 import server.py（会触发大量重型依赖的导入），
# 而是创建一个仅包含认证路由的最小应用。

@pytest.fixture
def test_client():
    """创建 FastAPI TestClient（仅含认证路由）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from auth.auth_routes import router as auth_router

    _app = FastAPI()
    _app.include_router(auth_router)
    return TestClient(_app)


# ── 模拟数据库操作的快捷方法 ──

def set_mock_cursor_fetchone(return_value):
    """设置 mock cursor.fetchone 的返回值。"""

    def _setup():
        conn = _make_mock_conn()
        cursor = conn.cursor()["__enter__"]() if callable(conn.cursor()) else MagicMock()
        # 重新获取当前活跃的 mock conn
        pass

    # 由于每次 _make_mock_conn 创建新对象，这里提供一个工具函数
    # 供测试用例直接操作 mock 返回值
    conn = MockConnect.return_value
    ctx = conn.cursor.return_value
    cursor = ctx.__enter__.return_value
    cursor.fetchone.return_value = return_value
    return cursor


def set_mock_cursor_fetchall(return_value):
    """设置 mock cursor.fetchall 的返回值。"""
    conn = MockConnect.return_value
    ctx = conn.cursor.return_value
    cursor = ctx.__enter__.return_value
    cursor.fetchall.return_value = return_value
    return cursor

