"""
角色权限系统 — 数据库表设计与 CRUD 操作
========================================
新增表：
  - roles                  : 角色表（替代 users.role 字符串）
  - user_roles             : 用户-角色多对多关联
  - assets                 : 资产注册表（数据库表 + 文件目录）
  - role_asset_permissions : 角色-资产权限（多对多，含 R/W/Admin）
  - access_audit_log       : 访问审计日志
"""

from __future__ import annotations

import json
import os
from datetime import datetime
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


CREATE_ROLES_TABLE = _gtd("roles")
CREATE_USER_ROLES_TABLE = _gtd("user_roles")
CREATE_ASSETS_TABLE = _gtd("assets")
CREATE_ROLE_ASSET_PERMISSIONS_TABLE = _gtd("role_asset_permissions")
CREATE_ACCESS_AUDIT_LOG_TABLE = _gtd("access_audit_log")
# ============================================================
# 预置种子数据
# ============================================================

SEED_ROLES = [
    ("admin",    "系统管理员，拥有所有资产的全部权限", 1),
    ("analyst",  "数据分析师，可读写业务数据但不能管理用户和系统配置", 1),
    ("operator", "产线操作员，可读取大部分数据但不能写入敏感资产", 1),
    ("viewer",   "只读观察者，仅可读取非敏感汇总数据", 1),
]

SEED_ASSETS_DATABASE = [
    ("OEE生产记录",     "database_table", "oee_production_records",  "OEE产能/效率原始数据", 1),
    ("OEE停机事件",     "database_table", "oee_downtime_events",     "设备停机事件记录", 1),
    ("OEE质量检测",     "database_table", "oee_quality_inspections", "VP视觉检测质量数据", 1),
    ("OEE日报汇总",     "database_table", "oee_daily_summary",       "OEE日报聚合数据", 0),
    ("OEE设备配置",     "database_table", "oee_machine_config",      "设备基础配置信息", 0),
    ("日报警统计",      "database_table", "daily_alarm_stats",       "PLC报警日报统计数据", 1),
    ("生产周期",        "database_table", "production_cycles",       "生产节拍周期数据", 1),
    ("系统事件",        "database_table", "system_events",            "PLC系统事件原始日志", 1),
    ("用户表",          "database_table", "users",                    "用户账号信息", 1),
    ("对话归档",        "database_table", "conversation_archive",    "用户对话历史记录", 1),
    ("短信验证日志",    "database_table", "sms_verification_logs",   "短信验证码发送记录", 1),
    ("角色表",          "database_table", "roles",                    "角色定义表", 1),
    ("用户角色关联",    "database_table", "user_roles",               "用户-角色关联", 1),
    ("资产注册表",      "database_table", "assets",                   "资产注册信息", 1),
    ("角色资产权限",    "database_table", "role_asset_permissions",  "角色-资产权限", 1),
    ("访问审计日志",    "database_table", "access_audit_log",        "访问审计记录", 1),
]

# 根据实际部署路径动态生成
import pathlib
_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent

SEED_ASSETS_FILESYSTEM = [
    ("PLC日志目录",     "file_directory", str(_PROJECT_ROOT / "data" / "Log"),        "PLC原始报警日志文件", 1),
    ("分析输出目录",    "file_directory", str(_PROJECT_ROOT / "log" / "output"),       "SQL导出CSV和分析结果", 0),
    ("分析报告目录",    "file_directory", str(_PROJECT_ROOT / "data"),                 "根因分析报告(MD/PDF)", 1),
    ("技能脚本目录",    "file_directory", str(_PROJECT_ROOT / "skills"),               "分析技能脚本", 0),
    ("系统提示词目录",  "file_directory", str(_PROJECT_ROOT / "prompts"),              "子Agent系统提示词", 1),
    ("子Agent配置目录", "file_directory", str(_PROJECT_ROOT / "subagents"),            "子Agent定义配置", 1),
    ("字典数据目录",    "file_directory", str(_PROJECT_ROOT / "dict"),                 "术语字典JSON数据", 0),
]

