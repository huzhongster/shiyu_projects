#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 前端演示 Mock 数据生成器
============================================
用途：为前端页面（总览卡片 / 趋势折线 / 意图饼图 / 技能排行 / 用户排行 / 明细表）
      生成一份**跨时间、有分布特征**的仿真人效数据，使图表有真实观感。

流程：
    [1/5] 建库（若不存在）
    [2/5] 建表（ai_efficiency_record / ai_efficiency_daily）
    [3/5] 清理旧 Mock 数据（event_id 前缀 mock-）
    [4/5] 生成明细（真实用户名 × 时间衰减 × 周末低谷 × 意图/技能/入口分布）
    [5/5] 按日全量重建日聚合（复用 repo.rebuild_daily，与增量口径完全一致）

用法：
    python mock_ai_efficiency_data.py                      # 生成近 90 天数据（默认）
    python mock_ai_efficiency_data.py --days 180           # 生成近 180 天
    python mock_ai_efficiency_data.py --reset              # 先清空两张表再生成
    python mock_ai_efficiency_data.py --dry-run            # 只统计不写库
    python mock_ai_efficiency_data.py --preview            # 生成后打印各接口样例响应

幂等：event_id 形如 mock-YYYYMMDD-00001，重复执行不会产生重复数据
      （--reset 会先按前缀清除旧 Mock 数据；--truncate 清空整表，慎用）。

⚠️ 写入的是**演示数据**，event_id 统一带 `mock-` 前缀，随时可用 --reset 清除。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pymysql  # noqa: E402

from core.config_manager import get_connection, get_db_config  # noqa: E402
from core.ai_efficiency import (  # noqa: E402
    SOURCE_CONVERSATION,
    SOURCE_REPORT,
    SOURCE_SKILL,
    compute_savings,
    describe_config,
)
from ai_efficiency.models import init_ai_efficiency_tables  # noqa: E402

MOCK_PREFIX = "mock-"

# ============================================================
# 仿真参数（可调，影响图表观感）
# ============================================================

# 真实用户（取自 users 表，避免前端显示成陌生账号）；权重 = 活跃度
USERS: list[tuple[int, str, float]] = [
    (1, "lxy", 5.0),          # 小组长，重度使用
    (4, "huzhong", 4.0),
    (7, "admin", 2.5),
    (23, "Xindong", 3.5),
    (27, "赵树娜", 3.0),
    (29, "刘都", 2.5),
    (3, "lxy1", 1.8),
    (6, "lxy11", 1.5),
    (11, "lxy4", 1.4),
    (24, "lxy2", 1.2),
    (25, "lxy5", 1.1),
    (12, "18667931855", 0.9),
    (13, "13718520903", 0.8),
    (14, "17317968069", 0.7),
    (17, "13381131086", 0.6),
    (18, "18936114968", 0.5),
]

# 意图：权重 + 典型耗时区间(秒) + 可关联技能
INTENTS: list[dict[str, Any]] = [
    {
        "name": "root_cause", "weight": 28, "sec": (45, 210),
        "skills": ["root-cause-analysis", "company-fault-analysis", "seat-rca"],
        "title": "根因分析",
    },
    {
        "name": "capacity", "weight": 14, "sec": (35, 130),
        "skills": ["capacity-analysis", "plan-optimization"],
        "title": "产能分析",
    },
    {
        "name": "oee", "weight": 12, "sec": (30, 120),
        "skills": ["capacity-analysis"],
        "title": "OEE 分析",
    },
    {
        "name": "compare", "weight": 11, "sec": (25, 100),
        "skills": ["compare-analysis"],
        "title": "对比分析",
    },
    {
        "name": "complex", "weight": 8, "sec": (55, 180),
        "skills": ["complex-analysis"],
        "title": "复杂分析",
    },
    {
        "name": "health_inspection", "weight": 7, "sec": (30, 110),
        "skills": ["health-inspection"],
        "title": "健康巡检",
    },
    {
        "name": "device_report", "weight": 6, "sec": (25, 90),
        "skills": ["device-report"],
        "title": "设备报告",
    },
    {
        "name": "data_query", "weight": 8, "sec": (5, 20),
        "skills": [],  # 只读查询类技能在黑名单，不产生技能记录
        "title": "数据查询",
    },
    {
        "name": "chat", "weight": 3, "sec": (6, 30),
        "skills": ["html-anything", "excel-xlsx", "excel-chart",
                   "caiwuzhushou", "fp-financial-analyst", "fin-report-analysis"],
        "title": "通用问答",
    },
    {
        "name": "finance", "weight": 3, "sec": (25, 95),
        "skills": ["financial-statement-review",
                   "finance-digitalization-product-manager"],
        "title": "财务分析",
    },
]

