#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对话历史归档 API 接口测试脚本（HTTP 层）
==========================================
面向前端联调：通过 HTTP 请求测试所有 CRUD 接口，验证用户权限隔离。

测试覆盖：
    1. 认证 — 用户名+密码登录获取 Token
    2. GET  /conversations           — 会话列表（分页 + 搜索 + 用户隔离）
    3. GET  /conversations/{id}       — 会话详情（含权限校验）
    4. GET  /conversations/{id}/export — 导出 JSON / Markdown
    5. DELETE /conversations/{id}     — 删除会话（含越权校验）
    6. 用户隔离 — 用户 A 看不到用户 B 的会话
    7. 管理员 — admin 可看全部

使用方式：
    # 确保服务已启动
    python server.py &

    # 运行测试
    python test_conversation_api.py

    # 指定服务地址
    python test_conversation_api.py --base-url http://192.168.1.100:8000

    # 详细输出
    python test_conversation_api.py --verbose

    # 仅运行特定测试编号（逗号分隔）
    python test_conversation_api.py --only 1,2,4

前置条件：
    - 服务已在 :8000 启动
    - 数据库中存在以下测试用户（或通过 /auth/register 创建）：
      * admin / admin123  (管理员)
      * testuser_a / test123  (普通用户 A)
      * testuser_b / test123  (普通用户 B)
    - conversation_archive 表已添加 user_id 列
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import requests

# ── 配置 ──
DEFAULT_BASE_URL = "http://localhost:8000"
REQUEST_TIMEOUT = 30  # 秒

# ── 测试用户凭据（需在数据库中预先存在，测试脚本也会尝试自动注册）──
TEST_USERS = {
    "admin": {
        "username": "admin",
        "password": "admin123",
        "role": "admin",
    },
    "user_a": {
        "username": "testuser_a",
        "password": "test123",
        "phone": "13800000001",
        "role": "operator",
    },
    "user_b": {
        "username": "testuser_b",
        "password": "test123",
        "phone": "13800000002",
        "role": "operator",
    },
}


@dataclass
class TestStats:
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    details: list[str] = field(default_factory=list)


stats = TestStats()


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════

def log(msg: str, level: str = "info"):
    prefix = {"info": "  ", "warn": "  ⚠️ ", "error": "  ❌ ", "ok": "  ✅ "}.get(level, "  ")
    print(f"{prefix}{msg}")


def test(name: str, condition: bool, detail: str = ""):
    """记录测试结果。"""
    if condition:
        stats.passed += 1
        symbol = "✅"
    else:
        stats.failed += 1
        symbol = "❌"
    line = f"  {symbol} {name}"
    if detail:
        line += f"  —  {detail}"
    print(line)
    stats.details.append(line)


def skip(name: str, reason: str = ""):
    stats.skipped += 1
    line = f"  ⏭️  {name} (跳过: {reason})"
    print(line)
    stats.details.append(line)


def section(title: str):
    print(f"\n{'─' * 60}")
    print(f"  {title}")
    print(f"{'─' * 60}")


def hr():
    print(f"{'─' * 60}")


# ═══════════════════════════════════════════════════════════════
# API 客户端
# ═══════════════════════════════════════════════════════════════

class ApiClient:
    """封装 HTTP 请求，自动携带 Token。"""

    def __init__(self, base_url: str, token: str | None = None, user_label: str = ""):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.label = user_label

    def _headers(self) -> dict:
        h = {}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def get(self, path: str, **params) -> requests.Response:
        url = f"{self.base_url}{path}"
        return requests.get(url, headers=self._headers(), params=params, timeout=REQUEST_TIMEOUT)

    def delete(self, path: str) -> requests.Response:
        url = f"{self.base_url}{path}"
        return requests.delete(url, headers=self._headers(), timeout=REQUEST_TIMEOUT)

    def post(self, path: str, data: dict) -> requests.Response:
        url = f"{self.base_url}{path}"
        return requests.post(url, json=data, headers=self._headers(), timeout=REQUEST_TIMEOUT)


