#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试脚本：验证 conversation_archive 表 user_id 迁移及 CRUD 操作
================================================================
测试范围：
    1. 迁移验证 — 确认 user_id 列和 idx_user_id 索引已存在
    2. save_message — 保存带 user_id 的消息，验证写入正确
    3. list_conversations — 按 user_id 过滤会话列表
    4. get_conversation_messages — 按 user_id 过滤消息详情
    5. export_conversation — 按 user_id 过滤导出
    6. delete_conversation — 按 user_id 鉴权删除

使用方式：
    # 先执行迁移（dry-run 确认）
    python migrate_add_user_id.py --dry-run

    # 执行迁移
    python migrate_add_user_id.py

    # 运行测试
    python test_migrate_user_id.py              # 使用默认配置
    python test_migrate_user_id.py --verbose    # 详细输出

注意：
    - 测试会在 conversation_archive 表中创建临时测试数据，测试结束后自动清理
    - 不会影响已有的对话记录
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from datetime import datetime

import pymysql

# ── 路径配置 ──
sys.path.insert(0, __file__.rsplit("/", 2)[0])  # 回退到项目根目录
from core.config_manager import get_connection

# ── 导入被测试模块 ──
from db_archive import (
    save_message,
    list_conversations,
    get_conversation_messages,
    export_conversation,
    delete_conversation,
)

logger = logging.getLogger("test_migrate_user_id")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ── 测试常量 ──
TEST_USER_ID_A = 99901  # 测试用户 A
TEST_USER_ID_B = 99902  # 测试用户 B
TEST_USER_ID_ADMIN = 1  # 管理员（假设存在）

PASS = 0
FAIL = 0


def test_result(name: str, ok: bool, detail: str = ""):
    """统一输出测试结果并统计。"""
    global PASS, FAIL
    symbol = "✅" if ok else "❌"
    msg = f"  {symbol} {name}"
    if detail:
        msg += f"  —  {detail}"
    print(msg)
    if ok:
        PASS += 1
    else:
        FAIL += 1


def get_column_info(cur) -> dict | None:
    """查询 user_id 列的元数据信息。"""
    cur.execute("""
        SELECT COLUMN_NAME, DATA_TYPE, COLUMN_DEFAULT, COLUMN_COMMENT
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'conversation_archive'
          AND COLUMN_NAME = 'user_id'
    """)
    row = cur.fetchone()
    if row:
        return {
            "name": row[0],
            "type": row[1],
            "default": row[2],
            "comment": row[3],
        }
    return None


def get_index_info(cur) -> dict | None:
    """查询 idx_user_id 索引的元数据信息。"""
    cur.execute("""
        SELECT INDEX_NAME, COLUMN_NAME, NON_UNIQUE
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'conversation_archive'
          AND INDEX_NAME = 'idx_user_id'
    """)
    row = cur.fetchone()
    if row:
        return {
            "index_name": row[0],
            "column_name": row[1],
            "non_unique": row[2],
        }
    return None


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ================================================================
# 测试 1：迁移验证
# ================================================================

def test_01_migration_verification():
    """验证 user_id 列和 idx_user_id 索引已存在。"""
    section("测试 1：迁移验证 — user_id 列 & idx_user_id 索引")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # 1a. 检查列存在
            col = get_column_info(cur)
            test_result(
                "1a - user_id 列存在",
                col is not None,
                f"列信息: {col}" if col else "列不存在！请先运行 migrate_add_user_id.py",
            )

            if col:
                test_result(
                    "1b - user_id 列类型正确",
                    col["type"] == "int",
                    f"类型: {col['type']}",
                )
                test_result(
                    "1c - user_id 默认值为 NULL",
                    col["default"] is None,
                    f"默认值: {col['default']}",
                )

            # 2. 检查索引存在
            idx = get_index_info(cur)
            test_result(
                "1d - idx_user_id 索引存在",
                idx is not None,
                f"索引信息: {idx}" if idx else "索引不存在！请先运行 migrate_add_user_id.py",
            )
    finally:
        conn.close()