# 入口权重（approve 走的也是重分析）
ENDPOINTS: list[tuple[str, int]] = [
    ("/chat/stream", 58),
    ("/chat", 28),
    ("/api/approve", 10),
    ("/recommended_questions", 4),
]

# 办公 Agent 技能完成（独立于对话，source_type=skill）
OFFICE_SKILLS: list[tuple[str, int]] = [
    ("html-anything", 22),
    ("excel-xlsx", 20),
    ("excel-chart", 16),
    ("caiwuzhushou", 14),
    ("fp-financial-analyst", 10),
    ("fin-report-analysis", 8),
    ("financial-statement-review", 6),
    ("finance-digitalization-product-manager", 4),
]

MODELS = ["deepseek-v4-flash", "deepseek-v4-pro", "qwen3-32b"]


# ============================================================
# 基础工具
# ============================================================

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


def _weighted(rng: random.Random, items: list[tuple[Any, float]]) -> Any:
    """按权重随机取一项。items = [(value, weight), ...]"""
    total = sum(w for _, w in items)
    r = rng.random() * total
    acc = 0.0
    for value, w in items:
        acc += w
        if r <= acc:
            return value
    return items[-1][0]


def _business_moment(rng: random.Random, day: date) -> datetime:
    """生成一个「上班时段」内的时间点（双峰：上午 9-11 点、下午 14-17 点）。"""
    peak = _weighted(rng, [("am", 45), ("pm", 45), ("noon", 6), ("night", 4)])
    if peak == "am":
        hour = rng.randint(8, 11)
    elif peak == "pm":
        hour = rng.randint(14, 17)
    elif peak == "noon":
        hour = rng.choice([12, 13])
    else:
        hour = rng.choice([7, 19, 20])
    return datetime.combine(
        day, time(hour, rng.randint(0, 59), rng.randint(0, 59))
    )


def _daily_volume(rng: random.Random, day: date, idx: int, total_days: int) -> int:
    """单日协作量：工作日高、周末低谷、随时间缓慢增长、带随机抖动。"""
    trend = 0.62 + 0.72 * (idx / max(total_days - 1, 1))   # 0.62 → 1.34
    if day.weekday() >= 5:                                  # 周六周日
        base = rng.randint(3, 9)
    elif day.weekday() == 0:                                # 周一开工高峰
        base = rng.randint(22, 33)
    else:
        base = rng.randint(16, 27)
    return max(1, int(round(base * trend * rng.uniform(0.85, 1.15))))


# ============================================================
# 明细生成
# ============================================================

