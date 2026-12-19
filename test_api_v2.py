#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
接口改造测试用例 (v2.0 — 2026-06-28)
=====================================
覆盖本次改造的全部新增/修改接口：

  Phase 1  — users 表 enterprise 字段
  Phase 2  — 用户列表多条件查询 + RBAC 权限放开
  Phase 3  — GET /api/roles/{role_id}/users（角色下用户查询）
  Phase 4  — 注册自动分配 operator 角色 + 菜单/角色兜底 BUG 修复
  Phase 5  — 数据源列表分页 + 多维筛选

使用方式：
    # 先启动服务
    python server.py

    # 再运行测试（需安装 requests）
    pip install requests
    python test_api_v2.py

    # 或指定 Base URL
    BASE_URL=http://10.0.0.1:8000 python test_api_v2.py

环境变量:
    BASE_URL   — 服务地址（默认 http://127.0.0.1:8000）
    TEST_PHONE — 测试用手机号（默认 13800000001，需短信服务可用）
"""

from __future__ import annotations

import os
import sys
import json
import time
from typing import Any

import requests

# ── 配置 ─────────────────────────────────────────

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000")
TEST_PHONE = os.environ.get("TEST_PHONE", "13800000001")

# 测试用户（每次运行使用唯一后缀，避免冲突）
SUFFIX = str(int(time.time()))[-6:]
TEST_USERNAME = f"testuser_{SUFFIX}"
TEST_PASSWORD = "test123456"

passed = 0
failed = 0

# ── 工具函数 ─────────────────────────────────────

def log(level: str, msg: str) -> None:
    """带颜色的日志输出"""
    if level == "OK":
        print(f"  ✅ {msg}")
    elif level == "FAIL":
        print(f"  ❌ {msg}")
    elif level == "HDR":
        print(f"\n{'='*60}\n  {msg}\n{'='*60}")
    elif level == "SUB":
        print(f"\n  ── {msg} ──")
    else:
        print(f"  ℹ️  {msg}")


def assert_eq(actual: Any, expected: Any, label: str) -> None:
    global passed, failed
    if actual == expected:
        passed += 1
        log("OK", f"{label}: {actual!r}")
    else:
        failed += 1
        log("FAIL", f"{label}: 期望 {expected!r}，实际 {actual!r}")


def assert_true(condition: bool, label: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        log("OK", label)
    else:
        failed += 1
        log("FAIL", label)


def assert_in(sub: Any, container: Any, label: str) -> None:
    global passed, failed
    if sub in container:
        passed += 1
        log("OK", f"{label}: {sub!r} in {container!r}")
    else:
        failed += 1
        log("FAIL", f"{label}: {sub!r} NOT in {container!r}")


class Session:
    """封装带 token 的请求会话"""

    def __init__(self):
        self.s = requests.Session()
        self.token: str = ""
        self.user_id: int = 0
        self.username: str = ""
        self.role: str = ""

    def _headers(self) -> dict:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        return {}

    def get(self, path: str, **kwargs) -> requests.Response:
        return self.s.get(f"{BASE_URL}{path}", headers=self._headers(), **kwargs)

    def post(self, path: str, **kwargs) -> requests.Response:
        return self.s.post(f"{BASE_URL}{path}", headers=self._headers(), **kwargs)

    def put(self, path: str, **kwargs) -> requests.Response:
        return self.s.put(f"{BASE_URL}{path}", headers=self._headers(), **kwargs)

    def delete(self, path: str, **kwargs) -> requests.Response:
        return self.s.delete(f"{BASE_URL}{path}", headers=self._headers(), **kwargs)


# ╔══════════════════════════════════════════════╗
# ║  Phase 1: enterprise 字段 + 注册/登录       ║
# ╚══════════════════════════════════════════════╝

def test_register_with_enterprise(s: Session) -> None:
    log("SUB", "Phase 1 — 注册（含 enterprise 字段）")
    resp = s.post("/auth/register", json={
        "username": TEST_USERNAME,
        "password": TEST_PASSWORD,
        "phone": TEST_PHONE,
        "code": "000000",  # 测试环境可能绕过短信
        "email": f"{TEST_USERNAME}@test.com",
        "enterprise": "测试企业",
        "role": "operator",
    })
    data = resp.json()
    # 如果短信验证码不可用，注册可能失败（预期内）
    if resp.status_code == 200 and data.get("success"):
        assert_true(True, "注册成功（含 enterprise 字段）")
        assert_in("user_id", data, "返回 user_id")
    elif resp.status_code == 401 and "验证码" in data.get("detail", ""):
        log("OK", "短信验证码拦截正常（测试环境预期行为）")
        s.user_id = -1  # 后续用已有用户测试
    else:
        log("FAIL", f"注册异常: {resp.status_code} {data}")


def test_login_and_check_enterprise(s: Session) -> None:
    """用已知用户登录，检查 enterprise 字段"""
    log("SUB", "Phase 1 — 登录响应含 enterprise")

    # 尝试用 admin 登录（测试环境默认管理员）
    resp = s.post("/auth/login/password", json={
        "username": "admin",
        "password": "admin123",
    })
    data = resp.json()

    if resp.status_code != 200:
        log("FAIL", f"admin 登录失败: {data}")
        return

    assert_in("access_token", data, "返回 access_token")
    assert_in("user", data, "返回 user 对象")
    assert_in("enterprise", data["user"], "user 对象含 enterprise 字段")

    s.token = data["access_token"]
    s.user_id = data["user"]["id"]
    s.username = data["user"]["username"]
    s.role = data["user"].get("role", "")

    log("OK", f"已登录: username={s.username} role={s.role} user_id={s.user_id}")


# ╔══════════════════════════════════════════════╗
# ║  Phase 2: 用户列表多条件查询 + RBAC 权限    ║
# ╚══════════════════════════════════════════════╝

def test_list_users_basic(s: Session) -> None:
    log("SUB", "Phase 2.1 — 用户列表基础分页")
    resp = s.get("/auth/users", params={"page": 1, "page_size": 10})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_in("data", data, "含 data 字段")
    assert_in("total", data, "含 total 字段")
    assert_in("total_pages", data, "含 total_pages 字段")
    assert_eq(data.get("page"), 1, "page=1")
    assert_eq(data.get("page_size"), 10, "page_size=10")

    if data["data"]:
        user0 = data["data"][0]
        assert_in("enterprise", user0, "用户含 enterprise 字段")


def test_list_users_keyword(s: Session) -> None:
    log("SUB", "Phase 2.1 — 关键字 keyword 筛选")
    # 用 admin 用户名搜索
    resp = s.get("/auth/users", params={"keyword": "admin", "page_size": 100})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    found = any(u["username"] == "admin" for u in data["data"])
    assert_true(found, "keyword 筛选找到 admin 用户")


def test_list_users_enterprise(s: Session) -> None:
    log("SUB", "Phase 2.1 — enterprise 筛选")
    resp = s.get("/auth/users", params={"enterprise": "测试"})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    log("OK", f"enterprise 筛选返回 {data['total']} 条")


def test_list_users_role(s: Session) -> None:
    log("SUB", "Phase 2.1 — role 筛选")
    resp = s.get("/auth/users", params={"role": "admin"})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    if data["data"]:
        for u in data["data"]:
            assert_eq(u.get("role"), "admin", f"用户 {u['username']} role=admin")


def test_list_users_is_active(s: Session) -> None:
    log("SUB", "Phase 2.1 — is_active 筛选")
    resp = s.get("/auth/users", params={"is_active": 1})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    if data["data"]:
        for u in data["data"]:
            assert_eq(u.get("is_active"), 1, f"用户 {u['username']} is_active=1")


def test_list_users_combo(s: Session) -> None:
    log("SUB", "Phase 2.1 — 组合条件筛选")
    resp = s.get("/auth/users", params={
        "keyword": "admin",
        "role": "admin",
        "is_active": 1,
    })
    data = resp.json()
    assert_true(data.get("success"), "组合条件请求成功")
    if data["data"]:
        for u in data["data"]:
            assert_eq(u.get("role"), "admin", f"组合筛选: role=admin")


def test_list_users_reset_filters(s: Session) -> None:
    log("SUB", "Phase 2.1 — 清空筛选 = 全量")
    # 不传筛选参数
    resp_all = s.get("/auth/users")
    data_all = resp_all.json()
    # 带筛选
    resp_filtered = s.get("/auth/users", params={"role": "admin"})
    data_filtered = resp_filtered.json()
    assert_true(
        data_all["total"] >= data_filtered["total"],
        f"全量({data_all['total']}) >= 筛选后({data_filtered['total']})",
    )


def test_update_user_enterprise(s: Session) -> None:
    log("SUB", "Phase 2 — 更新用户 enterprise 字段")
    if s.user_id <= 0:
        log("OK", "跳过（无有效用户）")
        return

    enterprise_new = f"更新测试企业_{SUFFIX}"
    resp = s.put(f"/auth/users/{s.user_id}", json={"enterprise": enterprise_new})
    data = resp.json()
    assert_true(data.get("success"), "更新 enterprise 成功")

    # 验证回读
    resp2 = s.get("/auth/users/me")
    data2 = resp2.json()
    assert_true(data2.get("success"), "查询当前用户成功")
    assert_eq(
        data2["data"].get("enterprise", ""), enterprise_new,
        "enterprise 回读一致",
    )

    # 恢复
    s.put(f"/auth/users/{s.user_id}", json={"enterprise": ""})


def test_rbac_required_for_user_mgmt(s: Session) -> None:
    """验证无 token 用户被拦截"""
    log("SUB", "Phase 2.2 — RBAC 权限拦截")
    # 不传 token
    raw_s = requests.Session()
    resp = raw_s.get(f"{BASE_URL}/auth/users")
    assert_eq(resp.status_code, 401, "无 token → 401")
    assert_in("认证格式错误", resp.json().get("detail", ""), "提示认证格式错误")


# ╔══════════════════════════════════════════════╗
# ║  Phase 3: 角色用户查询接口                  ║
# ╚══════════════════════════════════════════════╝

def test_get_roles_list(s: Session) -> None:
    log("SUB", "Phase 3 — 获取角色列表")
    resp = s.get("/api/roles")
    data = resp.json()
    assert_true(data.get("success"), "角色列表请求成功")
    global role_ids_cache
    for r in data["data"]:
        role_ids_cache[r["name"]] = r["id"]
    log("OK", f"已有角色: {list(role_ids_cache.keys())}")


def test_get_role_users_operator(s: Session) -> None:
    log("SUB", "Phase 3 — 查询 operator 角色下的用户")
    op_id = role_ids_cache.get("operator")
    if not op_id:
        log("FAIL", "operator 角色不存在")
        return

    resp = s.get(f"/api/roles/{op_id}/users")
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_in("data", data, "含 data 字段")
    assert_in("total", data, "含 total 字段")
    log("OK", f"operator 角色下共 {data['total']} 个用户")

    if data["data"]:
        u0 = data["data"][0]
        assert_in("enterprise", u0, "用户含 enterprise 字段")


def test_get_role_users_admin(s: Session) -> None:
    log("SUB", "Phase 3 — 查询 admin 角色下的用户")
    admin_id = role_ids_cache.get("admin")
    if not admin_id:
        log("FAIL", "admin 角色不存在")
        return

    resp = s.get(f"/api/roles/{admin_id}/users")
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    # admin 用户应该至少包含当前登录用户
    usernames = [u["username"] for u in data["data"]]
    assert_in(s.username, usernames, f"含当前用户 {s.username}")


def test_get_role_users_nonexistent(s: Session) -> None:
    log("SUB", "Phase 3 — 查询不存在的角色")
    resp = s.get("/api/roles/99999/users")
    assert_eq(resp.status_code, 404, "404 — 角色不存在")


# ╔══════════════════════════════════════════════╗
# ║  Phase 4: BUG 修复 — 角色兜底              ║
# ╚══════════════════════════════════════════════╝

def test_get_user_roles_after_fix(s: Session) -> None:
    log("SUB", "Phase 4 — 用户角色查询（兜底逻辑）")
    resp = s.get(f"/api/users/{s.user_id}/roles")
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_in("role_names", data, "含 role_names")
    assert_in("data", data, "含 data（角色详情）")
    log("OK", f"用户角色: {data['role_names']}")

    # BUG 修复验证：不能返回空
    if not data["role_names"] and not data["data"]:
        # 兜底逻辑应该触发
        log("FAIL", "BUG 未修复：角色列表为空")
    else:
        log("OK", "角色列表非空 — 兜底逻辑正常")


def test_menus_after_fix(s: Session) -> None:
    log("SUB", "Phase 4 — 菜单加载（兜底逻辑）")
    resp = s.get("/api/menus/me/list")
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_in("data", data, "含 data")
    log("OK", f"当前用户可见菜单数: {len(data['data'])}")

    if not data["data"]:
        log("FAIL", "BUG 未修复：菜单为空")
    else:
        menu_codes = [m["code"] for m in data["data"]]
        log("OK", f"菜单项: {menu_codes}")


# ╔══════════════════════════════════════════════╗
# ║  Phase 5: 数据源分页 + 筛选                 ║
# ╚══════════════════════════════════════════════╝

def test_datasource_list_pagination(s: Session) -> None:
    log("SUB", "Phase 5 — 数据源列表分页")
    # 第 1 页，每页 5 条
    resp = s.get("/admin/datasources", params={"page": 1, "page_size": 5})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_in("total", data, "含 total")
    assert_in("page", data, "含 page")
    assert_in("page_size", data, "含 page_size")
    assert_in("total_pages", data, "含 total_pages")
    assert_in("sources", data, "含 sources")
    assert_true(data["page"] == 1, "page=1")
    assert_true(data["page_size"] == 5, "page_size=5")
    assert_true(len(data["sources"]) <= 5, "返回 <= page_size 条")


def test_datasource_type_filter(s: Session) -> None:
    log("SUB", "Phase 5 — source_type 筛选")
    resp = s.get("/admin/datasources", params={"source_type": "mysql"})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    for src in data["sources"]:
        assert_eq(src["source_type"], "mysql", f"source_type=mysql: {src['source_id']}")


def test_datasource_keyword_filter(s: Session) -> None:
    log("SUB", "Phase 5 — keyword 筛选")
    # 先获取一个已知的 source_id
    resp_all = s.get("/admin/datasources")
    data_all = resp_all.json()
    if not data_all["sources"]:
        log("OK", "无数据源，跳过 keyword 测试")
        return

    sample_id = data_all["sources"][0]["source_id"][:4]
    resp = s.get("/admin/datasources", params={"keyword": sample_id})
    data = resp.json()
    assert_true(data.get("success"), "请求成功")
    assert_true(data["total"] >= 1, f"keyword={sample_id} 至少 1 条结果")


def test_datasource_combo_filter(s: Session) -> None:
    log("SUB", "Phase 5 — 组合筛选（tenant + type + keyword）")
    resp = s.get("/admin/datasources", params={
        "tenant_id": "default",
        "source_type": "mysql",
        "keyword": "",
    })
    data = resp.json()
    assert_true(data.get("success"), "组合筛选请求成功")


def test_datasource_reset_filters(s: Session) -> None:
    log("SUB", "Phase 5 — 清空筛选 = 全量")
    resp_all = s.get("/admin/datasources")
    data_all = resp_all.json()
    resp_filtered = s.get("/admin/datasources", params={"source_type": "mysql"})
    data_filtered = resp_filtered.json()
    assert_true(
        data_all["total"] >= data_filtered["total"],
        f"全量({data_all['total']}) >= 筛选后({data_filtered['total']})",
    )


# ╔══════════════════════════════════════════════╗
# ║  主入口                                     ║
# ╚══════════════════════════════════════════════╝

# 全局角色 ID 缓存
role_ids_cache: dict[str, int] = {}

ALL_TESTS = [
    # Phase 1
    ("注册含 enterprise",      test_register_with_enterprise),
    ("登录含 enterprise",      test_login_and_check_enterprise),
    # Phase 2
    ("用户列表分页",            test_list_users_basic),
    ("keyword 筛选",           test_list_users_keyword),
    ("enterprise 筛选",        test_list_users_enterprise),
    ("role 筛选",              test_list_users_role),
    ("is_active 筛选",         test_list_users_is_active),
    ("组合条件筛选",            test_list_users_combo),
    ("清空筛选 = 全量",         test_list_users_reset_filters),
    ("更新 enterprise",        test_update_user_enterprise),
    ("RBAC 权限拦截",          test_rbac_required_for_user_mgmt),
    # Phase 3
    ("角色列表",                test_get_roles_list),
    ("operator 角色用户查询",   test_get_role_users_operator),
    ("admin 角色用户查询",      test_get_role_users_admin),
    ("不存在的角色 → 404",      test_get_role_users_nonexistent),
    # Phase 4
    ("用户角色查询兜底",         test_get_user_roles_after_fix),
    ("菜单加载兜底",            test_menus_after_fix),
    # Phase 5
    ("数据源分页",              test_datasource_list_pagination),
    ("source_type 筛选",       test_datasource_type_filter),
    ("keyword 筛选",           test_datasource_keyword_filter),
    ("组合筛选",                test_datasource_combo_filter),
    ("清空筛选 = 全量",         test_datasource_reset_filters),
]


def main() -> None:
    global passed, failed

    log("HDR", f"接口改造 v2.0 测试用例")
    log("OK", f"Base URL: {BASE_URL}")
    log("OK", f"测试用户: {TEST_USERNAME}")
    log("OK", f"共 {len(ALL_TESTS)} 项测试\n")

    # 先检查服务是否可达
    try:
        requests.get(f"{BASE_URL}/auth/login/password", timeout=5)
    except requests.ConnectionError:
        log("FAIL", "无法连接到服务，请先启动 server.py")
        sys.exit(1)
    log("OK", "服务连接正常")

    s = Session()

    for name, func in ALL_TESTS:
        print(f"\n▸ [{name}]")
        try:
            func(s)
        except Exception as e:
            failed += 1
            log("FAIL", f"异常: {type(e).__name__}: {e}")

    # ── 汇总 ──
    total = passed + failed
    print(f"\n{'='*60}")
    print(f"  总计: {total}  |  ✅ 通过: {passed}  |  ❌ 失败: {failed}")
    print(f"{'='*60}\n")

    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