# ================================================================
# 测试 2：save_message 带 user_id
# ================================================================

def test_02_save_message_with_user_id():
    """测试保存消息时写入 user_id 字段。"""
    section("测试 2：save_message — 写入 user_id 字段")

    test_conv_id = f"test-userid-{uuid.uuid4().hex[:12]}"
    test_msg_id_a = f"test-msg-a-{uuid.uuid4().hex[:8]}"
    test_msg_id_b = f"test-msg-b-{uuid.uuid4().hex[:8]}"

    try:
        # 2a. 保存用户 A 的消息
        res_a = save_message(
            conversation_id=test_conv_id,
            message_id=test_msg_id_a,
            role="user",
            content="测试消息 A — 带 user_id",
            metadata={"test": True, "user": "A"},
            user_id=TEST_USER_ID_A,
        )
        test_result(
            "2a - 保存带 user_id 的消息",
            res_a.get("success") is True,
            f"result: {res_a}",
        )

        # 2b. 保存同会话的 AI 回复（也带 user_id）
        res_b = save_message(
            conversation_id=test_conv_id,
            message_id=test_msg_id_b,
            role="assistant",
            content="AI 回复 — 带 user_id",
            metadata={"test": True, "type": "reply"},
            user_id=TEST_USER_ID_A,
        )
        test_result(
            "2b - 保存同会话 AI 回复（带 user_id）",
            res_b.get("success") is True,
            f"result: {res_b}",
        )

        # 2c. 保存不带 user_id 的消息（兼容旧行为）
        test_msg_id_c = f"test-msg-c-{uuid.uuid4().hex[:8]}"
        res_c = save_message(
            conversation_id=test_conv_id,
            message_id=test_msg_id_c,
            role="user",
            content="测试消息 C — 不带 user_id",
            metadata={"test": True, "user": None},
            user_id=None,  # 不传 user_id
        )
        test_result(
            "2c - 保存不带 user_id 的消息（兼容旧行为）",
            res_c.get("success") is True,
            f"result: {res_c}",
        )

        # 2d. 验证数据库中的实际值
        conn = get_connection()
        try:
            with conn.cursor(pymysql.cursors.DictCursor) as cur:
                cur.execute(
                    "SELECT message_id, user_id FROM conversation_archive "
                    "WHERE conversation_id = %s ORDER BY id",
                    (test_conv_id,),
                )
                rows = cur.fetchall()
                by_msg_id = {row["message_id"]: row["user_id"] for row in rows}

                test_result(
                    "2d - 消息 A 的 user_id 写入正确",
                    by_msg_id.get(test_msg_id_a) == TEST_USER_ID_A,
                    f"期望={TEST_USER_ID_A} 实际={by_msg_id.get(test_msg_id_a)}",
                )
                test_result(
                    "2e - 消息 B 的 user_id 写入正确",
                    by_msg_id.get(test_msg_id_b) == TEST_USER_ID_A,
                    f"期望={TEST_USER_ID_A} 实际={by_msg_id.get(test_msg_id_b)}",
                )
                test_result(
                    "2f - 消息 C 的 user_id 为 NULL",
                    by_msg_id.get(test_msg_id_c) is None,
                    f"实际={by_msg_id.get(test_msg_id_c)}",
                )
        finally:
            conn.close()

        # 2g. 重复 message_id 应失败
        res_dup = save_message(
            conversation_id=test_conv_id,
            message_id=test_msg_id_a,  # 重复的 ID
            role="user",
            content="重复消息",
            user_id=TEST_USER_ID_A,
        )
        test_result(
            "2g - 重复 message_id 应返回失败",
            res_dup.get("success") is False,
            f"error: {res_dup.get('error', 'N/A')}",
        )
    finally:
        # 清理测试数据
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM conversation_archive WHERE conversation_id = %s",
                    (test_conv_id,),
                )
                conn.commit()
                logger.info("测试数据已清理 | conv_id=%s", test_conv_id)
        finally:
            conn.close()


