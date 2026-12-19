"""
数据库表设计与 CRUD 操作
========================
- users 表：用户名 / 密码哈希 / 手机号 / 角色 / 状态
- sms_verification_logs 表：短信验证码发送记录
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta
from typing import Any

import pymysql

# ── 数据库配置（统一由 core.config_manager 管理） ──
from core.config_manager import get_connection as _get_connection


def _get_conn() -> pymysql.Connection:
    return _get_connection()


# ─────────────────────────────────────────────
# 建表语句（首次导入时自动执行）
# ─────────────────────────────────────────────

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


CREATE_USERS_TABLE = _gtd("users")
CREATE_SMS_LOGS_TABLE = _gtd("sms_verification_logs")
ADD_ENTERPRISE_COLUMN = """
ALTER TABLE users ADD COLUMN enterprise VARCHAR(128) DEFAULT '' COMMENT '企业/公司名称' AFTER email
"""

ADD_ENTERPRISE_INDEX = """
ALTER TABLE users ADD INDEX idx_enterprise (enterprise)
"""


def init_tables():
    """初始化数据库表"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_USERS_TABLE)
            cur.execute(CREATE_SMS_LOGS_TABLE)
            # 兼容已有数据库：新增 enterprise 列
            try:
                cur.execute(ADD_ENTERPRISE_COLUMN)
            except Exception:
                pass  # 列已存在则忽略
            try:
                cur.execute(ADD_ENTERPRISE_INDEX)
            except Exception:
                pass  # 索引已存在则忽略
        conn.commit()
    finally:
        conn.close()


# 自动建表
try:
    init_tables()
except Exception:
    pass  # 首次启动时 DB 可能尚未就绪


# ─────────────────────────────────────────────
# 密码哈希工具（SHA-256 + 盐值，避免引入额外依赖）
# ─────────────────────────────────────────────

SALT = os.environ.get("PASSWORD_SALT") or "deepagent_plc_salt_2026"


def hash_password(password: str) -> str:
    """SHA-256 哈希密码"""
    return hashlib.sha256(f"{SALT}:{password}".encode("utf-8")).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    """验证密码"""
    return hash_password(password) == password_hash


# ─────────────────────────────────────────────
# 用户 CRUD 操作
# ─────────────────────────────────────────────