# 预置角色权限矩阵
# 格式: (role_name, asset_identifier, can_read, can_write, can_admin)
SEED_PERMISSIONS = [
    # ── admin: 全部 RW ──
    # (自动化授予，此处省略)
    
    # ── analyst: 业务数据 RW，但不能管理用户/系统配置 ──
    ("analyst", "oee_production_records",   1, 1, 0),
    ("analyst", "oee_downtime_events",      1, 1, 0),
    ("analyst", "oee_quality_inspections",  1, 1, 0),
    ("analyst", "oee_daily_summary",        1, 1, 0),
    ("analyst", "oee_machine_config",       1, 1, 0),
    ("analyst", "daily_alarm_stats",        1, 1, 0),
    ("analyst", "production_cycles",        1, 1, 0),
    ("analyst", "system_events",            1, 1, 0),
    ("analyst", "conversation_archive",     1, 0, 0),  # 只读自己的
    
    # ── operator: 业务数据只读 + 非敏感文件读写 ──
    ("operator", "oee_production_records",   1, 0, 0),
    ("operator", "oee_downtime_events",      1, 0, 0),
    ("operator", "oee_quality_inspections",  1, 0, 0),
    ("operator", "oee_daily_summary",        1, 0, 0),
    ("operator", "oee_machine_config",       1, 0, 0),
    ("operator", "daily_alarm_stats",        1, 0, 0),
    ("operator", "production_cycles",        1, 0, 0),
    ("operator", "system_events",            1, 0, 0),
    ("operator", "conversation_archive",     1, 0, 0),  # 只读自己的
    
    # ── viewer: 仅非敏感汇总数据只读 ──
    ("viewer", "oee_daily_summary",    1, 0, 0),
    ("viewer", "oee_machine_config",   1, 0, 0),
    ("viewer", "conversation_archive", 1, 0, 0),  # 只读自己的
]

# 文件目录权限
SEED_FILE_PERMISSIONS = [
    ("analyst",  "PLC日志目录",     1, 0, 0),
    ("analyst",  "分析输出目录",     1, 1, 0),
    ("analyst",  "分析报告目录",     1, 1, 0),
    ("analyst",  "技能脚本目录",     1, 0, 0),
    ("analyst",  "字典数据目录",     1, 0, 0),
    
    ("operator", "PLC日志目录",     1, 0, 0),
    ("operator", "分析输出目录",     1, 1, 0),
    ("operator", "分析报告目录",     1, 0, 0),
    ("operator", "字典数据目录",     1, 0, 0),
    
    ("viewer",   "分析输出目录",     1, 0, 0),
    ("viewer",   "分析报告目录",     1, 0, 0),
    ("viewer",   "字典数据目录",     1, 0, 0),
]


# ============================================================
# 初始化函数
# ============================================================

