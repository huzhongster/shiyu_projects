# -*- coding: utf-8 -*-
"""db_archive — 对话历史归档 DAO。

与 deepagent_plc/db_archive.py **同签名、同返回形状**，差异仅三点：

  1. DDL 来源改为项目内 ``db_schema/sql/conversation.sql``（源项目走
     ``skills/mysql-skill/schema/generated`` 生成链，本项目只有 7 张表，直接手写）；
  2. 去掉了**导入期自动建表**（``try: init_tables() except: pass``）——建表统一由
     ``core.app_lifecycle.init_databases()`` 在启动钩子里做，避免 import 阶段连库；
  3. ``user_id`` 保留为可选过滤参数（本项目单租户，恒传 ``None``），语义与源项目一致，
     这样将来接 auth 时无需改签名。新建了 ``conversation_exists()`` 供路由做 404 判定。

表：``conversation_archive`` —— 会话ID + 消息ID 唯一，一条消息一行。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import pymysql

from core.config_manager import get_connection as _get_connection
from db_schema import get_table_ddl as _gtd

logger = logging.getLogger("changcheng_plc.db_archive")

TABLE_NAME = "conversation_archive"
CREATE_CONVERSATION_ARCHIVE_TABLE = _gtd("conversation_archive")

# 迁移语句：为已有表补 user_id 列（MySQL 8.0 不支持 ADD COLUMN IF NOT EXISTS，
# 故由 init_tables() 逐条 try/except 执行）
_MIGRATIONS: tuple[str, ...] = (
    "ALTER TABLE conversation_archive "
    "ADD COLUMN user_id INT DEFAULT NULL COMMENT '用户ID（单租户恒为 NULL）'",
    "ALTER TABLE conversation_archive ADD INDEX idx_user_id (user_id)",
)


def _get_conn() -> pymysql.Connection:
    return _get_connection()


def init_tables() -> None:
    """建表 + 迁移（幂等）。由 ``core.app_lifecycle.init_databases()`` 调用。"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_CONVERSATION_ARCHIVE_TABLE)
            for stmt in _MIGRATIONS:
                try:
                    cur.execute(stmt)
                except Exception:  # noqa: BLE001 —— 列/索引已存在
                    pass
        conn.commit()
        logger.info("conversation_archive 表就绪")
    finally:
        conn.close()


# ─────────────────────────────────────────────
# 写入
# ─────────────────────────────────────────────

def save_message(
    conversation_id: str,
    message_id: str,
    role: str,
    content: str,
    metadata: dict[str, Any] | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """保存一条对话消息。

    Args:
        conversation_id: 会话 ID（= thread_id）
        message_id: 消息唯一 ID（唯一键，重复插入返回 success=False）
        role: 'user' / 'assistant' / 'system'
        content: 消息正文
        metadata: 扩展元数据（artifacts / attachments / token_usage / quota …）
        user_id: 用户 ID（单租户恒 None）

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
    except Exception as e:  # noqa: BLE001
        logger.error("save_message 失败 | conversation_id=%s error=%s", conversation_id, e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


# ─────────────────────────────────────────────
# 读取
# ─────────────────────────────────────────────

def list_conversations(
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """分页查询会话列表（按最近活跃时间倒序）。

    Returns:
        {"success", "data": [...], "total", "page", "page_size", "total_pages"}
        每条 data 项：conversation_id / message_count / first_message_at /
                     last_message_at / first_user_query / user_id
    """
    conn = _get_conn()
    offset = (page - 1) * page_size
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            conditions: list[str] = []
            params: list[Any] = []
            if user_id is not None:
                conditions.append("user_id = %s")
                params.append(user_id)
            if keyword:
                conditions.append("content LIKE %s")
                params.append(f"%{keyword}%")
            where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

            cur.execute(
                f"SELECT COUNT(DISTINCT conversation_id) AS total "
                f"FROM conversation_archive {where_clause}",
                params,
            )
            total = cur.fetchone()["total"]

            cur.execute(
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
                "LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            rows = cur.fetchall()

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
    except Exception as e:  # noqa: BLE001
        logger.error("list_conversations 失败: %s", e)
        return {
            "success": False,
            "error": str(e),
            "data": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 0,
        }
    finally:
        conn.close()


def get_conversation_messages(
    conversation_id: str,
    page: int = 1,
    page_size: int = 100,
    user_id: int | None = None,
) -> dict[str, Any]:
    """获取指定会话的消息（按时间正序）。

    每条消息的 ``metadata_json`` 会被解析成 dict，并把 ``artifacts`` /
    ``attachments`` 提到顶层，前端无需下钻（``metadata_json`` 原样保留）。
    """
    conn = _get_conn()
    offset = (page - 1) * page_size
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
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
                "SELECT id, conversation_id, message_id, role, content, "
                "metadata_json, created_at, user_id "
                "FROM conversation_archive "
                f"{where_clause} "
                "ORDER BY created_at ASC, id ASC "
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
    except Exception as e:  # noqa: BLE001
        logger.error("get_conversation_messages 失败 | id=%s error=%s", conversation_id, e)
        return {
            "success": False,
            "error": str(e),
            "data": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 0,
        }
    finally:
        conn.close()


def conversation_exists(conversation_id: str) -> bool:
    """会话是否已归档过消息（路由 404 判定用）。"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM conversation_archive WHERE conversation_id = %s LIMIT 1",
                (conversation_id,),
            )
            return cur.fetchone() is not None
    except Exception:  # noqa: BLE001
        return False
    finally:
        conn.close()