# ================================================================
# 测试 3：list_conversations 按 user_id 过滤
# ================================================================

def test_03_list_conversations_by_user():
    """测试按 user_id 过滤会话列表。"""
    section("测试 3：list_conversations — 按 user_id 过滤")

    test_conv_a = f"test-list-a-{uuid.uuid4().hex[:8]}"
    test_conv_b = f"test-list-b-{uuid.uuid4().hex[:8]}"

    try:
        # 准备数据：用户 A 两个会话，用户 B 一个会话
        for conv_id, uid in [(test_conv_a, TEST_USER_ID_A), (test_conv_b, TEST_USER_ID_B)]:
            save_message(
                conversation_id=conv_id,
                message_id=f"msg-{uuid.uuid4().hex[:8]}",
                role="user",
                content=f"测试会话 {conv_id}",
                user_id=uid,
            )

        # 3a. 过滤用户 A 的会话
        res_a = list_conversations(page=1, page_size=20, user_id=TEST_USER_ID_A)
        test_result(
            "3a - 按 user_id 过滤用户 A 的会话",
            res_a.get("success") is True and any(
                r["conversation_id"] == test_conv_a for r in res_a.get("data", [])
            ),
            f"找到 {res_a.get('total', 0)} 个会话",
        )
        # 用户 A 不应该看到用户 B 的会话
        test_result(
            "3b - 用户 A 不应看到用户 B 的会话",
            not any(r["conversation_id"] == test_conv_b for r in res_a.get("data", [])),
            "用户 B 的会话已被正确隔离",
        )

        # 3c. 过滤用户 B 的会话
        res_b = list_conversations(page=1, page_size=20, user_id=TEST_USER_ID_B)
        test_result(
            "3c - 按 user_id 过滤用户 B 的会话",
            res_b.get("success") is True and any(
                r["conversation_id"] == test_conv_b for r in res_b.get("data", [])
            ),
            f"找到 {res_b.get('total', 0)} 个会话",
        )

        # 3d. 管理员（user_id=None）应看到所有会话
        res_all = list_conversations(page=1, page_size=200, user_id=None)
        found_conv_ids = {r["conversation_id"] for r in res_all.get("data", [])}
        test_result(
            "3d - user_id=None 可看到所有会话",
            test_conv_a in found_conv_ids and test_conv_b in found_conv_ids,
            f"共 {res_all.get('total', 0)} 个会话",
        )

        # 3e. user_id 字段出现在返回结果中
        for r in res_a.get("data", []):
            if r["conversation_id"] == test_conv_a:
                test_result(
                    "3e - 返回结果包含 user_id 字段",
                    r.get("user_id") == TEST_USER_ID_A,
                    f"user_id={r.get('user_id')}",
                )
                break
        else:
            test_result("3e - 返回结果包含 user_id 字段", False, "未找到会话记录")
    finally:
        # 清理
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                for cid in [test_conv_a, test_conv_b]:
                    cur.execute("DELETE FROM conversation_archive WHERE conversation_id = %s", (cid,))
                conn.commit()
        finally:
            conn.close()


# ================================================================
# 测试 4：get_conversation_messages 按 user_id 过滤
# ================================================================