def init_permission_tables():
    """初始化所有权限相关表 + 种子数据"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_ROLES_TABLE)
            cur.execute(CREATE_USER_ROLES_TABLE)
            cur.execute(CREATE_ASSETS_TABLE)
            cur.execute(CREATE_ROLE_ASSET_PERMISSIONS_TABLE)
            cur.execute(CREATE_ACCESS_AUDIT_LOG_TABLE)
        conn.commit()
        
        # 插入种子角色
        for name, desc, is_sys in SEED_ROLES:
            _seed_role(conn, name, desc, is_sys)
        
        # 插入种子资产（数据库表 + 文件目录）
        asset_ids: dict[str, int] = {}
        for name, atype, identifier, desc, sensitive in SEED_ASSETS_DATABASE + SEED_ASSETS_FILESYSTEM:
            aid = _seed_asset(conn, name, atype, identifier, desc, sensitive)
            asset_ids[name] = aid
        
        # admin 角色获得所有资产的 RW+Admin 权限
        admin_role_id = _get_role_id(conn, "admin")
        if admin_role_id:
            for aid in asset_ids.values():
                _seed_permission(conn, admin_role_id, aid, 1, 1, 1)
        
        # analyst / operator / viewer 按预置矩阵分配
        for role_name, asset_identifier, can_read, can_write, can_admin in SEED_PERMISSIONS:
            role_id = _get_role_id(conn, role_name)
            aid = asset_ids.get(asset_identifier)
            if role_id and aid:
                _seed_permission(conn, role_id, aid, can_read, can_write, can_admin)
        
        for role_name, asset_name, can_read, can_write, can_admin in SEED_FILE_PERMISSIONS:
            role_id = _get_role_id(conn, role_name)
            aid = asset_ids.get(asset_name)
            if role_id and aid:
                _seed_permission(conn, role_id, aid, can_read, can_write, can_admin)
        
        conn.commit()
        return True
    except Exception as e:
        print(f"[permission_models] 初始化警告: {e}")
        return False
    finally:
        conn.close()


def _seed_role(conn, name: str, description: str, is_system: int):
    """插入角色（如果不存在）"""
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM roles WHERE name = %s", (name,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO roles (name, description, is_system) VALUES (%s, %s, %s)",
                (name, description, is_system),
            )


def _seed_asset(conn, name: str, asset_type: str, identifier: str, description: str, is_sensitive: int) -> int:
    """插入资产（如果不存在），返回资产 ID"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM assets WHERE asset_type = %s AND asset_identifier = %s",
            (asset_type, identifier),
        )
        row = cur.fetchone()
        if row:
            return row[0]
        cur.execute(
            "INSERT INTO assets (name, asset_type, asset_identifier, description, is_sensitive) "
            "VALUES (%s, %s, %s, %s, %s)",
            (name, asset_type, identifier, description, is_sensitive),
        )
        return cur.lastrowid


def _seed_permission(conn, role_id: int, asset_id: int, can_read: int, can_write: int, can_admin: int):
    """插入权限（如果不存在）"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM role_asset_permissions WHERE role_id = %s AND asset_id = %s",
            (role_id, asset_id),
        )
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO role_asset_permissions (role_id, asset_id, can_read, can_write, can_admin) "
                "VALUES (%s, %s, %s, %s, %s)",
                (role_id, asset_id, can_read, can_write, can_admin),
            )


def _get_role_id(conn, name: str) -> int | None:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM roles WHERE name = %s", (name,))
        row = cur.fetchone()
        return row[0] if row else None


# ============================================================
# 角色 CRUD
# ============================================================

def list_roles() -> list[dict[str, Any]]:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("SELECT * FROM roles ORDER BY id")
            return cur.fetchall()
    finally:
        conn.close()


def create_role(name: str, description: str = "", is_system: int = 0) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO roles (name, description, is_system) VALUES (%s, %s, %s)",
                (name, description, is_system),
            )
            conn.commit()
            return {"success": True, "role_id": cur.lastrowid}
    except pymysql.IntegrityError:
        return {"success": False, "error": f"角色 '{name}' 已存在"}
    finally:
        conn.close()


def update_role(role_id: int, name: str = "", description: str = "") -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT is_system FROM roles WHERE id = %s", (role_id,))
            row = cur.fetchone()
            if not row:
                return {"success": False, "error": "角色不存在"}
            if row[0] == 1 and name:
                return {"success": False, "error": "系统内置角色不可重命名"}
            
            updates = []
            params = []
            if name:
                updates.append("name = %s")
                params.append(name)
            if description:
                updates.append("description = %s")
                params.append(description)
            if not updates:
                return {"success": False, "error": "无更新内容"}
            params.append(role_id)
            cur.execute(f"UPDATE roles SET {', '.join(updates)} WHERE id = %s", params)
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


def delete_role(role_id: int) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT is_system FROM roles WHERE id = %s", (role_id,))
            row = cur.fetchone()
            if not row:
                return {"success": False, "error": "角色不存在"}
            if row[0] == 1:
                return {"success": False, "error": "系统内置角色不可删除"}
            cur.execute("DELETE FROM roles WHERE id = %s", (role_id,))
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 用户-角色关联 CRUD
# ============================================================

def get_user_roles(user_id: int) -> list[str]:
    """获取用户的所有角色名列表（含兜底：user_roles 无记录时回退到 users.role 字段）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT r.name FROM roles r "
                "INNER JOIN user_roles ur ON r.id = ur.role_id "
                "WHERE ur.user_id = %s",
                (user_id,),
            )
            roles = [row[0] for row in cur.fetchall()]
            # 兜底：user_roles 表无记录时，回退到 users.role 字段
            if not roles:
                cur.execute("SELECT role FROM users WHERE id = %s", (user_id,))
                user_row = cur.fetchone()
                if user_row and user_row[0]:
                    legacy_role = user_row[0]
                    cur.execute("SELECT name FROM roles WHERE name = %s", (legacy_role,))
                    role_row = cur.fetchone()
                    if role_row:
                        roles = [role_row[0]]
            return roles
    finally:
        conn.close()