def count_messages(conversation_id: str) -> int:
    """会话消息条数。"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM conversation_archive WHERE conversation_id = %s",
                (conversation_id,),
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001
        return 0
    finally:
        conn.close()


# ─────────────────────────────────────────────
# 导出
# ─────────────────────────────────────────────

def export_conversation(
    conversation_id: str,
    format: str = "json",
    user_id: int | None = None,
) -> dict[str, Any]:
    """导出会话为 JSON 或 Markdown 文本。

    Returns:
        {"success": True, "data": "<文本>", "format": "markdown"|"json"}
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
                "SELECT role, content, created_at, user_id "
                "FROM conversation_archive "
                f"{where_clause} "
                "ORDER BY created_at ASC, id ASC",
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

            return {
                "success": True,
                "data": json.dumps(
                    {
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
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                "format": "json",
            }
    except Exception as e:  # noqa: BLE001
        logger.error("export_conversation 失败 | id=%s error=%s", conversation_id, e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


# ─────────────────────────────────────────────
# 删除
# ─────────────────────────────────────────────

def delete_conversation(conversation_id: str, user_id: int | None = None) -> dict[str, Any]:
    """删除指定会话的全部消息（物理删除）。"""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if user_id is not None:
                cur.execute(
                    "SELECT COUNT(*) FROM conversation_archive "
                    "WHERE conversation_id = %s AND user_id = %s",
                    (conversation_id, user_id),
                )
                if cur.fetchone()[0] == 0:
                    cur.execute(
                        "SELECT COUNT(*) FROM conversation_archive WHERE conversation_id = %s",
                        (conversation_id,),
                    )
                    if cur.fetchone()[0] > 0:
                        return {"success": False, "error": "无权删除该会话（不属于当前用户）"}
                    return {"success": False, "error": f"会话 '{conversation_id}' 不存在"}

            cur.execute(
                "DELETE FROM conversation_archive WHERE conversation_id = %s",
                (conversation_id,),
            )
            deleted = cur.rowcount
            conn.commit()
            return {"success": True, "deleted": deleted}
    except Exception as e:  # noqa: BLE001
        logger.error("delete_conversation 失败 | id=%s error=%s", conversation_id, e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


def batch_delete_conversations(
    conversation_ids: list[str],
    user_id: int | None = None,
) -> dict[str, Any]:
    """批量删除多个会话（物理删除）。

    Returns:
        {"success": True, "deleted": N, "requested": M, "deleted_ids": [...]}
    """
    ids = [cid for cid in dict.fromkeys(conversation_ids) if cid and cid.strip()]
    if not ids:
        return {"success": False, "error": "conversation_ids 不能为空"}

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            placeholders = ", ".join(["%s"] * len(ids))

            if user_id is not None:
                cur.execute(
                    "SELECT DISTINCT conversation_id FROM conversation_archive "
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
    except Exception as e:  # noqa: BLE001
        logger.error("batch_delete_conversations 失败: %s", e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


__all__ = [
    "TABLE_NAME",
    "CREATE_CONVERSATION_ARCHIVE_TABLE",
    "init_tables",
    "save_message",
    "list_conversations",
    "get_conversation_messages",
    "conversation_exists",
    "count_messages",
    "export_conversation",
    "delete_conversation",
    "batch_delete_conversations",
]