def build_records(days: int, seed: int) -> list[dict[str, Any]]:
    """生成明细记录列表（纯内存，不触库）。"""
    rng = random.Random(seed)
    today = date.today()
    start = today - timedelta(days=days - 1)

    intent_pool = [(i, float(i["weight"])) for i in INTENTS]
    endpoint_pool = [(e, float(w)) for e, w in ENDPOINTS]

    records: list[dict[str, Any]] = []

    for idx in range(days):
        day = start + timedelta(days=idx)
        volume = _daily_volume(rng, day, idx, days)
        seq = 0

        for _ in range(volume):
            seq += 1
            created = _business_moment(rng, day)
            intent = _weighted(rng, intent_pool)
            endpoint = _weighted(rng, endpoint_pool)

            # ── 用户：约 2.5% 匿名（未登录/内嵌调用）──
            if rng.random() < 0.025:
                user_id, username = None, None
            else:
                user_id, username, _ = _weighted(
                    rng, [(u, u[2]) for u in USERS]
                )

            # ── 耗时：意图典型区间 × 个体抖动 ──
            # （超长会话单独在下方「超长会话」块注入，便于稳定演示 capped=1）
            lo, hi = intent["sec"]
            sec = rng.uniform(lo, hi) * rng.uniform(0.75, 1.3)
            elapsed_ms = max(4_000.0, round(sec * 1000, 2))

            # ── 状态：约 1.8% 失败（不进入人效统计）──
            status = "error" if rng.random() < 0.018 else "ok"

            # ── 来源：约 4% 由报告生成产生 ──
            source_type = SOURCE_REPORT if rng.random() < 0.04 else SOURCE_CONVERSATION

            conv_skills = intent["skills"]
            picked_skills = (
                rng.sample(conv_skills, rng.randint(1, min(2, len(conv_skills))))
                if conv_skills and rng.random() < 0.55 else []
            )

            thread_id = f"th-{day.strftime('%Y%m%d')}-{seq:05d}"
            event_id = f"{MOCK_PREFIX}{day.strftime('%Y%m%d')}-{seq:05d}"

            savings = compute_savings(
                elapsed_ms,
                intent=intent["name"],
                endpoint=endpoint,
                source_type=source_type,
            )
            if not savings:
                continue

            records.append({
                **savings,
                "event_id": event_id,
                "source_type": source_type,
                "user_id": user_id,
                "username": username,
                "endpoint": endpoint,
                "intent": intent["name"],
                "skill_name": None,
                "thread_id": thread_id,
                "request_id": f"req-{day.strftime('%Y%m%d')}-{seq:05d}",
                "status": status,
                "stat_date": day,
                "created_at": created,
                "metadata": {
                    "model": _weighted(rng, [(m, 1.0) for m in MODELS]),
                    "llm_call_count": rng.randint(2, 14),
                    "skills": picked_skills,
                    "mock": True,
                },
            })

            # ── 技能级明细：计入总量之外，仅供 /by-skill 下钻 ──
            for sname in picked_skills:
                s_sec = rng.uniform(8, 55)
                s_savings = compute_savings(
                    round(s_sec * 1000, 2), endpoint=endpoint,
                    skill_name=sname, source_type=SOURCE_SKILL,
                )
                if not s_savings:
                    continue
                records.append({
                    **s_savings,
                    "event_id": f"{event_id}-sk-{sname[:18]}",
                    "source_type": SOURCE_SKILL,
                    "user_id": user_id,
                    "username": username,
                    "endpoint": endpoint,
                    "intent": intent["name"],
                    "skill_name": sname,
                    "thread_id": thread_id,
                    "request_id": f"req-{day.strftime('%Y%m%d')}-{seq:05d}",
                    "status": "ok",
                    "stat_date": day,
                    "created_at": created + timedelta(seconds=rng.randint(3, 90)),
                    "metadata": {"mock": True, "parent_event_id": event_id},
                })

        # ── 办公 Agent 平台独立技能完成（不走对话入口）──
        office_volume = rng.randint(0, 5) if day.weekday() < 5 else rng.randint(0, 2)
        for k in range(office_volume):
            seq += 1
            created = _business_moment(rng, day)
            sname = _weighted(rng, [(s, float(w)) for s, w in OFFICE_SKILLS])
            s_savings = compute_savings(
                round(rng.uniform(20, 180) * 1000, 2),
                endpoint="/api/agent",
                skill_name=sname,
                source_type=SOURCE_SKILL,
            )
            if not s_savings:
                continue
            if rng.random() < 0.025:
                user_id, username = None, None
            else:
                user_id, username, _ = _weighted(rng, [(u, u[2]) for u in USERS])
            records.append({
                **s_savings,
                "event_id": f"{MOCK_PREFIX}{day.strftime('%Y%m%d')}-{seq:05d}-office",
                "source_type": SOURCE_SKILL,
                "user_id": user_id,
                "username": username,
                "endpoint": "/api/agent",
                "intent": None,
                "skill_name": sname,
                "thread_id": f"agent-{day.strftime('%Y%m%d')}-{k + 1:03d}",
                "request_id": None,
                "status": "ok",
                "stat_date": day,
                "created_at": created,
                "metadata": {"mock": True, "channel": "office_agent"},
            })

        # ── 超长会话：演示 max_saved_hours 封顶（capped=1）──
        # 每天 ~10% 概率产生一次，90 天下来稳定出现若干个封顶样本，
        # 又不至于因单次 40h 上限把总量口径拉高太多。
        if rng.random() < 0.10:
            seq += 1
            created = _business_moment(rng, day)
            long_intent = _weighted(rng, [
                (INTENTS[0], 60.0),   # root_cause
                (INTENTS[4], 25.0),   # complex
                (INTENTS[1], 15.0),   # capacity
            ])
            # 45~200 分钟：折算后必然超过 max_saved_hours(40h)
            elapsed_ms = round(rng.uniform(45, 200) * 60_000, 2)
            savings = compute_savings(
                elapsed_ms, intent=long_intent["name"], endpoint="/chat/stream",
                source_type=SOURCE_CONVERSATION,
            )
            if savings:
                user_id, username, _ = _weighted(rng, [(u, u[2]) for u in USERS])
                records.append({
                    **savings,
                    "event_id": f"{MOCK_PREFIX}{day.strftime('%Y%m%d')}-{seq:05d}-long",
                    "source_type": SOURCE_CONVERSATION,
                    "user_id": user_id,
                    "username": username,
                    "endpoint": "/chat/stream",
                    "intent": long_intent["name"],
                    "skill_name": None,
                    "thread_id": f"th-{day.strftime('%Y%m%d')}-{seq:05d}",
                    "request_id": f"req-{day.strftime('%Y%m%d')}-{seq:05d}",
                    "status": "ok",
                    "stat_date": day,
                    "created_at": created,
                    "metadata": {
                        "mock": True,
                        "long_session": True,
                        "wall_minutes": round(elapsed_ms / 60_000, 1),
                    },
                })

    return records


