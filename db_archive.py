"""
对话历史归档数据库模块
======================
- conversation_archive 表：存储用户与 AI 的对话记录
- 提供 INSERT / SELECT / EXPORT 操作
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


# ─────────────────────────────────────────────
# 建表语句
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


CREATE_CONVERSATION_ARCHIVE_TABLE = _gtd("conversation_archive")
# 迁移语句：为已有表添加 user_id 列（如果尚不存在）
MIGRATE_ADD_USER_ID = """
ALTER TABLE conversation_archive
ADD COLUMN IF NOT EXISTS user_id INT DEFAULT NULL COMMENT '用户ID（关联 auth 用户表）',
ADD INDEX IF NOT EXISTS idx_user_id (user_id);
"""


def init_tables():
    """初始化归档表（含迁移：为已有表添加 user_id 列）"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_CONVERSATION_ARCHIVE_TABLE)
            # 兼容已有表：尝试添加 user_id 列（MySQL 5.7+ / 8.0 语法略有差异）
            try:
                cur.execute("ALTER TABLE conversation_archive ADD COLUMN user_id INT DEFAULT NULL COMMENT '用户ID（关联 auth 用户表）'")
            except Exception:
                pass  # 列已存在则忽略
            try:
                cur.execute("ALTER TABLE conversation_archive ADD INDEX idx_user_id (user_id)")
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
# CRUD 操作
# ─────────────────────────────────────────────

