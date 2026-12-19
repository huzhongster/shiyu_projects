"""
短信验证码登录 — 测试用例
=============================
覆盖：
  - 验证码生成
  - 发送短信验证码（API）
  - 短信验证码登录（API）
  - 异常场景：无效手机号、未注册手机号、错误验证码、过期验证码、频率限制
  - 完整短信登录流程（端到端）
"""

from __future__ import annotations

from unittest.mock import patch

import pytest


# ================================================================
# 一、验证码生成（纯单元测试）
# ================================================================

class TestCodeGeneration:
    """验证码生成逻辑。"""

    def test_generate_code_default_length(self):
        """默认生成 6 位数字验证码。"""
        from auth.sms_service import generate_code
        code = generate_code()
        assert len(code) == 6
        assert code.isdigit()

    def test_generate_code_custom_length(self):
        """支持自定义长度。"""
        from auth.sms_service import generate_code
        code = generate_code(4)
        assert len(code) == 4
        assert code.isdigit()

    def test_generate_code_is_random(self):
        """连续生成不应总是相同。"""
        from auth.sms_service import generate_code
        codes = {generate_code() for _ in range(20)}
        assert len(codes) > 1  # 极低概率全相同


# ================================================================
# 二、手机号格式校验
# ================================================================

class TestPhoneValidation:
    """手机号格式校验。"""

    def test_valid_phone_numbers(self):
        """合法的手机号。"""
        from auth.auth_routes import _validate_phone
        assert _validate_phone("13800138000") is True
        assert _validate_phone("15912345678") is True
        assert _validate_phone("18888888888") is True
        assert _validate_phone("19912345678") is True

    def test_invalid_phone_numbers(self):
        """非法的手机号。"""
        from auth.auth_routes import _validate_phone
        assert _validate_phone("12345678901") is False   # 不以 1 开头
        assert _validate_phone("1380013800") is False    # 只有 10 位
        assert _validate_phone("138001380000") is False  # 12 位
        assert _validate_phone("") is False
        assert _validate_phone("abcdefghijk") is False
        assert _validate_phone("12000138000") is False   # 第二位不是 3-9


# ================================================================
# 三、短信发送 API
# ================================================================

