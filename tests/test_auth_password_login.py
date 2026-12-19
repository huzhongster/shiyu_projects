"""
用户名 + 密码登录 — 测试用例
=============================
覆盖：
  - 密码哈希与校验
  - 用户注册（API）
  - 用户名+密码登录（API）
  - JWT token 生成与验证
  - 异常场景：错误密码、不存在用户、禁用账户
"""

from __future__ import annotations

from unittest.mock import patch

import pytest


# ================================================================
# 一、密码哈希与校验（纯单元测试，不依赖数据库）
# ================================================================

class TestPasswordHashing:
    """密码哈希与校验逻辑。"""

    def test_hash_password_returns_consistent_result(self):
        """相同密码应该产生相同的哈希值。"""
        from auth.models import hash_password
        h1 = hash_password("mypassword")
        h2 = hash_password("mypassword")
        assert h1 == h2
        assert len(h1) == 64  # SHA-256 输出 64 个十六进制字符

    def test_hash_password_different_for_different_inputs(self):
        """不同密码产生不同的哈希值。"""
        from auth.models import hash_password
        h1 = hash_password("password1")
        h2 = hash_password("password2")
        assert h1 != h2

    def test_verify_password_correct(self):
        """正确密码校验通过。"""
        from auth.models import hash_password, verify_password
        h = hash_password("secure_pass")
        assert verify_password("secure_pass", h) is True

    def test_verify_password_incorrect(self):
        """错误密码校验失败。"""
        from auth.models import hash_password, verify_password
        h = hash_password("secure_pass")
        assert verify_password("wrong_pass", h) is False

    def test_verify_password_empty(self):
        """空密码也能正常校验。"""
        from auth.models import hash_password, verify_password
        h = hash_password("")
        assert verify_password("", h) is True
        assert verify_password("x", h) is False


# ================================================================
# 二、JWT Token（纯单元测试）
# ================================================================

class TestJWTToken:
    """JWT token 生成与验证。"""

    @pytest.fixture
    def user_payload(self):
        return {
            "id": 42,
            "username": "jwtuser",
            "role": "operator",
            "phone": "13800001111",
            "email": "jwt@test.com",
        }

    def test_create_token_returns_string(self, user_payload):
        """create_token 返回一个有效的 JWT 字符串。"""
        from auth.jwt_handler import create_token
        token = create_token(user_payload, expires_in_hours=1)
        assert isinstance(token, str)
        parts = token.split(".")
        assert len(parts) == 3  # header.payload.signature

    def test_verify_token_valid(self, user_payload):
        """有效 token 校验通过。"""
        from auth.jwt_handler import create_token, verify_token
        token = create_token(user_payload, expires_in_hours=1)
        payload = verify_token(token)
        assert payload is not None
        assert payload["sub"] == "42"
        assert payload["username"] == "jwtuser"
        assert payload["role"] == "operator"

    def test_verify_token_tampered(self, user_payload):
        """被篡改的 token 校验失败。"""
        from auth.jwt_handler import create_token, verify_token
        token = create_token(user_payload)
        # 修改 payload 部分中的任意字符
        parts = token.split(".")
        tampered = parts[0] + "." + parts[1][:-1] + ("A" if parts[1][-1] != "A" else "B") + "." + parts[2]
        assert verify_token(tampered) is None

    def test_verify_token_expired(self, user_payload):
        """过期 token 校验失败。"""
        from auth.jwt_handler import create_token, verify_token
        token = create_token(user_payload, expires_in_hours=-1)  # 立即过期
        assert verify_token(token) is None

    def test_verify_token_invalid_format(self):
        """非法格式的 token 校验失败。"""
        from auth.jwt_handler import verify_token
        assert verify_token("not.a.jwt") is None
        assert verify_token("") is None
        assert verify_token("only.two") is None

    def test_get_user_from_token(self, user_payload):
        """从 token 提取用户信息。"""
        from auth.jwt_handler import create_token, get_user_from_token
        token = create_token(user_payload)
        user = get_user_from_token(token)
        assert user is not None
        assert user["user_id"] == 42
        assert user["username"] == "jwtuser"
        assert user["role"] == "operator"
        assert user["phone"] == "13800001111"


# ================================================================
# 三、用户注册 API（需 mock DB）
# ================================================================