def create_user(username: str, password: str, phone: str = "", email: str = "", role: str = "operator", enterprise: str = "") -> dict[str, Any]:
    """创建新用户，并自动分配默认角色到 user_roles 表"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            pw_hash = hash_password(password)
            sql = (
                "INSERT INTO users (username, password_hash, phone, email, enterprise, role) "
                "VALUES (%s, %s, %s, %s, %s, %s)"
            )
            cur.execute(sql, (username, pw_hash, phone, email, enterprise, role))
            user_id = cur.lastrowid

            # 自动分配默认角色到 user_roles 表（RBAC 体系）
            cur.execute(
                "SELECT id FROM roles WHERE name = %s", (role,)
            )
            role_row = cur.fetchone()
            if role_row:
                try:
                    cur.execute(
                        "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                        (user_id, role_row[0]),
                    )
                except pymysql.IntegrityError:
                    pass  # 关联已存在则忽略

            conn.commit()
            return {"success": True, "user_id": user_id, "username": username}
    except pymysql.IntegrityError as e:
        err_code, err_msg = e.args if len(e.args) == 2 else (0, str(e))
        if err_code == 1062 or "Duplicate" in str(err_msg):
            return {"success": False, "error": f"用户名 '{username}' 已存在"}
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


def get_user_by_username(username: str) -> dict[str, Any] | None:
    """根据用户名查询用户"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT id, username, password_hash, phone, email, enterprise, role, is_active, created_at, updated_at "
                "FROM users WHERE username = %s",
                (username,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def get_user_by_phone(phone: str) -> dict[str, Any] | None:
    """根据手机号查询用户"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT id, username, password_hash, phone, email, enterprise, role, is_active, created_at, updated_at "
                "FROM users WHERE phone = %s",
                (phone,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    """根据 ID 查询用户"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT id, username, password_hash, phone, email, enterprise, role, is_active, created_at, updated_at "
                "FROM users WHERE id = %s",
                (user_id,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_users(
    page: int = 1,
    page_size: int = 20,
    keyword: str = "",
    enterprise: str = "",
    role: str = "",
    is_active: int | None = None,
) -> dict[str, Any]:
    """分页查询用户列表，支持多条件筛选"""
    conn = _get_conn()
    offset = (page - 1) * page_size
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 构建动态 WHERE 条件
            conditions: list[str] = []
            params: list[Any] = []

            if keyword:
                like_kw = f"%{keyword}%"
                conditions.append("(username LIKE %s OR phone LIKE %s OR email LIKE %s OR enterprise LIKE %s)")
                params.extend([like_kw, like_kw, like_kw, like_kw])
            if enterprise:
                conditions.append("enterprise LIKE %s")
                params.append(f"%{enterprise}%")
            if role:
                conditions.append("role = %s")
                params.append(role)
            if is_active is not None:
                conditions.append("is_active = %s")
                params.append(is_active)

            where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

            # 查询总数
            count_sql = f"SELECT COUNT(*) AS total FROM users {where_clause}"
            cur.execute(count_sql, params)
            total = cur.fetchone()["total"]

            # 查询数据
            data_sql = (
                f"SELECT id, username, phone, email, enterprise, role, is_active, created_at, updated_at "
                f"FROM users {where_clause} ORDER BY id DESC LIMIT %s OFFSET %s"
            )
            cur.execute(data_sql, params + [page_size, offset])
            rows = cur.fetchall()
            return {
                "success": True,
                "data": rows,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
            }
    finally:
        conn.close()


def update_user(
    user_id: int,
    username: str | None = None,
    password: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    enterprise: str | None = None,
    role: str | None = None,
    is_active: int | None = None,
) -> dict[str, Any]:
    """更新用户信息"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            fields = []
            values: list[Any] = []

            if username is not None:
                fields.append("username = %s")
                values.append(username)
            if password is not None:
                fields.append("password_hash = %s")
                values.append(hash_password(password))
            if phone is not None:
                fields.append("phone = %s")
                values.append(phone)
            if email is not None:
                fields.append("email = %s")
                values.append(email)
            if enterprise is not None:
                fields.append("enterprise = %s")
                values.append(enterprise)
            if role is not None:
                fields.append("role = %s")
                values.append(role)
            if is_active is not None:
                fields.append("is_active = %s")
                values.append(is_active)

            if not fields:
                return {"success": False, "error": "没有需要更新的字段"}

            values.append(user_id)
            sql = f"UPDATE users SET {', '.join(fields)} WHERE id = %s"
            cur.execute(sql, values)
            conn.commit()

            if cur.rowcount == 0:
                return {"success": False, "error": "用户不存在"}
            return {"success": True, "message": "更新成功"}
    except pymysql.IntegrityError as e:
        err_code, err_msg = e.args if len(e.args) == 2 else (0, str(e))
        if err_code == 1062 or "Duplicate" in str(err_msg):
            return {"success": False, "error": "用户名已存在"}
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


def delete_user(user_id: int) -> dict[str, Any]:
    """删除用户"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
            conn.commit()
            if cur.rowcount == 0:
                return {"success": False, "error": "用户不存在"}
            return {"success": True, "message": "删除成功"}
    finally:
        conn.close()


def change_password(user_id: int, old_password: str, new_password: str) -> dict[str, Any]:
    """修改密码"""
    user = get_user_by_id(user_id)
    if not user:
        return {"success": False, "error": "用户不存在"}
    if not verify_password(old_password, user["password_hash"]):
        return {"success": False, "error": "原密码不正确"}
    return update_user(user_id, password=new_password)


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    """用户名+密码认证，成功返回用户信息（不含密码哈希），失败返回 None"""
    user = get_user_by_username(username)
    if not user:
        return None
    if not user["is_active"]:
        return None
    if not verify_password(password, user["password_hash"]):
        return None
    # 去除敏感字段
    user.pop("password_hash", None)
    return user


# ─────────────────────────────────────────────
# 短信验证码记录操作
# ─────────────────────────────────────────────

def save_sms_code(phone: str, code: str, purpose: str = "login", ttl_minutes: int = 5) -> None:
    """保存短信验证码到数据库"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            expires_at = datetime.now() + timedelta(minutes=ttl_minutes)
            sql = (
                "INSERT INTO sms_verification_logs (phone, code, purpose, expires_at) "
                "VALUES (%s, %s, %s, %s)"
            )
            cur.execute(sql, (phone, code, purpose, expires_at))
            conn.commit()
    finally:
        conn.close()


def verify_sms_code(phone: str, code: str, purpose: str = "login") -> bool:
    """校验短信验证码（有效期内、未被使用）"""
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            now = datetime.now()
            sql = (
                "SELECT id, code, expires_at, is_used FROM sms_verification_logs "
                "WHERE phone = %s AND purpose = %s AND is_used = 0 AND expires_at > %s "
                "ORDER BY id DESC LIMIT 1"
            )
            cur.execute(sql, (phone, purpose, now))
            row = cur.fetchone()
            if not row:
                return False
            if row["code"] != code:
                return False
            # 标记为已使用
            cur.execute("UPDATE sms_verification_logs SET is_used = 1 WHERE id = %s", (row["id"],))
            conn.commit()
            return True
    finally:
        conn.close()