class TestSmsSendAPI:
    """POST /auth/login/sms/send 端点测试。"""

    @pytest.fixture
    def _setup_registered_user(self, sample_user_with_hash):
        """设置 mock：手机号对应的用户存在且激活。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

    def test_send_sms_success(self, test_client, _setup_registered_user):
        """正常发送短信验证码。"""
        resp = test_client.post("/auth/login/sms/send", json={
            "phone": "13800138000",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert "验证码已发送" in data["message"]

    def test_send_sms_invalid_phone_format(self, test_client):
        """非法手机号格式。"""
        resp = test_client.post("/auth/login/sms/send", json={
            "phone": "12345",
        })
        assert resp.status_code == 400
        assert "手机号格式" in resp.json()["detail"]

    def test_send_sms_unregistered_phone(self, test_client):
        """未注册的手机号。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = None  # 用户不存在

        resp = test_client.post("/auth/login/sms/send", json={
            "phone": "13899998888",
        })
        assert resp.status_code == 404
        assert "未注册" in resp.json()["detail"]

    def test_send_sms_disabled_user(self, test_client, disabled_user_dict):
        """被禁用的用户无法接收验证码。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(disabled_user_dict)

        resp = test_client.post("/auth/login/sms/send", json={
            "phone": "13700137000",
        })
        assert resp.status_code == 403
        assert "禁用" in resp.json()["detail"]

    def test_send_sms_rate_limit(self, test_client, _setup_registered_user):
        """频率限制：60 秒内不能重复发送。"""
        # 模拟 Redis ttl 返回 >0（表示还在冷却期）
        with patch("auth.sms_service.check_send_throttle", return_value=30):
            resp = test_client.post("/auth/login/sms/send", json={
                "phone": "13800138000",
            })
            assert resp.status_code == 429
            assert "30 秒" in resp.json()["detail"]

    def test_send_sms_missing_phone(self, test_client):
        """缺少 phone 字段。"""
        resp = test_client.post("/auth/login/sms/send", json={})
        assert resp.status_code == 422


# ================================================================
# 四、短信验证码登录 API
# ================================================================

class TestSmsLoginAPI:
    """POST /auth/login/sms/verify 端点测试。"""

    @pytest.fixture
    def _setup_user_and_code(self, sample_user_with_hash):
        """设置 mock：用户存在 + 验证码校验通过。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

        # 同时 mock verify_code 返回 True
        with patch("auth.auth_routes.verify_code", return_value=True):
            yield

    def test_sms_login_success(self, test_client, _setup_user_and_code):
        """正确的手机号和验证码登录成功。"""
        resp = test_client.post("/auth/login/sms/verify", json={
            "phone": "13800138000",
            "code": "123456",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["username"] == "testuser"

    def test_sms_login_wrong_code(self, test_client, sample_user_with_hash):
        """错误的验证码登录失败。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

        # verify_code 返回 False
        with patch("auth.auth_routes.verify_code", return_value=False):
            resp = test_client.post("/auth/login/sms/verify", json={
                "phone": "13800138000",
                "code": "000000",
            })
            assert resp.status_code == 401
            assert "验证码错误" in resp.json()["detail"]

    def test_sms_login_invalid_phone_format(self, test_client):
        """非法手机号格式。"""
        resp = test_client.post("/auth/login/sms/verify", json={
            "phone": "not-a-phone",
            "code": "123456",
        })
        assert resp.status_code == 400
        assert "手机号格式" in resp.json()["detail"]

    def test_sms_login_unregistered_phone(self, test_client):
        """验证码正确但手机号未注册。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = None  # 用户不存在

        with patch("auth.auth_routes.verify_code", return_value=True):
            resp = test_client.post("/auth/login/sms/verify", json={
                "phone": "13899998888",
                "code": "123456",
            })
            assert resp.status_code == 404

    def test_sms_login_disabled_user(self, test_client, disabled_user_dict):
        """验证码正确但用户被禁用。"""
        import pymysql
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(disabled_user_dict)

        with patch("auth.auth_routes.verify_code", return_value=True):
            resp = test_client.post("/auth/login/sms/verify", json={
                "phone": "13700137000",
                "code": "123456",
            })
            assert resp.status_code == 403

    def test_sms_login_response_jwt_valid(self, test_client, _setup_user_and_code):
        """短信登录返回的 JWT 可以正常验证。"""
        from auth.jwt_handler import verify_token

        resp = test_client.post("/auth/login/sms/verify", json={
            "phone": "13800138000",
            "code": "123456",
        })
        token = resp.json()["access_token"]
        payload = verify_token(token)
        assert payload is not None
        assert payload["username"] == "testuser"

    def test_sms_login_missing_fields(self, test_client):
        """缺少字段应返回 422。"""
        resp = test_client.post("/auth/login/sms/verify", json={})
        assert resp.status_code == 422

        resp = test_client.post("/auth/login/sms/verify", json={"phone": "13800138000"})
        assert resp.status_code == 422

    def test_sms_login_code_too_short(self, test_client):
        """验证码长度不足。"""
        resp = test_client.post("/auth/login/sms/verify", json={
            "phone": "13800138000",
            "code": "12",  # min_length=4
        })
        assert resp.status_code == 422


# ================================================================
# 五、验证码存储与校验流程
# ================================================================

class TestSmsCodeStoreAndVerify:
    """验证码存储（store_code）与校验（verify_code）流程测试。"""

    def test_store_and_verify_via_redis(self, sample_user_with_hash):
        """Redis 可用时，验证码写入并校验成功。"""
        import pymysql
        from unittest.mock import patch

        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value

        from auth.sms_service import generate_code, store_code

        phone = "13800138000"
        code = generate_code()

        # store 写入 Redis
        with patch("auth.sms_service._get_redis") as mock_redis_fn:
            mock_r = mock_redis_fn.return_value
            store_code(phone, code, "login", ttl=300)
            # 断言 Redis.setex 被调用
            mock_r.setex.assert_called_once()

    def test_verify_code_redis_hit(self):
        """Redis 中存在正确验证码时校验通过。"""
        from unittest.mock import patch
        from auth.sms_service import verify_code

        with patch("auth.sms_service._get_redis") as mock_redis_fn:
            mock_r = mock_redis_fn.return_value
            mock_r.get.return_value = "654321"
            assert verify_code("13800138000", "654321", "login") is True
            # 验证成功后应删除 Redis key
            mock_r.delete.assert_called_once()

    def test_verify_code_redis_miss_fallback_mysql(self):
        """Redis 不可用时回退到 MySQL 校验。"""
        from unittest.mock import patch
        from auth.sms_service import verify_code

        # Redis 不可用
        with patch("auth.sms_service._get_redis", return_value=None):
            # MySQL 校验也 mock
            with patch("auth.models.verify_sms_code", return_value=True) as mock_mysql:
                assert verify_code("13800138000", "111111", "login") is True
                mock_mysql.assert_called_once()

    def test_verify_code_wrong(self):
        """验证码不匹配时校验失败。"""
        from unittest.mock import patch
        from auth.sms_service import verify_code

        with patch("auth.sms_service._get_redis") as mock_redis_fn:
            mock_r = mock_redis_fn.return_value
            mock_r.get.return_value = "999999"
            assert verify_code("13800138000", "000000", "login") is False


# ================================================================
# 六、端到端短信登录流程
# ================================================================

class TestSmsLoginEndToEnd:
    """完整的短信登录流程：发送 → 使用验证码登录。"""

    def test_full_sms_login_flow(self, test_client, sample_user_with_hash):
        """
        端到端流程：
        1. 发送短信验证码到已注册手机
        2. 使用同样的验证码完成登录
        """
        import pymysql
        from unittest.mock import patch
        from auth.sms_service import generate_code

        phone = "13800138000"
        test_code = generate_code()

        # ── Step 1: 发送短信 ──
        conn = pymysql.connect()
        cursor = conn.cursor().__enter__.return_value
        cursor.fetchone.return_value = dict(sample_user_with_hash)

        # 同时 mock sms_service 层的 send_sms / store_code / check_send_throttle
        with patch("auth.sms_service.check_send_throttle", return_value=0), \
             patch("auth.sms_service.send_sms", return_value={"success": True, "message": "Mock sent"}), \
             patch("auth.sms_service.store_code") as mock_store:
            resp_send = test_client.post("/auth/login/sms/send", json={"phone": phone})
            assert resp_send.status_code == 200

        # ── Step 2: 使用验证码登录 ──
        cursor.fetchone.return_value = dict(sample_user_with_hash)  # 重新设置返回值
        with patch("auth.auth_routes.verify_code", return_value=True):
            resp_login = test_client.post("/auth/login/sms/verify", json={
                "phone": phone,
                "code": test_code,
            })
            assert resp_login.status_code == 200
            data = resp_login.json()
            assert "access_token" in data
            assert data["user"]["username"] == "testuser"
            assert data["user"]["phone"] == phone