# ============================================================
# 写库
# ============================================================

_INSERT_SQL = """
INSERT INTO ai_efficiency_record
    (event_id, source_type, user_id, username, endpoint, intent, skill_name,
     thread_id, request_id, ai_elapsed_ms, multiplier, multiplier_key,
     hourly_rate, saved_hours, saved_value, currency, capped, status,
     metadata_json, created_at)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
ON DUPLICATE KEY UPDATE
    source_type = VALUES(source_type), user_id = VALUES(user_id),
    username = VALUES(username), endpoint = VALUES(endpoint),
    intent = VALUES(intent), skill_name = VALUES(skill_name),
    ai_elapsed_ms = VALUES(ai_elapsed_ms), multiplier = VALUES(multiplier),
    multiplier_key = VALUES(multiplier_key), hourly_rate = VALUES(hourly_rate),
    saved_hours = VALUES(saved_hours), saved_value = VALUES(saved_value),
    capped = VALUES(capped), status = VALUES(status),
    metadata_json = VALUES(metadata_json), created_at = VALUES(created_at)
"""


def insert_records(records: list[dict[str, Any]], batch: int = 500) -> int:
    """批量写入明细（显式指定 created_at 以支持历史数据回填）。"""
    conn = get_connection()
    written = 0
    try:
        for i in range(0, len(records), batch):
            chunk = records[i:i + batch]
            rows = []
            for r in chunk:
                rows.append((
                    r["event_id"][:64],
                    (r.get("source_type") or "conversation")[:32],
                    r.get("user_id"),
                    (r.get("username") or "")[:64] or None,
                    (r.get("endpoint") or "")[:64] or None,
                    (r.get("intent") or "")[:64] or None,
                    (r.get("skill_name") or "")[:128] or None,
                    (r.get("thread_id") or "")[:64] or None,
                    (r.get("request_id") or "")[:64] or None,
                    round(float(r.get("ai_elapsed_ms") or 0), 2),
                    round(float(r.get("multiplier") or 0), 4),
                    (r.get("multiplier_key") or "")[:64] or None,
                    round(float(r.get("hourly_rate") or 0), 4),
                    round(float(r.get("saved_hours") or 0), 4),
                    round(float(r.get("saved_value") or 0), 4),
                    (r.get("currency") or "CNY")[:8],
                    1 if r.get("capped") else 0,
                    (r.get("status") or "ok")[:16],
                    json.dumps(r.get("metadata"), ensure_ascii=False)
                    if r.get("metadata") else None,
                    r.get("created_at"),
                ))
            with conn.cursor() as cur:
                cur.executemany(_INSERT_SQL, rows)
            conn.commit()
            written += len(rows)
    finally:
        conn.close()
    return written


