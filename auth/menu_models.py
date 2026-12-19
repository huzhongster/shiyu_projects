"""
菜单 / 语言（i18n）系统 — 数据库表设计与 CRUD 操作
====================================================
新增表：
  - menus            : 前端菜单表（编码 / 中英文名 / 文件路径 / 分组 / 中英文描述 / 图标）
  - languages        : 语言词条表（编码 / 中文 / 英文）
  - role_menus       : 角色-菜单多对多关联

登录后按用户角色过滤菜单：用户拥有多个角色 → 合并所有角色可见的菜单 → 去重返回。
admin 角色可见全部启用菜单。
"""

from __future__ import annotations

import os
from typing import Any

import pymysql

# ── 数据库配置（统一由 core.config_manager 管理） ──
from core.config_manager import get_connection as _get_connection


def _get_conn() -> pymysql.Connection:
    return _get_connection()


# ============================================================
# 建表 DDL
# ============================================================

# DDL 真相源已迁移至 skills/mysql-skill/schema/*.json（改表结构 → 改本文件后
# 运行 extract_mysql_ddl.py 重新提取；运行时通过 db_schema.get_table_ddl 取用）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "db_schema").is_dir():
        if str(_d) not in _sys.path:
            _sys.path.insert(0, str(_d))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402


CREATE_MENUS_TABLE = _gtd("menus")
CREATE_LANGUAGES_TABLE = _gtd("languages")
CREATE_ROLE_MENUS_TABLE = _gtd("role_menus")
# ============================================================
# 预置种子数据
# ============================================================

# (code, name_zh, name_en, file_path, group, desc_zh, desc_en, icon, sort_order)
SEED_MENUS = [
    ("dashboard",       "首页看板",   "Dashboard",        "/dashboard",          "概览", "系统总览看板",       "System overview dashboard", "dashboard", 10),
    ("root_cause",      "根因分析",   "Root Cause",       "/analysis/root-cause", "分析", "PLC报警根因分析",    "PLC alarm root cause analysis", "alert", 20),
    ("capacity",        "产能分析",   "Capacity",         "/analysis/capacity",   "分析", "OEE产能效益分析",    "OEE capacity analysis", "chart", 30),
    ("data_query",      "数据查询",   "Data Query",       "/analysis/query",      "分析", "自然语言数据查询",   "Natural language data query", "search", 40),
    ("conversations",   "对话历史",   "Conversations",    "/conversations",       "记录", "历史对话归档",       "Conversation archive", "history", 50),
    ("admin_roles",     "角色管理",   "Roles",            "/admin/roles",         "系统管理", "角色与权限配置",  "Role and permission config", "team", 60),
    ("admin_users",     "用户管理",   "Users",            "/admin/users",         "系统管理", "用户账号管理",    "User account management", "user", 70),
    ("admin_menus",     "菜单管理",   "Menus",            "/admin/menus",         "系统管理", "前端菜单配置",    "Frontend menu config", "menu", 80),
    ("admin_languages", "语言管理",   "Languages",        "/admin/languages",     "系统管理", "多语言词条配置",  "i18n config", "global", 90),
    ("admin_audit",     "审计日志",   "Audit Logs",       "/admin/audit",         "系统管理", "访问审计日志",    "Access audit logs", "file-text", 100),
]

# 角色默认可见菜单（admin 见全部，无需在此列出）
# (role_name, menu_code)
SEED_ROLE_MENUS = [
    ("analyst",  "dashboard"),
    ("analyst",  "root_cause"),
    ("analyst",  "capacity"),
    ("analyst",  "data_query"),
    ("analyst",  "conversations"),

    ("operator", "dashboard"),
    ("operator", "root_cause"),
    ("operator", "capacity"),
    ("operator", "conversations"),

    ("viewer",   "dashboard"),
    ("viewer",   "capacity"),
    ("viewer",   "conversations"),
]