def test_04_get_messages_by_user():
    """测试按 user_id 过滤消息详情。"""
    section("测试 4：get_conversation_messages — 按 user_id 过滤")

    test_conv = f"test-msg-{uuid.uuid4().hex[:8]}"

    try:
        # 准备数据
        save_message(
            conversation_id=test_conv,
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            role="user",
            content="用户 A 的消息",
            user_id=TEST_USER_ID_A,
        )

        # 4a. 用户 A 可查看自己会话的消息
        res_a = get_conversation_messages(
            conversation_id=test_conv, user_id=TEST_USER_ID_A,
        )
        test_result(
            "4a - 用户 A 可查看自己会话的消息",
            res_a.get("success") is True and res_a.get("total", 0) > 0,
            f"total={res_a.get('total')}",
        )

        # 4b. 用户 B 不可查看用户 A 会话的消息
        res_b = get_conversation_messages(
            conversation_id=test_conv, user_id=TEST_USER_ID_B,
        )
        test_result(
            "4b - 用户 B 不可查看用户 A 会话的消息",
            res_b.get("total", 0) == 0,
            f"total={res_b.get('total')} (期望=0)",
        )

        # 4c. 管理员可查看所有消息
        res_admin = get_conversation_messages(
            conversation_id=test_conv, user_id=None,
        )
        test_result(
            "4c - 管理员可查看所有消息",
            res_admin.get("success") is True and res_admin.get("total", 0) > 0,
            f"total={res_admin.get('total')}",
        )

        # 4d. 返回数据中包含 user_id 字段
        data = res_a.get("data", [])
        if data:
            test_result(
                "4d - 返回消息中包含 user_id",
                data[0].get("user_id") == TEST_USER_ID_A,
                f"user_id={data[0].get('user_id')}",
            )
    finally:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM conversation_archive WHERE conversation_id = %s", (test_conv,))
                conn.commit()
        finally:
            conn.close()


# ================================================================
# 测试 5：export_conversation 按 user_id 过滤
# ================================================================

def test_05_export_by_user():
    """测试按 user_id 过滤导出。"""
    section("测试 5：export_conversation — 按 user_id 过滤")

    test_conv = f"test-export-{uuid.uuid4().hex[:8]}"

    try:
        save_message(
            conversation_id=test_conv,
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            role="user",
            content="导出的测试消息",
            user_id=TEST_USER_ID_A,
        )

        # 5a. 用户 A 可导出自己的会话
        res_a = export_conversation(
            conversation_id=test_conv, format="json", user_id=TEST_USER_ID_A,
        )
        test_result(
            "5a - 用户 A 可导出自己的会话",
            res_a.get("success") is True,
            f"format={res_a.get('format')}",
        )
        data_a = json.loads(res_a.get("data", "{}"))
        test_result(
            "5b - 导出数据包含 user_id",
            data_a.get("user_id") == TEST_USER_ID_A,
            f"user_id={data_a.get('user_id')}",
        )

        # 5c. 用户 B 不可导出用户 A 的会话
        res_b = export_conversation(
            conversation_id=test_conv, format="json", user_id=TEST_USER_ID_B,
        )
        test_result(
            "5c - 用户 B 不可导出用户 A 的会话",
            res_b.get("success") is False or res_b.get("data") is None,
            f"success={res_b.get('success')} error={res_b.get('error', 'N/A')}",
        )

        # 5d. Markdown 格式导出
        res_md = export_conversation(
            conversation_id=test_conv, format="markdown", user_id=TEST_USER_ID_A,
        )
        test_result(
            "5d - Markdown 格式导出",
            res_md.get("success") is True and "测试消息" in res_md.get("data", ""),
            f"format={res_md.get('format')} data_len={len(res_md.get('data', ''))}",
        )
    finally:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM conversation_archive WHERE conversation_id = %s", (test_conv,))
                conn.commit()
        finally:
            conn.close()


# ================================================================
# 测试 6：delete_conversation 按 user_id 鉴权
# ================================================================

