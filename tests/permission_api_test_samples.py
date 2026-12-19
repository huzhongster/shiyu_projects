#!/usr/bin/env python3
"""
DeepAgent PLC 权限管理 API — 前端调用测试样例
===============================================
本脚本演示前端工程师如何调用所有权限管理 API（含菜单/语言/角色菜单）。
包含完整的前端交互场景模拟，可直接运行（需安装 requests）。

运行方式：
    # 1. 确保服务已启动
    cd /root/projects/shiyu_project/deepagent_plc
    python server.py &

    # 2. 运行测试样例
    python tests/permission_api_test_samples.py

    # 3. 或指定远程服务器
    BASE_URL=http://192.168.1.100:8000 python tests/permission_api_test_samples.py
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

# 尝试导入 requests，如果不存在则提示安装
try:
    import requests
except ImportError:
    print("请先安装 requests: pip install requests")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════
# 配置
# ═══════════════════════════════════════════════════════════

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
ADMIN_USERNAME = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASS", "admin123")


# 美化打印
def p(title: str, data: Any, max_lines: int = 30):
    """格式化打印 API 响应"""
    print(f"\n{'─'*60}")
    print(f"  {title}")
    print(f"{'─'*60}")
    if isinstance(data, (dict, list)):
        text = json.dumps(data, ensure_ascii=False, indent=2)
        lines = text.split("\n")
        if len(lines) > max_lines:
            text = "\n".join(lines[:max_lines]) + f"\n  ... (共 {len(lines)} 行，已截断)"
        print(text)
    else:
        print(data)


class PermissionAPIClient:
    """
    封装所有权限管理 API 调用的客户端类。
    前端可以直接参考此类中的方法实现。
    """

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.token: str = ""
        self.session = requests.Session()

    # ══════════════════════════════════════════════════════
    # 认证
    # ══════════════════════════════════════════════════════

    def login(self, username: str, password: str) -> dict:
        """
        用户名+密码登录获取 Token。

        登录响应中包含:
          - access_token : JWT
          - user         : 用户基础信息
          - roles        : 用户角色名列表
          - menus        : 按角色过滤后的菜单列表（前端可直接渲染左侧菜单）
        """
        resp = self.session.post(
            f"{self.base_url}/auth/login/password",
            json={"username": username, "password": password},
        )
        resp.raise_for_status()
        data = resp.json()
        self.token = data["access_token"]
        self.session.headers["Authorization"] = f"Bearer {self.token}"
        return data

    # ══════════════════════════════════════════════════════
    # 资产管理 API
    # ══════════════════════════════════════════════════════

    def list_assets(self, asset_type: str = "") -> dict:
        """列出所有资产，可按类型筛选"""
        params = {"asset_type": asset_type} if asset_type else {}
        resp = self.session.get(f"{self.base_url}/api/assets", params=params)
        resp.raise_for_status()
        return resp.json()

    def create_asset(self, name: str, asset_type: str,
                     asset_identifier: str, description: str = "",
                     is_sensitive: int = 0) -> dict:
        """注册新资产"""
        resp = self.session.post(
            f"{self.base_url}/api/assets",
            json={
                "name": name,
                "asset_type": asset_type,
                "asset_identifier": asset_identifier,
                "description": description,
                "is_sensitive": is_sensitive,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def update_asset(self, asset_id: int, **kwargs) -> dict:
        """更新资产信息"""
        resp = self.session.put(f"{self.base_url}/api/assets/{asset_id}", json=kwargs)
        resp.raise_for_status()
        return resp.json()

    def delete_asset(self, asset_id: int) -> dict:
        """删除资产"""
        resp = self.session.delete(f"{self.base_url}/api/assets/{asset_id}")
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 角色管理 API
    # ══════════════════════════════════════════════════════

    def list_roles(self) -> dict:
        """列出所有角色"""
        resp = self.session.get(f"{self.base_url}/api/roles")
        resp.raise_for_status()
        return resp.json()

    def create_role(self, name: str, description: str = "") -> dict:
        """创建新角色"""
        resp = self.session.post(
            f"{self.base_url}/api/roles",
            json={"name": name, "description": description},
        )
        resp.raise_for_status()
        return resp.json()

    def update_role(self, role_id: int, name: str = "", description: str = "") -> dict:
        """更新角色"""
        resp = self.session.put(
            f"{self.base_url}/api/roles/{role_id}",
            json={"name": name, "description": description},
        )
        resp.raise_for_status()
        return resp.json()

    def delete_role(self, role_id: int) -> dict:
        """删除角色"""
        resp = self.session.delete(f"{self.base_url}/api/roles/{role_id}")
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 权限分配 API
    # ══════════════════════════════════════════════════════

    def get_role_permissions(self, role_id: int) -> dict:
        """查看角色的所有资产权限（含权限矩阵）"""
        resp = self.session.get(f"{self.base_url}/api/roles/{role_id}/permissions")
        resp.raise_for_status()
        return resp.json()

    def batch_set_role_permissions(self, role_id: int, permissions: list[dict]) -> dict:
        """
        批量设置角色权限（覆盖式）。

        Args:
            role_id: 角色ID
            permissions: [{asset_id, can_read, can_write, can_admin}, ...]
        """
        resp = self.session.put(
            f"{self.base_url}/api/roles/{role_id}/permissions",
            json={"permissions": permissions},
        )
        resp.raise_for_status()
        return resp.json()

    def set_single_permission(self, role_id: int, asset_id: int,
                              can_read: int = 0, can_write: int = 0,
                              can_admin: int = 0) -> dict:
        """添加或更新角色的单个资产权限"""
        resp = self.session.post(
            f"{self.base_url}/api/roles/{role_id}/permissions/{asset_id}",
            json={
                "asset_id": asset_id,
                "can_read": can_read,
                "can_write": can_write,
                "can_admin": can_admin,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def remove_permission(self, role_id: int, asset_id: int) -> dict:
        """移除角色对某资产的权限"""
        resp = self.session.delete(
            f"{self.base_url}/api/roles/{role_id}/permissions/{asset_id}"
        )
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 用户-角色关联 API
    # ══════════════════════════════════════════════════════

    def list_users(self, page: int = 1, page_size: int = 20) -> dict:
        """分页列出所有用户（含用户名、手机号、邮箱、角色、状态）"""
        resp = self.session.get(
            f"{self.base_url}/api/users",
            params={"page": page, "page_size": page_size},
        )
        resp.raise_for_status()
        return resp.json()

    def get_user_roles(self, user_id: int) -> dict:
        """查看用户的所有角色"""
        resp = self.session.get(f"{self.base_url}/api/users/{user_id}/roles")
        resp.raise_for_status()
        return resp.json()

    def set_user_roles(self, user_id: int, role_ids: list[int]) -> dict:
        """
        设置用户的角色（覆盖式）。

        Args:
            user_id: 用户ID
            role_ids: 角色ID列表，传空列表可清除所有角色
        """
        resp = self.session.put(
            f"{self.base_url}/api/users/{user_id}/roles",
            json={"role_ids": role_ids},
        )
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 菜单管理 API
    # ══════════════════════════════════════════════════════

    def list_menus(self, menu_group: str = "", only_active: bool = False) -> dict:
        """列出所有菜单，可按分组/启用状态筛选"""
        params: dict[str, Any] = {}
        if menu_group:
            params["menu_group"] = menu_group
        if only_active:
            params["only_active"] = "true"
        resp = self.session.get(f"{self.base_url}/api/menus", params=params)
        resp.raise_for_status()
        return resp.json()

    def get_menu(self, menu_id: int) -> dict:
        """获取菜单详情"""
        resp = self.session.get(f"{self.base_url}/api/menus/{menu_id}")
        resp.raise_for_status()
        return resp.json()

    def create_menu(self, code: str, name_zh: str = "", name_en: str = "",
                    file_path: str = "", menu_group: str = "",
                    desc_zh: str = "", desc_en: str = "", icon: str = "",
                    sort_order: int = 0, is_active: int = 1) -> dict:
        """创建菜单"""
        resp = self.session.post(
            f"{self.base_url}/api/menus",
            json={
                "code": code,
                "name_zh": name_zh,
                "name_en": name_en,
                "file_path": file_path,
                "menu_group": menu_group,
                "desc_zh": desc_zh,
                "desc_en": desc_en,
                "icon": icon,
                "sort_order": sort_order,
                "is_active": is_active,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def update_menu(self, menu_id: int, **kwargs) -> dict:
        """更新菜单（仅传需要修改的字段）"""
        resp = self.session.put(f"{self.base_url}/api/menus/{menu_id}", json=kwargs)
        resp.raise_for_status()
        return resp.json()

    def delete_menu(self, menu_id: int) -> dict:
        """删除菜单"""
        resp = self.session.delete(f"{self.base_url}/api/menus/{menu_id}")
        resp.raise_for_status()
        return resp.json()

    def get_my_menus(self) -> dict:
        """获取当前登录用户可见菜单（按角色过滤）"""
        resp = self.session.get(f"{self.base_url}/api/menus/me/list")
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 角色-菜单关联 API
    # ══════════════════════════════════════════════════════

    def get_role_menus(self, role_id: int) -> dict:
        """查看角色已分配的菜单ID列表"""
        resp = self.session.get(f"{self.base_url}/api/roles/{role_id}/menus")
        resp.raise_for_status()
        return resp.json()

    def set_role_menus(self, role_id: int, menu_ids: list[int]) -> dict:
        """
        设置角色可见菜单（覆盖式）。

        Args:
            role_id: 角色ID
            menu_ids: 菜单ID列表，传空列表可清除该角色所有菜单
        """
        resp = self.session.put(
            f"{self.base_url}/api/roles/{role_id}/menus",
            json={"menu_ids": menu_ids},
        )
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 语言词条 API（i18n）
    # ══════════════════════════════════════════════════════

    def list_languages(self, keyword: str = "") -> dict:
        """列出/搜索语言词条"""
        params = {"keyword": keyword} if keyword else {}
        resp = self.session.get(f"{self.base_url}/api/languages", params=params)
        resp.raise_for_status()
        return resp.json()

    def get_language(self, lang_id: int) -> dict:
        """获取词条详情"""
        resp = self.session.get(f"{self.base_url}/api/languages/{lang_id}")
        resp.raise_for_status()
        return resp.json()

    def create_language(self, code: str, text_zh: str = "", text_en: str = "") -> dict:
        """创建语言词条"""
        resp = self.session.post(
            f"{self.base_url}/api/languages",
            json={"code": code, "text_zh": text_zh, "text_en": text_en},
        )
        resp.raise_for_status()
        return resp.json()

    def update_language(self, lang_id: int, **kwargs) -> dict:
        """更新语言词条（仅传需要修改的字段）"""
        resp = self.session.put(f"{self.base_url}/api/languages/{lang_id}", json=kwargs)
        resp.raise_for_status()
        return resp.json()

    def delete_language(self, lang_id: int) -> dict:
        """删除语言词条"""
        resp = self.session.delete(f"{self.base_url}/api/languages/{lang_id}")
        resp.raise_for_status()
        return resp.json()

    # ══════════════════════════════════════════════════════
    # 审计日志 API
    # ══════════════════════════════════════════════════════

    def query_audit_logs(self, user_id: int = 0, action: str = "",
                         start_date: str = "", end_date: str = "",
                         page: int = 1, page_size: int = 50) -> dict:
        """查询访问审计日志（分页）"""
        params = {
            "user_id": user_id,
            "action": action,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
        }
        params = {k: v for k, v in params.items() if v}
        resp = self.session.get(
            f"{self.base_url}/api/audit/access-logs", params=params
        )
        resp.raise_for_status()
        return resp.json()


# ═══════════════════════════════════════════════════════════
# 场景1：登录并渲染菜单 — 前端核心流程
# ═══════════════════════════════════════════════════════════

def scenario_01_login_and_menu(api: PermissionAPIClient, login_data: dict):
    """
    模拟前端登录后渲染左侧菜单的完整流程。

    页面功能：
    - 登录成功后直接使用响应中的 menus 字段渲染菜单
    - 也演示 GET /api/menus/me/list 二次拉取
    """
    print("\n" + "=" * 70)
    print("  场景1: 登录并渲染菜单 — 前端核心流程")
    print("=" * 70)

    # ── Step 1: 登录响应中的角色与菜单 ──
    print("\n>>> Step 1: 登录响应中的 roles 与 menus")
    p("用户角色", login_data.get("roles", []))
    menus = login_data.get("menus", [])
    p(f"菜单列表（共 {len(menus)} 项）", menus, max_lines=20)

    # ── Step 2: 按 menu_group 分组渲染（模拟前端导航树）──
    print("\n>>> Step 2: 按 menu_group 分组渲染左侧导航（模拟）")
    groups: dict[str, list] = {}
    for m in menus:
        groups.setdefault(m.get("menu_group", "其他"), []).append(m)
    for grp, items in groups.items():
        print(f"  📂 {grp}")
        for m in sorted(items, key=lambda x: x.get("sort_order", 0)):
            print(f"     - {m['name_zh']} ({m['name_en']})  → {m['file_path']}  [icon={m['icon']}]")

    # ── Step 3: 二次拉取当前用户菜单（如角色变更后刷新）──
    print("\n>>> Step 3: 调用 GET /api/menus/me/list 重新获取当前用户菜单")
    my_menus = api.get_my_menus()
    p("当前用户菜单 codes", [m["code"] for m in my_menus.get("data", [])])


# ═══════════════════════════════════════════════════════════
# 场景2：菜单 CRUD — 创建/编辑/删除
# ═══════════════════════════════════════════════════════════

def scenario_02_menu_crud(api: PermissionAPIClient):
    """
    模拟前端 "菜单管理" 页面的 CRUD 操作。
    """
    print("\n" + "=" * 70)
    print("  场景2: 菜单 CRUD — 创建 → 编辑 → 删除")
    print("=" * 70)

    # ── Step 1: 列出全部菜单 ──
    print("\n>>> Step 1: 列出全部菜单")
    menus = api.list_menus()
    p("菜单列表（仅 code）", [m["code"] for m in menus.get("data", [])])

    # ── Step 2: 创建新菜单 ──
    print("\n>>> Step 2: 创建测试菜单 'test_report_center'")
    create_resp = api.create_menu(
        code="test_report_center",
        name_zh="测试-报表中心",
        name_en="Test Report Center",
        file_path="/reports",
        menu_group="分析",
        desc_zh="各类分析报表",
        desc_en="Analysis reports",
        icon="chart",
        sort_order=45,
        is_active=1,
    )
    p("创建结果", create_resp)
    new_menu_id = create_resp.get("menu_id")

    if not new_menu_id:
        # 可能已存在，查找现有
        for m in api.list_menus()["data"]:
            if m["code"] == "test_report_center":
                new_menu_id = m["id"]
                break

    # ── Step 3: 获取详情 ──
    print(f"\n>>> Step 3: 获取菜单详情 (id={new_menu_id})")
    p("菜单详情", api.get_menu(new_menu_id).get("data", {}))

    # ── Step 4: 更新菜单 ──
    print(f"\n>>> Step 4: 更新菜单名称与排序")
    update_resp = api.update_menu(
        new_menu_id, name_zh="测试-报表中心(已更新)", sort_order=46
    )
    p("更新结果", update_resp)

    # ── Step 5: 停用菜单 ──
    print(f"\n>>> Step 5: 停用菜单 (is_active=0)")
    p("停用结果", api.update_menu(new_menu_id, is_active=0))

    # ── Step 6: 删除菜单 ──
    print(f"\n>>> Step 6: 删除测试菜单 (id={new_menu_id})")
    p("删除结果", api.delete_menu(new_menu_id))


# ═══════════════════════════════════════════════════════════
# 场景3：角色菜单分配 — 完整交互流程
# ═══════════════════════════════════════════════════════════

def scenario_03_role_menu_assignment(api: PermissionAPIClient):
    """
    模拟前端 "角色菜单分配" 页面的完整交互流程。

    页面功能：
    - 左侧：角色列表
    - 右侧：所有菜单的 checkbox（按 menu_group 分组），已分配的打勾
    - 点击保存
    """
    print("\n" + "=" * 70)
    print("  场景3: 角色菜单分配 — 前端完整交互模拟")
    print("=" * 70)

    # 获取 analyst 角色
    roles = api.list_roles()["data"]
    analyst_id = next((r["id"] for r in roles if r["name"] == "analyst"), None)
    if analyst_id is None:
        print("⚠️  未找到 analyst 角色，跳过")
        return

    # ── Step 1: 并行获取全部菜单 + 该角色已分配菜单 ──
    print(f"\n>>> Step 1: 获取全部菜单 + analyst (id={analyst_id}) 已分配菜单")
    all_menus = api.list_menus()["data"]
    assigned = api.get_role_menus(analyst_id)["data"]
    p("全部菜单 codes", [m["code"] for m in all_menus])
    p("analyst 已分配菜单ID", assigned)

    # ── Step 2: 渲染 checkbox（模拟前端，按分组）──
    print("\n>>> Step 2: 渲染菜单 checkbox（按分组）")
    assigned_set = set(assigned)
    groups: dict[str, list] = {}
    for m in all_menus:
        groups.setdefault(m.get("menu_group", "其他"), []).append(m)
    for grp, items in groups.items():
        print(f"  📂 {grp}")
        for m in sorted(items, key=lambda x: x.get("sort_order", 0)):
            box = "☑" if m["id"] in assigned_set else "☐"
            print(f"     {box} {m['name_zh']} ({m['code']})")

    # ── Step 3: 修改后保存（新增"数据查询"菜单）──
    print("\n>>> Step 3: 为 analyst 新增 data_query 菜单后保存")
    new_ids = list(assigned_set)
    data_query = next((m["id"] for m in all_menus if m["code"] == "data_query"), None)
    if data_query and data_query not in new_ids:
        new_ids.append(data_query)
    p("即将保存的 menu_ids", new_ids)
    p("保存结果", api.set_role_menus(analyst_id, new_ids))

    # ── Step 4: 验证 ──
    print("\n>>> Step 4: 验证保存结果")
    p("保存后 analyst 菜单ID", api.get_role_menus(analyst_id)["data"])

    # ── Step 5: 恢复原状 ──
    print("\n>>> Step 5: 恢复 analyst 原有菜单")
    p("恢复结果", api.set_role_menus(analyst_id, assigned))


# ═══════════════════════════════════════════════════════════
# 场景4：语言词条 CRUD（i18n）
# ═══════════════════════════════════════════════════════════

def scenario_04_language_crud(api: PermissionAPIClient):
    """
    模拟前端 "语言管理" 页面的 CRUD + 搜索。
    """
    print("\n" + "=" * 70)
    print("  场景4: 语言词条 CRUD（i18n）")
    print("=" * 70)

    # ── Step 1: 列出全部词条 ──
    print("\n>>> Step 1: 列出全部语言词条")
    langs = api.list_languages()
    p("词条列表（前10条）", langs.get("data", [])[:10])

    # ── Step 2: 组装前端 i18n 字典（演示用法）──
    print("\n>>> Step 2: 组装前端 i18n 字典 { code: {zh, en} }")
    i18n_dict = {
        item["code"]: {"zh": item["text_zh"], "en": item["text_en"]}
        for item in langs.get("data", [])
    }
    p("i18n 字典（前5条）", dict(list(i18n_dict.items())[:5]))

    # ── Step 3: 创建词条 ──
    print("\n>>> Step 3: 创建测试词条 'test.menu.report'")
    create_resp = api.create_language("test.menu.report", "报表", "Report")
    p("创建结果", create_resp)
    new_lang_id = create_resp.get("language_id")
    if not new_lang_id:
        for item in api.list_languages()["data"]:
            if item["code"] == "test.menu.report":
                new_lang_id = item["id"]
                break

    # ── Step 4: 搜索词条 ──
    print("\n>>> Step 4: 搜索关键词 'report'")
    p("搜索结果", api.list_languages(keyword="report").get("data", []))

    # ── Step 5: 更新词条 ──
    print(f"\n>>> Step 5: 更新词条 (id={new_lang_id})")
    p("更新结果", api.update_language(new_lang_id, text_zh="报表中心", text_en="Reports"))

    # ── Step 6: 删除词条 ──
    print(f"\n>>> Step 6: 删除测试词条 (id={new_lang_id})")
    p("删除结果", api.delete_language(new_lang_id))


# ═══════════════════════════════════════════════════════════
# 场景5：角色权限编辑页面 — 完整前端交互流程
# ═══════════════════════════════════════════════════════════

def scenario_05_role_permission_editor(api: PermissionAPIClient):
    """
    模拟前端 "角色权限编辑" 页面的完整交互流程。
    """
    print("\n" + "=" * 70)
    print("  场景5: 角色权限编辑器 — 前端完整交互模拟")
    print("=" * 70)

    # ── Step 1: 页面初始化 — 并行加载角色列表和资产列表 ──
    print("\n>>> Step 1: 页面初始化 — 并行获取角色和资产列表")
    roles_resp = api.list_roles()
    assets_resp = api.list_assets()
    all_assets = assets_resp["data"]
    roles = roles_resp["data"]
    db_assets = [a for a in all_assets if a["asset_type"] == "database_table"]
    file_assets = [a for a in all_assets if a["asset_type"] == "file_directory"]
    p("资产分组", {
        "database_table": f"{len(db_assets)} 个",
        "file_directory": f"{len(file_assets)} 个",
        "total": len(all_assets),
    })

    # ── Step 2: 用户点击 analyst 角色，获取该角色权限 ──
    print("\n>>> Step 2: 用户点击 analyst 角色，查看其权限")
    analyst_role_id = next((r["id"] for r in roles if r["name"] == "analyst"), None)
    if analyst_role_id is None:
        print("⚠️  未找到 analyst 角色，跳过后续步骤")
        return
    perm_resp = api.get_role_permissions(analyst_role_id)
    matrix = perm_resp.get("matrix", {})

    # ── Step 3: 前端构建权限矩阵 checkbox ──
    print("\n>>> Step 3: 前端构建权限矩阵表格（模拟 checkbox 初始状态）")
    print("资产名称".ljust(28) + "读".ljust(6) + "写".ljust(6) + "管理")
    print("-" * 50)
    for asset in all_assets[:8]:
        perm = matrix.get(asset["asset_identifier"],
                          {"can_read": False, "can_write": False, "can_admin": False})
        read = "☑" if perm["can_read"] else "☐"
        write = "☑" if perm["can_write"] else "☐"
        admin = "☑" if perm["can_admin"] else "☐"
        print(f"  {asset['name']:<24} {read:<4} {write:<4} {admin}")

    # ── Step 4: 保存（保留原有权限 + 新增 users 只读）──
    print("\n>>> Step 4: 模拟用户修改权限后保存")
    new_permissions = []
    for asset in all_assets:
        a_name = asset["asset_identifier"]
        existing = matrix.get(a_name, {})
        can_read = existing.get("can_read", False) or (a_name == "users")
        can_write = existing.get("can_write", False)
        can_admin = existing.get("can_admin", False)
        if can_read or can_write or can_admin:
            new_permissions.append({
                "asset_id": asset["id"],
                "can_read": 1 if can_read else 0,
                "can_write": 1 if can_write else 0,
                "can_admin": 1 if can_admin else 0,
            })
    save_resp = api.batch_set_role_permissions(analyst_role_id, new_permissions)
    p("保存结果", save_resp)

    # ── Step 5: 验证 ──
    print("\n>>> Step 5: 重新获取权限验证保存结果")
    verify_resp = api.get_role_permissions(analyst_role_id)
    p("users 表的权限（应为 can_read=true）",
      verify_resp.get("matrix", {}).get("users", {}))


# ═══════════════════════════════════════════════════════════
# 场景6：用户角色分配页面 — 完整交互流程
# ═══════════════════════════════════════════════════════════

def scenario_06_user_role_assignment(api: PermissionAPIClient):
    """
    模拟前端 "用户角色分配" 页面的完整交互流程。
    """
    print("\n" + "=" * 70)
    print("  场景6: 用户角色分配 — 前端完整交互模拟")
    print("=" * 70)

    target_user_id = 2

    print(f"\n>>> Step 1: 列出全部用户（分页）")
    users_resp = api.list_users(page=1, page_size=20)
    p("用户列表", {
        "total": users_resp.get("total"),
        "users": [
            {"id": u["id"], "username": u["username"], "role": u["role"]}
            for u in users_resp.get("data", [])
        ],
    })

    print(f"\n>>> Step 2: 获取用户 {target_user_id} 当前角色 + 全部角色")
    user_roles_resp = api.get_user_roles(target_user_id)
    all_roles_resp = api.list_roles()
    current_role_names = user_roles_resp.get("role_names", [])
    all_roles = all_roles_resp["data"]

    print(f"\n>>> Step 3: 渲染角色选择 checkbox")
    print("角色名称".ljust(18) + "当前状态")
    print("-" * 40)
    for role in all_roles:
        is_assigned = role["name"] in current_role_names
        checkbox = "☑ (已分配)" if is_assigned else "☐ (未分配)"
        locked = "🔒内置" if role["is_system"] else ""
        print(f"  {role['name']:<16}  {checkbox} {locked}")

    print(f"\n>>> Step 4: 模拟为用户 {target_user_id} 新增 operator 角色并保存")
    new_role_ids = [
        r["id"] for r in all_roles
        if r["name"] in current_role_names or r["name"] == "operator"
    ]
    p("即将保存的 role_ids", new_role_ids)
    p("保存结果", api.set_user_roles(target_user_id, new_role_ids))

    print("\n>>> Step 5: 验证角色分配结果")
    p("保存后的用户角色", api.get_user_roles(target_user_id))


# ═══════════════════════════════════════════════════════════
# 场景7：审计日志查询
# ═══════════════════════════════════════════════════════════

def scenario_07_audit_log_query(api: PermissionAPIClient):
    """
    模拟前端审计日志页面：筛选条件 + 分页表格。
    """
    print("\n" + "=" * 70)
    print("  场景7: 审计日志查询")
    print("=" * 70)

    print("\n>>> 查询最近被拒绝 (DENIED) 的访问记录")
    logs = api.query_audit_logs(action="DENIED", page=1, page_size=10)
    p("DENIED 日志", logs)

    print("\n>>> 查询全部访问日志（第1页，每页20条）")
    logs = api.query_audit_logs(page=1, page_size=20)
    p("全部日志（统计）", {
        "total": logs.get("total"),
        "page": logs.get("page"),
        "page_size": logs.get("page_size"),
        "current_count": len(logs.get("data", [])),
    })


# ═══════════════════════════════════════════════════════════
# 场景8：TypeScript 前端代码示例
# ═══════════════════════════════════════════════════════════

def scenario_08_typescript_example():
    """打印 TypeScript 前端调用示例（供复制粘贴到前端项目）。"""
    print("\n" + "=" * 70)
    print("  场景8: TypeScript 前端代码示例")
    print("=" * 70)

    ts_code = r'''
// ═══════════════════════════════════════════════════════
// TypeScript / Axios 前端调用示例
// ═══════════════════════════════════════════════════════

import axios from 'axios';

const BASE_URL = 'http://localhost:8000';
const api = axios.create({ baseURL: BASE_URL });

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('access_token');
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

// ── 类型定义 ──

interface Menu {
  id: number;
  code: string;
  name_zh: string;
  name_en: string;
  file_path: string;
  menu_group: string;
  desc_zh: string;
  desc_en: string;
  icon: string;
  sort_order: number;
  is_active: number;
}

interface Language {
  id: number;
  code: string;
  text_zh: string;
  text_en: string;
}

interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: { id: number; username: string; role: string };
  roles: string[];
  menus: Menu[];
}

// ── 认证：登录后保存 token + 渲染菜单 ──

export async function login(username: string, password: string) {
  const { data } = await axios.post<LoginResponse>(
    `${BASE_URL}/auth/login/password`, { username, password }
  );
  localStorage.setItem('access_token', data.access_token);
  // 直接使用 data.menus 渲染左侧导航（按 menu_group 分组）
  renderSideMenu(data.menus);
  return data;
}

// ── API 函数 ──

export const permissionApi = {
  // 菜单
  listMenus: (params?: { menu_group?: string; only_active?: boolean }) =>
    api.get<{ success: boolean; data: Menu[] }>('/api/menus', { params }),
  getMenu: (id: number) =>
    api.get<{ success: boolean; data: Menu }>(`/api/menus/${id}`),
  createMenu: (data: Partial<Menu> & { code: string }) =>
    api.post<{ success: boolean; menu_id: number }>('/api/menus', data),
  updateMenu: (id: number, data: Partial<Menu>) =>
    api.put<{ success: boolean }>(`/api/menus/${id}`, data),
  deleteMenu: (id: number) =>
    api.delete<{ success: boolean }>(`/api/menus/${id}`),
  getMyMenus: () =>
    api.get<{ success: boolean; data: Menu[] }>('/api/menus/me/list'),

  // 角色-菜单
  getRoleMenus: (roleId: number) =>
    api.get<{ success: boolean; data: number[] }>(`/api/roles/${roleId}/menus`),
  setRoleMenus: (roleId: number, menuIds: number[]) =>
    api.put<{ success: boolean }>(`/api/roles/${roleId}/menus`, { menu_ids: menuIds }),

  // 语言词条
  listLanguages: (keyword?: string) =>
    api.get<{ success: boolean; data: Language[] }>('/api/languages', { params: { keyword } }),
  createLanguage: (data: { code: string; text_zh: string; text_en: string }) =>
    api.post<{ success: boolean; language_id: number }>('/api/languages', data),
  updateLanguage: (id: number, data: Partial<Language>) =>
    api.put<{ success: boolean }>(`/api/languages/${id}`, data),
  deleteLanguage: (id: number) =>
    api.delete<{ success: boolean }>(`/api/languages/${id}`),

  // 角色
  listRoles: () => api.get('/api/roles'),
  // 资产
  listAssets: (assetType?: string) =>
    api.get('/api/assets', { params: { asset_type: assetType } }),
  // 权限
  getRolePermissions: (roleId: number) =>
    api.get(`/api/roles/${roleId}/permissions`),
  batchSetPermissions: (roleId: number, permissions: any[]) =>
    api.put(`/api/roles/${roleId}/permissions`, { permissions }),
  // 用户-角色
  setUserRoles: (userId: number, roleIds: number[]) =>
    api.put(`/api/users/${userId}/roles`, { role_ids: roleIds }),
  listUsers: (page = 1, pageSize = 20) =>
    api.get('/api/users', { params: { page, page_size: pageSize } }),
};

// ── 使用示例：角色菜单分配页 ──

async function loadRoleMenuEditor(roleId: number) {
  const [menusRes, assignedRes] = await Promise.all([
    permissionApi.listMenus(),
    permissionApi.getRoleMenus(roleId),
  ]);
  const allMenus = menusRes.data.data;
  const assignedIds = new Set(assignedRes.data.data);
  renderMenuCheckboxes(allMenus, assignedIds); // 按 menu_group 分组渲染
}

async function saveRoleMenus(roleId: number, menuIds: number[]) {
  await permissionApi.setRoleMenus(roleId, menuIds);
  message.success('菜单分配已更新');
}
'''
    print(ts_code)


# ═══════════════════════════════════════════════════════════
# 主函数
# ═══════════════════════════════════════════════════════════

def main():
    print("=" * 70)
    print("  DeepAgent PLC 权限管理 API — 前端调用测试样例")
    print(f"  服务地址: {BASE_URL}")
    print(f"  管理员: {ADMIN_USERNAME}")
    print("=" * 70)

    api = PermissionAPIClient(BASE_URL)

    # ── 登录 ──
    try:
        print(f"\n>>> 登录中... (username={ADMIN_USERNAME})")
        login_resp = api.login(ADMIN_USERNAME, ADMIN_PASSWORD)
        p("登录成功", {
            "user": login_resp.get("user"),
            "roles": login_resp.get("roles"),
            "menus_count": len(login_resp.get("menus", [])),
        })
    except requests.HTTPError as e:
        print(f"\n❌ 登录失败: {e}")
        print(f"   请确认服务已启动: python server.py")
        print(f"   或通过环境变量指定凭据: ADMIN_USER=xxx ADMIN_PASS=xxx")
        print(f"\n   服务地址: {BASE_URL}")
        sys.exit(1)
    except requests.ConnectionError:
        print(f"\n❌ 无法连接到服务: {BASE_URL}")
        print(f"   请先启动服务: cd /root/projects/shiyu_project/deepagent_plc && python server.py")
        sys.exit(1)

    # ── 运行场景 ──
    scenarios = [
        ("登录并渲染菜单", lambda a: scenario_01_login_and_menu(a, login_resp)),
        ("菜单CRUD", scenario_02_menu_crud),
        ("角色菜单分配", scenario_03_role_menu_assignment),
        ("语言词条CRUD", scenario_04_language_crud),
        ("角色权限编辑器", scenario_05_role_permission_editor),
        ("用户角色分配", scenario_06_user_role_assignment),
        ("审计日志查询", scenario_07_audit_log_query),
    ]

    print(f"\n{'█'*70}")
    print(f"  共 {len(scenarios)} 个测试场景，开始执行...")
    print(f"{'█'*70}")

    for name, func in scenarios:
        try:
            func(api)
        except requests.HTTPError as e:
            print(f"\n  ⚠️  场景 [{name}] HTTP错误: {e}")
            if e.response is not None:
                try:
                    print(f"     响应体: {e.response.json()}")
                except Exception:
                    print(f"     响应体: {e.response.text[:200]}")
        except Exception as e:
            print(f"\n  ⚠️  场景 [{name}] 异常: {e}")

    # ── TypeScript 示例 ──
    scenario_08_typescript_example()

    print(f"\n{'█'*70}")
    print(f"  所有场景执行完毕！")
    print(f"{'█'*70}\n")


if __name__ == "__main__":
    main()