def reset_mock_data(truncate: bool = False) -> int:
    """清除旧演示数据。truncate=True 时清空整表（含真实数据，慎用）。

    非 truncate 模式只删 `mock-` 前缀的明细；日聚合交给后续
    `rebuild_daily()` 按日重建（它会先 DELETE 该日再按明细全量重算），
    因此不会影响区间外或真实数据对应的聚合行。
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if truncate:
                cur.execute("DELETE FROM ai_efficiency_record")
                cur.execute("DELETE FROM ai_efficiency_daily")
                n = cur.rowcount
                for t in ("ai_efficiency_record", "ai_efficiency_daily"):
                    try:
                        cur.execute(f"ALTER TABLE {t} AUTO_INCREMENT = 1")
                    except Exception:  # noqa: BLE001
                        pass
            else:
                cur.execute(
                    "DELETE FROM ai_efficiency_record WHERE event_id LIKE %s",
                    (MOCK_PREFIX + "%",),
                )
                n = cur.rowcount
        conn.commit()
        return n
    finally:
        conn.close()


def mock_dates() -> list[date]:
    """
    当前明细中所有含 mock 数据的日期（用于清理后精确重建日聚合）。
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT DATE(created_at) FROM ai_efficiency_record "
                "WHERE event_id LIKE %s ORDER BY 1",
                (MOCK_PREFIX + "%",),
            )
            return [r[0] for r in cur.fetchall() if r[0]]
    finally:
        conn.close()


def clean_mock(dry_run: bool = False) -> int:
    """仅清除演示数据，并重建受影响日期的聚合（保留真实数据）。"""
    from ai_efficiency.repo import rebuild_daily

    days = mock_dates()
    if dry_run:
        print(f"    [dry-run] 将清除 {len(days)} 个日期的 mock 明细并重建聚合")
        return 0
    n = reset_mock_data()
    rebuilt = sum(rebuild_daily(d) for d in days)
    print(f"    ✅ 已删除 {n} 行 mock 明细，重建 {len(days)} 天聚合（{rebuilt} 行）")
    return n


def rebuild_all_days(days: int) -> tuple[int, int]:
    """按日重建日聚合（复用 repo.rebuild_daily，口径与增量写入完全一致）。"""
    from ai_efficiency.repo import rebuild_daily

    today = date.today()
    total_rows = 0
    for idx in range(days):
        day = today - timedelta(days=days - 1 - idx)
        total_rows += rebuild_daily(day)
    return days, total_rows