def test_06_delete_by_user():
    """测试按 user_id 鉴权删除会话。"""
    section("测试 6：delete_conversation — 按 user_id 鉴权")

    test_conv = f"test-del-{uuid.uuid4().hex[:8]}"

    try:
        save_message(
            conversation_id=test_conv,
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            role="user",
            content="待删除的测试消息",
            user_id=TEST_USER_ID_A,
        )

        # 6a. 用户 B 无权删除用户 A 的会话
        res_b = delete_conversation(
            conversation_id=test_conv, user_id=TEST_USER_ID_B,
        )
        test_result(
            "6a - 用户 B 无权删除用户 A 的会话",
            res_b.get("success") is False and "无权" in str(res_b.get("error", "")),
            f"error: {res_b.get('error', 'N/A')}",
        )

        # 6b. 用户 A 可删除自己的会话
        res_a = delete_conversation(
            conversation_id=test_conv, user_id=TEST_USER_ID_A,
        )
        test_result(
            "6b - 用户 A 可删除自己的会话",
            res_a.get("success") is True and res_a.get("deleted", 0) > 0,
            f"deleted={res_a.get('deleted')}",
        )

        # 6c. 删除后再次查询应不存在
        res_gone = get_conversation_messages(conversation_id=test_conv)
        test_result(
            "6c - 删除后会话不存在",
            res_gone.get("total", 0) == 0,
            f"total={res_gone.get('total')}",
        )

        # 6d. 删除不存在的会话
        res_none = delete_conversation(
            conversation_id="nonexistent-conv-99999",
            user_id=TEST_USER_ID_A,
        )
        test_result(
            "6d - 删除不存在的会话返回错误",
            res_none.get("success") is False,
            f"error: {res_none.get('error', 'N/A')}",
        )
    finally:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM conversation_archive WHERE conversation_id = %s", (test_conv,))
                conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


# ================================================================
# 测试 7：管理员权限（user_id=None）
# ================================================================

def test_07_admin_full_access():
    """测试管理员（user_id=None）拥有全部权限。"""
    section("测试 7：管理员权限 — user_id=None 拥有全部权限")

    test_conv = f"test-admin-{uuid.uuid4().hex[:8]}"

    try:
        save_message(
            conversation_id=test_conv,
            message_id=f"msg-{uuid.uuid4().hex[:8]}",
            role="user",
            content="管理员测试消息",
            user_id=TEST_USER_ID_A,
        )

        # 7a. 管理员可查看所有会话
        res_list = list_conversations(page=1, page_size=200, user_id=None)
        found = any(r["conversation_id"] == test_conv for r in res_list.get("data", []))
        test_result(
            "7a - 管理员可查看所有会话",
            found,
            f"找到测试会话: {found}",
        )

        # 7b. 管理员可删除任意会话
        res_del = delete_conversation(conversation_id=test_conv, user_id=None)
        test_result(
            "7b - 管理员可删除任意会话",
            res_del.get("success") is True and res_del.get("deleted", 0) > 0,
            f"deleted={res_del.get('deleted')}",
        )
    finally:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM conversation_archive WHERE conversation_id = %s", (test_conv,))
                conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


# ================================================================
# 主入口
# ================================================================

def main():
    global PASS, FAIL
    PASS = 0
    FAIL = 0

    parser = argparse.ArgumentParser(
        description="测试 conversation_archive 表 user_id 迁移及 CRUD 操作",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="详细输出")
    args = parser.parse_args()

    if args.verbose:
        logger.setLevel(logging.DEBUG)

    print("╔" + "═" * 58 + "╗")
    print("║  conversation_archive user_id 迁移 & CRUD 测试套件" + " " * 8 + "║")
    print("║  " + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " * 30 + "║")
    print("╚" + "═" * 58 + "╝")

    print("\n⚠️  注意：测试会创建临时数据，测试结束后自动清理。")
    print("   请确保已先运行 migrate_add_user_id.py 完成迁移。\n")

    # 按序执行所有测试
    test_01_migration_verification()
    test_02_save_message_with_user_id()
    test_03_list_conversations_by_user()
    test_04_get_messages_by_user()
    test_05_export_by_user()
    test_06_delete_by_user()
    test_07_admin_full_access()

    # 汇总结果
    total = PASS + FAIL
    print(f"\n{'='*60}")
    print(f"  测试汇总: 通过 {PASS}/{total}  失败 {FAIL}/{total}")
    if FAIL == 0:
        print(f"  🎉 全部测试通过！")
        print(f"{'='*60}\n")
        sys.exit(0)
    else:
        print(f"  ⚠️ 有 {FAIL} 项测试失败，请检查上方日志。")
        print(f"{'='*60}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