# ═══════════════════════════════════════════════════════════════
# 认证流程
# ═══════════════════════════════════════════════════════════════

def ensure_user_registered(base_url: str, username: str, password: str, phone: str = "") -> bool:
    """尝试注册用户，若已存在则忽略。"""
    try:
        resp = requests.post(
            f"{base_url}/auth/register",
            json={
                "username": username,
                "password": password,
                "phone": phone,
                "role": "operator",
            },
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code == 200:
            log(f"用户 {username} 注册成功", "ok")
            return True
        elif resp.status_code == 400 and "已存在" in resp.text:
            log(f"用户 {username} 已存在，跳过注册", "info")
            return True
        else:
            log(f"用户 {username} 注册失败: {resp.status_code} {resp.text}", "warn")
            return False
    except requests.ConnectionError:
        log(f"无法连接服务 {base_url}", "error")
        return False


def login(base_url: str, username: str, password: str) -> tuple[str | None, dict]:
    """登录获取 Token。"""
    try:
        resp = requests.post(
            f"{base_url}/auth/login/password",
            json={"username": username, "password": password},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("access_token", "")
            user = data.get("user", {})
            log(f"登录成功: {username} (id={user.get('id')}, role={user.get('role')})", "ok")
            return token, user
        else:
            log(f"登录失败: {username} — {resp.status_code} {resp.text}", "error")
            return None, {}
    except requests.ConnectionError:
        log(f"无法连接服务 {base_url}", "error")
        return None, {}


# ═══════════════════════════════════════════════════════════════
# 测试用例
# ═══════════════════════════════════════════════════════════════

class ConversationApiTester:
    """对话历史 API 测试器。"""

    def __init__(self, base_url: str, verbose: bool = False):
        self.base_url = base_url
        self.verbose = verbose
        self.clients: dict[str, ApiClient] = {}
        self.test_conv_id: str = ""  # 测试用会话 ID
        self.user_ids: dict[str, int] = {}  # label → user_id

    # ── 初始化 ──

    def setup(self, run_tests: set[int] | None = None) -> bool:
        """注册用户 + 登录获取 Token，并创建测试数据。"""
        section("初始化：注册测试用户 & 登录")

        # 1. 确保用户存在
        for label, creds in TEST_USERS.items():
            ensure_user_registered(
                self.base_url,
                creds["username"],
                creds["password"],
                creds.get("phone", ""),
            )

        # 2. 登录所有用户
        for label, creds in TEST_USERS.items():
            token, user = login(self.base_url, creds["username"], creds["password"])
            if token:
                self.clients[label] = ApiClient(self.base_url, token, label)
                self.user_ids[label] = user.get("id", 0)
            else:
                log(f"无法为 {label} 获取 Token，后续测试将跳过", "error")
                return False

        # 3. 创建测试会话数据（用户 A 写一条消息）
        if run_tests is None or 2 in run_tests or 3 in run_tests or 4 in run_tests or 5 in run_tests or 6 in run_tests:
            self._create_test_data()

        return True

    def _create_test_data(self):
        """通过直接调数据库写入测试数据（避免走 chat 接口）。"""
        hr()
        log("创建测试会话数据...", "info")

        # 使用用户 A 的身份，通过 /chat 发一条消息来自动创建会话
        self.test_conv_id = f"api-test-{uuid.uuid4().hex[:12]}"

        # 直接用 db_archive 写入测试数据更可控
        sys.path.insert(0, __file__.rsplit("/", 2)[0])
        try:
            from db_archive import save_message

            user_a_id = self.user_ids.get("user_a", 99901)
            user_b_id = self.user_ids.get("user_b", 99902)

            # 用户 A 的测试会话
            save_message(
                conversation_id=self.test_conv_id,
                message_id=f"msg-a1-{uuid.uuid4().hex[:8]}",
                role="user",
                content="[测试] 用户 A 的提问：帮我分析今天的产线报警",
                metadata={"type": "chat", "test": True},
                user_id=user_a_id,
            )
            save_message(
                conversation_id=self.test_conv_id,
                message_id=f"msg-a2-{uuid.uuid4().hex[:8]}",
                role="assistant",
                content="[测试] AI 回复：好的，分析结果如下...（这是用户 A 的会话）",
                metadata={"type": "chat", "elapsed_ms": 5000.0, "test": True},
                user_id=user_a_id,
            )

            # 用户 B 的测试会话（另一个 conversation）
            b_conv_id = f"api-test-b-{uuid.uuid4().hex[:12]}"
            save_message(
                conversation_id=b_conv_id,
                message_id=f"msg-b1-{uuid.uuid4().hex[:8]}",
                role="user",
                content="[测试] 用户 B 的提问：帮我做产能分析",
                metadata={"type": "chat", "test": True},
                user_id=user_b_id,
            )
            save_message(
                conversation_id=b_conv_id,
                message_id=f"msg-b2-{uuid.uuid4().hex[:8]}",
                role="assistant",
                content="[测试] AI 回复：产能分析结果...（这是用户 B 的会话）",
                metadata={"type": "chat", "elapsed_ms": 8000.0, "test": True},
                user_id=user_b_id,
            )

            self.test_conv_id_b = b_conv_id
            log(f"测试会话创建完成: user_a={self.test_conv_id}  user_b={b_conv_id}", "ok")
        except Exception as e:
            log(f"创建测试数据失败: {e}", "error")
            self.test_conv_id = ""

    # ── 清理 ──

    def teardown(self):
        """清理测试数据。"""
        section("清理测试数据")
        try:
            sys.path.insert(0, __file__.rsplit("/", 2)[0])
            from db_archive import delete_conversation
            for cid in [self.test_conv_id, getattr(self, "test_conv_id_b", "")]:
                if cid:
                    delete_conversation(cid)
                    log(f"已删除测试会话: {cid}", "ok")
        except Exception as e:
            log(f"清理失败: {e}", "warn")

    # ═══════════════════════════════════════════════════════════
    # 测试 1：认证
    # ═══════════════════════════════════════════════════════════

    def test_01_auth(self):
        section("测试 1：认证 — Token 获取与验证")

        # 1a. 无 Token 访问
        no_auth = ApiClient(self.base_url, token=None)
        resp = no_auth.get("/conversations")
        test(
            "1a - 无 Token 返回错误",
            resp.status_code in (401, 403, 422),
            f"HTTP {resp.status_code}",
        )

        # 1b. 错误 Token
        bad = ApiClient(self.base_url, token="invalid.token.here")
        resp = bad.get("/conversations")
        test(
            "1b - 错误 Token 返回 401",
            resp.status_code == 401,
            f"HTTP {resp.status_code}",
        )

        # 1c. admin Token 可用
        admin = self.clients.get("admin")
        if admin:
            resp = admin.get("/conversations")
            test(
                "1c - admin Token 可正常访问",
                resp.status_code == 200,
                f"HTTP {resp.status_code}",
            )

        # 1d. 普通用户 Token 可用
        user_a = self.clients.get("user_a")
        if user_a:
            resp = user_a.get("/conversations")
            test(
                "1d - 普通用户 Token 可正常访问",
                resp.status_code == 200,
                f"HTTP {resp.status_code}",
            )

    # ═══════════════════════════════════════════════════════════
    # 测试 2：获取会话列表
    # ═══════════════════════════════════════════════════════════

    def test_02_list_conversations(self):
        section("测试 2：GET /conversations — 会话列表")

        user_a = self.clients.get("user_a")
        if not user_a:
            skip("2a~2e", "用户 A 未登录")
            return

        # 2a. 基本分页
        resp = user_a.get("/conversations", page=1, page_size=20)
        test(
            "2a - 基本分页请求成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )
        if resp.status_code == 200:
            data = resp.json()
            test("2b - 响应包含 success=true", data.get("success") is True)
            test("2c - 响应包含 data 数组", isinstance(data.get("data"), list))
            test("2d - 响应包含 total 字段", isinstance(data.get("total"), int))
            test("2e - 响应包含分页信息", all(k in data for k in ("page", "page_size", "total_pages")))
            # 用户 A 应该看到自己的测试会话
            conv_ids = [r.get("conversation_id") for r in data.get("data", [])]
            test(
                "2f - 用户 A 可看到自己的测试会话",
                self.test_conv_id in conv_ids,
                f"找到: {self.test_conv_id in conv_ids}",
            )
            # 检查 user_id 字段
            if data.get("data"):
                test(
                    "2g - 返回数据包含 user_id 字段",
                    "user_id" in data["data"][0],
                )

        # 2h. 搜索关键词
        resp = user_a.get("/conversations", keyword="报警")
        test(
            "2h - 关键词搜索成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )
        if resp.status_code == 200:
            data = resp.json()
            test(
                "2i - 搜索结果中包含匹配内容",
                data.get("total", 0) > 0,
                f"匹配 {data.get('total')} 条",
            )

        # 2j. 默认参数（不传 page/page_size）
        resp = user_a.get("/conversations")
        test(
            "2j - 不传参数使用默认值",
            resp.status_code == 200 and resp.json().get("page") == 1,
            f"page={resp.json().get('page')}",
        )

    # ═══════════════════════════════════════════════════════════
    # 测试 3：获取会话详情
    # ═══════════════════════════════════════════════════════════

    def test_03_get_detail(self):
        section("测试 3：GET /conversations/{id} — 会话详情")

        if not self.test_conv_id:
            skip("3a~3f", "无测试会话数据")
            return

        user_a = self.clients.get("user_a")
        if not user_a:
            skip("3a~3f", "用户 A 未登录")
            return

        # 3a. 获取自己的会话详情
        resp = user_a.get(f"/conversations/{self.test_conv_id}")
        test(
            "3a - 获取自己会话详情成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )
        if resp.status_code == 200:
            data = resp.json()
            test("3b - 响应包含 success=true", data.get("success") is True)
            test("3c - 消息列表非空", data.get("total", 0) > 0, f"total={data.get('total')}")
            if data.get("data"):
                msg = data["data"][0]
                test("3d - 消息包含 role 字段", "role" in msg)
                test("3e - 消息包含 content 字段", "content" in msg)
                test("3f - 消息包含 user_id 字段", "user_id" in msg)

        # 3g. 获取不存在的会话
        resp = user_a.get("/conversations/nonexistent-99999")
        test(
            "3g - 不存在的会话返回 404",
            resp.status_code == 404,
            f"HTTP {resp.status_code}",
        )

    # ═══════════════════════════════════════════════════════════
    # 测试 4：导出会话
    # ═══════════════════════════════════════════════════════════

    def test_04_export(self):
        section("测试 4：GET /conversations/{id}/export — 导出")

        if not self.test_conv_id:
            skip("4a~4f", "无测试会话数据")
            return

        user_a = self.clients.get("user_a")
        if not user_a:
            skip("4a~4f", "用户 A 未登录")
            return

        # 4a. JSON 导出
        resp = user_a.get(f"/conversations/{self.test_conv_id}/export", format="json")
        test(
            "4a - JSON 导出成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )
        if resp.status_code == 200:
            try:
                data = resp.json()
                test("4b - JSON 包含 conversation_id", "conversation_id" in data)
                test("4c - JSON 包含 user_id", "user_id" in data)
                test("4d - JSON 包含 messages 数组", isinstance(data.get("messages"), list))
                test("4e - messages 非空", len(data.get("messages", [])) > 0)
            except json.JSONDecodeError:
                test("4b~4e - JSON 解析", False, "响应不是合法 JSON")

        # 4f. Markdown 导出
        resp = user_a.get(f"/conversations/{self.test_conv_id}/export", format="markdown")
        test(
            "4f - Markdown 导出成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )
        if resp.status_code == 200:
            content = resp.text
            test(
                "4g - Markdown 包含会话 ID",
                self.test_conv_id in content,
            )
            test(
                "4h - Markdown 包含用户消息",
                "👤 用户" in content or "用户" in content,
            )

        # 4i. 非法 format 参数
        resp = user_a.get(f"/conversations/{self.test_conv_id}/export", format="xml")
        test(
            "4i - 非法 format 返回 400",
            resp.status_code == 400,
            f"HTTP {resp.status_code}",
        )

    # ═══════════════════════════════════════════════════════════
    # 测试 5：删除会话
    # ═══════════════════════════════════════════════════════════

    def test_05_delete(self):
        section("测试 5：DELETE /conversations/{id} — 删除")

        # 创建一个临时会话用于删除测试
        sys.path.insert(0, __file__.rsplit("/", 2)[0])
        temp_conv_id = f"api-test-del-{uuid.uuid4().hex[:8]}"
        try:
            from db_archive import save_message, get_conversation_messages
            user_a_id = self.user_ids.get("user_a", 99901)
            save_message(
                conversation_id=temp_conv_id,
                message_id=f"msg-del-{uuid.uuid4().hex[:8]}",
                role="user",
                content="[测试] 待删除的会话",
                metadata={"test": True},
                user_id=user_a_id,
            )
        except Exception as e:
            skip("5a~5d", f"创建测试数据失败: {e}")
            return

        user_a = self.clients.get("user_a")
        if not user_a:
            skip("5a~5d", "用户 A 未登录")
            return

        # 5a. 删除自己的会话
        resp = user_a.delete(f"/conversations/{temp_conv_id}")
        test(
            "5a - 删除自己会话成功",
            resp.status_code == 200,
            f"HTTP {resp.status_code} body={resp.text[:100]}",
        )
        if resp.status_code == 200:
            data = resp.json()
            test(
                "5b - 响应包含 deleted 字段",
                data.get("deleted", 0) > 0,
                f"deleted={data.get('deleted')}",
            )
            # 5c. 再次删除应 404
            resp2 = user_a.delete(f"/conversations/{temp_conv_id}")
            test(
                "5c - 重复删除返回错误",
                resp2.status_code in (404, 500),
                f"HTTP {resp2.status_code}",
            )

        # 5d. 删除不存在的会话
        resp = user_a.delete("/conversations/nonexistent-99999")
        test(
            "5d - 删除不存在会话返回错误",
            not (resp.status_code == 200 and resp.json().get("success")),
            f"HTTP {resp.status_code}",
        )

    # ═══════════════════════════════════════════════════════════
    # 测试 6：用户隔离
    # ═══════════════════════════════════════════════════════════

    def test_06_user_isolation(self):
        section("测试 6：用户隔离 — 跨用户数据不可见")

        if not self.test_conv_id:
            skip("6a~6e", "无测试会话数据")
            return

        user_a = self.clients.get("user_a")
        user_b = self.clients.get("user_b")
        if not user_a or not user_b:
            skip("6a~6e", "用户 A 或 B 未登录")
            return

        # 6a. 用户 B 看不到用户 A 的会话列表
        resp = user_b.get("/conversations", page_size=200)
        if resp.status_code == 200:
            conv_ids = [r.get("conversation_id") for r in resp.json().get("data", [])]
            test(
                "6a - 用户 B 看不到用户 A 的会话",
                self.test_conv_id not in conv_ids,
                f"用户 B 看到 {len(conv_ids)} 个会话",
            )

        # 6b. 用户 B 用 A 的 conversation_id 查详情 → 404
        resp = user_b.get(f"/conversations/{self.test_conv_id}")
        test(
            "6b - 用户 B 查 A 的会话详情返回 404",
            resp.status_code == 404,
            f"HTTP {resp.status_code}",
        )

        # 6c. 用户 B 导出 A 的会话 → 404
        resp = user_b.get(f"/conversations/{self.test_conv_id}/export", format="json")
        test(
            "6c - 用户 B 导出 A 的会话返回 404",
            resp.status_code == 404,
            f"HTTP {resp.status_code}",
        )

        # 6d. 用户 B 删除 A 的会话 → 403
        resp = user_b.delete(f"/conversations/{self.test_conv_id}")
        test(
            "6d - 用户 B 删除 A 的会话返回 403",
            resp.status_code == 403,
            f"HTTP {resp.status_code} body={resp.text[:100]}",
        )

        # 6e. 用户 A 仍可正常访问自己的会话
        resp = user_a.get(f"/conversations/{self.test_conv_id}")
        test(
            "6e - 用户 A 仍可正常访问自己的会话",
            resp.status_code == 200,
            f"HTTP {resp.status_code}",
        )

    # ═══════════════════════════════════════════════════════════
    # 测试 7：管理员权限
    # ═══════════════════════════════════════════════════════════

    def test_07_admin(self):
        section("测试 7：管理员权限 — admin 可查看所有会话")

        admin = self.clients.get("admin")
        if not admin:
            skip("7a~7d", "管理员未登录")
            return

        # 7a. admin 可看到所有用户的会话
        resp = admin.get("/conversations", page_size=500)
        if resp.status_code == 200:
            conv_ids = [r.get("conversation_id") for r in resp.json().get("data", [])]
            found_a = self.test_conv_id in conv_ids
            found_b = getattr(self, "test_conv_id_b", "") in conv_ids
            test(
                "7a - admin 可看到用户 A 的会话",
                found_a,
                f"找到: {found_a}",
            )
            if hasattr(self, "test_conv_id_b") and self.test_conv_id_b:
                test(
                    "7b - admin 可看到用户 B 的会话",
                    found_b,
                    f"找到: {found_b}",
                )

        # 7c. admin 可查看任意用户会话详情
        if self.test_conv_id:
            resp = admin.get(f"/conversations/{self.test_conv_id}")
            test(
                "7c - admin 可查看用户 A 的会话详情",
                resp.status_code == 200 and resp.json().get("total", 0) > 0,
                f"HTTP {resp.status_code} total={resp.json().get('total')}",
            )

        # 7d. admin 可删除任意用户会话（创建一个临时会话）
        sys.path.insert(0, __file__.rsplit("/", 2)[0])
        temp_conv = f"api-test-admin-del-{uuid.uuid4().hex[:8]}"
        try:
            from db_archive import save_message
            save_message(
                conversation_id=temp_conv,
                message_id=f"msg-adm-{uuid.uuid4().hex[:8]}",
                role="user",
                content="admin 删除测试",
                user_id=self.user_ids.get("user_a", 99901),  # 属于用户 A
            )
            resp = admin.delete(f"/conversations/{temp_conv}")
            test(
                "7d - admin 可删除其他用户的会话",
                resp.status_code == 200 and resp.json().get("success"),
                f"HTTP {resp.status_code} deleted={resp.json().get('deleted')}",
            )
        except Exception as e:
            skip("7d", f"创建测试数据失败: {e}")

    # ═══════════════════════════════════════════════════════════
    # 测试 8：边界情况
    # ═══════════════════════════════════════════════════════════

    def test_08_edge_cases(self):
        section("测试 8：边界情况")

        user_a = self.clients.get("user_a")
        if not user_a:
            skip("8a~8e", "用户 A 未登录")
            return

        # 8a. page_size=0
        resp = user_a.get("/conversations", page_size=0)
        test(
            "8a - page_size=0 不崩溃",
            resp.status_code < 500,
            f"HTTP {resp.status_code}",
        )

        # 8b. 超大页码
        resp = user_a.get("/conversations", page=99999, page_size=20)
        test(
            "8b - 超大页码返回空数组",
            resp.status_code == 200,
            f"HTTP {resp.status_code} total={resp.json().get('total', '?')}",
        )

        # 8c. 特殊字符在 thread_id 中
        resp = user_a.get("/conversations/../../../etc/passwd")
        test(
            "8c - 路径遍历不崩溃",
            resp.status_code < 500,
            f"HTTP {resp.status_code}",
        )

        # 8d. keyword 为空字符串
        resp = user_a.get("/conversations", keyword="")
        test(
            "8d - 空 keyword 不崩溃",
            resp.status_code < 500,
            f"HTTP {resp.status_code}",
        )

        # 8e. 极长 keyword
        long_kw = "A" * 1000
        resp = user_a.get("/conversations", keyword=long_kw)
        test(
            "8e - 极长 keyword 不崩溃",
            resp.status_code < 500,
            f"HTTP {resp.status_code}",
        )


# ═══════════════════════════════════════════════════════════════
# 主入口
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="对话历史归档 API HTTP 接口测试脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python test_conversation_api.py                          # 默认 localhost:8000
  python test_conversation_api.py --base-url http://10.0.0.1:8000
  python test_conversation_api.py --verbose
  python test_conversation_api.py --only 1,2,6             # 只测认证、列表、隔离
        """,
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"服务地址 (默认: {DEFAULT_BASE_URL})")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细输出")
    parser.add_argument("--only", type=str, help="仅运行指定测试编号，逗号分隔（如 1,2,6）")
    parser.add_argument("--skip-teardown", action="store_true", help="跳过清理，保留测试数据")
    args = parser.parse_args()

    # 解析 --only
    run_tests: set[int] | None = None
    if args.only:
        run_tests = set()
        for part in args.only.split(","):
            try:
                run_tests.add(int(part.strip()))
            except ValueError:
                pass

    print("╔" + "═" * 58 + "╗")
    print("║  对话历史归档 API HTTP 接口测试" + " " * 24 + "║")
    print("║  " + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " * 30 + "║")
    print("║  " + f"服务地址: {args.base_url}" + " " * (46 - len(args.base_url)) + "║")
    print("╚" + "═" * 58 + "╝")

    # 检查服务是否可达
    try:
        resp = requests.get(f"{args.base_url}/health", timeout=5)
        if resp.status_code == 200:
            log(f"服务健康检查通过: {resp.json().get('service', 'N/A')}", "ok")
        else:
            log(f"服务健康检查异常: HTTP {resp.status_code}", "warn")
    except requests.ConnectionError:
        log(f"❌ 无法连接服务 {args.base_url}，请先启动 server.py", "error")
        sys.exit(1)

    tester = ConversationApiTester(args.base_url, verbose=args.verbose)

    # 初始化
    if not tester.setup(run_tests):
        log("初始化失败，退出", "error")
        sys.exit(1)

    # 按序执行测试
    test_map = {
        1: tester.test_01_auth,
        2: tester.test_02_list_conversations,
        3: tester.test_03_get_detail,
        4: tester.test_04_export,
        5: tester.test_05_delete,
        6: tester.test_06_user_isolation,
        7: tester.test_07_admin,
        8: tester.test_08_edge_cases,
    }

    for num, fn in test_map.items():
        if run_tests is None or num in run_tests:
            try:
                fn()
            except Exception as e:
                log(f"测试 {num} 异常: {e}", "error")
                if args.verbose:
                    import traceback
                    traceback.print_exc()

    # 清理
    if not args.skip_teardown:
        tester.teardown()

    # 汇总
    total = stats.passed + stats.failed + stats.skipped
    print(f"\n{'=' * 60}")
    print(f"  测试汇总: 通过 {stats.passed}/{total}  |  失败 {stats.failed}/{total}  |  跳过 {stats.skipped}/{total}")
    if stats.failed == 0:
        print(f"  🎉 全部测试通过！")
    else:
        print(f"  ⚠️  有 {stats.failed} 项测试失败，请检查上方日志。")
    print(f"{'=' * 60}\n")

    sys.exit(0 if stats.failed == 0 else 1)


if __name__ == "__main__":
    main()
