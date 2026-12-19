#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 用量数据库一键初始化
========================
创建数据库（若不存在）+ 两张用量表，并可选做端到端写读自检。

用法：
    python init_usage_database.py            # 建库 + 建表 + 打印结果
    python init_usage_database.py --verify   # 额外写入一条自检记录 → 查询 → 清理

连接参数读取 core/config_manager.py（可用环境变量覆盖）：
    PLC_DB_HOST / PLC_DB_PORT / PLC_DB_USER / PLC_DB_PASSWORD / PLC_DB_NAME
    （默认 127.0.0.1:3306，root/123456，库名 testdb）

说明：
  - server.py 启动时只建表不建库（init_usage_tables()），因此首次部署
    需先运行本脚本（或手工 CREATE DATABASE），否则连接会因库不存在而失败。
  - 全程幂等，可重复执行。
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pymysql  # noqa: E402

from core.config_manager import get_db_config  # noqa: E402
from core.usage_store import (  # noqa: E402
    init_usage_tables,
    query_daily,
    save_usage_record,
)


def ensure_database() -> str:
    """连接 MySQL 服务器（不选库），CREATE DATABASE IF NOT EXISTS。"""
    cfg = get_db_config()
    conn = pymysql.connect(
        host=cfg.host, port=cfg.port, user=cfg.user, password=cfg.password,
        charset="utf8mb4", connect_timeout=cfg.connect_timeout,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE DATABASE IF NOT EXISTS `%s` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci" % cfg.database
            )
        conn.commit()
    finally:
        conn.close()
    return cfg.database


def verify_write_path() -> None:
    """端到端自检：save_usage_record 写入 → query_daily 读到 → 删除测试数据。

    使用独立的 request_id / 测试用户ID(999999999)，不与真实数据冲突。
    """
    test_req = "__init_selftest__" + uuid.uuid4().hex[:8]
    test_user = 999999999
    ok = save_usage_record({
        "request_id": test_req,
        "user_id": test_user,
        "username": "init_selftest",
        "endpoint": "/chat",
        "model": "deepseek-v4-flash",
        "llm_call_count": 1,
        "prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200,
        "cache_hit_tokens": 600, "cache_miss_tokens": 400,
        "status": "ok", "elapsed_ms": 321,
    })
    if not ok:
        raise RuntimeError("自检写入失败：save_usage_record 返回 False（查看日志）")

    import datetime as _dt
    today = _dt.date.today()
    rows = query_daily(str(today), str(today), user_id=test_user)
    hit = [r for r in rows if r.get("request_count")]
    assert hit, "自检读取失败：日聚合未查到测试记录"
    row = hit[0]
    print(f"    自检写入/读取 OK: request_count={row['request_count']}, "
          f"prompt_tokens={row['prompt_tokens']}, "
          f"cache_hit_tokens={row['cache_hit_tokens']}")

    # 清理测试数据（明细 + 日聚合）
    from core.usage_store import _get_conn
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM llm_usage_log WHERE request_id = %s", (test_req,))
            cur.execute("DELETE FROM llm_usage_daily WHERE user_id = %s", (test_user,))
        conn.commit()
    finally:
        conn.close()
    print("    自检数据已清理")


def main() -> int:
    do_verify = "--verify" in sys.argv

    print("=" * 60)
    cfg = get_db_config()
    print(f"MySQL  : {cfg.host}:{cfg.port}  (user={cfg.user})")
    print(f"数据库 : {cfg.database}")

    print("[1/3] 创建数据库（若不存在）...")
    ensure_database()
    print(f"    OK: `{cfg.database}` 已就绪")

    print("[2/3] 创建用量表（若不存在）...")
    if not init_usage_tables():
        print("    失败：无法创建表（请检查账号权限 / MySQL 状态）")
        return 1
    print("    OK: llm_usage_log（明细表）")
    print("    OK: llm_usage_daily（日聚合表）")

    print("[3/3] 校验表结构...")
    from core.usage_store import _get_conn
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            for table in ("llm_usage_log", "llm_usage_daily"):
                cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                cnt = cur.fetchone()[0]
                print(f"    {table}: 存在，当前 {cnt} 行")
    finally:
        conn.close()

    if do_verify:
        print("附加：端到端写读自检...")
        verify_write_path()

    print("=" * 60)
    print("全部完成。server.py 启动后会自动向这两张表写入用量数据。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