# (code, text_zh, text_en)
SEED_LANGUAGES = [
    ("common.confirm", "确认", "Confirm"),
    ("common.cancel",  "取消", "Cancel"),
    ("common.save",    "保存", "Save"),
    ("common.delete",  "删除", "Delete"),
    ("common.edit",    "编辑", "Edit"),
    ("login.title",    "登录", "Login"),
    ("menu.dashboard", "首页看板", "Dashboard"),
    ("menu.analysis",  "分析", "Analysis"),
    ("menu.system",    "系统管理", "System"),
]


# ============================================================
# 初始化函数
# ============================================================

def init_menu_tables() -> bool:
    """初始化菜单 / 语言 / 角色菜单关联表 + 种子数据"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_MENUS_TABLE)
            cur.execute(CREATE_LANGUAGES_TABLE)
            cur.execute(CREATE_ROLE_MENUS_TABLE)
        conn.commit()

        # 种子菜单
        menu_ids: dict[str, int] = {}
        for code, nz, ne, fp, grp, dz, de, icon, order in SEED_MENUS:
            mid = _seed_menu(conn, code, nz, ne, fp, grp, dz, de, icon, order)
            menu_ids[code] = mid

        # 种子语言词条
        for code, tz, te in SEED_LANGUAGES:
            _seed_language(conn, code, tz, te)

        # admin 角色可见所有菜单
        admin_role_id = _get_role_id(conn, "admin")
        if admin_role_id:
            for mid in menu_ids.values():
                _seed_role_menu(conn, admin_role_id, mid)

        # 其他角色按预置配置
        for role_name, menu_code in SEED_ROLE_MENUS:
            role_id = _get_role_id(conn, role_name)
            mid = menu_ids.get(menu_code)
            if role_id and mid:
                _seed_role_menu(conn, role_id, mid)

        conn.commit()
        return True
    except Exception as e:
        print(f"[menu_models] 初始化警告: {e}")
        return False
    finally:
        conn.close()


def _seed_menu(conn, code, name_zh, name_en, file_path, menu_group,
               desc_zh, desc_en, icon, sort_order) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM menus WHERE code = %s", (code,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur.execute(
            "INSERT INTO menus (code, name_zh, name_en, file_path, menu_group, "
            "desc_zh, desc_en, icon, sort_order) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (code, name_zh, name_en, file_path, menu_group, desc_zh, desc_en, icon, sort_order),
        )
        return cur.lastrowid


def _seed_language(conn, code, text_zh, text_en):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM languages WHERE code = %s", (code,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO languages (code, text_zh, text_en) VALUES (%s, %s, %s)",
                (code, text_zh, text_en),
            )


def _seed_role_menu(conn, role_id: int, menu_id: int):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM role_menus WHERE role_id = %s AND menu_id = %s",
            (role_id, menu_id),
        )
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO role_menus (role_id, menu_id) VALUES (%s, %s)",
                (role_id, menu_id),
            )


def _get_role_id(conn, name: str) -> int | None:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM roles WHERE name = %s", (name,))
        row = cur.fetchone()
        return row[0] if row else None


# ============================================================
# 菜单 CRUD
# ============================================================

def list_menus(menu_group: str = "", only_active: bool = False) -> list[dict[str, Any]]:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            conditions = []
            params: list[Any] = []
            if menu_group:
                conditions.append("menu_group = %s")
                params.append(menu_group)
            if only_active:
                conditions.append("is_active = 1")
            where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
            cur.execute(
                f"SELECT * FROM menus {where} ORDER BY sort_order, id",
                params,
            )
            rows = cur.fetchall()
            for row in rows:
                _stringify_dates(row)
            return rows
    finally:
        conn.close()


def get_menu(menu_id: int) -> dict[str, Any] | None:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("SELECT * FROM menus WHERE id = %s", (menu_id,))
            row = cur.fetchone()
            if row:
                _stringify_dates(row)
            return row
    finally:
        conn.close()


def create_menu(code: str, name_zh: str = "", name_en: str = "",
                file_path: str = "", menu_group: str = "",
                desc_zh: str = "", desc_en: str = "", icon: str = "",
                sort_order: int = 0, is_active: int = 1) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO menus (code, name_zh, name_en, file_path, menu_group, "
                "desc_zh, desc_en, icon, sort_order, is_active) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (code, name_zh, name_en, file_path, menu_group,
                 desc_zh, desc_en, icon, sort_order, is_active),
            )
            conn.commit()
            return {"success": True, "menu_id": cur.lastrowid}
    except pymysql.IntegrityError:
        return {"success": False, "error": f"菜单编码 '{code}' 已存在"}
    finally:
        conn.close()


def update_menu(menu_id: int, **kwargs) -> dict[str, Any]:
    allowed = {"code", "name_zh", "name_en", "file_path", "menu_group",
               "desc_zh", "desc_en", "icon", "sort_order", "is_active"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if not updates:
        return {"success": False, "error": "无有效更新字段"}
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            set_clause = ", ".join(f"{k} = %s" for k in updates)
            params = list(updates.values()) + [menu_id]
            cur.execute(f"UPDATE menus SET {set_clause} WHERE id = %s", params)
            conn.commit()
            return {"success": True}
    except pymysql.IntegrityError:
        return {"success": False, "error": "菜单编码冲突"}
    finally:
        conn.close()


def delete_menu(menu_id: int) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM menus WHERE id = %s", (menu_id,))
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 语言词条 CRUD
# ============================================================

def list_languages(keyword: str = "") -> list[dict[str, Any]]:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if keyword:
                like = f"%{keyword}%"
                cur.execute(
                    "SELECT * FROM languages WHERE code LIKE %s OR text_zh LIKE %s "
                    "OR text_en LIKE %s ORDER BY code",
                    (like, like, like),
                )
            else:
                cur.execute("SELECT * FROM languages ORDER BY code")
            rows = cur.fetchall()
            for row in rows:
                _stringify_dates(row)
            return rows
    finally:
        conn.close()


def get_language(lang_id: int) -> dict[str, Any] | None:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("SELECT * FROM languages WHERE id = %s", (lang_id,))
            row = cur.fetchone()
            if row:
                _stringify_dates(row)
            return row
    finally:
        conn.close()


def create_language(code: str, text_zh: str = "", text_en: str = "") -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO languages (code, text_zh, text_en) VALUES (%s, %s, %s)",
                (code, text_zh, text_en),
            )
            conn.commit()
            return {"success": True, "language_id": cur.lastrowid}
    except pymysql.IntegrityError:
        return {"success": False, "error": f"词条编码 '{code}' 已存在"}
    finally:
        conn.close()


def update_language(lang_id: int, **kwargs) -> dict[str, Any]:
    allowed = {"code", "text_zh", "text_en"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if not updates:
        return {"success": False, "error": "无有效更新字段"}
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            set_clause = ", ".join(f"{k} = %s" for k in updates)
            params = list(updates.values()) + [lang_id]
            cur.execute(f"UPDATE languages SET {set_clause} WHERE id = %s", params)
            conn.commit()
            return {"success": True}
    except pymysql.IntegrityError:
        return {"success": False, "error": "词条编码冲突"}
    finally:
        conn.close()


def delete_language(lang_id: int) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM languages WHERE id = %s", (lang_id,))
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 角色-菜单关联 CRUD
# ============================================================

def get_role_menu_ids(role_id: int) -> list[int]:
    """获取某角色已分配的菜单 ID 列表"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT menu_id FROM role_menus WHERE role_id = %s", (role_id,))
            return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def set_role_menus(role_id: int, menu_ids: list[int]) -> dict[str, Any]:
    """批量设置角色的可见菜单（覆盖式：先删后插）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM role_menus WHERE role_id = %s", (role_id,))
            for mid in menu_ids:
                cur.execute(
                    "INSERT INTO role_menus (role_id, menu_id) VALUES (%s, %s)",
                    (role_id, mid),
                )
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 按用户角色过滤菜单（登录后调用）
# ============================================================

def get_menus_for_user(user_id: int, role_names: list[str] | None = None) -> list[dict[str, Any]]:
    """
    根据用户角色返回其可见的菜单列表（已去重、仅启用、按 sort_order 排序）。

    - admin 角色：返回所有启用菜单
    - 其他角色：返回所有角色关联菜单的并集
    - 兜底：user_roles 无记录时，回退到 users.role 字段匹配 roles 表
    - 安全过滤：非 admin 用户不可见 admin_* 前缀的管理类菜单
    """
    # ── 判断用户是否为 admin（同时检查 RBAC 角色和旧 users.role 字段）──
    is_admin = bool(role_names and "admin" in role_names)
    if not is_admin:
        # RBAC 角色中不含 admin，再检查旧 users.role 字段
        conn_check = _get_conn()
        try:
            with conn_check.cursor(pymysql.cursors.DictCursor) as cur:
                cur.execute("SELECT role FROM users WHERE id = %s", (user_id,))
                user_row = cur.fetchone()
                if user_row and user_row.get("role") == "admin":
                    is_admin = True
        finally:
            conn_check.close()

    # admin 用户可看全部菜单
    if is_admin:
        return list_menus(only_active=True)

    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # ── 主查询：通过 user_roles → role_menus → menus 关联 ──
            cur.execute(
                "SELECT DISTINCT m.* FROM menus m "
                "INNER JOIN role_menus rm ON m.id = rm.menu_id "
                "INNER JOIN user_roles ur ON rm.role_id = ur.role_id "
                "WHERE ur.user_id = %s AND m.is_active = 1 "
                "ORDER BY m.sort_order, m.id",
                (user_id,),
            )
            rows = cur.fetchall()

            # ── 兜底 1：user_roles 有记录但 JOIN 返回 0 行，尝试按角色名直接查 role_menus ──
            if not rows and role_names:
                placeholders = ", ".join(["%s"] * len(role_names))
                cur.execute(
                    f"SELECT DISTINCT m.* FROM menus m "
                    f"INNER JOIN role_menus rm ON m.id = rm.menu_id "
                    f"INNER JOIN roles r ON rm.role_id = r.id "
                    f"WHERE r.name IN ({placeholders}) AND m.is_active = 1 "
                    f"ORDER BY m.sort_order, m.id",
                    role_names,
                )
                rows = cur.fetchall()

            # ── 兜底 2：仍然空，回退到 users.role 字段（兼容无 user_roles 的旧数据）──
            if not rows:
                cur.execute("SELECT role FROM users WHERE id = %s", (user_id,))
                user_row = cur.fetchone()
                if user_row and user_row.get("role"):
                    legacy_role = user_row["role"]
                    if legacy_role == "admin":
                        rows = _fetch_all_active_menus(cur)
                    else:
                        cur.execute(
                            "SELECT DISTINCT m.* FROM menus m "
                            "INNER JOIN role_menus rm ON m.id = rm.menu_id "
                            "INNER JOIN roles r ON rm.role_id = r.id "
                            "WHERE r.name = %s AND m.is_active = 1 "
                            "ORDER BY m.sort_order, m.id",
                            (legacy_role,),
                        )
                        rows = cur.fetchall()

            # ── 安全过滤：非 admin 用户移除 admin_* 前缀的管理类菜单 ──
            rows = [r for r in rows if not (r.get("code", "") or "").startswith("admin_")]

            for row in rows:
                _stringify_dates(row)
            return rows
    finally:
        conn.close()


def _fetch_all_active_menus(cur) -> list[dict[str, Any]]:
    """获取所有启用菜单（内部辅助函数）"""
    cur.execute(
        "SELECT * FROM menus WHERE is_active = 1 ORDER BY sort_order, id"
    )
    return cur.fetchall()


# ============================================================
# 工具
# ============================================================

def _stringify_dates(row: dict[str, Any]) -> None:
    for key in ("created_at", "updated_at"):
        if row.get(key) is not None:
            row[key] = str(row[key])


# 自动建表 + 种子数据
try:
    init_menu_tables()
except Exception as e:
    print(f"[menu_models] 初始化失败: {e}")