def get_user_roles_detailed(user_id: int) -> list[dict[str, Any]]:
    """获取用户的所有角色详情（含兜底：user_roles 无记录时回退到 users.role 字段）"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT r.* FROM roles r "
                "INNER JOIN user_roles ur ON r.id = ur.role_id "
                "WHERE ur.user_id = %s",
                (user_id,),
            )
            roles = cur.fetchall()
            # 兜底：user_roles 表无记录时，回退到 users.role 字段
            if not roles:
                cur.execute("SELECT role FROM users WHERE id = %s", (user_id,))
                user_row = cur.fetchone()
                if user_row and user_row["role"]:
                    cur.execute(
                        "SELECT * FROM roles WHERE name = %s", (user_row["role"],)
                    )
                    fallback = cur.fetchone()
                    if fallback:
                        roles = [fallback]
            return roles
    finally:
        conn.close()


def set_user_roles(user_id: int, role_ids: list[int]) -> dict[str, Any]:
    """批量设置用户的角色（先删后插）"""
    # 同时更新 users 表中的 role 字段（向后兼容）
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_roles WHERE user_id = %s", (user_id,))
            for rid in role_ids:
                cur.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                    (user_id, rid),
                )
            # 同步更新 users.role 为第一个角色名（向后兼容）
            if role_ids:
                cur.execute(
                    "SELECT name FROM roles WHERE id = %s", (role_ids[0],)
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "UPDATE users SET role = %s WHERE id = %s",
                        (row[0], user_id),
                    )
        conn.commit()
        return {"success": True}
    finally:
        conn.close()


def bind_users_to_role(role_id: int, user_ids: list[int]) -> dict[str, Any]:
    """将一个角色批量绑定到多个用户（upsert：已存在则跳过）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # 验证角色是否存在
            cur.execute("SELECT id, name FROM roles WHERE id = %s", (role_id,))
            role_row = cur.fetchone()
            if not role_row:
                return {"success": False, "error": f"角色不存在: role_id={role_id}"}

            role_name = role_row[1]
            inserted = 0
            skipped = 0

            for uid in user_ids:
                cur.execute(
                    "SELECT id FROM user_roles WHERE user_id = %s AND role_id = %s",
                    (uid, role_id),
                )
                if cur.fetchone():
                    skipped += 1
                    continue
                cur.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                    (uid, role_id),
                )
                inserted += 1

                # 如果用户还没有 role 字段值，则设置（向后兼容，不覆盖已有）
                cur.execute(
                    "UPDATE users SET role = %s WHERE id = %s AND (role = '' OR role IS NULL)",
                    (role_name, uid),
                )

        conn.commit()
        return {
            "success": True,
            "role_id": role_id,
            "inserted": inserted,
            "skipped": skipped,
        }
    finally:
        conn.close()


def get_users_by_role(role_id: int) -> list[dict[str, Any]]:
    """查询绑定指定角色的所有用户完整信息"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT u.id, u.username, u.phone, u.email, u.enterprise, "
                "u.role, u.is_active, u.created_at, u.updated_at "
                "FROM users u "
                "INNER JOIN user_roles ur ON u.id = ur.user_id "
                "WHERE ur.role_id = %s "
                "ORDER BY u.id",
                (role_id,),
            )
            return cur.fetchall()
    finally:
        conn.close()


def remove_user_from_role(role_id: int, user_id: int) -> dict[str, Any]:
    """删除用户与角色的绑定关系（移除 user_roles 中的一条记录）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # 检查绑定是否存在
            cur.execute(
                "SELECT id FROM user_roles WHERE user_id = %s AND role_id = %s",
                (user_id, role_id),
            )
            if not cur.fetchone():
                return {"success": False, "error": "该用户未绑定此角色"}

            cur.execute(
                "DELETE FROM user_roles WHERE user_id = %s AND role_id = %s",
                (user_id, role_id),
            )
        conn.commit()
        return {"success": True, "message": "已解除用户与角色的绑定"}
    finally:
        conn.close()