def save_message(
    conversation_id: str,
    message_id: str,
    role: str,
    content: str,
    metadata: dict[str, Any] | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """保存一条对话消息到归档表。

    Args:
        conversation_id: 会话 ID（对应 thread_id）
        message_id: 消息唯一 ID
        role: 角色，'user' 或 'assistant'
        content: 消息正文
        metadata: 扩展元数据（可选）
        user_id: 用户 ID（可选，用于绑定用户与对话）

    Returns:
        {"success": True, "id": row_id} 或 {"success": False, "error": "..."}
    """
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            sql = (
                "INSERT INTO conversation_archive "
                "(conversation_id, message_id, role, content, metadata_json, user_id) "
                "VALUES (%s, %s, %s, %s, %s, %s)"
            )
            meta_json = json.dumps(metadata, ensure_ascii=False) if metadata else None
            cur.execute(sql, (conversation_id, message_id, role, content, meta_json, user_id))
            conn.commit()
            return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        err_code, err_msg = e.args if len(e.args) == 2 else (0, str(e))
        if err_code == 1062 or "Duplicate" in str(err_msg):
            return {"success": False, "error": f"消息 ID '{message_id}' 已存在"}
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


def list_conversations(
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """分页查询会话列表（按最近活跃时间排序）。

    Args:
        page: 页码，从 1 开始
        page_size: 每页条数
        keyword: 可选搜索关键词（匹配 content）
        user_id: 可选用户 ID 过滤（只查询该用户的会话）

    Returns:
        {"success": True, "data": [...], "total": N, "page": 1, "page_size": 20}
    """
    conn = _get_conn()
    offset = (page - 1) * page_size
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 构建 WHERE 条件
            conditions = []
            params: list[Any] = []

            if user_id is not None:
                conditions.append("user_id = %s")
                params.append(user_id)

            if keyword:
                conditions.append("content LIKE %s")
                params.append(f"%{keyword}%")

            where_clause = ""
            if conditions:
                where_clause = "WHERE " + " AND ".join(conditions)

            count_sql = f"SELECT COUNT(DISTINCT conversation_id) AS total FROM conversation_archive {where_clause}"
            cur.execute(count_sql, params)
            total = cur.fetchone()["total"]

            # 在 SELECT 中也返回 user_id（取该会话中第一条消息的 user_id）
            list_sql = (
                "SELECT "
                "  conversation_id, "
                "  COUNT(*) AS message_count, "
                "  MIN(created_at) AS first_message_at, "
                "  MAX(created_at) AS last_message_at, "
                "  SUBSTRING(MAX(CASE WHEN role='user' THEN content END), 1, 100) AS first_user_query, "
                "  MAX(user_id) AS user_id "
                "FROM conversation_archive "
                f"{where_clause} "
                "GROUP BY conversation_id "
                "ORDER BY last_message_at DESC "
                "LIMIT %s OFFSET %s"
            )
            cur.execute(list_sql, params + [page_size, offset])
            rows = cur.fetchall()

            # 格式化时间
            for row in rows:
                for key in ("first_message_at", "last_message_at"):
                    if row.get(key) and isinstance(row[key], datetime):
                        row[key] = row[key].strftime("%Y-%m-%d %H:%M:%S")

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


def get_conversation_messages(
    conversation_id: str,
    page: int = 1,
    page_size: int = 100,
    user_id: int | None = None,
) -> dict[str, Any]:
    """获取指定会话的全部消息（按时间正序）。

    Args:
        conversation_id: 会话 ID
        page: 页码
        page_size: 每页条数
        user_id: 可选用户 ID 过滤（非管理员只能查看自己的会话消息）

    Returns:
        {"success": True, "data": [...], "total": N, ...}
    """
    conn = _get_conn()
    offset = (page - 1) * page_size
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 构建条件
            where_parts = ["conversation_id = %s"]
            params: list[Any] = [conversation_id]
            if user_id is not None:
                where_parts.append("user_id = %s")
                params.append(user_id)
            where_clause = "WHERE " + " AND ".join(where_parts)

            cur.execute(
                f"SELECT COUNT(*) AS total FROM conversation_archive {where_clause}",
                params,
            )
            total = cur.fetchone()["total"]

            if total == 0:
                return {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "total_pages": 0,
                }

            cur.execute(
                f"SELECT id, conversation_id, message_id, role, content, metadata_json, created_at, user_id "
                f"FROM conversation_archive "
                f"{where_clause} "
                "ORDER BY created_at ASC "
                "LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            rows = cur.fetchall()

            for row in rows:
                if row.get("created_at") and isinstance(row["created_at"], datetime):
                    row["created_at"] = row["created_at"].strftime("%Y-%m-%d %H:%M:%S")
                if row.get("metadata_json") and isinstance(row["metadata_json"], str):
                    try:
                        row["metadata_json"] = json.loads(row["metadata_json"])
                    except json.JSONDecodeError:
                        pass
                # ── 顶层提取 artifacts / attachments ──
                # 前端历史详情页可直接读 row["artifacts"] 渲染产物卡片、
                # row["attachments"] 渲染上传文件，无需下钻 metadata_json
                # （metadata_json 原样保留，向后兼容）。
                meta = row.get("metadata_json")
                row["artifacts"] = meta.get("artifacts") if isinstance(meta, dict) else None
                row["attachments"] = meta.get("attachments") if isinstance(meta, dict) else None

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


def export_conversation(conversation_id: str, format: str = "json", user_id: int | None = None) -> dict[str, Any]:
    """导出指定会话为 JSON 或 Markdown 格式。

    Args:
        conversation_id: 会话 ID
        format: "json" 或 "markdown"
        user_id: 可选用户 ID 过滤

    Returns:
        {"success": True, "data": "..."} 或 {"success": False, "error": "..."}
    """
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            where_parts = ["conversation_id = %s"]
            params: list[Any] = [conversation_id]
            if user_id is not None:
                where_parts.append("user_id = %s")
                params.append(user_id)
            where_clause = "WHERE " + " AND ".join(where_parts)

            cur.execute(
                f"SELECT role, content, created_at, user_id "
                f"FROM conversation_archive "
                f"{where_clause} "
                "ORDER BY created_at ASC",
                params,
            )
            rows = cur.fetchall()

            if not rows:
                return {"success": False, "error": f"会话 '{conversation_id}' 不存在"}

            for row in rows:
                if row.get("created_at") and isinstance(row["created_at"], datetime):
                    row["created_at"] = row["created_at"].strftime("%Y-%m-%d %H:%M:%S")

            if format == "markdown":
                lines = [f"# 对话记录 - {conversation_id}\n"]
                for i, row in enumerate(rows, 1):
                    role_label = "👤 用户" if row["role"] == "user" else "🤖 助手"
                    timestamp = row.get("created_at", "")
                    lines.append(f"## {i}. {role_label} ({timestamp})\n")
                    lines.append(row["content"])
                    lines.append("\n---\n")
                return {"success": True, "data": "\n".join(lines), "format": "markdown"}

            # JSON format
            return {
                "success": True,
                "data": json.dumps({
                    "conversation_id": conversation_id,
                    "user_id": rows[0].get("user_id") if rows else None,
                    "messages": [
                        {
                            "role": row["role"],
                            "content": row["content"],
                            "created_at": row.get("created_at"),
                            "user_id": row.get("user_id"),
                        }
                        for row in rows
                    ],
                }, ensure_ascii=False, indent=2),
                "format": "json",
            }
    finally:
        conn.close()


def delete_conversation(conversation_id: str, user_id: int | None = None) -> dict[str, Any]:
    """删除指定会话的全部消息（软删除暂不支持，直接物理删除）。

    Args:
        conversation_id: 会话 ID
        user_id: 可选，用于校验会话归属（仅当会话有 user_id 且匹配时才删除）
    """
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if user_id is not None:
                # 先检查是否有该用户的记录（防止越权删除）
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM conversation_archive "
                    "WHERE conversation_id = %s AND user_id = %s",
                    (conversation_id, user_id),
                )
                row = cur.fetchone()
                if row[0] == 0:
                    # 检查会话是否存在但属于其他用户
                    cur.execute(
                        "SELECT COUNT(*) AS cnt FROM conversation_archive WHERE conversation_id = %s",
                        (conversation_id,),
                    )
                    exist_row = cur.fetchone()
                    if exist_row[0] > 0:
                        return {"success": False, "error": "无权删除该会话（不属于当前用户）"}
                    return {"success": False, "error": f"会话 '{conversation_id}' 不存在"}

            cur.execute(
                "DELETE FROM conversation_archive WHERE conversation_id = %s",
                (conversation_id,),
            )
            deleted = cur.rowcount
            conn.commit()
            return {"success": True, "deleted": deleted}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


def batch_delete_conversations(
    conversation_ids: list[str], user_id: int | None = None
) -> dict[str, Any]:
    """批量删除多个会话的全部消息（物理删除）。

    Args:
        conversation_ids: 待删除的会话 ID 列表
        user_id: 可选，用于校验会话归属（仅删除属于该用户的会话）

    Returns:
        {"success": True, "deleted": N, "requested": M, "deleted_ids": [...]}
    """
    # 去重并过滤空值
    ids = [cid for cid in dict.fromkeys(conversation_ids) if cid and cid.strip()]
    if not ids:
        return {"success": False, "error": "conversation_ids 不能为空"}

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            placeholders = ", ".join(["%s"] * len(ids))

            # 校验归属：仅保留属于当前用户的会话 ID
            if user_id is not None:
                cur.execute(
                    f"SELECT DISTINCT conversation_id FROM conversation_archive "
                    f"WHERE conversation_id IN ({placeholders}) AND user_id = %s",
                    ids + [user_id],
                )
                owned = [row[0] for row in cur.fetchall()]
                if not owned:
                    return {
                        "success": False,
                        "error": "无可删除的会话（不存在或不属于当前用户）",
                    }
                ids = owned
                placeholders = ", ".join(["%s"] * len(ids))

            cur.execute(
                f"DELETE FROM conversation_archive WHERE conversation_id IN ({placeholders})",
                ids,
            )
            deleted = cur.rowcount
            conn.commit()
            return {
                "success": True,
                "deleted": deleted,
                "requested": len(conversation_ids),
                "deleted_ids": ids,
            }
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        conn.close()

