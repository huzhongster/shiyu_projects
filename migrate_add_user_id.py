#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据库迁移脚本：为 conversation_archive 表添加 user_id 列
==========================================================
用途：
    - 检查 conversation_archive 表中是否已存在 user_id 列
    - 如果不存在，执行 ALTER TABLE 添加列 + 索引
    - 支持 --dry-run 模式（仅打印 SQL，不执行）

使用方式：
    python migrate_add_user_id.py              # 执行迁移
    python migrate_add_user_id.py --dry-run    # 仅打印 SQL
    python migrate_add_user_id.py --verbose    # 打印详细日志
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime

import pymysql

# ── 使用与项目一致的数据库连接方式 ──
sys.path.insert(0, __file__.rsplit("/", 2)[0])  # 回退到项目根目录
from core.config_manager import get_connection

logger = logging.getLogger("migrate_user_id")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ── 迁移 SQL ──
ADD_COLUMN_SQL = (
    "ALTER TABLE conversation_archive "
    "ADD COLUMN user_id INT DEFAULT NULL COMMENT '用户ID（关联 auth 用户表）'"
)

ADD_INDEX_SQL = (
    "ALTER TABLE conversation_archive "
    "ADD INDEX idx_user_id (user_id)"
)

CHECK_COLUMN_SQL = """
SELECT COUNT(*) AS cnt
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'conversation_archive'
  AND COLUMN_NAME = 'user_id'
"""

CHECK_INDEX_SQL = """
SELECT COUNT(*) AS cnt
FROM information_schema.STATISTICS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'conversation_archive'
  AND INDEX_NAME = 'idx_user_id'
"""

CHECK_TABLE_SQL = """
SELECT COUNT(*) AS cnt
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'conversation_archive'
"""


def table_exists(cur) -> bool:
    """检查 conversation_archive 表是否存在。"""
    cur.execute(CHECK_TABLE_SQL)
    row = cur.fetchone()
    return row[0] > 0


def column_exists(cur) -> bool:
    """检查 user_id 列是否已存在。"""
    cur.execute(CHECK_COLUMN_SQL)
    row = cur.fetchone()
    return row[0] > 0


def index_exists(cur) -> bool:
    """检查 idx_user_id 索引是否已存在。"""
    cur.execute(CHECK_INDEX_SQL)
    row = cur.fetchone()
    return row[0] > 0


def run_migration(dry_run: bool = False, verbose: bool = False) -> dict:
    """
    执行迁移。

    Returns:
        {"success": bool, "added_column": bool, "added_index": bool, "logs": [...]}
    """
    logs: list[str] = []
    result = {"success": True, "added_column": False, "added_index": False, "logs": logs}

    def _log(msg: str, level: str = "info"):
        logs.append(f"[{level}] {msg}")
        if verbose or level in ("warning", "error"):
            getattr(logger, level)(msg)

    _log("=" * 60)
    _log(f"迁移开始 | 时间={datetime.now().isoformat()} | dry_run={dry_run}")
    _log("=" * 60)

    try:
        conn = get_connection()
        _log(f"数据库连接成功 | host={conn.host} db={conn.db.decode() if isinstance(conn.db, bytes) else conn.db}")
    except Exception as e:
        _log(f"数据库连接失败: {e}", "error")
        result["success"] = False
        return result

    try:
        with conn.cursor() as cur:
            # 1. 检查表是否存在
            if not table_exists(cur):
                _log("表 conversation_archive 不存在，无需迁移（创建表时会自动包含 user_id 列）", "warning")
                result["success"] = True
                return result
            _log("✓ 表 conversation_archive 存在")

            # 2. 检查列是否存在
            if column_exists(cur):
                _log("✓ user_id 列已存在，跳过添加列")
            else:
                _log("→ 需要添加 user_id 列")
                if dry_run:
                    _log(f"  [DRY-RUN] 将执行: {ADD_COLUMN_SQL}")
                else:
                    cur.execute(ADD_COLUMN_SQL)
                    conn.commit()
                    _log("✓ user_id 列添加成功")
                result["added_column"] = True

            # 3. 检查索引是否存在
            if index_exists(cur):
                _log("✓ idx_user_id 索引已存在，跳过添加索引")
            else:
                _log("→ 需要添加 idx_user_id 索引")
                if dry_run:
                    _log(f"  [DRY-RUN] 将执行: {ADD_INDEX_SQL}")
                else:
                    cur.execute(ADD_INDEX_SQL)
                    conn.commit()
                    _log("✓ idx_user_id 索引添加成功")
                result["added_index"] = True

            # 4. 验证迁移结果
            if not dry_run:
                col_ok = column_exists(cur)
                idx_ok = index_exists(cur)
                if col_ok and idx_ok:
                    _log("✅ 迁移验证通过: user_id 列和 idx_user_id 索引均已就绪")
                else:
                    _log(f"❌ 迁移验证失败: column_exists={col_ok} index_exists={idx_ok}", "error")
                    result["success"] = False
            else:
                _log("  [DRY-RUN] 未实际执行，跳过验证")

    except Exception as e:
        _log(f"迁移执行异常: {e}", "error")
        result["success"] = False
    finally:
        conn.close()
        _log("数据库连接已关闭")

    _log("=" * 60)
    _log(f"迁移结束 | success={result['success']} added_column={result['added_column']} added_index={result['added_index']}")
    _log("=" * 60)

    return result


def main():
    parser = argparse.ArgumentParser(
        description="为 conversation_archive 表添加 user_id 列",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅打印将要执行的 SQL，不实际执行",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="打印详细日志",
    )
    args = parser.parse_args()

    if args.verbose:
        logger.setLevel(logging.DEBUG)

    result = run_migration(dry_run=args.dry_run, verbose=args.verbose)

    if not result["success"]:
        print("\n❌ 迁移失败！详情请查看上方日志。")
        sys.exit(1)

    if result["added_column"] or result["added_index"]:
        parts = []
        if result["added_column"]:
            parts.append("user_id 列")
        if result["added_index"]:
            parts.append("idx_user_id 索引")
        print(f"\n✅ 迁移成功！已添加: {', '.join(parts)}")
    else:
        print("\n✅ 无需迁移，user_id 列和索引均已存在。")


if __name__ == "__main__":
    main()