# ============================================================
# 资产 CRUD
# ============================================================

def list_assets(asset_type: str = "") -> list[dict[str, Any]]:
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if asset_type:
                cur.execute("SELECT * FROM assets WHERE asset_type = %s ORDER BY id", (asset_type,))
            else:
                cur.execute("SELECT * FROM assets ORDER BY asset_type, id")
            return cur.fetchall()
    finally:
        conn.close()


def create_asset(name: str, asset_type: str, asset_identifier: str,
                 description: str = "", is_sensitive: int = 0) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO assets (name, asset_type, asset_identifier, description, is_sensitive) "
                "VALUES (%s, %s, %s, %s, %s)",
                (name, asset_type, asset_identifier, description, is_sensitive),
            )
            conn.commit()
            return {"success": True, "asset_id": cur.lastrowid}
    except pymysql.IntegrityError:
        return {"success": False, "error": f"资产 '{asset_type}:{asset_identifier}' 已存在"}
    finally:
        conn.close()


def update_asset(asset_id: int, **kwargs) -> dict[str, Any]:
    allowed = {"name", "description", "is_sensitive", "asset_identifier"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if not updates:
        return {"success": False, "error": "无有效更新字段"}
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            set_clause = ", ".join(f"{k} = %s" for k in updates)
            params = list(updates.values()) + [asset_id]
            cur.execute(f"UPDATE assets SET {set_clause} WHERE id = %s", params)
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


def delete_asset(asset_id: int) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM assets WHERE id = %s", (asset_id,))
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 角色-资产权限 CRUD
# ============================================================

def get_role_permissions(role_id: int) -> list[dict[str, Any]]:
    """获取某角色的所有资产权限"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT rap.*, a.name AS asset_name, a.asset_type, a.asset_identifier "
                "FROM role_asset_permissions rap "
                "INNER JOIN assets a ON rap.asset_id = a.id "
                "WHERE rap.role_id = %s "
                "ORDER BY a.asset_type, a.name",
                (role_id,),
            )
            return cur.fetchall()
    finally:
        conn.close()


def get_role_permissions_matrix(role_id: int) -> dict[str, dict[str, bool]]:
    """获取某角色的权限矩阵 {asset_identifier: {read, write, admin}}"""
    perms = get_role_permissions(role_id)
    return {
        p["asset_identifier"]: {
            "read": bool(p["can_read"]),
            "write": bool(p["can_write"]),
            "admin": bool(p["can_admin"]),
        }
        for p in perms
    }


def set_role_permission(role_id: int, asset_id: int,
                        can_read: int = 0, can_write: int = 0,
                        can_admin: int = 0) -> dict[str, Any]:
    """设置或更新角色对资产的权限（upsert）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM role_asset_permissions WHERE role_id = %s AND asset_id = %s",
                (role_id, asset_id),
            )
            row = cur.fetchone()
            if row:
                cur.execute(
                    "UPDATE role_asset_permissions SET can_read=%s, can_write=%s, can_admin=%s "
                    "WHERE role_id=%s AND asset_id=%s",
                    (can_read, can_write, can_admin, role_id, asset_id),
                )
            else:
                cur.execute(
                    "INSERT INTO role_asset_permissions (role_id, asset_id, can_read, can_write, can_admin) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (role_id, asset_id, can_read, can_write, can_admin),
                )
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


def delete_role_permission(role_id: int, asset_id: int) -> dict[str, Any]:
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM role_asset_permissions WHERE role_id = %s AND asset_id = %s",
                (role_id, asset_id),
            )
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