class TestRegisterAPI:
    """POST /auth/register 端点测试。"""

    def test_register_success(self, test_client):
        """正常注册用户。"""
        resp = test_client.post("/auth/register", json={
            "username": "newuser",
            "password": "pass123456",
            "phone": "13811112222",
            "email": "new@test.com",
            "role": "operator",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["user_id"] == 1

    def test_register_username_too_short(self, test_client):
        """用户名过短应返回 422。"""
        resp = test_client.post("/auth/register", json={
            "username": "a",  # min_length=2
            "password": "pass123456",
        })
        assert resp.status_code == 422

    def test_register_password_too_short(self, test_client):
        """密码过短应返回 422。"""
        resp = test_client.post("/auth/register", json={
            "username": "validuser",
            "password": "12345",  # min_length=6
        })
        assert resp.status_code == 422

    def test_register_duplicate_username(self, test_client):
        """重复用户名注册失败。"""
        # 模拟 pymysql IntegrityError (errno 1062 = Duplicate)
        from unittest.mock import MagicMock
        import pymysql

        # 获取当前 mock 连接的 cursor
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        # 第一次 execute（INSERT）抛出 IntegrityError
        cursor.execute.side_effect = pymysql.IntegrityError(1062, "Duplicate entry 'existing'")

        resp = test_client.post("/auth/register", json={
            "username": "existing",
            "password": "pass123456",
        })
        assert resp.status_code == 400
        assert "已存在" in resp.json()["detail"]

    def test_register_missing_required_fields(self, test_client):
        """缺少必填字段应返回 422。"""
        resp = test_client.post("/auth/register", json={})
        assert resp.status_code == 422


# ================================================================
# 四、用户名+密码登录 API
# ================================================================

class TestPasswordLoginAPI:
    """POST /auth/login/password 端点测试。"""

    @pytest.fixture
    def _setup_user(self, sample_user_with_hash):
        """让 mock cursor.fetchone 返回一个有效用户。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)
        return sample_user_with_hash

    def test_login_success(self, test_client, _setup_user):
        """正确的用户名和密码登录成功，返回 JWT token。"""
        resp = test_client.post("/auth/login/password", json={
            "username": "testuser",
            "password": "correct_password",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["expires_in"] > 0
        assert data["user"]["username"] == "testuser"
        assert data["user"]["role"] == "operator"

    def test_login_wrong_password(self, test_client, _setup_user):
        """错误密码登录失败。"""
        resp = test_client.post("/auth/login/password", json={
            "username": "testuser",
            "password": "wrong_password",
        })
        assert resp.status_code == 401
        assert "错误" in resp.json()["detail"]

    def test_login_nonexistent_user(self, test_client):
        """不存在的用户登录失败。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = None  # 用户不存在

        resp = test_client.post("/auth/login/password", json={
            "username": "ghost",
            "password": "whatever",
        })
        assert resp.status_code == 401

    def test_login_disabled_user(self, test_client, disabled_user_dict):
        """被禁用的用户登录失败。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(disabled_user_dict)

        resp = test_client.post("/auth/login/password", json={
            "username": "disabled_user",
            "password": "any_password",
        })
        assert resp.status_code == 401

    def test_login_response_contains_valid_jwt(self, test_client, _setup_user):
        """登录返回的 JWT 可以成功验证。"""
        from auth.jwt_handler import verify_token

        resp = test_client.post("/auth/login/password", json={
            "username": "testuser",
            "password": "correct_password",
        })
        token = resp.json()["access_token"]
        payload = verify_token(token)
        assert payload is not None
        assert payload["username"] == "testuser"

    def test_login_missing_fields(self, test_client):
        """缺少字段应返回 422。"""
        resp = test_client.post("/auth/login/password", json={})
        assert resp.status_code == 422

        resp = test_client.post("/auth/login/password", json={"username": "x"})
        assert resp.status_code == 422


# ================================================================
# 五、authenticate_user 函数（单元测试）
# ================================================================

class TestAuthenticateUserFunction:
    """auth.models.authenticate_user 函数测试。"""

    def test_authenticate_success(self, sample_user_with_hash):
        """正确凭证认证成功。"""
        from auth.models import authenticate_user

        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

        user = authenticate_user("testuser", "correct_password")
        assert user is not None
        assert user["username"] == "testuser"
        assert "password_hash" not in user  # 已脱敏

    def test_authenticate_wrong_password(self, sample_user_with_hash):
        """错误密码认证失败。"""
        from auth.models import authenticate_user

        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

        assert authenticate_user("testuser", "wrong") is None

    def test_authenticate_user_not_found(self):
        """用户不存在认证失败。"""
        from auth.models import authenticate_user

        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = None

        assert authenticate_user("nobody", "pass") is None

    def test_authenticate_disabled(self, disabled_user_dict):
        """禁用用户认证失败。"""
        from auth.models import authenticate_user

        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(disabled_user_dict)

        assert authenticate_user("disabled_user", "any_password") is None