# ============================================================
# 预览
# ============================================================

def preview(days: int) -> None:
    """打印各查询接口的样例响应，便于前端对齐字段。"""
    from ai_efficiency.repo import (
        query_by_dimension,
        query_by_user,
        query_conversation_efficiency,
        query_records,
        query_summary,
        query_timeline,
    )

    today = date.today()
    start = today - timedelta(days=days - 1)

    def _dump(title: str, payload: Any) -> None:
        print(f"\n{'─' * 66}\n【{title}】")
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str)[:1800])

    _dump("GET /api/ai-efficiency/summary",
          query_summary(start, today, None))
    tl = query_timeline(start, today, None, "day")
    _dump(f"GET /api/ai-efficiency/timeline?granularity=day （共 {len(tl)} 天，示末 7 天）",
          tl[-7:])
    _dump("GET /api/ai-efficiency/timeline?granularity=month",
          query_timeline(start, today, None, "month"))
    _dump("GET /api/ai-efficiency/by-intent",
          query_by_dimension("intent", start, today, None, 10))
    _dump("GET /api/ai-efficiency/by-skill",
          query_by_dimension("skill", start, today, None, 10))
    _dump("GET /api/ai-efficiency/by-source",
          query_by_dimension("source", start, today, None, 10))
    _dump("GET /api/ai-efficiency/by-user",
          query_by_user(start, today, 8))

    items, total = query_records(start, today, None, page=1, page_size=3)
    _dump(f"GET /api/ai-efficiency/records （total={total}，示 3 条）", items)

    first_thread = items[0]["thread_id"] if items else None
    if first_thread:
        _dump(f"GET /api/ai-efficiency/conversation/{first_thread}",
              query_conversation_efficiency(first_thread, None))


# ============================================================
# 主流程
# ============================================================