def batch_set_role_permissions(role_id: int, permissions: list[dict[str, Any]]) -> dict[str, Any]:
    """批量设置角色权限 [{asset_id, can_read, can_write, can_admin}, ...]"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM role_asset_permissions WHERE role_id = %s", (role_id,))
            for p in permissions:
                cur.execute(
                    "INSERT INTO role_asset_permissions (role_id, asset_id, can_read, can_write, can_admin) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (role_id, p["asset_id"], p.get("can_read", 0),
                     p.get("can_write", 0), p.get("can_admin", 0)),
                )
            conn.commit()
            return {"success": True}
    finally:
        conn.close()


# ============================================================
# 用户权限综合查询
# ============================================================

def get_user_all_permissions(user_id: int) -> dict[str, dict[str, bool]]:
    """获取用户所有角色合并后的资产权限（取最高权限）"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT a.asset_identifier, "
                "MAX(rap.can_read) AS can_read, "
                "MAX(rap.can_write) AS can_write, "
                "MAX(rap.can_admin) AS can_admin "
                "FROM role_asset_permissions rap "
                "INNER JOIN user_roles ur ON rap.role_id = ur.role_id "
                "INNER JOIN assets a ON rap.asset_id = a.id "
                "WHERE ur.user_id = %s "
                "GROUP BY a.asset_identifier",
                (user_id,),
            )
            rows = cur.fetchall()
            return {
                row["asset_identifier"]: {
                    "read": bool(row["can_read"]),
                    "write": bool(row["can_write"]),
                    "admin": bool(row["can_admin"]),
                }
                for row in rows
            }
    finally:
        conn.close()


def get_user_asset_identifiers(user_id: int, access_level: str = "read") -> list[str]:
    """获取用户可访问（指定级别）的所有资产标识符列表"""
    column = {"read": "can_read", "write": "can_write", "admin": "can_admin"}[access_level]
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT DISTINCT a.asset_identifier FROM role_asset_permissions rap "
                f"INNER JOIN user_roles ur ON rap.role_id = ur.role_id "
                f"INNER JOIN assets a ON rap.asset_id = a.id "
                f"WHERE ur.user_id = %s AND rap.{column} = 1",
                (user_id,),
            )
            return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


# ============================================================
# 审计日志
# ============================================================

def audit_log(user_id: int, username: str, asset_type: str, asset_name: str,
              action: str, detail: str = "", ip_address: str = "") -> dict[str, Any]:
    """记录访问审计日志"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO access_audit_log (user_id, username, asset_type, asset_name, action, detail, ip_address) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (user_id, username, asset_type, asset_name, action, detail[:2000], ip_address),
            )
            conn.commit()
            return {"success": True, "log_id": cur.lastrowid}
    except Exception:
        return {"success": False}
    finally:
        conn.close()


def query_audit_logs(user_id: int = 0, action: str = "",
                     start_date: str = "", end_date: str = "",
                     page: int = 1, page_size: int = 50) -> dict[str, Any]:
    """查询审计日志（分页）"""
    conn = _get_conn()
    offset = (page - 1) * page_size
    conditions = []
    params = []
    if user_id:
        conditions.append("user_id = %s")
        params.append(user_id)
    if action:
        conditions.append("action = %s")
        params.append(action)
    if start_date:
        conditions.append("created_at >= %s")
        params.append(start_date)
    if end_date:
        conditions.append("created_at <= %s")
        params.append(end_date + " 23:59:59")
    
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(f"SELECT COUNT(*) AS total FROM access_audit_log {where}", params)
            total = cur.fetchone()["total"]
            cur.execute(
                f"SELECT * FROM access_audit_log {where} ORDER BY id DESC LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            rows = cur.fetchall()
            for row in rows:
                if row.get("created_at"):
                    row["created_at"] = str(row["created_at"])
            return {
                "success": True, "data": rows, "total": total,
                "page": page, "page_size": page_size,
            }
    finally:
        conn.close()


# 自动建表 + 种子数据
try:
    init_permission_tables()
except Exception as e:
    print(f"[permission_models] 初始化失败: {e}")
