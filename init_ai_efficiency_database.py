#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 人效价值分析数据库一键初始化
================================
创建数据库（若不存在）+ 两张人效表，并可选做端到端写读自检。

用法：
    python init_ai_efficiency_database.py            # 建库 + 建表 + 打印结果
    python init_ai_efficiency_database.py --verify   # 额外写入自检记录 → 查询 → 清理
    python init_ai_efficiency_database.py --config   # 打印当前人效核算配置

连接参数读取 core/config_manager.py（可用环境变量覆盖）：
    PLC_DB_HOST / PLC_DB_PORT / PLC_DB_USER / PLC_DB_PASSWORD / PLC_DB_NAME
    （默认 127.0.0.1:3306，root/123456，库名 testdb）

说明：
  - server.py 启动时只建表不建库（init_ai_efficiency_tables()），首次部署
    需先运行本脚本（或手工 CREATE DATABASE）。
  - 核算系数/工时单价等业务配置在 config/ai_efficiency_config.json，
    改后热生效（无需重启），历史数据不回溯。
  - 全程幂等，可重复执行。
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pymysql  # noqa: E402

from core.config_manager import get_db_config  # noqa: E402
from ai_efficiency.models import (  # noqa: E402
    init_ai_efficiency_tables,
)
from ai_efficiency.repo import (  # noqa: E402
    query_conversation_efficiency,
    query_records,
    query_summary,
    save_efficiency_record,
)
from core.ai_efficiency import (  # noqa: E402
    SOURCE_CONVERSATION,
    SOURCE_SKILL,
    compute_savings,
    describe_config,
)

TEST_USER_ID = 999999999
TEST_THREAD_PREFIX = "__init_selftest__"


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
    """端到端自检：写入会话级 + 技能级记录 → 汇总查询 → 清理测试数据。

    使用独立的 event_id / 测试用户ID(999999999)，不与真实数据冲突。
    """
    import datetime as _dt

    today = _dt.date.today()
    thread_id = TEST_THREAD_PREFIX + uuid.uuid4().hex[:8]

    conv = compute_savings(600_000, intent="oee", endpoint="/chat",
                           source_type=SOURCE_CONVERSATION)
    skill = compute_savings(120_000, intent="oee", skill_name="capacity-analysis",
                            endpoint="/chat", source_type=SOURCE_SKILL)
    assert conv and skill, "自检失败：人效计算返回空（检查配置 enabled 与最小耗时阈值）"

    ok1 = save_efficiency_record({
        **conv,
        "event_id": f"{thread_id}-conv",
        "user_id": TEST_USER_ID, "username": "init_selftest",
        "endpoint": "/chat", "intent": "oee", "thread_id": thread_id,
        "status": "ok", "metadata": {"source": "init_selftest"},
    })
    ok2 = save_efficiency_record({
        **skill,
        "event_id": f"{thread_id}-skill",
        "user_id": TEST_USER_ID, "username": "init_selftest",
        "endpoint": "/chat", "intent": "oee", "skill_name": "capacity-analysis",
        "thread_id": thread_id, "status": "ok",
    })
    if not (ok1 and ok2):
        raise RuntimeError("自检写入失败：save_efficiency_record 返回 False（查看日志）")

    summary = query_summary(today, today, TEST_USER_ID)
    assert summary["total_events"] >= 1, "自检读取失败：汇总未查到测试记录"
    print(f"    自检写入/读取 OK: 会话记录事件数={summary['total_events']}, "
          f"节省工时={summary['total_saved_hours']:.2f}h, "
          f"节省价值=¥{summary['total_saved_value']:.2f}, "
          f"平均折算系数={summary['avg_multiplier']:.2f}")

    conv_eff = query_conversation_efficiency(thread_id, TEST_USER_ID)
    print(f"    按会话溯源 OK: 事件数={conv_eff['total_events']}, "
          f"技能数={len(conv_eff['by_skill'])}")

    items, total = query_records(start=today, end=today, user_id=TEST_USER_ID)
    print(f"    明细分页 OK: 命中 {total} 条")

    # 清理测试数据（明细 + 日聚合）
    from core.config_manager import get_connection
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM ai_efficiency_record WHERE thread_id = %s", (thread_id,))
            cur.execute("DELETE FROM ai_efficiency_daily WHERE user_id = %s", (TEST_USER_ID,))
        conn.commit()
    finally:
        conn.close()
    print("    自检数据已清理")


def print_config() -> None:
    """打印当前生效的人效核算配置（系数 / 单价 / 公式）。"""
    cfg = describe_config()
    print("[配置] config/ai_efficiency_config.json（改后热生效，历史不回溯）")
    print(f"    enabled             : {cfg.get('enabled')}")
    print(f"    currency            : {cfg.get('currency')}")
    print(f"    formula             : {cfg.get('formula')}")
    print(f"    默认折算系数        : {cfg.get('default_multiplier')}")
    rate = cfg.get("labor_rate") or {}
    print(f"    默认工时单价        : {rate.get('default_hourly_rate')} 元/小时")
    print(f"    按意图工时单价      : {json.dumps(rate.get('rates'), ensure_ascii=False)}")
    print(f"    最小计耗时(ms)      : {cfg.get('min_elapsed_ms')}")
    print(f"    单次封顶工时(h)     : {cfg.get('max_saved_hours')}")
    print(f"    去重(技能不重复计)  : {cfg.get('dedupe_tool_under_conversation')}")
    mult = cfg.get("multipliers") or {}
    print(f"    按意图系数          : {json.dumps(mult.get('by_intent'), ensure_ascii=False)}")
    print(f"    按端点系数          : {json.dumps(mult.get('by_endpoint'), ensure_ascii=False)}")
    print(f"    按技能系数({len(mult.get('by_skill') or {})} 项): "
          f"{json.dumps(mult.get('by_skill'), ensure_ascii=False)}")
    print(f"    技能白名单({len(cfg.get('skill_whitelist') or [])} 项) / "
          f"黑名单({len(cfg.get('skill_blacklist') or [])} 项)")


def main() -> int:
    do_verify = "--verify" in sys.argv

    print("=" * 64)
    cfg = get_db_config()
    print(f"MySQL  : {cfg.host}:{cfg.port}  (user={cfg.user})")
    print(f"数据库 : {cfg.database}")

    print("[1/4] 创建数据库（若不存在）...")
    ensure_database()
    print(f"    OK: `{cfg.database}` 已就绪")

    print("[2/4] 创建人效表（若不存在）...")
    result = init_ai_efficiency_tables()
    failed = [t for t, ok in (result or {}).items() if not ok]
    if failed:
        print(f"    失败：{', '.join(failed)}（请检查账号权限 / MySQL 状态）")
        return 1
    print("    OK: ai_efficiency_record（人效价值明细表）")
    print("    OK: ai_efficiency_daily（人效价值日聚合表）")

    print("[3/4] 校验表结构...")
    from core.config_manager import get_connection
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for table in ("ai_efficiency_record", "ai_efficiency_daily"):
                cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                cnt = cur.fetchone()[0]
                print(f"    {table}: 存在，当前 {cnt} 行")
    finally:
        conn.close()

    print("[4/4] 当前核算配置...")
    print_config()

    if do_verify:
        print("附加：端到端写读自检...")
        verify_write_path()

    print("=" * 64)
    print("全部完成。server.py 启动时自动建表，并随每次 AI 协作写入人效数据。")
    print("查询接口：GET /api/ai-efficiency/summary|timeline|by-intent|by-skill|by-user|records")
    return 0


if __name__ == "__main__":
    sys.exit(main())