def main() -> int:
    ap = argparse.ArgumentParser(
        description="AI 人效价值分析 — 前端演示 Mock 数据生成器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--days", type=int, default=90, help="生成近 N 天数据（默认 90）")
    ap.add_argument("--seed", type=int, default=20260914, help="随机种子（默认固定，保证可复现）")
    ap.add_argument("--reset", action="store_true", help="生成前清除旧 Mock 数据（mock- 前缀）")
    ap.add_argument("--truncate", action="store_true", help="生成前清空两张表（含真实数据，慎用）")
    ap.add_argument("--clean", action="store_true", help="仅清除演示数据并重建受影响日聚合，不生成新数据")
    ap.add_argument("--no-rebuild", action="store_true", help="跳过日聚合重建（不建议）")
    ap.add_argument("--preview", action="store_true", help="生成后打印各接口样例响应")
    ap.add_argument("--dry-run", action="store_true", help="只生成并统计，不写数据库")
    args = ap.parse_args()

    if args.days < 1 or args.days > 1090:
        print(f"❌ --days 需在 1~1090 之间，收到 {args.days}")
        return 1

    print("=" * 66)
    print("AI 人效价值分析 — 演示 Mock 数据生成")
    print("=" * 66)

    cfg = describe_config()
    if not cfg.get("enabled"):
        print("⚠️  当前 config/ai_efficiency_config.json 中 enabled=false，")
        print("    计算层会拒绝对所有事件计费，Mock 将为空。请先开启后再执行。")
        return 1
    print(f"人效开关 : 已启用 | 币种 {cfg.get('currency')} | "
          f"默认系数 {cfg.get('default_multiplier')} | "
          f"默认单价 {((cfg.get('labor_rate') or {}).get('default_hourly_rate'))} 元/小时")

    # ── --clean：只清理，不生成 ──
    if args.clean:
        print("\n[clean] 清除演示数据...")
        clean_mock(dry_run=args.dry_run)
        print("=" * 66)
        return 0

    # ── [1/5] 建库 ──
    if not args.dry_run:
        print("\n[1/5] 创建数据库（若不存在）...")
        print(f"    OK: `{ensure_database()}` 已就绪")
    else:
        print("\n[1/5] 跳过建库（--dry-run）")

    # ── [2/5] 建表 ──
    if not args.dry_run:
        print("[2/5] 创建人效表（若不存在）...")
        try:
            result = init_ai_efficiency_tables()
            for t, ok in (result or {}).items():
                print(f"    {'OK' if ok else 'FAIL'}: {t}")
        except Exception as e:  # noqa: BLE001
            print(f"    ❌ 建表失败: {e}")
            return 1
    else:
        print("[2/5] 跳过建表（--dry-run）")

    # ── [3/5] 清理 ──
    if args.reset or args.truncate:
        if args.dry_run:
            print("[3/5] 跳过清理（--dry-run）")
        else:
            print("[3/5] 清理旧数据...")
            n = reset_mock_data(truncate=args.truncate)
            print(f"    已删除 {n} 行"
                  f"{'（整表清空）' if args.truncate else '（仅 mock- 前缀明细）'}")
    else:
        print("[3/5] 保留既有数据（幂等覆盖同 event_id；如需清理用 --reset）")

    # ── [4/5] 生成 ──
    print(f"[4/5] 生成近 {args.days} 天明细...")
    records = build_records(args.days, args.seed)

    by_source: dict[str, int] = {}
    by_intent: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_date: dict[str, int] = {}
    capped = 0
    total_hours = total_value = 0.0
    for r in records:
        by_source[r["source_type"]] = by_source.get(r["source_type"], 0) + 1
        if r.get("intent"):
            by_intent[r["intent"]] = by_intent.get(r["intent"], 0) + 1
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        d = str(r["stat_date"])
        by_date[d] = by_date.get(d, 0) + 1
        capped += 1 if r.get("capped") else 0
        if r["source_type"] != SOURCE_SKILL:
            total_hours += r["saved_hours"]
            total_value += r["saved_value"]

    print(f"    生成 {len(records)} 条明细，覆盖 {len(by_date)} 天")
    print(f"    ├─ 来源分布   : {by_source}")
    print(f"    ├─ 状态分布   : {by_status}")
    print(f"    ├─ 日均条数   : {len(records) / max(len(by_date), 1):.1f}")
    print(f"    ├─ 封顶事件   : {capped} 条")
    print(f"    └─ 主记录口径 : 节省 {total_hours:,.2f} 小时 / 价值 ¥{total_value:,.2f}"
          f"（技能明细不计入总量）")
    print(f"    意图分布     : {dict(sorted(by_intent.items(), key=lambda kv: -kv[1]))}")

    if args.dry_run:
        print("\n[dry-run] 未写数据库。")
        return 0

    written = insert_records(records)
    print(f"    ✅ 写入 {written} 行到 ai_efficiency_record")

    # ── [5/5] 重建日聚合 ──
    if args.no_rebuild:
        print("[5/5] 跳过日聚合重建（--no-rebuild）")
        print("    ⚠️  未重建时接口仍会读到旧聚合，请慎用。")
    else:
        print(f"[5/5] 按日重建日聚合（{args.days} 天）...")
        n_days, n_rows = rebuild_all_days(args.days)
        print(f"    ✅ {n_days} 天，聚合 {n_rows} 行")

    if args.preview:
        preview(args.days)

    print("\n" + "=" * 66)
    print("完成。前端可调用以下接口查看演示数据：")
    print("  GET /api/ai-efficiency/summary")
    print("  GET /api/ai-efficiency/overview?top=10")
    print("  GET /api/ai-efficiency/timeline?granularity=day|week|month")
    print("  GET /api/ai-efficiency/by-intent | by-skill | by-source")
    print("  GET /api/ai-efficiency/by-user        （仅 admin）")
    print("  GET /api/ai-efficiency/records?page=1&page_size=20")
    print("清除演示数据：python mock_ai_efficiency_data.py --clean")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(main())
